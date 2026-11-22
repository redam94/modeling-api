"""``/v1/tenants/{tenant_id}/assistant/key``: a person's own model API key (v0.24 U1, S3).

Stored sealed, checked with the model provider at entry (an injected transport: no test
reaches the network), shown only as a hint and a status, never returned, and never in a
response, a header, a log record, an audit row, an error or a ``422`` body.

The key in these tests is a canary: every artefact a test can capture is searched for the
whole key and for every five-character piece of it (the four-character hint may be shown; one
character more may not).
"""

from __future__ import annotations

import ast
import dataclasses
import json
import logging
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any, get_args

import httpx
import mapi_server
import pytest
from fastapi import FastAPI
from mapi_server.api import assistant as api_assistant
from mapi_server.app import create_app
from mapi_server.auth.request import Credential, RequestAuth
from mapi_server.context import ServerContext
from mapi_server.db import models as m
from mapi_server.services.assistant import keys, validate
from mapi_server.services.quotas import KILL_SWITCHES_KEY
from mapi_server.services.runs import now
from mapi_server.services.secrets import ServerSecrets
from mapi_server.settings import Profile, Settings
from mapi_server_testkit.identity import (
    Caller,
    grant_role,
    make_tenant,
    make_token,
    make_user,
    session_caller,
    token_caller,
)
from mapi_spec.assistant import (
    KEY_CHARACTERS_MESSAGE,
    KEY_LENGTH_MESSAGE,
    KEY_TEXT_MESSAGE,
    AssistantKeySet,
    AssistantKeyView,
)
from mapi_spec.errors import MapiError
from pydantic import SecretStr
from sqlalchemy import select, update
from sqlalchemy.dialects.postgresql import insert

pytestmark = [pytest.mark.integration, pytest.mark.filterwarnings("ignore")]

URL = "/v1/tenants/acme/assistant/key"
OTHER_URL = "/v1/tenants/other/assistant/key"
OPS = "ops@platform.test"

CANARY = "Kq7h.2mX9-vL4p.R8tW-1cN6.bZ3d-F5gJ.0uY7-eTzq7Q"
"""Not a key of any provider, and not in the shape of one (a key scanner has nothing to
find): a recognisable value that must never leave the sealed column. No dictionary word is in
it, so a five-character piece is not found in ordinary text."""
SECOND = "Wn3B.8yT5-uE2w.Z7xC-4vM1.kH6j-G9fD.0aLq-8RNp4X"
HINT = CANARY[-4:]
UPSTREAM_TEXT = "UPSTREAM-BODY-MARKER-91c4"

OK_BODY: dict[str, Any] = {
    "candidates": [
        {"content": {"role": "model", "parts": [{"text": "OK"}]}, "finishReason": "STOP"}
    ],
    "usageMetadata": {"promptTokenCount": 6, "candidatesTokenCount": 1, "totalTokenCount": 7},
}


def pieces(key: str, size: int = 5) -> list[str]:
    """Every ``size``-character piece of ``key`` (so: more than the four-character hint)."""
    return [key[i : i + size] for i in range(len(key) - size + 1)]


def assert_no_key(text: str, *keys_: str, where: str = "") -> None:
    """Fail when ``text`` holds a key or a piece of one. The failure names the place and the
    position, never the text (pytest would otherwise compare megabytes of log)."""
    for key in keys_ or (CANARY, SECOND):
        found = [(piece, text.find(piece)) for piece in (key, *pieces(key)) if piece in text]
        if found:
            piece, at = found[0]
            around = text[max(0, at - 60) : at + 60].replace(piece, "<<PIECE>>")
            raise AssertionError(
                f"{len(found)} piece(s) of the key in {where or 'the text'}; the first has "
                f"{len(piece)} characters at offset {at}: ...{around!r}..."
            )


def response_text(r: httpx.Response) -> str:
    """Everything of a response a client can read: the status line, headers and body."""
    return "\n".join([str(r.status_code), *(f"{k}: {v}" for k, v in r.headers.items()), r.text])


class Provider:
    """The model provider behind an ``httpx.MockTransport``: records every request and
    answers with ``answer`` (``(status, body)`` or an exception to raise)."""

    def __init__(self) -> None:
        self.requests: list[httpx.Request] = []
        self.answer: tuple[int, Any] | Exception = (200, OK_BODY)

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        if isinstance(self.answer, Exception):
            raise self.answer
        status, body = self.answer
        if isinstance(body, bytes):
            return httpx.Response(status, content=body)
        return httpx.Response(status, json=body)


def error_body(status: int, name: str, reason: str | None = None) -> dict[str, Any]:
    err: dict[str, Any] = {"code": status, "message": UPSTREAM_TEXT, "status": name}
    if reason:
        err["details"] = [{"@type": "type.googleapis.com/google.rpc.ErrorInfo", "reason": reason}]
    return {"error": err}


@pytest.fixture
def settings(settings: Settings) -> Settings:
    return settings.model_copy(
        update={
            "profile": Profile.MULTI_TENANT,
            "operator_emails": [OPS],
            "assistant_provider": "gemini",
        }
    )


@pytest.fixture
def provider() -> Provider:
    return Provider()


@pytest.fixture
def app(ctx: ServerContext, provider: Provider) -> FastAPI:
    app = create_app(ctx.settings, ctx=ctx, manage_context=False)
    if ctx.settings.assistant_provider == "gemini":
        assert isinstance(app.state.assistant_key_validator, validate.GeminiKeyValidator)
        app.state.assistant_key_validator = validate.build_key_validator(
            ctx.settings, transport=httpx.MockTransport(provider)
        )
    return app


@pytest.fixture
async def client(app: FastAPI) -> AsyncIterator[httpx.AsyncClient]:
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1:8000") as c:
        yield c


async def people(ctx: ServerContext, client: httpx.AsyncClient) -> dict[str, Any]:
    await make_tenant(ctx, "acme", projects=("growth",))
    await make_tenant(ctx, "other", projects=("main",))
    out: dict[str, Any] = {}
    for role in ("viewer", "editor"):
        u = await make_user(ctx, f"{role}@acme.test")
        await grant_role(ctx, u, "acme", "growth", role)
        out[role] = await session_caller(ctx, client, u, tenant_id="acme", project_id="growth")
        out[f"{role}_user"] = u
    admin = await make_user(ctx, "admin@acme.test")
    await grant_role(ctx, admin, "acme", None, "admin")
    await grant_role(ctx, admin, "other", None, "admin")
    out["admin"] = await session_caller(ctx, client, admin)
    out["admin_user"] = admin
    cl = await make_user(ctx, "client@acme.test")
    await grant_role(ctx, cl, "acme", "growth", "client")
    out["client"] = await session_caller(ctx, client, cl)
    out["client_user"] = cl
    outsider = await make_user(ctx, "someone@other.test")
    await grant_role(ctx, outsider, "other", "main", "editor")
    out["outsider"] = await session_caller(ctx, client, outsider)
    ops = await make_user(ctx, OPS, operator=True)
    out["operator"] = await session_caller(ctx, client, ops)
    return out


