"""The assistant's routes (v0.24): your own model API key, and the assistant in a project.

**The assistant in a project** (S1, S2; :data:`project_router`). Project routes (the project
comes from ``X-Mapi-Project``, as for every project route) for signed-in members, viewer and
up. API tokens answer ``403``, a client-portal user ``404``, and a share link has no session.

* ``GET /v1/assistant`` answers :class:`~mapi_spec.assistant.AssistantAvailability`: may you
  use the assistant here, the reason if not, the model, the project's data level and the
  tasks it allows;
* ``POST /v1/assistant/turns`` runs one turn of one task
  (:func:`~mapi_server.services.assistant.loop.run_turn`) and answers ``200`` with the model's
  answer or with a ``fallback``. It answers ``400 CHAT_HISTORY_INVALID`` for a history that
  does not carry this server's signatures and ``429 RATE_LIMITED`` for too many turns in a
  minute. It takes no ``Idempotency-Key``.

The model of a turn is built for that turn with the signed-in person's own key by the app's
factory (``app.state.assistant_models``, :func:`get_assistant_models`; tests put a factory
with a scripted fake there). It is never the dashboard chat's model.

**Your own model API key**: ``/v1/tenants/{tenant_id}/assistant/key`` (S3).

Each person brings their own Gemini API key, one per tenant. Tenant routes for signed-in
members with at least the viewer role somewhere in the tenant, on every trust tier. API
tokens answer ``403`` (:data:`mapi_spec.api.SESSION_ONLY_OPERATIONS`, checked again in
:func:`~mapi_server.services.assistant.keys.person_of`); a client-portal user and a person
outside the tenant answer ``404``; a share link has no session and reaches nothing here.

* ``GET`` answers :class:`~mapi_spec.assistant.AssistantKeyView`: the last four characters, a
  status and when it was checked. Never the key;
* ``PUT`` checks the key with the model provider and stores it sealed in place of the one
  before. A key the provider refuses is not stored (``422 ASSISTANT_KEY_INVALID``, audited as
  ``assistant.key_refused``); a key the check could not judge (no answer, a quota) is stored
  as ``unchecked``. It takes no ``Idempotency-Key`` (a key is never kept in a replay record)
  and is limited per person and minute, so it cannot be used to test keys in bulk. It answers
  ``503 ASSISTANT_UNAVAILABLE`` (reason in ``errors[0]``, pointer ``/reason``) while the
  assistant is off or the tenant's data residency does not allow it: no key is taken then;
* ``DELETE`` removes the stored key (``204``, also when none is stored).

No answer, error, log record or audit row of these routes carries a key or a part of one
beyond the four-character hint. A ``422`` for a malformed request is rewritten here before the
error handler sees it (:class:`SecretBodyRoute`): it names only the fields of the contract and
carries only fixed text.
"""

from __future__ import annotations

from collections.abc import Callable, Coroutine
from typing import Annotated, Any, Final

from fastapi import APIRouter, Depends, Path, Request, Response, status
from fastapi.exceptions import RequestValidationError
from fastapi.routing import APIRoute
from mapi_spec.assistant import (
    KEY_CHARACTERS_MESSAGE,
    KEY_LENGTH_MESSAGE,
    KEY_TEXT_MESSAGE,
    AssistantAvailability,
    AssistantKeySet,
    AssistantKeyView,
    AssistantTurnRequest,
    AssistantTurnResponse,
    AssistantUnavailableReason,
)
from mapi_spec.audit import AuditAction
from mapi_spec.errors import ErrorCode, Issue, MapiError
from mapi_spec.tenancy import ResourceKind

