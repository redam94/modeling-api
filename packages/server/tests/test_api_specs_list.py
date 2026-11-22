"""``GET /v1/specs`` fills ``latest`` (v0.24, S5).

The Guided home lists the saved analyses of a project. It reads ``latest.document`` of every
item of this list (the label ``metadata.labels.guided`` names the template), and the Build
page reads ``latest.valid`` and ``latest.issues``. The list answered ``latest: null`` for
every item, so on a real server the Guided home was empty.

``latest`` is the whole latest revision, exactly what ``GET /v1/specs/{id}`` returns as
``latest``. It costs one more query for a page, whatever the number of specs on it.
"""

from __future__ import annotations

from typing import Any

import httpx
import pytest
from mapi_server.context import ServerContext
from mapi_server.settings import Profile, Settings
from mapi_server_testkit.builders import LEAKY_SPEC, TREND_SPEC, ready_dataset
from mapi_server_testkit.identity import grant_role, make_tenant, make_user, session_caller
from mapi_spec.api import Page, SpecDoc
from sqlalchemy import event

GUIDED = TREND_SPEC.replace(
    "metadata: {name: trend, project: default}",
    "metadata: {name: trend, project: default, labels: {guided: weekly_forecast}}",
)


def _named(yaml: str, name: str) -> str:
    return yaml.replace("name: trend", f"name: {name}")


async def _create(client: Any, yaml: str) -> dict[str, Any]:
    r = await client.post("/v1/specs", json={"yaml": yaml})
    assert r.status_code == 201, r.text
    return dict(r.json())


async def test_the_list_fills_latest_with_the_latest_revision(
    client: httpx.AsyncClient, ctx: ServerContext
) -> None:
    await ready_dataset(ctx)
    guided = await _create(client, GUIDED)
    plain = await _create(client, _named(TREND_SPEC, "plain"))
    # a second revision of the plain spec, with validation problems
    r = await client.post(
        f"/v1/specs/{plain['id']}/revisions",
        json={"yaml": _named(LEAKY_SPEC, "plain"), "parent_revision": 1},
    )
    assert r.status_code == 201, r.text

    page = Page[SpecDoc].model_validate((await client.get("/v1/specs")).json())
    by_id = {s.id: s for s in page.items}
    assert set(by_id) == {guided["id"], plain["id"]}
    # what the Guided home reads: the label that names the template
    latest = by_id[guided["id"]].latest
    assert latest is not None and latest.revision == 1 and latest.valid
    labels = latest.document["metadata"]["labels"]  # type: ignore[call-overload,index]
    assert labels == {"guided": "weekly_forecast"}
    # what the Build page reads: the newest revision's verdict and its issues
    newest = by_id[plain["id"]].latest
    assert newest is not None and newest.revision == 2 and not newest.valid
    assert any(i.code == "LEAKAGE_RISK" for i in newest.issues)
    assert "labels" not in newest.document["metadata"]  # type: ignore[call-overload,operator]

    # every item is exactly the document that GET /v1/specs/{id} returns
    listing = {s["id"]: s for s in (await client.get("/v1/specs")).json()["items"]}
    for spec_id in by_id:
        one = (await client.get(f"/v1/specs/{spec_id}")).json()
        assert listing[spec_id] == one