async def key_rows(ctx: ServerContext) -> list[m.AssistantKey]:
    async with ctx.db.session() as s:
        stmt = select(m.AssistantKey).order_by(m.AssistantKey.tenant_id, m.AssistantKey.user_id)
        return list((await s.execute(stmt)).scalars())


async def audit_rows(ctx: ServerContext, prefix: str = "assistant.") -> list[m.AuditEvent]:
    async with ctx.db.session() as s:
        stmt = select(m.AuditEvent).order_by(m.AuditEvent.ts, m.AuditEvent.id)
        return [r for r in (await s.execute(stmt)).scalars() if r.action.startswith(prefix)]


def dump(row: Any) -> str:
    return json.dumps(
        {c.name: getattr(row, c.name) for c in row.__table__.columns}, default=str, sort_keys=True
    )


def view(r: httpx.Response) -> AssistantKeyView:
    assert r.status_code == 200, r.text
    assert r.headers["Cache-Control"] == "no-store"
    assert set(r.json()) <= {"hint", "status", "checked_at"}
    return AssistantKeyView.model_validate(r.json())


# ============================================================================ store and show


async def test_put_checks_the_key_seals_it_and_shows_only_a_hint(
    ctx: ServerContext, client: httpx.AsyncClient, provider: Provider
) -> None:
    who = await people(ctx, client)
    before = view(await who["viewer"].get(URL))
    assert before == AssistantKeyView(status="none")

    put = view(await who["viewer"].put(URL, json={"key": CANARY}))
    assert (put.hint, put.status) == (HINT, "ok") and put.checked_at is not None
    assert view(await who["viewer"].get(URL)) == put

    # one call, to the configured endpoint and assistant model, with the key in the header only
    [request] = provider.requests
    settings = ctx.settings
    assert str(request.url) == (
        f"{settings.gemini_endpoint}/v1beta/models/{settings.assistant_model}:generateContent"
    )
    assert request.method == "POST"
    assert request.headers["x-goog-api-key"] == CANARY
    assert_no_key(str(request.url), where="the provider URL")
    assert settings.assistant_model == "gemini-4-neon"
    sent = json.loads(request.content)
    assert_no_key(request.content.decode(), where="the provider request body")
    # a fixed two-word prompt, one output token, the lowest thinking level Gemini 4 takes,
    # and nothing else: no tools, no system text, no sampling parameter
    assert sent == {
        "contents": [{"role": "user", "parts": [{"text": validate.CHECK_PROMPT}]}],
        "generationConfig": {"maxOutputTokens": 1, "thinkingConfig": {"thinkingLevel": "low"}},
        "store": False,
    }
    assert sent == validate.check_request_body()
    assert len(validate.CHECK_PROMPT.split()) == 2
    body_text = request.content.decode()
    for word in ("temperature", "topP", "top_p", "topK", "top_k", "minimal", "tools"):
        assert word not in body_text, word
    # nothing of a person or a workspace goes with it
    for word in ("acme", "growth", who["viewer_user"].id, "viewer@acme.test"):
        assert word not in request.content.decode()

    # sealed at rest: the row holds the hint, never the key
    [row] = await key_rows(ctx)
    assert (row.tenant_id, row.user_id) == ("acme", who["viewer_user"].id)
    assert (row.key_hint, row.status) == (HINT, "ok")
    assert row.key_sealed.startswith("v1.") and row.checked_at is not None
    assert row.last_used_at is None
    assert_no_key(dump(row), where="the stored row")

    # audited with the status only
    [event] = await audit_rows(ctx)
    assert (event.action, event.details) == ("assistant.key_set", {"status": "ok"})
    assert (event.tenant_id, event.actor_id) == ("acme", who["viewer_user"].id)
    assert HINT not in dump(event) and row.key_sealed not in dump(event)


async def test_put_replaces_the_key_and_keeps_no_previous_one(
    ctx: ServerContext, client: httpx.AsyncClient, provider: Provider
) -> None:
    who = await people(ctx, client)
    view(await who["editor"].put(URL, json={"key": CANARY}))
    [first] = await key_rows(ctx)
    second = view(await who["editor"].put(URL, json={"key": SECOND}))
    assert (second.hint, second.status) == (SECOND[-4:], "ok")
    [row] = await key_rows(ctx)  # one row per person and tenant
    assert row.key_sealed != first.key_sealed and row.key_hint == SECOND[-4:]
    assert [r.headers["x-goog-api-key"] for r in provider.requests] == [CANARY, SECOND]
    async with ctx.db.session() as s:
        blob = "".join((await s.execute(select(m.AssistantKey.key_sealed))).scalars())
    assert first.key_sealed not in blob


async def test_delete_removes_the_row_and_is_audited_once(
    ctx: ServerContext, client: httpx.AsyncClient
) -> None:
    who = await people(ctx, client)
    view(await who["viewer"].put(URL, json={"key": CANARY}))
    r = await who["viewer"].delete(URL)
    assert (r.status_code, r.content) == (204, b"")
    assert await key_rows(ctx) == []
    assert view(await who["viewer"].get(URL)) == AssistantKeyView(status="none")
    again = await who["viewer"].delete(URL)  # nothing stored: still 204, nothing audited
    assert again.status_code == 204
    events = await audit_rows(ctx)
    assert [(e.action, e.details) for e in events] == [
        ("assistant.key_set", {"status": "ok"}),
        ("assistant.key_delete", {"status": "ok"}),
    ]


# ============================================================================== the mapping

REFUSED, STORED_OK, STORED_UNCHECKED = "refused", "ok", "unchecked"

ANSWERS: list[tuple[str, tuple[int, Any] | Exception, str]] = [
    ("200 with an answer", (200, OK_BODY), STORED_OK),
    (
        "200 cut at the one-token limit",
        (200, {"candidates": [{"finishReason": "MAX_TOKENS"}], "usageMetadata": {}}),
        STORED_OK,
    ),
    (
        "200 stopped by a safety rule",
        (200, {"promptFeedback": {"blockReason": "SAFETY"}}),
        STORED_OK,
    ),
    ("400 API_KEY_INVALID", (400, error_body(400, "INVALID_ARGUMENT", "API_KEY_INVALID")), REFUSED),
    ("401", (401, error_body(401, "UNAUTHENTICATED")), REFUSED),
    ("403 PERMISSION_DENIED", (403, error_body(403, "PERMISSION_DENIED")), REFUSED),
    ("400 that is not about the key", (400, error_body(400, "INVALID_ARGUMENT")), STORED_UNCHECKED),
    (
        "400 FAILED_PRECONDITION",
        (400, error_body(400, "FAILED_PRECONDITION")),
        STORED_UNCHECKED,
    ),
    ("404", (404, error_body(404, "NOT_FOUND")), STORED_UNCHECKED),
    ("429", (429, error_body(429, "RESOURCE_EXHAUSTED")), STORED_UNCHECKED),
    ("500", (500, error_body(500, "INTERNAL")), STORED_UNCHECKED),
    ("503", (503, b"upstream " + UPSTREAM_TEXT.encode()), STORED_UNCHECKED),
    ("a redirect", (302, b""), STORED_UNCHECKED),
    ("200 with a body that is not JSON", (200, b"<html>" + UPSTREAM_TEXT.encode()), STORED_OK),
    ("204", (204, b""), STORED_OK),
    (
        "400 with a body that is not JSON",
        (400, b"API_KEY_INVALID " + UPSTREAM_TEXT.encode()),
        STORED_UNCHECKED,
    ),
    (
        "400 with a very large body",
        (400, b"x" * (validate.MAX_CHECK_RESPONSE_BYTES + 1)),
        STORED_UNCHECKED,
    ),
    ("402", (402, error_body(402, "PAYMENT_REQUIRED")), STORED_UNCHECKED),
    ("a timeout", httpx.ReadTimeout("slow"), STORED_UNCHECKED),
    ("a network error", httpx.ConnectError("down"), STORED_UNCHECKED),
]