from mapi_server.api.common import Auth, Ctx, Session
from mapi_server.api.problems import responses_for
from mapi_server.auth.request import RequestAuth
from mapi_server.context import ServerContext
from mapi_server.db import models as m
from mapi_server.errors import ProblemWithHeaders
from mapi_server.services.assistant import keys, loop
from mapi_server.services.assistant.model import AssistantModels
from mapi_server.services.assistant.validate import KeyValidator, key_message
from mapi_server.services.audit import write_audit
from mapi_server.services.quotas import count_requests, kill_switches
from mapi_server.services.runs import now

__all__ = [
    "KEY_BODY_MAX_BYTES",
    "KEY_BODY_PATHS",
    "TURN_BODY_MAX_BYTES",
    "TURN_BODY_PATHS",
    "AssistantModelsDep",
    "KeyValidatorDep",
    "SecretBodyRoute",
    "get_assistant_models",
    "get_key_validator",
    "project_router",
    "router",
    "scrub_validation_errors",
]

KEY_BODY_MAX_BYTES: Final = 2 * 1024
"""A key request: one field of at most 256 characters."""
KEY_BODY_PATHS: Final = (r"/v1/tenants/[a-z0-9][a-z0-9_-]{0,62}/assistant/key",)
TURN_BODY_MAX_BYTES: Final = 64 * 1024
"""A turn: at most 20 turns of text (24,000 characters of history) and a page context."""
TURN_BODY_PATHS: Final = (r"/v1/assistant/turns",)
NO_STORE: Final = "no-store"

TenantId = Annotated[str, Path(pattern=r"^[a-z0-9](?:[a-z0-9_-]{0,62}[a-z0-9])?$")]


# ======================================================================= a 422 with no input

_LOC_NAMES: Final = frozenset({"body", "path", "query", "header", "cookie", "key", "tenant_id"})
"""The only names a pointer of these routes may hold: the parts of a request and the fields of
the contract. A name the caller made up (an extra field) is cut off, because a key pasted in
the wrong place can be a field name."""
_FIXED_MESSAGES: Final[dict[str, str]] = {
    "missing": "Field required",
    "extra_forbidden": "Extra inputs are not permitted",
    "json_invalid": "JSON decode error",
    "model_attributes_type": "Input should be a valid dictionary or object to extract fields from",
}
"""The message of each error type that may be returned: fixed text of the framework."""
_KEY_MESSAGES: Final = frozenset({KEY_TEXT_MESSAGE, KEY_LENGTH_MESSAGE, KEY_CHARACTERS_MESSAGE})
_OTHER_MESSAGE: Final = "The request is not valid."


def scrub_validation_errors(errors: list[Any]) -> list[dict[str, Any]]:
    """Validation errors that hold nothing the caller sent: no ``input``, no ``ctx``, a
    location made of the contract's own names only, and a message from a fixed list."""
    out: list[dict[str, Any]] = []
    for err in errors:
        raw: dict[str, Any] = err if isinstance(err, dict) else {}
        loc: list[str | int] = []
        for part in tuple(raw.get("loc") or ()):
            if isinstance(part, bool) or not (
                isinstance(part, int) or (isinstance(part, str) and part in _LOC_NAMES)
            ):
                break
            loc.append(part)
        kind = str(raw.get("type", ""))
        msg = str(raw.get("msg", "")).removeprefix("Value error, ")
        if kind in _FIXED_MESSAGES:
            msg = _FIXED_MESSAGES[kind]
        elif not (kind == "value_error" and msg in _KEY_MESSAGES):
            msg = _OTHER_MESSAGE
        out.append({"type": kind if kind in _FIXED_MESSAGES else "value_error",
                    "loc": tuple(loc), "msg": msg})  # fmt: skip
    return out


class SecretBodyRoute(APIRoute):
    """A route whose request body holds a secret: a request that fails validation is raised
    again with :func:`scrub_validation_errors`, as a new exception that holds neither the body
    nor the rejected input."""

    def get_route_handler(self) -> Callable[[Request], Coroutine[Any, Any, Response]]:
        original = super().get_route_handler()

        async def handler(request: Request) -> Response:
            try:
                return await original(request)
            except RequestValidationError as exc:
                errors = scrub_validation_errors(list(exc.errors()))
            raise RequestValidationError(errors)

        return handler


