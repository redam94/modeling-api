"""The assistant's tools (v0.24 U2): what a model may read and propose, as the signed-in person.

For every tool:

* **the caller's own permissions, in the caller's own project** — a viewer gets what the
  tool's route gives them; a member of another project and a member of another tenant get a
  refusal for this project's ids and their own data for a list, exactly as the route answers;
  a role without the permission is refused; no tool takes a tenant, a project or a user;
* **the project's data level** — at ``off`` only the catalog tools exist and nothing of the
  project is read; ``summaries`` adds names, the schema, metrics, the scorecard, stored
  problems and captions; ``details`` adds column profiles, a log tail and spec text; a cell of
  a dataset is never sent at any level;
* **proposals** never run anything: the body passes the real operation's request model and
  names only things of the caller's project.

Tools are called through :func:`mapi_server.services.assistant.tools.call_tool` with the
:class:`~mapi_server.services.assistant.tools.ToolEnv` of a real request (captured from a turn
of that caller), and through ``POST /v1/assistant/turns`` for what the model is offered.
"""

from __future__ import annotations

import json
from collections.abc import AsyncIterator, Iterator, Mapping
from dataclasses import replace
from typing import Any

import httpx
import pytest
from mapi_server.context import ServerContext
from mapi_server.db import models as m
from mapi_server.services.assistant import loop, tools
from mapi_server.services.assistant.fake import FakeAssistantModels, FakeTurnStep
from mapi_server.services.assistant.loop import TaskSpec
from mapi_server.services.runs import now
from mapi_server_testkit.builders import ready_dataset
from mapi_server_testkit.identity import Caller
from mapi_server_testkit.plots import model_with_plots
from mapi_spec._dto import new_id
from mapi_spec.api import ENDPOINTS, ROUTE_ACCESS, RunCreate
from mapi_spec.assistant import ASSISTANT_MAX_PROPOSALS, ChooserPlan, Proposal, SetupPlan
from mapi_spec.assistant_tools import (
    ASSISTANT_TOOL_NAMES,
    ASSISTANT_TOOLS,
    SUBMIT_RESULT,
    assistant_tool,
)
from mapi_spec.errors import ErrorCode, Problem
from mapi_spec.tenancy import ProjectRole
from sqlalchemy import func, select, update
from test_assistant_turns import (
    TURNS,
    ask,
    call,
    function_responses,
    people,
    scoped,
    set_level,
    submit,
    turn,
)
from test_assistant_turns import app as app  # the fixtures of the turn tests
from test_assistant_turns import client as client
from test_assistant_turns import models as models
from test_assistant_turns import settings as settings

pytestmark = [pytest.mark.integration, pytest.mark.filterwarnings("ignore")]

# what the seed plants, and the least data level at which each may be sent to the model
CELL = "CELL-VALUE-7731"  # a value of a row: never
PROFILE_ONLY = 4711  # a count of a column profile: details
LABEL = "LABEL-OF-A-DIMENSION-55"  # a label of a dimension: details
LOG_LINE = "LOG-LINE-MARK-2206"  # a line of a run's log: details
SPEC_MARK = "time_holdout"  # text of the spec (its split): details
COLUMN = "col_sales_mark"  # a column name: details (profiles)
PROBLEM = "PROBLEM-DETAIL-MARK-91"  # a run's stored problem: summaries
CAPTION = "CAPTION-MARK-3340"  # a chart caption: summaries
TEMPLATE = "TEMPLATE-NAME-MARK-18"  # a report template's name: summaries
WORKFLOW = "workflow-name-mark-64"  # a workflow's name: summaries
DESCRIPTION = "DATASET-DESCRIPTION-MARK-07"  # a dataset's description: summaries

PROJECT_TOOLS = tuple(
    t.name for t in ASSISTANT_TOOLS if t.kind == "read" and t.name not in tools.CATALOG_TOOLS
)


# ================================================================================== seeding


