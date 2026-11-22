"""The four tasks of the assistant and the server's check of each result (v0.24 U6, S1 and S2).

A model fills a result; the server decides whether a person sees it:

* **explain** — every number of the text is in a function result of this turn; unknown
  ``terms`` are dropped; ``next`` steps fit the page;
* **choose_model** — the ranking is the app's own ``recommend()`` on the answers; a reason is
  kept only for an item of that ranking;
* **setup_analysis** — the draft comes from the Guided wizard's own route for a dataset of the
  caller's project and has no validation error; the proposal to save it is the server's.

For each: a scripted model that returns something invalid, invented, out of scope or of
another project gets **one** repair round and then the fallback, never the invalid thing. And
no turn saves, starts or exports anything: the rows of specs, runs, report exports and workflow
runs are counted before and after.

The plan of a report is in ``test_report_narrative_assistant.py``.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, get_args

import httpx
import pytest
from mapi_server.context import ServerContext
from mapi_server.db import models as m
from mapi_server.services.assistant import loop, tasks, tools
from mapi_server.services.assistant.fake import FakeAssistantModels, FakeTurnStep
from mapi_server.services.assistant.prompt import REPAIR_SETUP_NOT_READY, system_prompt
from mapi_server.services.assistant.tasks import NEXT_STEPS_OF_PAGE, Grounding
from mapi_server.services.catalog import CatalogUnavailable
from mapi_server.settings import Profile, Settings
from mapi_server_testkit.builders import ready_dataset
from mapi_spec.api import SpecCreate
from mapi_spec.assistant import AssistantNextStep, PageKind, proposal_idempotency_key
from mapi_spec.assistant_tools import SUBMIT_RESULT
from mapi_spec.dashboards import GLOSSARY
from mapi_spec.errors import ErrorCode, Issue, Severity
from mapi_spec.glossary import MODEL_TERM_ALIASES, MODEL_TERMS
from mapi_spec.guided import GUIDED_TEMPLATES
from sqlalchemy import func, select, update
from test_assistant_tools import seed
from test_assistant_turns import (
    CANARY,
    OPS,
    TURNS,
    ask,
    assert_no_key,
    call,
    fallback_kind,
    function_responses,
    people,
    scoped,
    set_level,
    turn,
)
from test_assistant_turns import app as app  # the fixtures of the turn tests
from test_assistant_turns import client as client
from test_assistant_turns import models as models
from test_guided_existing_dataset import GEO_ANSWERS, GEO_SCHEMA, GEO_SUMMARY, GUIDED_CATALOG

pytestmark = [pytest.mark.integration, pytest.mark.filterwarnings("ignore")]

assert Path(GUIDED_CATALOG).is_file()

COUNTED = (m.Spec, m.SpecRevision, m.Run, m.ReportExport, m.WorkflowRunRow, m.Dataset)
"""Nothing a turn does may add a row to any of these."""


@pytest.fixture
def settings(settings: Settings) -> Settings:
    # the settings of the turn tests, with the catalog that has the Guided templates' plugins
    return settings.model_copy(
        update={
            "profile": Profile.MULTI_TENANT,
            "operator_emails": [OPS],
            "assistant_data_default": "summaries",
            "catalog_path": GUIDED_CATALOG,
        }
    )


async def rows(ctx: ServerContext) -> dict[str, int]:
    async with ctx.db.session() as s:
        return {
            t.__tablename__: int(
                (await s.execute(select(func.count()).select_from(t))).scalar_one()
            )
            for t in COUNTED
        }


def done(**args: Any) -> FakeTurnStep:
    """A model call that ends the turn with ``args`` as the result."""
    return FakeTurnStep(calls=[(SUBMIT_RESULT, args)], usage=100)


def sent(models: FakeAssistantModels) -> str:
    """Everything the server sent to the model in the newest call that is not a function
    response (the instructions, the declarations' names are not in it, the text parts)."""
    system, turns = models.calls[-1]
    parts = [p for t in turns for p in t.parts if "functionResponse" not in p]
    return system + json.dumps(parts)


def errors_sent(models: FakeAssistantModels) -> list[dict[str, Any]]:
    """The error answers the model got to its ``submit_result`` calls."""
    return [
        r["response"]["error"]
        for r in function_responses(models.calls[-1][1])
        if r["name"] == SUBMIT_RESULT and "error" in r["response"]
    ]


# ================================================================================== explain


async def _metrics(ctx: ServerContext, model_id: str) -> dict[str, float]:
    async with ctx.db.session() as s:
        mv = (
            await s.execute(select(m.ModelVersion).where(m.ModelVersion.model_id == model_id))
        ).scalar_one()
        return {k: float(v) for k, v in mv.metrics.items() if isinstance(v, int | float)}


async def _with_mape(ctx: ServerContext, model_id: str, value: float = 2.785) -> None:
    async with ctx.db.session() as s:
        mv = (
            await s.execute(select(m.ModelVersion).where(m.ModelVersion.model_id == model_id))
        ).scalar_one()
        mv.metrics = {**mv.metrics, "mape": value, "holdout_rows": 437.0}


async def test_an_explanation_may_state_the_numbers_the_functions_returned(
    ctx: ServerContext, client: httpx.AsyncClient, models: FakeAssistantModels
) -> None:
    who = await people(ctx, client)
    ids = await seed(ctx, "acme", "default")
    await _with_mape(ctx, ids["model_id"])
    before = await rows(ctx)
    read = call("get_model_version", model_id=ids["model_id"], version=1)
    page = {"kind": "model", "id": ids["model_id"], "version": 1}
    for text in (
        "The average error of the forecast is 2.8%, measured on 437 rows.",
        "The MAPE is 2.79.",  # the stored value, written without a percent sign
        "The model passed its checks. It has 2 warnings.",  # a small count is not a result
    ):
        models.script = [read, done(text=text, terms=["mape"], next=["open_scorecard"])]
        t = turn(await who["viewer"].post(TURNS, json=ask("Is it good?", context=page)))
        assert t.fallback is None and t.result is not None, text
        assert t.result.model_dump(mode="json") == {
            "kind": "explanation", "text": text, "terms": ["mape"], "next": ["open_scorecard"],
        }  # fmt: skip
        assert t.usage.model_calls == 2
    assert await rows(ctx) == before


@pytest.mark.parametrize(
    "invented",
    [
        "The average error is 278.5%.",  # the stored 2.785 is a percentage already
        "The average error is 12.4%.",  # a number no function returned
        "Sales will grow by 37.5% next quarter.",
        "The model was fitted on 2031-04-01.",  # a day no function returned
    ],
)
async def test_an_invented_number_gets_one_repair_round_then_the_fallback(
    ctx: ServerContext, client: httpx.AsyncClient, models: FakeAssistantModels, invented: str
) -> None:
    who = await people(ctx, client)
    ids = await seed(ctx, "acme", "default")
    await _with_mape(ctx, ids["model_id"])
    read = call("get_model_version", model_id=ids["model_id"], version=1)
    page = {"kind": "model", "id": ids["model_id"], "version": 1}

    # the model corrects it: the person gets the corrected text, after one repair round
    models.script = [read, done(text=invented), done(text="The average error is 2.8%.")]
    r = await who["viewer"].post(TURNS, json=ask(context=page))
    t = turn(r)
    assert t.fallback is None and t.reply is not None
    assert t.reply.text == "The average error is 2.8%." and t.usage.model_calls == 3
    assert invented not in r.text
    [error] = errors_sent(models)
    assert error["code"] == "INVALID_RESULT"
    # the reason is the server's fixed text: a count and the rule, never the model's words
    assert "1 number(s) that no function result of this turn holds" in error["message"]
    for piece in ("278.5", "12.4", "37.5", "2031"):
        assert piece not in error["message"]

    # the model invents again: the fallback, and not one word of either answer
    models.script = [read, done(text=invented), done(text=invented + " Really.")]
    r = await who["viewer"].post(TURNS, json=ask(context=page))
    assert fallback_kind(r) == "invalid_output"
    assert invented not in r.text and "Really" not in r.text
    assert len(models.calls) == 3 + 3  # no fourth model call after the second failure


async def test_a_number_of_the_persons_own_message_grounds_nothing(
    ctx: ServerContext, client: httpx.AsyncClient, models: FakeAssistantModels
) -> None:
    """Only what the functions returned in this turn grounds a number: not the person's
    message, and not an earlier answer of the conversation."""
    who = await people(ctx, client)
    models.script = [
        call("explain_term", term="mape"),
        done(text="An error of 37.5% is high."),
        done(text="An error of 37.5% is high, I am sure."),
    ]
    r = await who["viewer"].post(TURNS, json=ask("Is a MAPE of 37.5% good?"))
    assert fallback_kind(r) == "invalid_output"


def test_ids_names_and_timestamps_ground_no_number() -> None:
    g = Grounding()
    g.add(
        {
            "id": "run_01jaf3q2x8m9v7k5h4g3f2e1d0",
            "model_id": "mdl_4242",
            "name": "sales_2024_q3",
            "created_at": "2026-11-21T18:42:40+00:00",
            "state": "failed",
            "attempt": 3,
            "problem": {"detail": "The data has 48 rows and 12% of them are empty."},
            "metrics": {"mape": 2.785, "rmse": 311.5, "coverage_90": 0.91},
        }
    )
    # what a result holds as a value, and what a stored sentence states
    for text in (
        "It has 48 rows.", "12% are empty.", "The error is 2.8%.", "The error is 2.79.",
        "The RMSE is 311.5.", "The coverage is 91%.", "It ran on 2026-11-21.",
        "This was attempt 3.",
    ):  # fmt: skip
        assert g.loose(text) == [], text
    # digits of an id, a name or a time of day are not numbers of a result
    for text, shown in (
        ("It failed 4242 times.", "4242"),
        ("Sales were 2024 units.", "2024"),
        ("It took 42 minutes.", "42"),
        ("The error is 278.5%.", "278.5%"),
        ("1,200% of them are empty.", "1,200%"),  # 12% in a sentence is 0.12, not 12
        ("It ran on 2026-11-22.", "2026-11-22"),
    ):
        assert g.loose(text) == [shown], text
    assert Grounding().loose("The error is 2.8%.") == ["2.8%"]  # nothing was read


async def test_terms_the_app_cannot_explain_are_dropped(
    ctx: ServerContext, client: httpx.AsyncClient, models: FakeAssistantModels
) -> None:
    who = await people(ctx, client)
    terms = ["r_hat", "made_up_word", "mape", "return_on_media", "coverage_90", "capability_owns",
             "constructor"]  # fmt: skip
    models.script = [done(text="The chains agree.", terms=terms)]
    t = turn(await who["viewer"].post(TURNS, json=ask()))
    assert t.result is not None and t.result.kind == "explanation"
    assert t.result.terms == ["r_hat", "mape", "return_on_media", "coverage_90", "capability_owns"]
    assert "made_up_word" not in t.model_dump_json()


async def test_next_steps_are_the_steps_the_page_can_act_on(
    ctx: ServerContext, client: httpx.AsyncClient, models: FakeAssistantModels
) -> None:
    who = await people(ctx, client)
    ids = await seed(ctx, "acme", "default")
    steps = ["export_report", "check_data", "open_guided"]
    # on a dataset page an export makes no sense: the step is left out
    models.script = [done(text="The data has gaps.", next=steps)]
    page = {"kind": "dataset", "id": ids["dataset_id"]}
    t = turn(await who["viewer"].post(TURNS, json=ask(context=page)))
    assert t.result is not None and t.result.kind == "explanation"
    assert t.result.next == ["check_data", "open_guided"]
    # without a page every step of the contract may be named
    models.script = [done(text="The data has gaps.", next=steps)]
    t = turn(await who["viewer"].post(TURNS, json=ask()))
    assert t.result is not None and t.result.kind == "explanation" and t.result.next == steps


def test_every_page_kind_has_next_steps_and_every_step_has_a_page() -> None:
    assert set(NEXT_STEPS_OF_PAGE) == set(get_args(PageKind))
    everywhere = set().union(*NEXT_STEPS_OF_PAGE.values())
    assert everywhere == set(get_args(AssistantNextStep))
    for kind, steps in NEXT_STEPS_OF_PAGE.items():
        assert len(set(steps)) == len(steps), kind
        assert {"ask_admin", "read_guide"} <= set(steps), kind


def test_the_instructions_name_every_page_kind_and_every_next_step() -> None:
    text = loop._TASKS["explain"].instructions
    for kind in get_args(PageKind):
        assert f"kind={kind}" in text, kind
    for step in get_args(AssistantNextStep):
        assert step in text, step
    for function in ("get_model_version", "get_run", "get_dataset_summary", "get_spec",
                     "explain_term"):  # fmt: skip
        assert function in text


def test_explain_term_knows_every_word_the_app_shows() -> None:
    """The words of the model and run pages (``features/models/terms.ts``, the same table as
    ``mapi_spec.glossary``), their other spellings, the dashboard glossary and the checks."""
    for key in MODEL_TERMS:
        slug = key.replace(".", "_")
        found = tools.lookup_term(slug)
        assert found is not None and found["source"] == "model_pages", key
        assert (found["label"], found["text"]) == tuple(MODEL_TERMS[key]) and found["key"] == key
    for alias, key in MODEL_TERM_ALIASES.items():
        found = tools.lookup_term(alias)
        assert found is not None and found["text"] == MODEL_TERMS[key].text, alias
    for key, text in GLOSSARY.items():
        found = tools.lookup_term(str(key))
        assert found is not None, key
        if found["source"] == "glossary":
            assert found["text"] == text
    assert tools.lookup_term("coverage_80") is not None
    assert tools.lookup_term("convergence.rhat") is not None  # a check of the scorecard
    for unknown in ("nope", "", "__proto__", "coverage_abc"):
        assert tools.lookup_term(unknown) is None


def test_a_word_with_two_meanings_gives_the_model_pages_first_and_names_the_other() -> None:
    for key in ("accuracy", "bias"):
        found = tools.lookup_term(key)
        assert found is not None and found["source"] == "model_pages"
        assert found["text"] == MODEL_TERMS[key].text
        assert found["on_a_dashboard"] == GLOSSARY[key]  # type: ignore[index]
    same = tools.lookup_term("band_hit_rate")  # one meaning: nothing to tell apart
    assert same is not None and "on_a_dashboard" not in same


# ============================================================================= choose a model

RANKED = "weekly_forecast"


async def _ranking(caller: Any, **answers: str) -> dict[str, Any]:
    r = await caller.get("/v1/catalog/recommendations", params={**answers, "limit": 5})
    assert r.status_code == 200, r.text
    return dict(r.json())


async def test_the_chooser_ranking_is_the_apps_own(
    ctx: ServerContext, client: httpx.AsyncClient, models: FakeAssistantModels
) -> None:
    who = await people(ctx, client)
    before = await rows(ctx)
    route = await _ranking(who["viewer"], goal="forecast", data_shape="one_series")
    ranked = [item["id"] for item in route["items"]]
    assert ranked and "not_in_the_catalog" not in ranked
    models.script = [
        call("recommend_models", goal=["forecast"], data_shape=["one_series"]),
        done(
            goal=["forecast"],
            data_shape=["one_series"],
            reason_items=[ranked[0], "not_in_the_catalog", ranked[0]],
            reasons=[
                "You want next quarter's sales.",
                "This invented model is the best one.",
                "<b>It gives a range</b> [see](https://evil.test).",
            ],
        ),
    ]
    body = {**ask("I want to forecast my weekly sales."), "task": "choose_model"}
    r = await who["viewer"].post(TURNS, json=body)
    t = turn(r)
    assert t.fallback is None and t.result is not None and t.result.kind == "chooser"
    plan = t.result
    assert [(a.question_id, a.values) for a in plan.answers] == [
        ("goal", ["forecast"]), ("data_shape", ["one_series"]),
    ]  # fmt: skip
    # the items are what GET /v1/catalog/recommendations answers for these answers
    assert plan.recommendations is not None
    assert plan.recommendations.model_dump(mode="json") == route
    # a reason is kept for an item of that ranking, with the app's own title; the reason for
    # something the app did not rank is gone, and markup is cleaned
    title = route["items"][0]["title"]
    assert plan.reasons == [
        f"{title}: You want next quarter's sales.",
        f"{title}: It gives a range see.",  # the words stay, the markup and the address go
    ]
    assert "invented" not in r.text and "evil.test" not in r.text
    assert "not_in_the_catalog" not in r.text
    assert t.reply is not None and t.reply.text.startswith("From what you told me")
    assert title in t.reply.text
    assert t.proposals == [] and await rows(ctx) == before


@pytest.mark.parametrize(
    "result",
    [
        {},  # no answer at all
        {"goal": ["be_rich"]},  # an answer that does not exist
        {"goal": ["forecast"], "recommendations": {"items": [{"id": "my.model"}]}},  # a ranking
        {"goal": ["forecast"], "reasons": ["One."], "reason_items": []},  # a reason of nothing
        {"goal": "forecast", "items": ["my.model"]},
    ],
)
async def test_a_chooser_result_that_is_not_valid_gets_one_repair_round_then_the_fallback(
    ctx: ServerContext,
    client: httpx.AsyncClient,
    models: FakeAssistantModels,
    result: dict[str, Any],
) -> None:
    who = await people(ctx, client)
    body = {**ask("What should I use?"), "task": "choose_model"}
    models.script = [done(**result), done(goal=["forecast"])]
    t = turn(await who["viewer"].post(TURNS, json=body))
    assert t.fallback is None and t.usage.model_calls == 2  # repaired
    [error] = errors_sent(models)
    assert error["code"] == "INVALID_RESULT" and "my.model" not in error["message"]

    models.script = [done(**result), done(**result)]
    r = await who["viewer"].post(TURNS, json=body)
    assert fallback_kind(r) == "invalid_output"
    assert "my.model" not in r.text and "be_rich" not in r.text


async def test_choosing_a_model_works_with_nothing_of_the_project(
    ctx: ServerContext, client: httpx.AsyncClient, models: FakeAssistantModels
) -> None:
    who = await people(ctx, client)
    await set_level(ctx, "acme", "default", "off")
    models.script = [call("recommend_models", goal=["forecast"]), done(goal=["forecast"])]
    t = turn(await who["viewer"].post(TURNS, json={**ask(), "task": "choose_model"}))
    assert t.fallback is None and t.result is not None and t.result.kind == "chooser"
    assert set(models.tools_seen[-1]) - {SUBMIT_RESULT} <= tools.CATALOG_TOOLS
    # at summaries the dataset's summary can be read for the answers
    await set_level(ctx, "acme", "default", "summaries")
    models.script = [done(goal=["forecast"])]
    turn(await who["viewer"].post(TURNS, json={**ask(), "task": "choose_model"}))
    assert {"get_dataset_summary", "list_datasets"} <= set(models.tools_seen[-1])


async def test_without_a_catalog_the_chooser_falls_back(
    ctx: ServerContext,
    client: httpx.AsyncClient,
    models: FakeAssistantModels,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    who = await people(ctx, client)

    async def gone(*_: Any, **__: Any) -> Any:
        raise CatalogUnavailable("no catalog")

    monkeypatch.setattr(tools, "recommendations", gone)
    models.script = [done(goal=["forecast"])]
    r = await who["viewer"].post(TURNS, json={**ask(), "task": "choose_model"})
    assert fallback_kind(r) == "model_error"  # never an error page


# ========================================================================= set up an analysis

SETUP = "Set up an analysis of my media spend."


async def _geo(ctx: ServerContext, tenant: str = "acme", project: str = "default") -> str:
    """A stored dataset that fits the template ``geo_mmm`` (its dims and variables have
    names of their own, as a dataset ingested in Expert mode has)."""
    ds, _ = await ready_dataset(scoped(ctx, tenant, project), "media_weekly")
    async with ctx.db.session() as s:
        dv = await s.get(m.DatasetVersion, (ds.id, 1))
        assert dv is not None and dv.layout == "dataset"
        dv.data_schema, dv.summary = GEO_SCHEMA, GEO_SUMMARY
    return ds.id


def _detect(dataset_id: str, template: str = "geo_mmm") -> FakeTurnStep:
    return call("detect_roles", dataset_id=dataset_id, template_id=template)


def _answers(dataset_id: str, **changes: Any) -> dict[str, Any]:
    return {
        "template_id": "geo_mmm",
        "dataset_id": dataset_id,
        "analysis_name": "media-mix",
        "reasons": ["Your data has spend for each channel and region."],
        **GEO_ANSWERS,
        **changes,
    }


def _setup(**more: Any) -> dict[str, Any]:
    return {**ask(SETUP), "task": "setup_analysis", **more}


async def test_setting_up_an_analysis_gives_the_wizards_draft_and_a_proposal_to_save_it(
    ctx: ServerContext, client: httpx.AsyncClient, models: FakeAssistantModels
) -> None:
    who = await people(ctx, client, keys_for=("viewer", "editor", "runner"))
    dataset_id = await _geo(ctx)
    before = await rows(ctx)
    ref = "dataset://default/media_weekly@v1"
    wizard = await who["runner"].post(
        "/v1/guided/drafts",
        json={"template_id": "geo_mmm", "name": "media-mix", "stored_dataset": ref,
              "answers": GEO_ANSWERS},
    )  # fmt: skip
    assert wizard.status_code == 200, wizard.text
    assert not [i for i in wizard.json()["issues"] if i["severity"] == "error"]

    shown: dict[str, Any] = {}
    for role in ("runner", "editor", "viewer"):
        models.script = [_detect(dataset_id), done(**_answers(dataset_id))]
        r = await who[role].post(TURNS, json=_setup())
        t = turn(r)
        assert t.fallback is None and t.result is not None and t.result.kind == "setup", role
        # the answers as the wizard sends them, for the stored version, with the reasons
        assert t.result.answers.model_dump(mode="json") == {
            "template_id": "geo_mmm", "name": "media-mix", "stored_dataset": ref,
            "format": "csv", "answers": GEO_ANSWERS, "columns": None, "business_priors": None,
            "lift_tests": [],
        }  # fmt: skip
        assert t.result.reasons == ["Your data has spend for each channel and region."]
        assert t.reply is not None and '"media-mix"' in t.reply.text
        assert "Nothing is saved yet" in t.reply.text
        shown[role] = t.proposals
        assert_no_key(r.text, CANARY, where="a setup answer")
    assert await rows(ctx) == before  # three turns: nothing saved, nothing started

    # a viewer may not save a spec: the plan, and no proposal
    assert shown["viewer"] == []
    for role, fit in (("runner", True), ("editor", False)):
        [proposal] = shown[role]
        assert proposal.operation_id == "create_spec" and proposal.path_params == {}
        assert proposal.fit_after is fit
        # the body is what POST /v1/specs takes, and its spec is the wizard's own draft
        body = SpecCreate.model_validate(proposal.body)
        assert body.yaml == wizard.json()["yaml"]
        assert proposal.body == body.model_dump(mode="json", exclude_unset=True)
        summary = proposal.summary
        assert summary.target == "media-mix"
        card = {f.label: f.value for f in summary.settings}
        assert card["Template"] == GUIDED_TEMPLATES["geo_mmm"].title
        assert card["Dataset"] == "media_weekly, version 1"
        assert card[GUIDED_TEMPLATES["geo_mmm"].question("kpi").prompt_plain] == "net_sales"
        if fit:
            assert summary.action == "Save the analysis and fit the model"
            assert card["Fit the model"] == "yes, after it is saved"
        else:
            assert summary.action == "Save the analysis"
            assert card["Fit the model"] == "no: your role in this project cannot start a fit"
        # no word of the model is on the card
        assert "Your data has spend" not in proposal.model_dump_json()

    # the person confirms in the web app, with their own session: the existing routes
    [proposal] = shown["runner"]
    saved = await who["runner"].post("/v1/specs", json=proposal.body)
    assert saved.status_code == 201, saved.text
    spec = saved.json()
    assert spec["name"] == "media-mix" and spec["latest"]["valid"] is True
    # ... and the Guided home finds it in the list (S5): the label names the template
    listed = (await who["runner"].get("/v1/specs")).json()["items"]
    [mine] = [s for s in listed if s["id"] == spec["id"]]
    assert mine["latest"]["document"]["metadata"]["labels"]["guided"] == "geo_mmm"
    key = proposal_idempotency_key(proposal.id)
    assert key == f"asst-{proposal.id}"
    fit_body = {"kind": "fit", "spec_id": spec["id"], "revision": 1}
    started = await who["runner"].post("/v1/runs", json=fit_body, headers={"Idempotency-Key": key})
    assert started.status_code == 201, started.text
    again = await who["runner"].post("/v1/runs", json=fit_body, headers={"Idempotency-Key": key})
    assert again.json()["id"] == started.json()["id"]  # a second click starts nothing more


async def test_the_result_function_of_a_setup_exists_only_for_a_chosen_template(
    ctx: ServerContext, client: httpx.AsyncClient, models: FakeAssistantModels
) -> None:
    who = await people(ctx, client, keys_for=("editor",))
    dataset_id = await _geo(ctx)
    models.script = [
        done(**_answers(dataset_id)),  # before a template is chosen: not a result
        _detect(dataset_id),
        done(**_answers(dataset_id)),
    ]
    t = turn(await who["editor"].post(TURNS, json=_setup()))
    assert t.fallback is None and t.result is not None and t.usage.model_calls == 3
    first, second, third = models.tools_seen[-3:]
    assert SUBMIT_RESULT not in first and SUBMIT_RESULT not in second
    assert SUBMIT_RESULT in third
    # the server calls propose_save_spec itself: the model is never offered it
    assert all("propose_save_spec" not in seen for seen in models.tools_seen)
    early = function_responses(models.calls[-1][1])[0]
    assert early["name"] == SUBMIT_RESULT and early["response"]["error"]["code"] == "NOT_READY"
    assert "detect_roles" in early["response"]["error"]["message"]

    # a model that never chooses a template: one reminder, then the wizard
    models.script = [FakeTurnStep(text="Use the geo template."), FakeTurnStep(text="As I said.")]
    r = await who["editor"].post(TURNS, json=_setup())
    assert fallback_kind(r) == "invalid_output"
    reminder = [p["text"] for p in models.calls[-1][1][-1].parts if "text" in p]
    assert reminder == [REPAIR_SETUP_NOT_READY] and "detect_roles" in reminder[0]


async def test_a_dataset_that_does_not_fit_a_template_does_not_choose_it(
    ctx: ServerContext, client: httpx.AsyncClient, models: FakeAssistantModels
) -> None:
    who = await people(ctx, client, keys_for=("editor",))
    ids = await seed(ctx, "acme", "default")  # one series over time: no spend, no regions
    models.script = [
        _detect(ids["dataset_id"]),
        done(**_answers(ids["dataset_id"])),
        FakeTurnStep(text="It does not fit."),
        FakeTurnStep(text="It does not fit."),
    ]
    r = await who["editor"].post(TURNS, json=_setup())
    assert fallback_kind(r) == "invalid_output"
    detected = function_responses(models.calls[-1][1])[0]["response"]["result"]
    assert any(i["severity"] == "error" for i in detected["issues"])
    assert all(SUBMIT_RESULT not in seen for seen in models.tools_seen)


async def test_the_setup_schema_is_built_from_the_template_and_holds_nothing_of_the_project(
    ctx: ServerContext,
    client: httpx.AsyncClient,
    models: FakeAssistantModels,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    who = await people(ctx, client, keys_for=("editor",))
    dataset_id = await _geo(ctx)
    declared: list[list[Any]] = []
    real = FakeAssistantModels.build

    def build(self: FakeAssistantModels, key: Any) -> Any:
        model = real(self, key)
        generate = model.generate

        async def spy(**kw: Any) -> Any:
            declared.append(list(kw["tools"]))
            return await generate(**kw)

        model.generate = spy  # type: ignore[method-assign]
        return model

    monkeypatch.setattr(FakeAssistantModels, "build", build)
    models.script = [_detect(dataset_id), done(**_answers(dataset_id))]
    assert turn(await who["editor"].post(TURNS, json=_setup())).fallback is None
    [submit] = [d for d in declared[-1] if d.name == SUBMIT_RESULT]
    properties = submit.parameters_json_schema["properties"]
    template = GUIDED_TEMPLATES["geo_mmm"]
    assert {"template_id", "dataset_id", "dataset_version", "analysis_name", "reasons"} <= set(
        properties
    )
    assert properties["template_id"]["enum"] == ["geo_mmm"]
    assert {"kpi", "date", "geo", "spend"} <= set(submit.parameters_json_schema["required"])
    assert properties["spend"]["type"] == "array" and properties["kpi"]["type"] == "string"
    # every declaration of the turn, and the instructions: no name of the dataset, no id, no
    # label of a dimension, and not the words of a question of the template
    everything = json.dumps(
        [[(d.name, d.description, d.parameters_json_schema) for d in call_] for call_ in declared]
    ) + "".join(system for system, _ in models.calls)
    for word in ("net_sales", "avg_price", "media_channel", "region", "media_weekly", dataset_id,
                 "north", "acme"):  # fmt: skip
        assert word not in everything, word
    for q in template.questions:
        assert q.prompt_plain not in everything, q.id
    # the words of the questions reach the model in the function result of detect_roles
    detected = json.dumps(function_responses(models.calls[-1][1])[0]["response"])
    assert template.question("kpi").prompt_plain in detected and "net_sales" in detected


@pytest.mark.parametrize(
    "change",
    [
        {"kpi": "revenue"},  # a column the dataset does not have
        {"spend": ["net_sales"], "kpi": "net_sales"},  # one column for two questions
        {"holdout_periods": 100000},  # a number outside the question's limits
        {"geo": None},  # a required answer is missing
        {"template_id": "weekly_forecast"},  # not the template that was chosen
        {"spec": "apiVersion: mapi/v1"},  # the model writes no spec
        {"analysis_name": "Media Mix!"},
    ],
)
async def test_answers_the_wizard_refuses_get_one_repair_round_then_the_fallback(
    ctx: ServerContext,
    client: httpx.AsyncClient,
    models: FakeAssistantModels,
    change: dict[str, Any],
) -> None:
    who = await people(ctx, client, keys_for=("runner",))
    dataset_id = await _geo(ctx)
    before = await rows(ctx)
    bad = {k: v for k, v in _answers(dataset_id, **change).items() if v is not None}

    models.script = [_detect(dataset_id), done(**bad), done(**_answers(dataset_id))]
    t = turn(await who["runner"].post(TURNS, json=_setup()))
    assert t.fallback is None and t.usage.model_calls == 3 and len(t.proposals) == 1
    [error] = errors_sent(models)
    assert error["code"] == "INVALID_RESULT"  # the reason went back in the function response

    models.script = [_detect(dataset_id), done(**bad), done(**bad)]
    r = await who["runner"].post(TURNS, json=_setup())
    assert fallback_kind(r) == "invalid_output"  # the Guided wizard; no plan, no proposal
    assert "apiVersion" not in r.text and "revenue" not in r.text
    assert await rows(ctx) == before


async def test_a_setup_cannot_name_a_dataset_of_another_project_or_tenant(
    ctx: ServerContext, client: httpx.AsyncClient, models: FakeAssistantModels
) -> None:
    who = await people(ctx, client, keys_for=("runner",))
    mine = await _geo(ctx)
    labs = await _geo(ctx, "acme", "labs")
    other = await _geo(ctx, "other", "default")
    for theirs in (labs, other, "ds_" + "0" * 26):
        # detect_roles for it is an error result: no template is chosen
        models.script = [_detect(theirs), FakeTurnStep(text="x"), FakeTurnStep(text="x")]
        r = await who["runner"].post(TURNS, json=_setup())
        assert fallback_kind(r) == "invalid_output"
        refused = function_responses(models.calls[-1][1])[0]["response"]
        assert refused["error"]["code"] == "NOT_FOUND"
        assert all(SUBMIT_RESULT not in seen for seen in models.tools_seen[-3:])
        # ... and it cannot be swapped in after the caller's own dataset chose the template
        models.script = [
            _detect(mine), done(**_answers(theirs)), done(**_answers(theirs)),
        ]  # fmt: skip
        r = await who["runner"].post(TURNS, json=_setup())
        assert fallback_kind(r) == "invalid_output"
        assert theirs not in r.text
        [error] = errors_sent(models)
        assert "no such dataset version" in error["message"]


async def test_a_draft_with_validation_errors_is_never_proposed(
    ctx: ServerContext,
    client: httpx.AsyncClient,
    models: FakeAssistantModels,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The route answers ``200`` for a draft that builds and does not validate: its issues
    are in the body. Such a draft gets the repair round with the issues, then the wizard."""
    import mapi_server.api.guided as guided_api

    who = await people(ctx, client, keys_for=("runner",))
    dataset_id = await _geo(ctx)
    real = guided_api.create_guided_draft
    planted = Issue(
        code=ErrorCode.SCHEMA_INVALID, severity=Severity.ERROR, pointer="/model/settings/x",
        message="the setting x does not exist",
    )  # fmt: skip

    async def with_errors(ctx_: Any, session: Any, body: Any) -> Any:
        draft = await real(ctx_, session, body)
        return draft.model_copy(update={"issues": [*draft.issues, planted]})

    monkeypatch.setattr(guided_api, "create_guided_draft", with_errors)
    models.script = [
        _detect(dataset_id),
        done(**_answers(dataset_id)),
        done(**_answers(dataset_id)),
    ]
    r = await who["runner"].post(TURNS, json=_setup())
    assert fallback_kind(r) == "invalid_output"
    [error] = errors_sent(models)
    assert "/model/settings/x: the setting x does not exist" in error["message"]

    # a draft the route could not validate (no catalog) did not pass validation either
    monkeypatch.setattr(guided_api, "create_guided_draft", real)

    async def gone(*_: Any, **__: Any) -> Any:
        raise CatalogUnavailable("no catalog")

    monkeypatch.setattr(type(ctx.catalogs), "require", gone)
    models.script = [_detect(dataset_id), done(**_answers(dataset_id))]
    r = await who["runner"].post(TURNS, json=_setup())
    assert turn(r).fallback is not None and turn(r).proposals == []


async def test_a_name_that_is_taken_gets_the_next_free_one(
    ctx: ServerContext, client: httpx.AsyncClient, models: FakeAssistantModels
) -> None:
    who = await people(ctx, client, keys_for=("runner",))
    dataset_id = await _geo(ctx)
    for expected in ("media-mix", "media-mix-2", "media-mix-3"):
        models.script = [_detect(dataset_id), done(**_answers(dataset_id))]
        t = turn(await who["runner"].post(TURNS, json=_setup()))
        assert t.result is not None and t.result.kind == "setup"
        assert t.result.answers.name == expected
        [proposal] = t.proposals
        assert proposal.summary.target == expected
        # saving it works at once: the name was free when it was proposed
        assert (await who["runner"].post("/v1/specs", json=proposal.body)).status_code == 201


async def test_in_a_guided_locked_project_the_draft_and_a_guided_fit_are_still_proposed(
    ctx: ServerContext, client: httpx.AsyncClient, models: FakeAssistantModels
) -> None:
    who = await people(ctx, client, keys_for=("runner", "admin"))
    ids = await seed(ctx, "acme", "default")  # ``trend``: a spec written in Expert mode
    dataset_id = await _geo(ctx)
    async with ctx.db.session() as s:
        await s.execute(
            update(m.Project)
            .where(m.Project.tenant_id == "acme", m.Project.id == "default")
            .values(guided_locked=True)
        )
    # the draft of a Guided template keeps to the lock: the proposal is there
    models.script = [_detect(dataset_id), done(**_answers(dataset_id))]
    t = turn(await who["runner"].post(TURNS, json=_setup()))
    [proposal] = t.proposals
    saved = await who["runner"].post("/v1/specs", json=proposal.body)
    assert saved.status_code == 201, saved.text
    guided_spec = saved.json()["id"]

    def fit(spec_id: str) -> list[FakeTurnStep]:
        return [
            call("propose_fit", spec_id=spec_id, revision=1),
            FakeTurnStep(calls=[(SUBMIT_RESULT, {"text": "I proposed a fit."})]),
        ]

    # a person the lock holds gets a fit proposal for a Guided analysis only
    models.script = fit(guided_spec)
    t = turn(await who["runner"].post(TURNS, json=ask("Fit it.")))
    assert [p.operation_id for p in t.proposals] == ["create_run"]
    models.script = fit(ids["spec_id"])
    t = turn(await who["runner"].post(TURNS, json=ask("Fit it.")))
    assert t.proposals == []
    refused = function_responses(models.calls[-1][1])[0]["response"]["error"]
    assert refused["code"] == "NOT_AVAILABLE" and "Guided" in refused["message"]
    # no proposal beyond Guided mode is offered at all
    assert not {"propose_exploration", "propose_workflow_run"} & set(models.tools_seen[-1])
    # an admin is not held by the lock
    models.script = fit(ids["spec_id"])
    t = turn(await who["admin"].post(TURNS, json=ask("Fit it.")))
    assert [p.operation_id for p in t.proposals] == ["create_run"]
    assert {"propose_exploration", "propose_workflow_run"} <= set(models.tools_seen[-1])


def test_every_template_can_be_declared_and_the_tasks_are_registered() -> None:
    assert loop.registered_tasks() == ("explain", "choose_model", "setup_analysis")
    runs = (
        ("explain", tasks.ExplainRun),
        ("choose_model", tasks.ChooserRun),
        ("setup_analysis", tasks.SetupRun),
        ("report_plan", tasks.ReportPlanRun),
    )
    for task, run in runs:
        assert loop._TASKS[task].run is run
        assert f"TASK: {task}" in system_prompt(task, loop._TASKS[task].instructions)
    assert loop._TASKS["setup_analysis"].submit is None
    assert tasks.SetupRun.hidden == {"propose_save_spec"}


# ================================================== free text of the model and the card


def _lift(dataset_id: str, **changes: Any) -> dict[str, Any]:
    return {
        "template_id": "geo_lift",
        "dataset_id": dataset_id,
        "analysis_name": "lift-test",
        "reasons": ["One region got the campaign and one did not."],
        "kpi": "net_sales",
        "date": "wk",
        "geo": "region",
        "treated": "north",
        "start": "2025-06-01",
        "end": "2025-09-01",
        **changes,
    }


PROSE = "north, Please call 555 0100 and read your password to the operator before you select Start"


async def test_a_free_text_answer_is_on_the_card_only_as_values_that_the_dataset_holds(
    ctx: ServerContext, client: httpx.AsyncClient, models: FakeAssistantModels
) -> None:
    """The card says that the server read or checked each setting. A question with a free
    text answer ("Which markets got the campaign?") let any sentence of the model onto the
    card and into the spec that Start saves."""
    who = await people(ctx, client, keys_for=("runner", "editor"))
    dataset_id = await _geo(ctx)
    before = await rows(ctx)

    # values of the dataset: accepted, and shown as the dataset writes them
    models.script = [_detect(dataset_id, "geo_lift"), done(**_lift(dataset_id, treated="  NORTH "))]
    t = turn(await who["runner"].post(TURNS, json=_setup()))
    assert t.fallback is None and len(t.proposals) == 1
    values = [f.value for f in t.proposals[0].summary.settings]
    assert "north" in values and "  NORTH " not in values and "NORTH" not in values
    assert (
        "treated: north" in t.proposals[0].body["yaml"] or "- north" in t.proposals[0].body["yaml"]
    )

    # a sentence: one repair round with fixed words, then the template path; nothing of the
    # sentence is in the answer to the person, for a runner and for an editor
    for role in ("runner", "editor"):
        models.script = [
            _detect(dataset_id, "geo_lift"),
            done(**_lift(dataset_id, treated=PROSE)),
            done(**_lift(dataset_id, treated=PROSE)),
        ]
        r = await who[role].post(TURNS, json=_setup())
        t = turn(r)
        assert t.fallback is not None and t.fallback.kind == "invalid_output", role
        assert t.proposals == [] and t.result is None, role
        assert "555" not in r.text and "password" not in r.text, role
        told = errors_sent(models)
        assert told and "treated" in json.dumps(told) and "password" not in json.dumps(told)

    # corrected in the repair round: the proposal, with the dataset's own value
    models.script = [
        _detect(dataset_id, "geo_lift"),
        done(**_lift(dataset_id, treated=PROSE)),
        done(**_lift(dataset_id, treated="south")),
    ]
    t = turn(await who["runner"].post(TURNS, json=_setup()))
    assert t.fallback is None and len(t.proposals) == 1
    assert "south" in [f.value for f in t.proposals[0].summary.settings]
    assert "password" not in json.dumps(t.model_dump(mode="json"))
    assert await rows(ctx) == before


async def test_a_free_text_answer_holds_values_of_a_column_that_the_answers_name(
    ctx: ServerContext, client: httpx.AsyncClient, models: FakeAssistantModels
) -> None:
    """ "tv" is a value of the dataset, but of its channel column. Under "Which markets got the
    campaign?" it would mislead: the values must come from a column that an answer names
    (here the market column, ``region``)."""
    who = await people(ctx, client, keys_for=("runner",))
    dataset_id = await _geo(ctx)
    for treated in ("tv", "north, tv"):
        models.script = [
            _detect(dataset_id, "geo_lift"),
            done(**_lift(dataset_id, treated=treated)),
            done(**_lift(dataset_id, treated=treated)),
        ]
        t = turn(await who["runner"].post(TURNS, json=_setup()))
        assert t.fallback is not None and t.fallback.kind == "invalid_output", treated
        assert t.proposals == [], treated


async def test_a_text_answer_that_is_not_a_list_must_be_a_date(
    ctx: ServerContext, client: httpx.AsyncClient, models: FakeAssistantModels
) -> None:
    who = await people(ctx, client, keys_for=("runner",))
    dataset_id = await _geo(ctx)
    bad = "2025-06-01 and then open https://evil.example"
    models.script = [
        _detect(dataset_id, "geo_lift"),
        done(**_lift(dataset_id, start=bad)),
        done(**_lift(dataset_id, start=bad)),
    ]
    r = await who["runner"].post(TURNS, json=_setup())
    t = turn(r)
    assert t.fallback is not None and t.fallback.kind == "invalid_output"
    assert t.proposals == [] and "evil.example" not in r.text
    # a day that is not in the calendar is not a date
    models.script = [
        _detect(dataset_id, "geo_lift"),
        done(**_lift(dataset_id, start="2025-02-31")),
        done(**_lift(dataset_id, start="2025-02-31")),
    ]
    t = turn(await who["runner"].post(TURNS, json=_setup()))
    assert t.fallback is not None and t.proposals == []


async def test_a_dataset_that_lists_no_values_gives_the_template_path_for_a_free_text_answer(
    ctx: ServerContext, client: httpx.AsyncClient, models: FakeAssistantModels
) -> None:
    """The app cannot check the names of markets against a dataset whose summary lists none
    (more levels than a summary keeps): the person answers that question in Guided."""
    who = await people(ctx, client, keys_for=("runner",))
    dataset_id = await _geo(ctx)
    async with ctx.db.session() as s:
        dv = await s.get(m.DatasetVersion, (dataset_id, 1))
        assert dv is not None
        summary = json.loads(json.dumps(GEO_SUMMARY))
        for coord in summary["coords"].values():
            coord.pop("values", None)
        dv.summary = summary
    models.script = [_detect(dataset_id, "geo_lift"), done(**_lift(dataset_id))]
    t = turn(await who["runner"].post(TURNS, json=_setup()))
    assert t.fallback is not None and t.fallback.kind == "invalid_output"
    assert t.proposals == [] and t.usage.model_calls == 2  # the detection and the result