router = APIRouter(
    prefix="/v1/tenants/{tenant_id}/assistant", tags=["assistant"], route_class=SecretBodyRoute
)


def _op(operation_id: str) -> dict[str, Any]:
    return {"operation_id": operation_id, "responses": responses_for(operation_id)}


# ================================================================================= the check


def get_key_validator(request: Request) -> KeyValidator | None:
    """The app's key check (``None`` when ``MAPI_ASSISTANT_PROVIDER=off``; tests replace it
    with one that has an injected transport)."""
    validator: KeyValidator | None = getattr(request.app.state, "assistant_key_validator", None)
    return validator


KeyValidatorDep = Annotated[KeyValidator | None, Depends(get_key_validator)]

_UNAVAILABLE_TEXT: Final[dict[str, str]] = {
    "off": "The assistant is turned off on this server, so no API key is taken now.",
    "residency": (
        "This workspace keeps its data in a region the model provider does not serve, so "
        "the assistant is not available here and no API key is taken."
    ),
}


def _unavailable(reason: AssistantUnavailableReason) -> MapiError:
    """``503 ASSISTANT_UNAVAILABLE`` with its reason in ``errors[0]`` (pointer ``/reason``),
    as ``CHAT_DISABLED`` carries its reason."""
    return MapiError(
        _UNAVAILABLE_TEXT[reason],
        code=ErrorCode.ASSISTANT_UNAVAILABLE,
        issues=[Issue(code=ErrorCode.ASSISTANT_UNAVAILABLE, pointer="/reason", message=reason)],
    )


async def _gate(ctx: ServerContext, tenant_id: str, validator: KeyValidator | None) -> None:
    """Refuse a new key while the assistant cannot be used in this tenant at all: the
    deployment has it off, the operator's kill switch is off, or the tenant's residency is
    not served. Nothing is sent to the model provider in any of these cases."""
    if validator is None or ctx.settings.assistant_provider == "off":
        raise _unavailable("off")
    async with ctx.db.session() as s:  # platform tables (the gateway role inside a request)
        switches = await kill_switches(s)
        tenant = await s.get(m.Tenant, tenant_id)
    if not switches.assistant_enabled:
        raise _unavailable("off")
    residency = tenant.data_residency if tenant is not None else ""
    if not ctx.settings.assistant_residency_allowed(residency):
        raise _unavailable("residency")


async def _count_entry(ctx: ServerContext, user_id: str) -> None:
    """The per-person limit of key entries (every tenant together; counted in its own
    transaction, so a refused key counts too)."""
    settings = ctx.settings
    if not settings.rate_limits_enabled:
        return
    at = now()
    async with ctx.db.session() as s:
        before = await count_requests(s, keys.key_set_subject(user_id), now=at)
    if before >= settings.assistant_key_sets_per_minute:
        raise ProblemWithHeaders(
            "You sent too many API keys in a short time. Wait a minute and try again.",
            code=ErrorCode.RATE_LIMITED,
            headers={"Retry-After": str(max(1, 60 - at.second))},
        )


def _audit(ctx: ServerContext, auth: RequestAuth, action: AuditAction, status_: str) -> Any:
    # the status only: never the key, its hint or the provider's text
    return auth.audit(
        ctx,
        action,
        ResourceKind.TENANT_MEMBER,
        resource_id=auth.principal_id,
        details={"status": status_},
    )


# ================================================================================= the routes


@router.get("/key", response_model=AssistantKeyView, **_op("get_assistant_key"))
async def get_assistant_key(
    ctx: Ctx, auth: Auth, session: Session, tenant_id: TenantId, response: Response
) -> AssistantKeyView:
    """Whether you stored a model API key in this workspace: its last four characters, its
    status and when it was checked. Never the key."""
    response.headers["Cache-Control"] = NO_STORE
    return await keys.view_for(ctx, session, auth)