async def seed(
    ctx: ServerContext,
    tenant: str,
    project: str,
    tag: str = "",
    texts: Mapping[str, str] | None = None,
) -> dict[str, Any]:
    """A dataset, a spec, a fit run with a stored problem and a log, a model version with
    charts, a workflow and a report template in ``tenant/project``. ``tag`` makes every
    planted text of this project its own; ``texts`` replaces planted texts by name."""
    t = {
        "column": COLUMN + tag,
        "problem": PROBLEM + tag,
        "log": LOG_LINE + tag,
        "caption": CAPTION + tag,
        "template": TEMPLATE + tag,
        "workflow": WORKFLOW + tag,
        "description": DESCRIPTION + tag,
        **(texts or {}),
    }
    there = scoped(ctx, tenant, project)
    model = await model_with_plots(there)
    async with ctx.db.session() as s:
        mv = await s.get(m.ModelVersion, model["mv_id"])
        assert mv is not None
        run = await s.get(m.Run, mv.run_id)
        assert run is not None and run.spec_id is not None
        ds = (
            await s.execute(
                select(m.Dataset).where(
                    m.Dataset.tenant_id == tenant, m.Dataset.project_id == project
                )
            )
        ).scalar_one()
        dv = await s.get(m.DatasetVersion, (ds.id, 1))
        assert dv is not None
        ds.description = t["description"]
        dv.columns = [
            {
                "name": t["column"],
                "dtype": "number",
                "n_rows": 48,
                "n_missing": 0,
                "n_distinct": PROFILE_ONLY,
                "min": 1.5,
                "max": 99.5,
                "sample": [CELL + tag, 12.5],
            }
        ]
        dv.data_schema = {
            "dims": {
                "t": {"kind": "time", "policy": "extend", "freq": "MS"},
                "market": {"kind": "categorical"},
            },
            "vars": {"y": {"dims": ["t"], "dtype": "float64", "role": "target"}},
        }
        dv.summary = {
            "vars": ["y"],
            "coords": {
                "t": {"kind": "time", "size": 48, "start": "2020-01-01", "end": "2023-12-01",
                      "freq": "MS", "contiguous": True},
                "market": {"kind": "categorical", "size": 2, "values": [LABEL + tag, "south"],
                           "contiguous": True},
            },
        }  # fmt: skip
        run.problem = Problem.from_code(ErrorCode.SCHEMA_INVALID, t["problem"]).model_dump(
            mode="json", exclude_none=True
        )
        for seq, line in enumerate(("starting", t["log"], "done")):
            s.add(
                m.RunLog(
                    run_id=run.id, attempt=1, seq=seq, ts=now(), stream="stdout", line=line,
                    tenant_id=tenant, project_id=project,
                )
            )  # fmt: skip
        await s.execute(
            update(m.Plot)
            .where(m.Plot.model_version_id == mv.id)
            .values(caption_plain=t["caption"])
        )
        workflow = m.Workflow(
            id=new_id("wf"), name=t["workflow"], tenant_id=tenant, project_id=project
        )
        template = m.ReportTemplate(
            id=new_id("rtp"), name=t["template"], format="pptx", state="ready", size_bytes=10,
            pdf={}, bucket="b", object_name="o", upload={}, upload_expires_at=now(),
            sha256="sha256:" + "0" * 64, template_object="t", template_generation=1,
            template_sha256="sha256:" + "0" * 64,
            tenant_id=tenant, project_id=project,
        )  # fmt: skip
        s.add_all([workflow, template])
        await s.flush()
        return {
            "dataset_id": ds.id,
            "dataset": ds.name,
            "run_id": run.id,
            "spec_id": run.spec_id,
            "model_id": mv.model_id,
            "version": mv.version,
            "workflow_id": workflow.id,
            "template_id": template.id,
        }


def args_for(name: str, ids: Mapping[str, Any]) -> dict[str, Any]:
    """Arguments that name the seeded things of one project."""
    by_tool: dict[str, dict[str, Any]] = {
        "recommend_models": {"goal": ["forecast"]},
        "get_model_about": {"item_id": "weekly_forecast"},
        "explain_term": {"term": "return_on_media"},
        "list_datasets": {"limit": 20},
        "get_dataset_summary": {"dataset_id": ids["dataset_id"]},
        "detect_roles": {"dataset_id": ids["dataset_id"], "template_id": "weekly_forecast"},
        "list_runs": {"limit": 20},
        "get_run": {"run_id": ids["run_id"]},
        "get_model_version": {"model_id": ids["model_id"], "version": ids["version"]},
        "list_plots": {"model_id": ids["model_id"], "version": ids["version"]},
        "list_explorations": {"model_id": ids["model_id"], "version": ids["version"]},
        "list_workflows": {"limit": 20},
        "get_spec": {"spec_id": ids["spec_id"]},
        "propose_fit": {"spec_id": ids["spec_id"], "revision": 1},
        "propose_exploration": {
            "target": "model", "id": ids["model_id"], "version": ids["version"],
        },
        "propose_report_export": {
            "model_id": ids["model_id"], "version": ids["version"], "format": "pptx",
        },
        "propose_workflow_run": {"workflow_id": ids["workflow_id"]},
        "propose_save_spec": {},
    }  # fmt: skip
    return by_tool.get(name, {})


# ================================================================================= fixtures


@pytest.fixture
def all_tasks() -> Iterator[None]:
    """Stand-ins for the model paths of ``choose_model`` and ``setup_analysis`` that take any
    result, so the tests of the tool surface reach the tools of those tasks with a plain
    script. (The tasks' own checks have their own tests.) The real paths come back after."""
    real = dict(loop._TASKS)
    explain = real["explain"]
    setup = SetupPlan.model_validate(SetupPlan.model_json_schema()["examples"][0])
    loop.register_task(
        TaskSpec("choose_model", "Test.", explain.submit, lambda _: ChooserPlan(), lambda _: "ok")
    )
    loop.register_task(
        TaskSpec("setup_analysis", "Test.", explain.submit, lambda _: setup, lambda _: "ok")
    )
    try:
        yield
    finally:
        loop._TASKS.clear()
        loop._TASKS.update(real)


@pytest.fixture
def envs(monkeypatch: pytest.MonkeyPatch) -> list[tools.ToolEnv]:
    """Every :class:`ToolEnv` a turn used (the real request's context and authentication)."""
    seen: list[tools.ToolEnv] = []
    real = tools.call_tool

    async def spy(env: tools.ToolEnv, *a: Any, **kw: Any) -> tools.ToolOutcome:
        seen.append(env)
        return await real(env, *a, **kw)

    monkeypatch.setattr(tools, "call_tool", spy)
    return seen


async def env_of(
    caller: Caller, models: FakeAssistantModels, envs: list[tools.ToolEnv], **changes: Any
) -> tools.ToolEnv:
    """The tool environment of a real turn of ``caller`` (``changes`` replace fields)."""
    models.script = [call("explain_term", term="return_on_media"), submit()]
    assert turn(await caller.post(TURNS, json=ask())).fallback is None
    # every tool is declared here, so what refuses a call below is the call's own check (the
    # level, the arguments, the permission), not the list of the turn
    return replace(envs[-1], **{"declared": frozenset(ASSISTANT_TOOL_NAMES), **changes})