@pytest.mark.parametrize(("answer", "expected"), [(a, e) for _, a, e in ANSWERS],
                         ids=[name for name, _, _ in ANSWERS])  # fmt: skip
async def test_the_provider_answer_decides_whether_the_key_is_stored(
    ctx: ServerContext,
    client: httpx.AsyncClient,
    provider: Provider,
    answer: tuple[int, Any] | Exception,
    expected: str,
) -> None:
    who = await people(ctx, client)
    provider.answer = answer
    r = await who["editor"].put(URL, json={"key": CANARY})
    assert len(provider.requests) == 1  # one call, no retry, a redirect is not followed
    text = response_text(r)
    assert UPSTREAM_TEXT not in text  # the provider's text is never echoed
    assert_no_key(text, where="the response")
    rows = await key_rows(ctx)
    events = await audit_rows(ctx)
    if expected == REFUSED:
        assert r.status_code == 422, r.text
        problem = r.json()
        assert problem["code"] == "ASSISTANT_KEY_INVALID"
        # fixed wording; for this model it also says that only a paid-tier key works
        assert problem["detail"] == validate.key_message("refused", "gemini-4-neon")
        assert "Nothing was stored." in problem["detail"]
        assert "paid-tier Gemini API key" in problem["detail"]
        assert rows == []
        assert [(e.action, e.details) for e in events] == [
            ("assistant.key_refused", {"status": "invalid"})
        ]
        assert view(await who["editor"].get(URL)) == AssistantKeyView(status="none")
        return
    got = view(r)
    assert (got.hint, got.status) == (HINT, expected)
    assert (got.checked_at is not None) == (expected == STORED_OK)
    [row] = rows
    assert row.status == expected
    assert [(e.action, e.details) for e in events] == [("assistant.key_set", {"status": expected})]


def test_the_mapping_is_one_table_over_every_outcome() -> None:
    assert set(validate.OUTCOMES) == set(get_args(validate.CheckOutcome))
    assert {k for k, v in validate.OUTCOMES.items() if v == "refused"} == {"key_refused"}
    assert {k for k, v in validate.OUTCOMES.items() if v == "ok"} == {"accepted"}
    assert set(validate.OUTCOMES.values()) == set(get_args(validate.KeyVerdict))
    bad_key = json.dumps(error_body(400, "INVALID_ARGUMENT", "API_KEY_INVALID")).encode()
    other = json.dumps(error_body(400, "INVALID_ARGUMENT", "SOMETHING_ELSE")).encode()
    assert [validate.classify(s) for s in (200, 201, 204, 299)] == ["accepted"] * 4
    assert [validate.classify(s, bad_key) for s in (401, 403, 400)] == ["key_refused"] * 3
    assert validate.classify(401) == validate.classify(403) == "key_refused"
    assert validate.classify(429, bad_key) == "rate_limited"
    # a hostile provider: a 400 whose body is very deep JSON must not raise (json raises
    # RecursionError, which is not a ValueError); the key is then stored as unchecked
    deep = b"[" * 50_000
    assert validate.classify(400, deep) == "other"
    assert validate.OUTCOMES[validate.classify(400, deep)] == "unchecked"
    assert [validate.classify(s, bad_key) for s in (500, 502, 503, 504, 599)] == (
        ["provider_error"] * 5
    )
    # a 400 for any other reason, an unreadable 400, and every other answer: never refused
    for status, raw in ((400, other), (400, b""), (400, b"[1]"), (400, b'{"error": 5}'),
                        (400, b'{"error": {"details": "API_KEY_INVALID"}}'),
                        (400, b'{"error": {"message": "API_KEY_INVALID"}}'),
                        (301, bad_key), (302, b""), (402, bad_key), (404, bad_key),
                        (408, b""), (409, b""), (422, bad_key), (100, b"")):  # fmt: skip
        assert validate.classify(status, raw) == "other", (status, raw)


def test_the_wording_for_the_person_is_fixed_text() -> None:
    assert "gemini-4-neon" in validate.PAID_TIER_MODELS
    for verdict in ("refused", "unchecked"):
        plain = validate.key_message(verdict, "gemini-3.1-flash-lite")  # type: ignore[arg-type]
        paid = validate.key_message(verdict, "gemini-4-neon")  # type: ignore[arg-type]
        assert "paid-tier" not in plain and validate.key_message(verdict, None) == plain  # type: ignore[arg-type]
        assert paid.startswith(plain) and "gemini-4-neon" in paid
        assert "works only with a paid-tier Gemini API key" in paid
    # an accepted key needs no such note
    assert "paid-tier" not in validate.key_message("ok", "gemini-4-neon")
    assert "Nothing was stored." in validate.key_message("refused", None)
    assert "is stored" in validate.key_message("unchecked", None)


async def test_a_refused_key_leaves_the_stored_key_as_it_was(
    ctx: ServerContext, client: httpx.AsyncClient, provider: Provider
) -> None:
    who = await people(ctx, client)
    view(await who["editor"].put(URL, json={"key": CANARY}))
    [before] = await key_rows(ctx)
    provider.answer = (400, error_body(400, "INVALID_ARGUMENT", "API_KEY_INVALID"))
    r = await who["editor"].put(URL, json={"key": SECOND})
    assert r.status_code == 422 and r.json()["code"] == "ASSISTANT_KEY_INVALID"
    [after] = await key_rows(ctx)
    assert (after.key_sealed, after.key_hint, after.status) == (
        before.key_sealed, HINT, "ok"
    )  # fmt: skip