@router.put("/key", response_model=AssistantKeyView, **_op("put_assistant_key"))
async def put_assistant_key(
    ctx: Ctx,
    auth: Auth,
    tenant_id: TenantId,
    body: AssistantKeySet,
    validator: KeyValidatorDep,
    response: Response,
) -> AssistantKeyView:
    """Store your own model API key for this workspace, sealed, in place of the one before.
    The model provider checks it first: a refused key is not stored, and a key the check
    could not judge is stored as ``unchecked``."""
    response.headers["Cache-Control"] = NO_STORE
    person = keys.person_of(auth)
    await _gate(ctx, person.tenant_id, validator)
    assert validator is not None
    await _count_entry(ctx, person.user_id)
    # no database transaction is open while the provider is asked
    verdict = await validator.check(body.key)
    if verdict == "refused":
        await write_audit(ctx.db, [_audit(ctx, auth, AuditAction.ASSISTANT_KEY_REFUSED, "invalid")])
        raise MapiError(
            key_message("refused", validator.model_id),
            code=ErrorCode.ASSISTANT_KEY_INVALID,
        )
    async with ctx.db.tenant_session(person.tenant_id) as session:
        view = await keys.set_for(ctx, session, auth, body.key, status=verdict)
        await write_audit(
            ctx.db, [_audit(ctx, auth, AuditAction.ASSISTANT_KEY_SET, verdict)], session=session
        )
    return view


@router.delete("/key", status_code=status.HTTP_204_NO_CONTENT, **_op("delete_assistant_key"))
async def delete_assistant_key(
    ctx: Ctx, auth: Auth, session: Session, tenant_id: TenantId
) -> Response:
    """Delete your stored model API key (``204`` also when none is stored)."""
    had = await keys.delete_for(session, auth)
    if had is not None:
        await write_audit(
            ctx.db, [_audit(ctx, auth, AuditAction.ASSISTANT_KEY_DELETE, had)], session=session
        )
    return Response(status_code=status.HTTP_204_NO_CONTENT, headers={"Cache-Control": NO_STORE})


# ================================================================ the assistant in a project

project_router = APIRouter(prefix="/v1/assistant", tags=["assistant"])


def get_assistant_models(request: Request) -> AssistantModels | None:
    """The app's factory of assistant models (``None`` when ``MAPI_ASSISTANT_PROVIDER=off``;
    tests replace it with a factory that builds a scripted fake)."""
    models: AssistantModels | None = getattr(request.app.state, "assistant_models", None)
    return models


AssistantModelsDep = Annotated[AssistantModels | None, Depends(get_assistant_models)]


@project_router.get("", response_model=AssistantAvailability, **_op("get_assistant"))
async def get_assistant(
    ctx: Ctx, auth: Auth, models: AssistantModelsDep, response: Response
) -> AssistantAvailability:
    """May you use the assistant in this project now: the reason if not, the model it uses,
    whether that model needs a paid-tier key, the project's data level and the tasks that
    level allows."""
    response.headers["Cache-Control"] = NO_STORE
    return await loop.availability(ctx, auth, models)


@project_router.post("/turns", response_model=AssistantTurnResponse, **_op("post_assistant_turn"))
async def post_assistant_turn(
    ctx: Ctx,
    auth: Auth,
    request: Request,
    body: AssistantTurnRequest,
    models: AssistantModelsDep,
    response: Response,
) -> AssistantTurnResponse:
    """One turn of one task, with your own model API key. The answer is the model's (a
    reply, the structured result of the task and any proposals for you to confirm) or a
    ``fallback``: the page then shows the task's own path without a model."""
    response.headers["Cache-Control"] = NO_STORE
    # no database transaction is held open here: the turn opens short ones as it goes
    return await loop.run_turn(ctx, request, auth, body, models)