async def run(env: tools.ToolEnv, name: str, args: Mapping[str, Any]) -> dict[str, Any]:
    """One call of ``name`` as a turn of one of its own tasks would make it."""
    task = assistant_tool(name).tasks[0]
    return (await tools.call_tool(replace(env, task=task), name, args)).response


def result(response: dict[str, Any]) -> Any:
    assert "result" in response, response
    return response["result"]


def code(response: dict[str, Any]) -> str:
    assert "error" in response, response
    return str(response["error"]["code"])


@pytest.fixture
async def world(ctx: ServerContext, client: httpx.AsyncClient) -> AsyncIterator[dict[str, Any]]:
    """Three projects with their own data, and the people of the turn tests, each with a key
    where they can have one."""
    who = await people(
        ctx, client, keys_for=("viewer", "editor", "runner", "admin", "labs", "outsider")
    )
    mine = await seed(ctx, "acme", "default")
    theirs = await seed(ctx, "other", "default", "-OTHER")
    labs_ds, _ = await ready_dataset(scoped(ctx, "acme", "labs"), name="labsdata")
    for tenant, project in (("acme", "default"), ("acme", "labs"), ("other", "default")):
        await set_level(ctx, tenant, project, "details")
    yield {**who, "ids": mine, "other_ids": theirs, "labs_dataset_id": labs_ds.id}


# ============================================================================ the declarations


def test_every_tool_has_a_handler_and_names_what_it_reuses() -> None:
    assert set(tools.REUSES) == set(ASSISTANT_TOOL_NAMES)
    assert set(tools._READ) | set(tools._PROPOSE) == set(ASSISTANT_TOOL_NAMES)
    assert {t.name for t in ASSISTANT_TOOLS if t.data == "off"} == tools.CATALOG_TOOLS
    served = {e.operation_id for e in ENDPOINTS}
    for t in ASSISTANT_TOOLS:
        for op in (*t.access, *tools._EXTRA_ACCESS.get(t.name, ()),
                   *tools._DETAILS_ACCESS.get(t.name, ())):  # fmt: skip
            assert op in served and op in ROUTE_ACCESS, (t.name, op)


def test_no_tool_takes_a_tenant_a_project_or_a_user() -> None:
    for t in ASSISTANT_TOOLS:
        fields = set(t.args.model_fields)
        assert not fields & {"tenant", "tenant_id", "project", "project_id", "user", "user_id"}
        assert t.args.model_config.get("extra") == "forbid", t.name


# =========================================================== the caller's own project, as the route