async def test_the_check_reads_no_proxy_variable(
    ctx: ServerContext,
    client: httpx.AsyncClient,
    provider: Provider,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # as the dashboard chat's adapter: trust_env is off, so a proxy in the environment (which
    # would see the key header) is not used. The mock transport would be bypassed by a proxy.
    for name in ("HTTPS_PROXY", "https_proxy", "ALL_PROXY"):
        monkeypatch.setenv(name, "http://proxy.invalid:3128")
    who = await people(ctx, client)
    assert view(await who["viewer"].put(URL, json={"key": CANARY})).status == "ok"
    assert len(provider.requests) == 1


# =================================================================================== access


async def test_who_may_use_the_key_routes(
    ctx: ServerContext, client: httpx.AsyncClient, provider: Provider
) -> None:
    who = await people(ctx, client)

    async def all_three(caller: Caller) -> list[int]:
        return [
            (await caller.get(URL)).status_code,
            (await caller.put(URL, json={"key": CANARY})).status_code,
            (await caller.delete(URL)).status_code,
        ]

    # every member from viewer up
    for name in ("viewer", "editor", "admin"):
        assert await all_three(who[name]) == [200, 200, 204], name
    # an API token never, whatever its owner's role or its scopes (it is tested with a token)
    secret = await make_token(ctx, who["admin_user"], "acme", "growth", ["admin"])
    assert await all_three(token_caller(client, secret)) == [403, 403, 403]
    # a client-portal user and a person of another tenant: as if it did not exist
    assert await all_three(who["client"]) == [404, 404, 404]
    assert await all_three(who["outsider"]) == [404, 404, 404]
    # an operator who is not a member of the tenant has no key here
    assert await all_three(who["operator"]) == [403, 403, 403]
    # no session at all (a share link has none)
    assert [
        (await client.get(URL)).status_code,
        (await client.put(URL, json={"key": CANARY})).status_code,
        (await client.delete(URL)).status_code,
    ] == [401, 401, 401]
    # only the three members reached the provider, and nothing is stored after their deletes
    assert len(provider.requests) == 3
    assert await key_rows(ctx) == []


@pytest.mark.parametrize("tier", ["internal", "verified", "public"])
async def test_every_trust_tier_may_store_a_key(
    ctx: ServerContext, client: httpx.AsyncClient, tier: str
) -> None:
    await make_tenant(ctx, "acme", tier=tier, projects=("growth",))
    user = await make_user(ctx, "viewer@acme.test")
    await grant_role(ctx, user, "acme", "growth", "viewer")
    caller = await session_caller(ctx, client, user)
    assert view(await caller.put(URL, json={"key": CANARY})).status == "ok"


async def test_a_key_is_one_persons_in_one_tenant(
    ctx: ServerContext, client: httpx.AsyncClient
) -> None:
    who = await people(ctx, client)
    view(await who["admin"].put(URL, json={"key": CANARY}))
    # another member of the same tenant sees no key, and cannot delete the admin's
    assert view(await who["viewer"].get(URL)) == AssistantKeyView(status="none")
    assert (await who["viewer"].delete(URL)).status_code == 204
    # the same person in another tenant has no key there
    assert view(await who["admin"].get(OTHER_URL)) == AssistantKeyView(status="none")
    view(await who["admin"].put(OTHER_URL, json={"key": SECOND}))
    rows = await key_rows(ctx)
    assert [(r.tenant_id, r.user_id, r.key_hint) for r in rows] == [
        ("acme", who["admin_user"].id, HINT),
        ("other", who["admin_user"].id, SECOND[-4:]),
    ]
    assert (await who["admin"].delete(OTHER_URL)).status_code == 204
    assert [r.tenant_id for r in await key_rows(ctx)] == ["acme"]


# ====================================================================== the person, in code


async def captured_auths(
    who: dict[str, Any], monkeypatch: pytest.MonkeyPatch, *names: str, url: str = URL
) -> dict[str, RequestAuth]:
    """The real ``RequestAuth`` of a ``GET`` by each named caller."""
    seen: list[RequestAuth] = []
    real = keys.view_for

    async def spy(ctx: ServerContext, session: Any, auth: RequestAuth) -> AssistantKeyView:
        seen.append(auth)
        return await real(ctx, session, auth)

    monkeypatch.setattr(keys, "view_for", spy)
    out: dict[str, RequestAuth] = {}
    for name in names:
        assert (await who[name].get(url)).status_code == 200
        out[name] = seen[-1]
    monkeypatch.setattr(keys, "view_for", real)
    return out


async def opened(ctx: ServerContext, auth: RequestAuth) -> str | None:
    assert auth.tenant_id is not None
    async with ctx.db.tenant_session(auth.tenant_id) as s:
        key = await keys.open_for(ctx, s, auth)
    return None if key is None else key.get_secret_value()


async def test_open_for_gives_the_key_to_its_person_only(
    ctx: ServerContext, client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    who = await people(ctx, client)
    view(await who["admin"].put(URL, json={"key": CANARY}))
    auths = await captured_auths(who, monkeypatch, "admin", "viewer")
    [there] = (await captured_auths(who, monkeypatch, "admin", url=OTHER_URL)).values()
    admin, viewer = auths["admin"], auths["viewer"]
    assert await opened(ctx, admin) == CANARY
    assert await opened(ctx, viewer) is None  # person B, same tenant
    assert await opened(ctx, there) is None  # person A, another tenant

    # the row moved to person B in the database: it does not open for B, and reads invalid
    async with ctx.db.session() as s:
        await s.execute(update(m.AssistantKey).values(user_id=who["viewer_user"].id))
    assert await opened(ctx, viewer) is None
    assert view(await who["viewer"].get(URL)) == AssistantKeyView(
        hint=HINT, status="invalid", checked_at=(await key_rows(ctx))[0].checked_at
    )
    [row] = await key_rows(ctx)
    assert row.status == "invalid"

    # ... and copied to person A in tenant Y: it does not open there either
    async with ctx.db.session() as s:
        await s.execute(
            update(m.AssistantKey).values(
                tenant_id="other", user_id=who["admin_user"].id, status="ok"
            )
        )
    assert await opened(ctx, there) is None
    assert view(await who["admin"].get(OTHER_URL)).status == "invalid"

    # back where it was sealed, it opens again once the person's status is reset by a new PUT
    async with ctx.db.session() as s:
        await s.execute(
            update(m.AssistantKey).values(
                tenant_id="acme", user_id=who["admin_user"].id, status="ok"
            )
        )
    assert await opened(ctx, admin) == CANARY


async def test_the_accessor_refuses_a_token_and_a_stranger_outright(
    ctx: ServerContext, client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    who = await people(ctx, client)
    view(await who["admin"].put(URL, json={"key": CANARY}))
    admin = (await captured_auths(who, monkeypatch, "admin"))["admin"]
    assert keys.person_of(admin) == keys.Person("acme", who["admin_user"].id)

    # the route never lets these come this far (the auth layer answers first): the code
    # refuses them anyway
    refused: list[RequestAuth] = [
        dataclasses.replace(admin, credential=Credential.TOKEN),
        dataclasses.replace(admin, credential=Credential.SERVICE),
        dataclasses.replace(admin, credential=Credential.ANONYMOUS),
        dataclasses.replace(admin, token=object()),  # type: ignore[arg-type]
        dataclasses.replace(admin, tenant_id=None),
        dataclasses.replace(admin, context=None),
        dataclasses.replace(admin, memberships=()),
        # an identity the server built to act FOR the person (a dashboard what-if runs as its
        # owner for a client or a share-link viewer): the same credential, another operation
        dataclasses.replace(admin, operation_id="dashboard_owner_run"),
        dataclasses.replace(admin, operation_id="score_model"),
        # a membership of another tenant, or of another person, does not count
        dataclasses.replace(
            admin, memberships=tuple(mm for mm in admin.memberships if mm.tenant_id != "acme")
        ),
    ]
    for auth in refused:
        with pytest.raises(MapiError) as err:
            keys.person_of(auth)
        assert err.value.code.value == "FORBIDDEN"
        assert_no_key(str(err.value) + repr(err.value), where="the refusal")
        async with ctx.db.tenant_session("acme") as s:
            with pytest.raises(MapiError):
                await keys.open_for(ctx, s, auth)
        async with ctx.db.tenant_session("acme") as s:
            for fn in (keys.delete_for, keys.mark_used, keys.mark_invalid):
                with pytest.raises(MapiError):
                    await fn(s, auth)
            with pytest.raises(MapiError):
                await keys.set_for(ctx, s, auth, SecretStr(SECOND), status="ok")
            with pytest.raises(MapiError):
                await keys.view_for(ctx, s, auth)
    [row] = await key_rows(ctx)
    assert (row.key_hint, row.status, row.last_used_at) == (HINT, "ok", None)


async def test_mark_used_and_mark_invalid_change_only_the_persons_row(
    ctx: ServerContext, client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    who = await people(ctx, client)
    view(await who["admin"].put(URL, json={"key": CANARY}))
    view(await who["viewer"].put(URL, json={"key": SECOND}))
    auths = await captured_auths(who, monkeypatch, "admin", "viewer")
    async with ctx.db.tenant_session("acme") as s:
        await keys.mark_used(s, auths["admin"])
    by_user = {r.user_id: r for r in await key_rows(ctx)}
    assert by_user[who["admin_user"].id].last_used_at is not None
    assert by_user[who["viewer_user"].id].last_used_at is None
    async with ctx.db.tenant_session("acme") as s:
        await keys.mark_invalid(s, auths["admin"])
    by_user = {r.user_id: r for r in await key_rows(ctx)}
    assert by_user[who["admin_user"].id].status == "invalid"
    assert by_user[who["viewer_user"].id].status == "ok"
    # a key the provider refused is not handed out again; the other person's still is
    assert await opened(ctx, auths["admin"]) is None
    assert await opened(ctx, auths["viewer"]) == SECOND
    assert view(await who["admin"].get(URL)).status == "invalid"


async def test_a_rotated_server_secret_reads_as_enter_your_key_again(
    ctx: ServerContext,
    client: httpx.AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    who = await people(ctx, client)
    stored = view(await who["viewer"].put(URL, json={"key": CANARY}))
    auth = (await captured_auths(who, monkeypatch, "viewer"))["viewer"]
    old = ctx.secrets
    # every other derived key stays, so the session still authenticates: only the sealing key
    # of the assistant changes, as it would with a new server secret
    ctx.secrets = dataclasses.replace(old, assistant_key=ServerSecrets.generate().assistant_key)
    caplog.set_level(logging.DEBUG)
    r = await who["viewer"].get(URL)
    assert view(r) == AssistantKeyView(hint=HINT, status="invalid", checked_at=stored.checked_at)
    assert await opened(ctx, auth) is None
    [row] = await key_rows(ctx)
    assert row.status == "invalid"
    assert_no_key(caplog.text + row.key_sealed, where="the logs")
    # entering the key again seals it under the new secret
    assert view(await who["viewer"].put(URL, json={"key": CANARY})).status == "ok"
    assert await opened(ctx, auth) == CANARY
    # a row that is not a sealed value at all is no error either
    async with ctx.db.session() as s:
        await s.execute(update(m.AssistantKey).values(key_sealed="not-a-sealed-value", status="ok"))
    assert view(await who["viewer"].get(URL)).status == "invalid"
    assert await opened(ctx, auth) is None


# ============================================================== the only place a key opens

_SERVER = Path(mapi_server.__file__).parent
_KEYS = _SERVER / "services" / "assistant" / "keys.py"


def _reads_the_sealing_key(tree: ast.AST) -> bool:
    """Does the code read ``ServerSecrets.assistant_key`` (by attribute or by name)?"""
    for node in ast.walk(tree):
        if isinstance(node, ast.Attribute) and node.attr == "assistant_key":
            return True
        if isinstance(node, ast.Constant) and node.value == "assistant_key":
            return True  # getattr(secrets, "assistant_key")
    return False


def _calls(tree: ast.AST, name: str) -> list[str]:
    """The functions of ``tree`` whose body calls ``name`` (a function or a method)."""
    out: list[str] = []
    for fn in ast.walk(tree):
        if not isinstance(fn, ast.FunctionDef | ast.AsyncFunctionDef):
            continue
        for node in ast.walk(fn):
            if not isinstance(node, ast.Call):
                continue
            f = node.func
            called = f.attr if isinstance(f, ast.Attribute) else getattr(f, "id", None)
            if called == name:
                out.append(fn.name)
    return sorted(out)


def test_open_for_is_the_only_unsealing_call_site() -> None:
    readers = [
        p.relative_to(_SERVER).as_posix()
        for p in sorted(_SERVER.rglob("*.py"))
        if _reads_the_sealing_key(ast.parse(p.read_text("utf-8")))
    ]
    # only the accessor module uses the box with the assistant purpose
    assert readers == ["services/assistant/keys.py"]
    tree = ast.parse(_KEYS.read_text("utf-8"))
    assert _calls(tree, "open") == ["_unseal"]  # one unsealing call, in one function
    assert _calls(tree, "_unseal") == ["_load"]
    assert _calls(tree, "_load") == ["open_for", "view_for"]
    # view_for drops the key; open_for is the one function that returns it
    returns_a_key = sorted(
        fn.name
        for fn in ast.walk(tree)
        if isinstance(fn, ast.FunctionDef | ast.AsyncFunctionDef)
        and not fn.name.startswith("_")
        and "SecretStr" in ast.unparse(fn.returns or ast.Constant(None))
    )
    assert returns_a_key == ["open_for"]


def test_the_guard_sees_another_unsealing_call_site() -> None:
    for source in (
        "box = SecretBox(ctx.secrets.assistant_key)",
        "k = getattr(ctx.secrets, 'assistant_key')",
        "from x import y\ny.open(row.key_sealed, owner=o, key=secrets.assistant_key)",
    ):
        assert _reads_the_sealing_key(ast.parse(source)), source
    assert not _reads_the_sealing_key(ast.parse("box = SecretBox(ctx.secrets.webhook_key)"))
    extra = ast.parse(
        _KEYS.read_text("utf-8") + "\n\ndef leak(box, row):\n    return box.open(row)\n"
    )
    assert _calls(extra, "open") == ["_unseal", "leak"]


# ================================================================== limits, gates, no replay


async def test_key_entries_are_limited_per_person_across_tenants(
    ctx: ServerContext, client: httpx.AsyncClient, provider: Provider
) -> None:
    ctx.settings = ctx.settings.model_copy(update={"assistant_key_sets_per_minute": 3})
    who = await people(ctx, client)
    provider.answer = (400, error_body(400, "INVALID_ARGUMENT", "API_KEY_INVALID"))
    # refused keys count too, and so do entries in another tenant
    assert (await who["admin"].put(URL, json={"key": CANARY})).status_code == 422
    assert (await who["admin"].put(OTHER_URL, json={"key": CANARY})).status_code == 422
    assert (await who["admin"].put(URL, json={"key": SECOND})).status_code == 422
    for url in (URL, OTHER_URL):
        r = await who["admin"].put(url, json={"key": CANARY})
        assert r.status_code == 429, r.text
        assert r.json()["code"] == "RATE_LIMITED" and int(r.headers["Retry-After"]) >= 1
        assert_no_key(response_text(r), where="the 429")
    assert len(provider.requests) == 3  # a limited request never reaches the provider
    # another person is not limited by it, and reading and deleting are not counted
    provider.answer = (200, OK_BODY)
    assert view(await who["viewer"].put(URL, json={"key": CANARY})).status == "ok"
    assert (await who["admin"].get(URL)).status_code == 200
    assert (await who["admin"].delete(URL)).status_code == 204
    async with ctx.db.session() as s:
        subjects = set((await s.execute(select(m.RateCounter.subject))).scalars())
    assert keys.key_set_subject(who["admin_user"].id) in subjects
    assert all(CANARY[-4:] not in s_ for s_ in subjects)


async def test_put_takes_no_idempotency_key(
    ctx: ServerContext, client: httpx.AsyncClient, provider: Provider
) -> None:
    who = await people(ctx, client)
    headers = {"Idempotency-Key": "asst-key-0001"}
    for _ in range(2):
        r = await who["viewer"].put(URL, json={"key": CANARY}, headers=headers)
        assert view(r).status == "ok"
    assert len(provider.requests) == 2  # nothing was replayed from a stored record
    async with ctx.db.session() as s:
        assert (await s.execute(select(m.IdempotencyKey))).first() is None


async def _set_switch(ctx: ServerContext, **values: Any) -> None:
    async with ctx.db.session() as s:
        value = {"untrusted_execution_enabled": True, "chat_enabled": True, **values}
        await s.execute(
            insert(m.PlatformSetting)
            .values(key=KILL_SWITCHES_KEY, value=value, updated_at=now())
            .on_conflict_do_update(index_elements=["key"], set_={"value": value})
        )


async def _refused_as(r: httpx.Response, reason: str) -> None:
    assert r.status_code == 503, r.text
    problem = r.json()
    assert problem["code"] == "ASSISTANT_UNAVAILABLE"
    assert [(e["pointer"], e["message"]) for e in problem["errors"]] == [("/reason", reason)]
    assert_no_key(response_text(r), where="the 503")


async def test_no_key_is_taken_while_the_kill_switch_is_off_or_the_region_is_not_served(
    ctx: ServerContext, client: httpx.AsyncClient, provider: Provider
) -> None:
    who = await people(ctx, client)
    view(await who["viewer"].put(URL, json={"key": CANARY}))
    await _set_switch(ctx, assistant_enabled=False)
    await _refused_as(await who["viewer"].put(URL, json={"key": SECOND}), "off")
    await _set_switch(ctx, assistant_enabled=True, chat_enabled=False)  # the chat's switch
    assert view(await who["viewer"].put(URL, json={"key": CANARY})).status == "ok"
    async with ctx.db.session() as s:
        await s.execute(update(m.Tenant).where(m.Tenant.id == "acme").values(data_residency="eu"))
    await _refused_as(await who["viewer"].put(URL, json={"key": SECOND}), "residency")
    assert len(provider.requests) == 2  # the two refusals sent nothing to the provider
    # what is stored can still be seen and deleted
    assert view(await who["viewer"].get(URL)).hint == HINT
    assert (await who["viewer"].delete(URL)).status_code == 204
    assert await key_rows(ctx) == []


class TestProviderOff:
    @pytest.fixture
    def settings(self, settings: Settings) -> Settings:
        return settings.model_copy(update={"assistant_provider": "off"})

    async def test_no_key_is_taken_and_nothing_is_sent(
        self, ctx: ServerContext, app: FastAPI, client: httpx.AsyncClient, provider: Provider
    ) -> None:
        assert app.state.assistant_key_validator is None
        who = await people(ctx, client)
        await _refused_as(await who["viewer"].put(URL, json={"key": CANARY}), "off")
        assert provider.requests == [] and await key_rows(ctx) == []
        assert view(await who["viewer"].get(URL)) == AssistantKeyView(status="none")
        assert (await who["viewer"].delete(URL)).status_code == 204


class TestLocalAdministrator:
    """The single-tenant profile: the person is the local administrator, with no credential."""

    @pytest.fixture
    def settings(self, settings: Settings) -> Settings:
        return settings.model_copy(
            update={"profile": Profile.SINGLE_TENANT, "assistant_provider": "gemini"}
        )

    async def test_the_local_administrator_stores_a_key_and_housekeeping_keeps_it(
        self,
        ctx: ServerContext,
        client: httpx.AsyncClient,
        provider: Provider,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        from mapi_server.auth.identity import LOCAL_USER_ID
        from mapi_server.services.housekeeping import Housekeeper

        url = f"/v1/tenants/{ctx.settings.tenant_id}/assistant/key"
        stored = view(await client.put(url, json={"key": CANARY}))
        assert (stored.hint, stored.status) == (HINT, "ok")
        assert provider.requests[0].headers["x-goog-api-key"] == CANARY
        [row] = await key_rows(ctx)
        assert (row.tenant_id, row.user_id) == (ctx.settings.tenant_id, LOCAL_USER_ID)
        # the sweep for keys of people who left keeps the key of a person who is a member
        await Housekeeper(ctx).sweep_once()
        assert [r.user_id for r in await key_rows(ctx)] == [LOCAL_USER_ID]
        assert view(await client.get(url)) == stored
        auth = (await captured_auths({"local": client}, monkeypatch, "local", url=url))["local"]
        assert auth.credential is Credential.LOCAL
        assert await opened(ctx, auth) == CANARY
        assert (await client.delete(url)).status_code == 204
        assert await key_rows(ctx) == []


class TestFakeProvider:
    @pytest.fixture
    def settings(self, settings: Settings) -> Settings:
        return settings.model_copy(update={"profile": Profile.DEV, "assistant_provider": "fake"})

    async def test_the_fake_check_is_deterministic_and_offline(
        self, ctx: ServerContext, app: FastAPI, client: httpx.AsyncClient, provider: Provider
    ) -> None:
        assert isinstance(app.state.assistant_key_validator, validate.FakeKeyValidator)
        await make_tenant(ctx, "acme", projects=("growth",))
        user = await make_user(ctx, "viewer@acme.test")
        await grant_role(ctx, user, "acme", "growth", "viewer")
        caller = await session_caller(ctx, client, user)
        assert view(await caller.put(URL, json={"key": CANARY})).status == "ok"
        assert view(await caller.put(URL, json={"key": "dev-key-unchecked-0001"})).status == (
            "unchecked"
        )
        r = await caller.put(URL, json={"key": "dev-key-refused-000001"})
        assert r.status_code == 422 and r.json()["code"] == "ASSISTANT_KEY_INVALID"
        assert "paid-tier" not in r.json()["detail"]  # no provider model is called
        assert view(await caller.get(URL)).hint == "0001"  # the refused key replaced nothing
        assert provider.requests == []


def test_the_validator_is_built_from_the_assistant_settings_only() -> None:
    assert validate.build_key_validator(Settings(assistant_provider="off")) is None
    # on by default: the default settings build the real validator
    assert isinstance(validate.build_key_validator(Settings()), validate.GeminiKeyValidator)
    assert isinstance(
        validate.build_key_validator(Settings(assistant_provider="fake")),
        validate.FakeKeyValidator,
    )
    real = validate.build_key_validator(
        Settings(assistant_provider="gemini", assistant_request_timeout_s=4)
    )
    assert isinstance(real, validate.GeminiKeyValidator)
    assert real._timeout_s == 4  # never longer than the assistant's own call limit
    assert repr(real) == "GeminiKeyValidator(model_id='gemini-4-neon')"
    assert real.model_id == "gemini-4-neon"
    older = validate.build_key_validator(
        Settings(assistant_provider="gemini", assistant_model="gemini-3.1-flash-lite")
    )
    assert older is not None and older.model_id == "gemini-3.1-flash-lite"
    with pytest.raises(ValueError, match="model id is not valid"):
        validate.GeminiKeyValidator(endpoint="https://x.invalid", model_id="Not A Model")


# ============================================================= a 422 never returns the input

TOO_LONG = CANARY * 7  # 308 characters
BAD_BODIES: list[tuple[str, dict[str, Any]]] = [
    ("a wrong field name", {"json": {"api_key": CANARY}}),
    ("a wrong field name beside the right one", {"json": {"key": CANARY, "apiKey": SECOND}}),
    ("an extra field", {"json": {"key": CANARY, "note": SECOND}}),
    ("a number", {"json": {"key": 12345678901234567890}}),
    ("a list", {"json": {"key": [CANARY]}}),
    ("an object", {"json": {"key": {"value": CANARY}}}),
    ("null", {"json": {"key": None}}),
    ("too long", {"json": {"key": TOO_LONG}}),
    ("too short", {"json": {"key": CANARY[:12]}}),
    ("a space inside", {"json": {"key": CANARY[:20] + " " + CANARY[20:]}}),
    ("a line break inside", {"json": {"key": CANARY[:20] + "\n" + CANARY[20:]}}),
    ("a control character", {"json": {"key": CANARY + "\x07"}}),
    ("the key as a field name", {"json": {CANARY: "key"}}),
    ("the key as a nested field name", {"json": {"key": CANARY, "x": {SECOND: 1}}}),
    ("the body is the key", {"json": CANARY}),
    ("a list body", {"json": [CANARY]}),
    (
        "malformed JSON",
        {
            "content": b'{"key": "' + CANARY.encode(),
            "headers": {"Content-Type": "application/json"},
        },
    ),
    ("not JSON", {"content": CANARY.encode(), "headers": {"Content-Type": "text/plain"}}),
    ("a form", {"data": {"key": CANARY}}),
    ("an empty body", {"content": b""}),
]


@pytest.mark.parametrize("kwargs", [k for _, k in BAD_BODIES], ids=[n for n, _ in BAD_BODIES])
async def test_a_422_of_the_key_route_holds_no_part_of_what_was_sent(
    ctx: ServerContext,
    client: httpx.AsyncClient,
    provider: Provider,
    caplog: pytest.LogCaptureFixture,
    kwargs: dict[str, Any],
) -> None:
    caplog.set_level(logging.DEBUG)
    who = await people(ctx, client)
    r = await who["viewer"].put(URL, **kwargs)
    assert r.status_code == 422, r.text
    problem = r.json()
    assert problem["code"] == "SCHEMA_INVALID"
    assert_no_key(response_text(r), where="the 422")
    assert_no_key(caplog.text, where="the logs")
    # only the contract's own names, only fixed text
    allowed = {
        "Field required", "Extra inputs are not permitted", "JSON decode error",
        "Input should be a valid dictionary or object to extract fields from",
        "The request is not valid.", KEY_TEXT_MESSAGE, KEY_LENGTH_MESSAGE,
        KEY_CHARACTERS_MESSAGE,
    }  # fmt: skip
    for issue in problem["errors"]:
        assert issue["message"] in allowed, issue
        parts = [p for p in issue["pointer"].split("/") if p]
        assert all(p in ("body", "key") or p.isdigit() for p in parts), issue
        assert "untrusted_text" not in issue
    assert provider.requests == [] and await key_rows(ctx) == []
    assert await audit_rows(ctx) == []


def test_the_scrubbed_errors_keep_nothing_of_the_input() -> None:
    raw = [
        {
            "type": "extra_forbidden",
            "loc": ("body", CANARY),
            "msg": "Extra inputs are not permitted",
            "input": SECOND,
        },
        {
            "type": "union_tag_invalid",
            "loc": ("body", "key"),
            "input": CANARY,
            "msg": f"Input tag '{CANARY}' found using 'kind' does not match",
            "ctx": {"tag": CANARY},
        },
        {
            "type": "value_error",
            "loc": ("body", "key"),
            "msg": f"Value error, bad key {CANARY}",
            "input": CANARY,
            "ctx": {"error": ValueError(CANARY)},
        },
        {
            "type": "value_error",
            "loc": ("body", "key"),
            "msg": "Value error, " + KEY_LENGTH_MESSAGE,
        },
        {
            "type": "json_invalid",
            "loc": ("body", 9),
            "msg": "JSON decode error",
            "ctx": {"error": CANARY},
        },
        "not a dict",
    ]
    out = api_assistant.scrub_validation_errors(raw)
    assert_no_key(repr(out), where="the scrubbed errors")
    assert out == [
        {"type": "extra_forbidden", "loc": ("body",), "msg": "Extra inputs are not permitted"},
        {"type": "value_error", "loc": ("body", "key"), "msg": "The request is not valid."},
        {"type": "value_error", "loc": ("body", "key"), "msg": "The request is not valid."},
        {"type": "value_error", "loc": ("body", "key"), "msg": KEY_LENGTH_MESSAGE},
        {"type": "json_invalid", "loc": ("body", 9), "msg": "JSON decode error"},
        {"type": "value_error", "loc": (), "msg": "The request is not valid."},
    ]


async def test_the_422_of_every_other_route_is_what_it_was(
    ctx: ServerContext, client: httpx.AsyncClient
) -> None:
    """Only the key routes rewrite their validation errors: another route still names the
    field the caller sent, with the framework's own message (the error handler is unchanged)."""
    who = await people(ctx, client)
    r = await who["admin"].patch("/v1/tenants/acme/projects/growth", json={"nme": "x"})
    assert r.status_code == 422, r.text
    problem = r.json()
    assert problem["code"] == "SCHEMA_INVALID"
    assert problem["detail"] == (
        "the request is invalid (1 problem); first at /body/nme: Extra inputs are not permitted"
    )
    assert problem["errors"] == [
        {
            "code": "SCHEMA_INVALID",
            "severity": "error",
            "pointer": "/body/nme",
            "message": "Extra inputs are not permitted",
            "context": {},
        }
    ]
    r = await who["admin"].patch("/v1/tenants/acme/projects/growth", json={"name": 7})
    assert [(e["pointer"], e["message"]) for e in r.json()["errors"]] == [
        ("/body/name", "Input should be a valid string")
    ]


async def test_a_body_over_the_cap_is_cut_off_before_it_is_parsed(
    ctx: ServerContext, client: httpx.AsyncClient, provider: Provider
) -> None:
    who = await people(ctx, client)
    big = {"key": CANARY, "pad": "x" * api_assistant.KEY_BODY_MAX_BYTES}
    r = await who["viewer"].put(URL, json=big)
    assert r.status_code == 413, r.text
    assert_no_key(response_text(r), where="the 413")
    assert provider.requests == []


# ================================================================ nothing ever shows the key


async def test_no_artefact_of_the_key_routes_holds_the_key(
    ctx: ServerContext,
    app: FastAPI,
    client: httpx.AsyncClient,
    provider: Provider,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """One pass through everything the routes can do, with every response, header, log
    record, audit row, stored row, counter and the OpenAPI document searched for the two
    keys, their pieces and the sealed values."""
    caplog.set_level(logging.DEBUG)
    ctx.settings = ctx.settings.model_copy(update={"assistant_key_sets_per_minute": 5})
    who = await people(ctx, client)
    viewer = who["viewer"]
    seen: list[str] = []
    sealed: list[str] = []

    async def call(method: str, **kwargs: Any) -> httpx.Response:
        r = await getattr(viewer, method)(URL, **kwargs)
        seen.append(response_text(r))
        sealed.extend(row.key_sealed for row in await key_rows(ctx))
        return r

    assert (await call("put", json={"key": CANARY})).status_code == 200
    assert (await call("get")).status_code == 200
    provider.answer = (403, error_body(403, "PERMISSION_DENIED"))
    assert (await call("put", json={"key": SECOND})).status_code == 422  # refused
    provider.answer = httpx.ConnectError(f"cannot connect with {SECOND}")
    assert (await call("put", json={"key": SECOND})).status_code == 200  # unchecked
    provider.answer = (500, f"echo {SECOND} {CANARY}".encode())
    assert (await call("put", json={"key": CANARY})).status_code == 200
    assert (await call("put", json={"api_key": CANARY})).status_code == 422
    assert (await call("put", json={CANARY: SECOND})).status_code == 422
    assert (await call("put", json={"key": SECOND})).status_code == 200
    assert (await call("put", json={"key": CANARY})).status_code == 429  # the limit of five
    await _set_switch(ctx, assistant_enabled=False)
    assert (await call("put", json={"key": CANARY})).status_code == 503
    assert (await call("get")).status_code == 200
    assert (await call("delete")).status_code == 204
    secret = await make_token(ctx, who["viewer_user"], "acme", "growth", ["admin"])
    r = await token_caller(client, secret).put(URL, json={"key": CANARY})
    assert r.status_code == 403
    seen.append(response_text(r))
    r = await who["client"].put(URL, json={"key": CANARY})
    assert r.status_code == 404
    seen.append(response_text(r))

    async with ctx.db.session() as s:
        audits = [dump(r) for r in (await s.execute(select(m.AuditEvent))).scalars()]
        counters = [dump(r) for r in (await s.execute(select(m.RateCounter))).scalars()]
    assert {json.loads(a)["action"] for a in audits} >= {
        "assistant.key_set", "assistant.key_refused", "assistant.key_delete"
    }  # fmt: skip
    openapi = json.dumps(app.openapi())
    artefacts = {
        "a response": "\n".join(seen),
        "the logs": caplog.text,
        "the log records": "\n".join(repr(r.__dict__) for r in caplog.records),
        "an audit row": "\n".join(audits),
        "a rate counter": "\n".join(counters),
        "the OpenAPI document": openapi,
    }
    assert len(set(sealed)) >= 3
    for where, text in artefacts.items():
        assert_no_key(text, where=where)
        for value in set(sealed):
            assert value not in text, f"a sealed key is in {where}"
    # the request example of the contract and the schema hold no value at all
    schema = app.openapi()["components"]["schemas"]["AssistantKeySet"]
    assert "examples" not in schema and "example" not in schema
    assert schema["properties"]["key"]["writeOnly"] is True
    assert "x7Qd" in openapi  # the hint of the response example, four characters


async def test_the_key_check_puts_no_key_in_a_span_or_a_log(
    caplog: pytest.LogCaptureFixture,
) -> None:
    from opentelemetry.instrumentation.httpx import AsyncOpenTelemetryTransport
    from opentelemetry.sdk.trace import TracerProvider
    from opentelemetry.sdk.trace.export import SimpleSpanProcessor
    from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

    caplog.set_level(logging.DEBUG)
    exporter = InMemorySpanExporter()
    tracer = TracerProvider()
    tracer.add_span_processor(SimpleSpanProcessor(exporter))
    provider = Provider()
    # the same span code the production httpx instrumentation runs, around the mock
    traced = AsyncOpenTelemetryTransport(httpx.MockTransport(provider), tracer_provider=tracer)
    check = validate.GeminiKeyValidator(
        endpoint="https://generativelanguage.googleapis.com",
        model_id="gemini-4-neon",
        transport=traced,
    )
    verdicts = []
    for answer in (
        (200, OK_BODY),
        (400, error_body(400, "INVALID_ARGUMENT", "API_KEY_INVALID")),
        (429, f"quota of {CANARY}".encode()),
        httpx.ConnectError("no route to host"),  # the span records an error's own message
    ):
        provider.answer = answer
        verdicts.append(await check.check(SecretStr(CANARY)))
    assert verdicts == ["ok", "refused", "unchecked", "unchecked"]
    spans = exporter.get_finished_spans()
    assert len(spans) == 4
    for span in spans:
        dumped = json.dumps(
            {
                "name": span.name,
                "attributes": dict(span.attributes or {}),
                "events": [dict(e.attributes or {}) for e in span.events],
                "status": str(span.status.description),
            },
            default=str,
        )
        assert_no_key(dumped, where="a span")
        assert "x-goog-api-key" not in dumped.lower() and "key=" not in dumped
    assert_no_key(caplog.text, where="the logs")
    assert UPSTREAM_TEXT not in caplog.text
    assert "assistant key check: model=gemini-4-neon outcome=key_refused status=400" in caplog.text
    assert_no_key(repr(check) + str(vars(check)), where="the validator")


def test_no_repr_or_error_shows_a_key() -> None:
    body = AssistantKeySet(key=CANARY)
    person = keys.Person("acme", "usr_1")
    texts = [
        repr(body),
        str(body),
        body.model_dump_json(),
        repr(body.model_dump()),
        repr(person),
        repr(validate.FakeKeyValidator()),
        repr(validate.GeminiKeyValidator(endpoint="https://x.invalid", model_id="m-1")),
        repr(ServerSecrets.generate()),
    ]
    for bad in (
        {"key": CANARY[:9] + " " + CANARY[9:]},
        {"key": CANARY * 9},
        {"key": [CANARY]},
        {"kee": CANARY},
    ):
        with pytest.raises(ValueError) as err:
            AssistantKeySet.model_validate(bad)
        texts += [str(err.value), repr(err.value)]
    for text in texts:
        assert_no_key(text, where="a repr or an error")


# ================================================================================ the search


def test_the_search_finds_a_leaked_piece() -> None:
    # the search itself: the hint alone passes, one character more does not
    assert_no_key(f"key ending in {HINT}", where="a hint")
    for leaked in (CANARY, CANARY[:22], CANARY[22:], CANARY[-5:], CANARY[7:12], SECOND[-5:]):
        with pytest.raises(AssertionError):
            assert_no_key(f"prefix {leaked} suffix", where="a leak")