async def test_the_list_leaves_out_the_latest_revision_of_a_large_spec(
    client: httpx.AsyncClient, ctx: ServerContext
) -> None:
    """A page can hold 200 specs and a spec can be 256 KiB of text. The list fills ``latest``
    only for a spec whose text is small (a Guided analysis is a few KiB), so a page stays
    small. A large spec lists as before this field was filled; its own route gives it."""
    from mapi_server.api.specs import LIST_LATEST_MAX_CHARS

    await ready_dataset(ctx)
    small = await _create(client, GUIDED)
    filler = "# " + "x" * 198 + "\n"
    big_yaml = _named(TREND_SPEC, "large") + filler * (LIST_LATEST_MAX_CHARS // len(filler) + 1)
    assert len(big_yaml) > LIST_LATEST_MAX_CHARS
    big = await _create(client, big_yaml)

    items = {s["id"]: s for s in (await client.get("/v1/specs")).json()["items"]}
    assert items[small["id"]]["latest"] is not None
    assert items[big["id"]]["latest"] is None
    assert items[big["id"]]["latest_revision"] == 1
    one = (await client.get(f"/v1/specs/{big['id']}")).json()
    assert one["latest"] is not None and one["latest"]["yaml"] == big_yaml
    # the answer does not grow with the text of the large spec
    assert len((await client.get("/v1/specs")).content) < LIST_LATEST_MAX_CHARS


async def test_every_other_field_of_the_list_is_as_before(
    client: httpx.AsyncClient, ctx: ServerContext
) -> None:
    """The differential of this change: without ``latest`` an item is what it was (the
    fields of the spec row), the order is newest first, and paging did not change."""
    await ready_dataset(ctx)
    made = [await _create(client, _named(TREND_SPEC, f"s{i}")) for i in range(3)]
    listing = (await client.get("/v1/specs")).json()
    assert listing["next_cursor"] is None
    assert [s["id"] for s in listing["items"]] == sorted((s["id"] for s in made), reverse=True)
    for item in listing["items"]:
        created = next(s for s in made if s["id"] == item["id"])
        assert set(item) == set(created)
        # compared as the contract's model: a time is the same time in any offset
        was, now_ = SpecDoc.model_validate(created), SpecDoc.model_validate(item)
        for field in set(SpecDoc.model_fields) - {"latest"}:
            assert getattr(now_, field) == getattr(was, field), field
    first = (await client.get("/v1/specs?limit=2")).json()
    assert len(first["items"]) == 2 and first["next_cursor"]
    assert all(s["latest"] is not None for s in first["items"])
    rest = (await client.get(f"/v1/specs?cursor={first['next_cursor']}")).json()
    assert [s["id"] for s in first["items"] + rest["items"]] == [s["id"] for s in listing["items"]]


async def test_an_empty_project_lists_nothing(client: httpx.AsyncClient) -> None:
    assert (await client.get("/v1/specs")).json() == {"items": [], "next_cursor": None}


async def test_the_list_costs_the_same_number_of_queries_for_one_spec_and_for_many(
    client: httpx.AsyncClient, ctx: ServerContext
) -> None:
    await ready_dataset(ctx)
    statements: list[str] = []

    def count(conn: Any, cursor: Any, statement: str, *rest: Any) -> None:
        if "spec" in statement.lower():
            statements.append(statement)

    engines = [ctx.db.app_engine.sync_engine, ctx.db.system_engine.sync_engine]
    for engine in engines:
        event.listen(engine, "before_cursor_execute", count)
    try:
        await _create(client, _named(TREND_SPEC, "one"))
        statements.clear()
        assert len((await client.get("/v1/specs")).json()["items"]) == 1
        for_one = len(statements)
        for i in range(4):
            await _create(client, _named(TREND_SPEC, f"more{i}"))
        statements.clear()
        assert len((await client.get("/v1/specs")).json()["items"]) == 5
        for_five = len(statements)
    finally:
        for engine in engines:
            event.remove(engine, "before_cursor_execute", count)
    # the specs of the page, then their latest revisions: two queries, not one per row
    assert for_one == for_five == 2, (for_one, for_five)
    # the revision query does not read the resolved spec (large, and not in the answer)
    revisions = next(s for s in statements if "spec_revisions" in s)
    assert "resolved" not in revisions


class TestScoping:
    """Each caller sees the specs of the project of their request, with those specs' own
    latest revisions: never a spec or a revision of another project or tenant."""

    @pytest.fixture
    def settings(self, settings: Settings) -> Settings:
        return settings.model_copy(update={"profile": Profile.MULTI_TENANT})

    async def test_a_list_holds_only_the_callers_project(
        self, ctx: ServerContext, client: httpx.AsyncClient
    ) -> None:
        await make_tenant(ctx, "acme", tier="internal", projects=("default", "labs"))
        await make_tenant(ctx, "other", tier="internal", projects=("default",))
        callers = {}
        for name, tenant, project in (
            ("mine", "acme", "default"),
            ("labs", "acme", "labs"),
            ("other", "other", "default"),
        ):
            user = await make_user(ctx, f"{name}@{tenant}.test")
            await grant_role(ctx, user, tenant, project, "editor")
            callers[name] = await session_caller(
                ctx, client, user, tenant_id=tenant, project_id=project
            )
        made = {}
        for name, caller in callers.items():
            project = "labs" if name == "labs" else "default"
            yaml = GUIDED.replace("project: default", f"project: {project}").replace(
                "name: trend", f"name: of-{name}"
            )
            made[name] = await _create(caller, yaml)
        for name, caller in callers.items():
            items = (await caller.get("/v1/specs")).json()["items"]
            assert [s["id"] for s in items] == [made[name]["id"]], name
            latest = items[0]["latest"]
            assert latest["spec_id"] == made[name]["id"]
            assert latest["document"]["metadata"]["name"] == f"of-{name}"
            assert (latest["tenant_id"], latest["project_id"]) == (
                made[name]["tenant_id"],
                made[name]["project_id"],
            )
            text = (await caller.get("/v1/specs")).text
            for theirs in set(made) - {name}:
                assert made[theirs]["id"] not in text and f"of-{theirs}" not in text