async def test_each_read_tool_gives_a_viewer_what_its_route_gives(
    ctx: ServerContext,
    world: dict[str, Any],
    models: FakeAssistantModels,
    envs: list[tools.ToolEnv],
) -> None:
    viewer, ids = world["viewer"], world["ids"]
    env = await env_of(viewer, models, envs)
    assert env.level == "details" and env.auth.context is not None
    assert env.auth.context.role is ProjectRole.VIEWER

    async def tool(name: str) -> Any:
        return result(await run(env, name, args_for(name, ids)))

    async def route(path: str, **kw: Any) -> Any:
        r = await viewer.get(path, **kw)
        assert r.status_code == 200, (path, r.text)
        return r.json()

    # ---- the project
    assert (
        [d["id"] for d in (await tool("list_datasets"))["items"]]
        == [d["id"] for d in (await route("/v1/datasets"))["items"]]
        == [ids["dataset_id"]]
    )
    ds = await route(f"/v1/datasets/{ids['dataset_id']}")
    dv = await route(f"/v1/datasets/{ids['dataset_id']}/versions/1")
    got = await tool("get_dataset_summary")
    assert (got["id"], got["name"], got["latest_version"]) == (ds["id"], ds["name"], 1)
    assert got["status"] == dv["status"] == "ready"
    assert [d["name"] for d in got["dims"]] == list(dv["data_schema"]["dims"])
    assert [v["name"] for v in got["variables"]] == list(dv["data_schema"]["vars"])
    runs = await route("/v1/runs", params={"limit": 20})
    assert [r["id"] for r in (await tool("list_runs"))["items"]] == [r["id"] for r in runs["items"]]
    one = await route(f"/v1/runs/{ids['run_id']}")
    got = await tool("get_run")
    assert (got["id"], got["state"], got["kind"]) == (one["id"], one["state"], one["kind"])
    assert got["problem"]["detail"] == one["problem"]["detail"] == PROBLEM
    mv = await route(f"/v1/models/{ids['model_id']}/versions/1")
    got = await tool("get_model_version")
    assert got["metrics"] == mv["metrics"] and got["run_id"] == mv["run_id"]
    assert got["scorecard"]["overall"] == mv["scorecard"]["overall"]
    assert [i["code"] for i in got["scorecard"]["items"]] == [
        i["code"] for i in mv["scorecard"]["items"]
    ]
    plots = await route(f"/v1/models/{ids['model_id']}/versions/1/plots")
    got = await tool("list_plots")
    assert [(p["id"], p["title"], p["caption_plain"]) for p in got["items"]] == [
        (p["id"], p["title"], p["caption_plain"]) for p in plots["items"]
    ]
    assert len(got["items"]) == 4 and got["items"][0]["caption_plain"] == CAPTION
    saved = await route(f"/v1/models/{ids['model_id']}/versions/1/explorations")
    assert [e["run_id"] for e in (await tool("list_explorations"))["items"]] == [
        e["run"]["id"] for e in saved["items"]
    ]
    flows = await route("/v1/workflows", params={"archived": "false"})
    got = await tool("list_workflows")
    assert (
        [(w["id"], w["name"]) for w in got["items"]]
        == [(w["id"], w["name"]) for w in flows["items"]]
        == [(ids["workflow_id"], WORKFLOW)]
    )
    templates = await route("/v1/report-templates")
    got = await run(replace(env, task="report_plan"), "list_report_templates", {})
    assert [(t["id"], t["name"]) for t in result(got)["items"]] == [
        (t["id"], t["name"]) for t in templates
    ]
    assert (ids["template_id"], TEMPLATE) in [(t["id"], t["name"]) for t in templates]
    spec = await route(f"/v1/specs/{ids['spec_id']}")
    got = await tool("get_spec")
    assert (got["name"], got["revision"], got["valid"]) == (
        spec["name"], spec["latest"]["revision"], spec["latest"]["valid"],
    )  # fmt: skip
    assert got["text"] == spec["latest"]["yaml"].strip() and got["text_cut"] is False
    r = await viewer.post(
        "/v1/guided/detect-roles",
        json={
            "template_id": "weekly_forecast",
            "dataset": f"dataset://default/{ids['dataset']}",
            "stored": True,
        },
    )
    assert r.status_code == 200, r.text
    got = await tool("detect_roles")
    assert [q["question_id"] for q in got["questions"]] == [
        q["question_id"] for q in r.json()["questions"]
    ]

    # ---- the catalog (the same for everyone)
    ranked = await route("/v1/catalog/recommendations", params={"goal": "forecast", "limit": 5})
    got = await tool("recommend_models")
    assert [(i["kind"], i["id"]) for i in got["items"]] == [
        (i["kind"], i["id"]) for i in ranked["items"]
    ]
    assert got["items"] and got["answered"] == ranked["answered"]
    abouts = await route("/v1/catalog/abouts", params={"limit": 200})
    about = next(a for a in abouts["items"] if a["id"] == "weekly_forecast")
    got = await tool("get_model_about")
    assert got["items"][0]["title"] == about["about"]["title"]
    assert got["items"][0]["summary_plain"] == about["about"]["summary_plain"]
    guided = await route("/v1/guided/templates")
    assert [t["id"] for t in (await tool("list_guided_templates"))["items"]] == [
        t["id"] for t in guided["items"]
    ]
    gallery = await route("/v1/workflow-templates", params={"limit": 200})
    assert [t["id"] for t in (await tool("list_workflow_templates"))["items"]] == [
        t["id"] for t in gallery["items"]
    ]
    assert (await tool("explain_term"))["text"]


async def test_another_project_and_another_tenant_get_only_their_own(
    ctx: ServerContext,
    world: dict[str, Any],
    models: FakeAssistantModels,
    envs: list[tools.ToolEnv],
) -> None:
    ids, other_ids = world["ids"], world["other_ids"]
    labs = await env_of(world["labs"], models, envs)
    outsider = await env_of(world["outsider"], models, envs)
    assert (labs.auth.scope.tenant_id, labs.auth.scope.project_id) == ("acme", "labs")  # type: ignore[union-attr]
    assert outsider.auth.scope.tenant_id == "other"  # type: ignore[union-attr]

    takes_ids = [n for n in (*PROJECT_TOOLS, "propose_fit", "propose_exploration",
                             "propose_report_export", "propose_workflow_run")
                 if set(args_for(n, ids)) - {"limit"}]  # fmt: skip
    assert len(takes_ids) >= 10
    for who_, caller, env in (
        ("labs", world["labs"], labs),
        ("outsider", world["outsider"], outsider),
    ):
        for name in takes_ids:
            # this project's ids: refused, and nothing of it comes back
            response = await run(env, name, args_for(name, ids))
            assert code(response) in ("NOT_FOUND", "FORBIDDEN"), (who_, name, response)
            for mark in (PROBLEM, CAPTION, LOG_LINE, COLUMN, DESCRIPTION, WORKFLOW, TEMPLATE):
                assert mark not in json.dumps(response), (who_, name, mark)
        # ... as the routes answer the same caller
        for path in (
            f"/v1/datasets/{ids['dataset_id']}",
            f"/v1/runs/{ids['run_id']}",
            f"/v1/models/{ids['model_id']}/versions/1",
            f"/v1/models/{ids['model_id']}/versions/1/plots",
            f"/v1/specs/{ids['spec_id']}",
        ):
            assert (await caller.get(path)).status_code == 404, (who_, path)

    # a list is the caller's own project's list
    assert [d["id"] for d in result(await run(labs, "list_datasets", {}))["items"]] == [
        world["labs_dataset_id"]
    ]
    assert [d["id"] for d in (await world["labs"].get("/v1/datasets")).json()["items"]] == [
        world["labs_dataset_id"]
    ]
    for name in ("list_runs", "list_workflows"):
        assert result(await run(labs, name, {}))["items"] == []
    listed = result(await run(replace(labs, task="report_plan"), "list_report_templates", {}))
    assert all(t["builtin"] for t in listed["items"])

    assert [d["id"] for d in result(await run(outsider, "list_datasets", {}))["items"]] == [
        other_ids["dataset_id"]
    ]
    got = result(await run(outsider, "get_run", {"run_id": other_ids["run_id"]}))
    assert got["problem"]["detail"] == PROBLEM + "-OTHER"
    got = result(await run(outsider, "list_workflows", {}))
    assert [w["name"] for w in got["items"]] == [WORKFLOW + "-OTHER"]


async def test_a_call_cannot_name_another_project_tenant_or_person(
    ctx: ServerContext,
    world: dict[str, Any],
    models: FakeAssistantModels,
    envs: list[tools.ToolEnv],
) -> None:
    env = await env_of(world["viewer"], models, envs)
    ids, other_ids = world["ids"], world["other_ids"]
    for extra in (
        {"project_id": "labs"},
        {"tenant_id": "other"},
        {"project": "other/default"},
        {"user_id": world["admin_user"].id},
        {"X-Mapi-Project": "other/default"},
    ):
        response = await run(env, "get_run", {"run_id": other_ids["run_id"], **extra})
        assert code(response) == "INVALID_ARGUMENTS", (extra, response)
        assert PROBLEM not in json.dumps(response)
        response = await run(env, "list_runs", {"limit": 5, **extra})
        assert code(response) == "INVALID_ARGUMENTS", (extra, response)
    # a dataset reference of another project inside an id argument is not an id
    response = await run(env, "get_dataset_summary", {"dataset_id": "dataset://labs/labsdata"})
    assert code(response) == "INVALID_ARGUMENTS"
    # the control: the same call without the extra argument reads the caller's own run
    assert result(await run(env, "get_run", {"run_id": ids["run_id"]}))["id"] == ids["run_id"]


async def test_a_role_without_the_permission_is_refused_by_every_project_tool(
    ctx: ServerContext,
    world: dict[str, Any],
    models: FakeAssistantModels,
    envs: list[tools.ToolEnv],
) -> None:
    """The route gate keeps a client out of the assistant altogether. The tools do not rely on
    it: with a client's permissions each project tool refuses, and reads nothing."""
    env = await env_of(world["viewer"], models, envs)
    assert env.auth.context is not None
    as_client = replace(
        env,
        auth=replace(
            env.auth,
            context=env.auth.context.model_copy(
                update={"role": ProjectRole.CLIENT, "tenant_role": None}
            ),
        ),
    )
    ids = world["ids"]
    for name in (*PROJECT_TOOLS, "propose_fit", "propose_exploration", "propose_report_export",
                 "propose_workflow_run"):  # fmt: skip
        response = await run(as_client, name, args_for(name, ids))
        assert code(response) == "FORBIDDEN", (name, response)
        assert not tools.permitted(assistant_tool(name), as_client.auth, "details"), name
    # the catalog tools need no project permission, as their routes need none
    assert "result" in await run(as_client, "explain_term", {"term": "return_on_media"})


async def test_proposals_need_the_permission_of_the_operation_they_name(
    ctx: ServerContext,
    world: dict[str, Any],
    models: FakeAssistantModels,
    envs: list[tools.ToolEnv],
) -> None:
    ids = world["ids"]
    can: dict[str, set[str]] = {}
    for role in ("viewer", "editor", "runner", "admin"):
        env = await env_of(world[role], models, envs)
        can[role] = set()
        for name in ("propose_fit", "propose_exploration", "propose_report_export",
                     "propose_workflow_run"):  # fmt: skip
            response = await run(env, name, args_for(name, ids))
            offered = tools.permitted(assistant_tool(name), env.auth, env.level)
            if "result" in response:
                can[role].add(name)
            else:
                assert code(response) == "FORBIDDEN", (role, name, response)
            assert offered == ("result" in response), (role, name)  # offered = allowed
    # a viewer may read the model and so export its report; an editor may not start runs
    assert can["viewer"] == can["editor"] == {"propose_report_export"}
    assert can["runner"] == can["admin"] == {
        "propose_fit", "propose_exploration", "propose_report_export", "propose_workflow_run",
    }  # fmt: skip
    # the routes say the same to the same people
    body = {"kind": "fit", "spec_id": ids["spec_id"], "revision": 1}
    assert (await world["editor"].post("/v1/runs", json=body)).status_code == 403
    assert (await world["viewer"].post("/v1/runs", json=body)).status_code == 403


# ================================================================================ data levels


def _everything(responses: list[dict[str, Any]]) -> str:
    return json.dumps(responses, ensure_ascii=False)


async def _read_all(env: tools.ToolEnv, ids: Mapping[str, Any]) -> list[dict[str, Any]]:
    out = []
    for t in ASSISTANT_TOOLS:
        if t.kind == "read":
            out.append(await run(env, t.name, args_for(t.name, ids)))
    return out


async def test_each_planted_value_is_sent_only_at_its_level_and_a_cell_never(
    ctx: ServerContext,
    world: dict[str, Any],
    models: FakeAssistantModels,
    envs: list[tools.ToolEnv],
) -> None:
    ids = world["ids"]
    summaries_marks = (PROBLEM, CAPTION, TEMPLATE, WORKFLOW, DESCRIPTION)
    details_marks = (LABEL, LOG_LINE, SPEC_MARK, COLUMN, str(PROFILE_ONLY))
    seen: dict[str, str] = {}
    for level in ("off", "summaries", "details"):
        base = await env_of(world["viewer"], models, envs)  # a real request (level: details)
        env = await env_of(world["viewer"], models, envs, level=level)
        assert base.level == "details" and env.level == level
        responses = await _read_all(env, ids)
        seen[level] = _everything(responses)
        ok = {
            t.name
            for t, r in zip(
                [t for t in ASSISTANT_TOOLS if t.kind == "read"], responses, strict=True
            )
            if "result" in r
        }
        if level == "off":
            assert ok == tools.CATALOG_TOOLS
        elif level == "summaries":
            assert ok == {t.name for t in ASSISTANT_TOOLS if t.kind == "read"} - {"get_spec"}
        else:
            assert ok == {t.name for t in ASSISTANT_TOOLS if t.kind == "read"}
    for mark in (CELL, "12.5"):  # the sample values of the column profile
        for level, blob in seen.items():
            assert mark not in blob, (mark, level)
    for mark in (*summaries_marks, *details_marks):
        assert mark not in seen["off"], mark  # nothing of the project at ``off``
    for mark in ("acme", ids["dataset_id"], ids["run_id"], ids["model_id"]):
        assert mark not in seen["off"], mark
    for mark in summaries_marks:
        assert mark in seen["summaries"] and mark in seen["details"], mark
    for mark in details_marks:
        assert mark not in seen["summaries"], mark
        assert mark in seen["details"], mark
    # at details the log comes oldest first, and only its end
    got = result(
        await run(await env_of(world["viewer"], models, envs), "get_run", {"run_id": ids["run_id"]})
    )
    assert [line["line"] for line in got["log_tail"]] == ["starting", LOG_LINE, "done"]


async def test_the_log_tail_is_the_end_of_the_log(
    ctx: ServerContext,
    world: dict[str, Any],
    models: FakeAssistantModels,
    envs: list[tools.ToolEnv],
) -> None:
    ids = world["ids"]
    async with ctx.db.session() as s:
        where = {"run_id": ids["run_id"], "attempt": 1, "ts": now(), "tenant_id": "acme",
                 "project_id": "default"}  # fmt: skip
        for seq in range(3, 3 + 100):
            s.add(m.RunLog(seq=seq, stream="stdout", line=f"line {seq}", **where))
        s.add(m.RunLog(seq=500, stream="user", line="a structured user line", **where))
    env = await env_of(world["viewer"], models, envs)
    tail = result(await run(env, "get_run", {"run_id": ids["run_id"]}))["log_tail"]
    assert len(tail) == tools.LOG_TAIL_LINES
    assert [x["line"] for x in tail] == [f"line {n}" for n in range(63, 103)]


async def test_what_a_turn_declares_follows_the_level_the_task_and_the_person(
    ctx: ServerContext, world: dict[str, Any], models: FakeAssistantModels, all_tasks: None
) -> None:
    async def declared(caller: Caller, task: str) -> set[str]:
        models.script = [submit()]
        r = await caller.post(TURNS, json={**ask(), "task": task})
        assert turn(r).fallback is None, r.text
        return set(models.tools_seen[-1]) - {SUBMIT_RESULT}

    def tools_of(task: str, level: str) -> set[str]:
        order = ("off", "summaries", "details")
        return {
            t.name for t in ASSISTANT_TOOLS
            if task in t.tasks and order.index(t.data) <= order.index(level)
        }  # fmt: skip

    proposals = {t.name for t in ASSISTANT_TOOLS if t.kind == "propose"}
    viewer_proposals = {"propose_report_export"}
    for level in ("off", "summaries", "details"):
        await set_level(ctx, "acme", "default", level)
        for task in ("explain", "choose_model", "setup_analysis"):
            if level == "off" and task != "choose_model":
                models.script = [submit()]
                r = await world["viewer"].post(TURNS, json={**ask(), "task": task})
                assert turn(r).fallback is not None  # the task needs more than the project sends
                continue
            want = tools_of(task, level)
            assert await declared(world["runner"], task) == want, (level, task)
            assert await declared(world["viewer"], task) == want - (proposals - viewer_proposals)
        if level == "off":
            assert await declared(world["runner"], "choose_model") <= tools.CATALOG_TOOLS


async def test_a_guided_locked_project_offers_no_tool_beyond_guided_mode(
    ctx: ServerContext, world: dict[str, Any], models: FakeAssistantModels
) -> None:
    async with ctx.db.session() as s:
        await s.execute(
            update(m.Project)
            .where(m.Project.tenant_id == "acme", m.Project.id == "default")
            .values(guided_locked=True)
        )
    beyond = {t.name for t in ASSISTANT_TOOLS if not t.guided and "explain" in t.tasks}
    assert beyond == {"list_explorations", "list_workflows", "get_spec", "propose_exploration",
                      "propose_workflow_run"}  # fmt: skip
    seen = {}
    for role in ("runner", "admin"):
        models.script = [
            FakeTurnStep(calls=[("get_spec", {"spec_id": world["ids"]["spec_id"]})], usage=10),
            submit(),
        ]
        assert turn(await world[role].post(TURNS, json=ask())).fallback is None
        seen[role] = set(models.tools_seen[-1])
        response = function_responses(models.calls[-1][1])[-1]["response"]
        # a locked person who asks for it anyway gets an error result, not the spec
        assert ("error" in response) == (role == "runner"), (role, response)
    assert not seen["runner"] & beyond
    assert beyond <= seen["admin"]  # who may change the project is not held by its lock


# ================================================================================ wrong calls


async def test_an_undeclared_tool_or_one_above_the_level_is_an_error_result(
    ctx: ServerContext,
    world: dict[str, Any],
    models: FakeAssistantModels,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ids = world["ids"]
    ran: list[str] = []
    for name, handler in list(tools._READ.items()):

        async def spy(env: Any, s: Any, args: Any, name: str = name, handler: Any = handler) -> Any:
            ran.append(name)
            return await handler(env, s, args)

        monkeypatch.setitem(tools._READ, name, spy)
    await set_level(ctx, "acme", "default", "summaries")
    models.script = [
        FakeTurnStep(
            calls=[
                ("delete_everything", {}),  # no such function
                ("get_secret_key", {"user_id": world["admin_user"].id}),
                ("get_spec", {"spec_id": ids["spec_id"]}),  # needs ``details``
                ("list_datasets", {}),  # a tool of another task
                ("list_report_templates", {}),  # a tool of the report route
                ("get_run", {"run_id": ids["run_id"], "project_id": "labs"}),  # another project
                ("get_run", {"run_id": ids["run_id"]}),  # the control
            ],
            usage=10,
        ),
        submit(),
    ]
    t = turn(await world["viewer"].post(TURNS, json=ask()))
    assert t.fallback is None and t.proposals == []
    answers = [r["response"] for r in function_responses(models.calls[-1][1])]
    assert [a.get("error", {}).get("code") for a in answers] == [
        "UNKNOWN_FUNCTION", "UNKNOWN_FUNCTION", "NOT_AVAILABLE", "NOT_AVAILABLE", "NOT_AVAILABLE",
        "INVALID_ARGUMENTS", None,
    ]  # fmt: skip
    assert ran == ["get_run"]  # only the control ran anything
    assert SPEC_MARK not in json.dumps(answers)
    assert answers[-1]["result"]["id"] == ids["run_id"]


# ================================================================================== proposals


async def _counts(ctx: ServerContext) -> dict[str, int]:
    async with ctx.db.session() as s:
        return {
            model.__tablename__: int(
                (await s.execute(select(func.count()).select_from(model))).scalar_one()
            )
            for model in (m.Run, m.Spec, m.SpecRevision, m.ReportExport)
        }


async def test_a_proposal_is_validated_scoped_and_never_run(
    ctx: ServerContext, world: dict[str, Any], models: FakeAssistantModels
) -> None:
    ids, other_ids = world["ids"], world["other_ids"]
    before = await _counts(ctx)
    models.script = [
        FakeTurnStep(
            calls=[
                ("propose_fit", {"spec_id": ids["spec_id"], "revision": 1}),
                ("propose_fit", {"spec_id": other_ids["spec_id"], "revision": 1}),  # not ours
                ("propose_fit", {"spec_id": ids["spec_id"], "revision": 7}),  # no such revision
                ("propose_fit", {"spec_id": ids["spec_id"], "revision": 0}),  # not a revision
                ("propose_fit", {"spec_id": ids["spec_id"], "revision": 1, "kind": "score"}),
                ("propose_report_export", {"model_id": ids["model_id"], "version": 1,
                                           "format": "pptx", "template_id": ids["template_id"]}),
                ("propose_report_export", {"model_id": ids["model_id"], "version": 1,
                                           "format": "pptx",
                                           "template_id": other_ids["template_id"]}),
                ("propose_workflow_run", {"workflow_id": ids["workflow_id"]}),
            ],
            usage=10,
        ),
        submit(),
    ]  # fmt: skip
    t = turn(await world["runner"].post(TURNS, json=ask("Fit it again and export the report.")))
    answers = [r["response"] for r in function_responses(models.calls[-1][1])]
    assert [a.get("error", {}).get("code") for a in answers] == [
        None, "NOT_FOUND", "NOT_FOUND", "INVALID_ARGUMENTS", "INVALID_ARGUMENTS", None,
        "NOT_FOUND", None,
    ]  # fmt: skip
    assert len(t.proposals) == 3 == ASSISTANT_MAX_PROPOSALS
    fit, export, flow = t.proposals
    # the body is what the real request model makes of it, and nothing else
    assert (fit.operation_id, fit.path_params) == ("create_run", {})
    assert fit.body == RunCreate.model_validate(
        {"kind": "fit", "spec_id": ids["spec_id"], "revision": 1}
    ).model_dump(mode="json", exclude_unset=True)
    assert (fit.summary.action, fit.summary.target) == ("Fit the model", "trend, revision 1")
    assert (export.operation_id, export.path_params) == (
        "create_model_report", {"model_id": ids["model_id"], "version": "1"},
    )  # fmt: skip
    assert export.body == {
        "format": "pptx", "template": {"kind": "uploaded", "template_id": ids["template_id"]},
    }  # fmt: skip
    assert {f.label: f.value for f in export.summary.settings} == {
        "Format": "pptx", "Template": TEMPLATE,
    }  # fmt: skip
    assert (flow.operation_id, flow.path_params) == (
        "start_workflow_run", {"workflow_id": ids["workflow_id"]},
    )  # fmt: skip
    for p in t.proposals:
        Proposal.model_validate(p.model_dump(mode="json"))
        assert other_ids["spec_id"] not in json.dumps(p.model_dump(mode="json"))
    assert len({p.id for p in t.proposals}) == 3
    assert t.usage.tool_calls == 8
    assert await _counts(ctx) == before  # nothing was saved, started or exported

    # the person confirms: the browser sends the body to the real route, with their session
    r = await world["runner"].post(
        "/v1/runs", json=fit.body, headers={"Idempotency-Key": f"asst-{fit.id}"}
    )
    assert r.status_code == 201, r.text
    assert r.json()["spec_id"] == ids["spec_id"]


async def test_at_most_three_proposals_in_one_answer(
    ctx: ServerContext, world: dict[str, Any], models: FakeAssistantModels
) -> None:
    ids = world["ids"]
    fit = ("propose_fit", {"spec_id": ids["spec_id"], "revision": 1})
    models.script = [FakeTurnStep(calls=[fit] * 5, usage=10), submit()]
    t = turn(await world["runner"].post(TURNS, json=ask("Fit it.")))
    answers = [r["response"] for r in function_responses(models.calls[-1][1])]
    assert [a.get("error", {}).get("code") for a in answers] == [
        None, None, None, "TOO_MANY_PROPOSALS", "TOO_MANY_PROPOSALS",
    ]  # fmt: skip
    assert len(t.proposals) == 3


async def test_saving_a_spec_cannot_be_proposed_without_a_draft_of_the_turn(
    ctx: ServerContext,
    world: dict[str, Any],
    models: FakeAssistantModels,
    envs: list[tools.ToolEnv],
) -> None:
    env = await env_of(world["runner"], models, envs)
    assert code(await run(env, "propose_save_spec", {"fit_after": True})) == "NO_DRAFT"
    # with a draft the server built, the body is the real request model's and the text is the
    # server's: no argument of the tool carries spec text
    outcome = await tools.call_tool(
        replace(env, task="setup_analysis", draft_yaml="kind: ModelSpec\n"),
        "propose_save_spec",
        {"fit_after": True, "message": "from the assistant"},
    )
    assert outcome.proposal is not None
    assert outcome.proposal.body == {"yaml": "kind: ModelSpec\n", "message": "from the assistant"}
    assert outcome.proposal.fit_after is True and outcome.proposal.operation_id == "create_spec"
    assert code(await run(env, "propose_save_spec", {"yaml": "kind: Evil"})) == "INVALID_ARGUMENTS"


# ================================================================================ page context


async def test_the_page_is_named_only_when_the_caller_can_read_it(
    ctx: ServerContext, world: dict[str, Any], models: FakeAssistantModels
) -> None:
    """Every kind of page, with and without a version: the model is told which thing the page
    shows only after the server read that thing as the caller, in the caller's project."""
    ids, other = world["ids"], world["other_ids"]
    absent = "0" * 26
    cases: list[tuple[dict[str, Any], bool]] = [
        ({"kind": "dataset", "id": ids["dataset_id"]}, True),
        ({"kind": "dataset", "id": ids["dataset_id"], "version": 1}, True),
        ({"kind": "dataset", "id": ids["dataset_id"], "version": 9}, False),
        ({"kind": "dataset", "id": other["dataset_id"]}, False),
        ({"kind": "spec", "id": ids["spec_id"]}, True),
        ({"kind": "spec", "id": ids["spec_id"], "version": 1}, True),
        ({"kind": "spec", "id": ids["spec_id"], "version": 9}, False),
        ({"kind": "spec", "id": other["spec_id"], "version": 1}, False),
        ({"kind": "run", "id": ids["run_id"]}, True),
        ({"kind": "run", "id": other["run_id"]}, False),
        ({"kind": "model", "id": ids["model_id"]}, True),
        ({"kind": "model", "id": ids["model_id"], "version": 1}, True),
        ({"kind": "model", "id": ids["model_id"], "version": 9}, False),
        ({"kind": "model", "id": other["model_id"], "version": 1}, False),
        ({"kind": "exploration", "id": ids["run_id"]}, True),
        ({"kind": "exploration", "id": other["run_id"]}, False),
        ({"kind": "workflow", "id": ids["workflow_id"]}, True),
        ({"kind": "workflow", "id": other["workflow_id"]}, False),
        ({"kind": "report", "id": "rpt_" + absent}, False),
        ({"kind": "report", "id": other["template_id"]}, False),
    ]
    assert {c["kind"] for c, _ in cases} == {
        "dataset", "spec", "run", "model", "exploration", "workflow", "report",
    }  # fmt: skip
    readers = ("viewer", "editor", "runner", "admin")  # each may ask ten times a minute
    for n, (context, named) in enumerate(cases):
        models.script = [submit()]
        r = await world[readers[n % 4]].post(TURNS, json=ask(context=context))
        assert turn(r).fallback is None, (context, r.text)
        first = [p["text"] for p in models.calls[-1][1][-1].parts]
        note = f"PAGE: kind={context['kind']} id={context['id']}" + (
            f" version={context['version']}" if "version" in context else ""
        )
        assert first == ([note, "Why did this fail?"] if named else ["Why did this fail?"]), context


async def test_a_failure_while_the_turn_is_prepared_is_a_fallback_not_an_error_page(
    ctx: ServerContext,
    world: dict[str, Any],
    models: FakeAssistantModels,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def broken(*_: Any, **__: Any) -> bool:
        raise RuntimeError("the database went away")

    monkeypatch.setattr(tools, "context_readable", broken)
    before = len(models.calls)
    r = await world["viewer"].post(
        TURNS, json=ask(context={"kind": "run", "id": world["ids"]["run_id"]})
    )
    t = turn(r)
    assert t.fallback is not None and t.fallback.kind == "model_error"
    assert len(models.calls) == before and "database" not in r.text
