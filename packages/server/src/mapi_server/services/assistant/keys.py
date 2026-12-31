"""A person's own model API key in one tenant (v0.24, ``assistant_keys``).

The key is stored AES-GCM sealed under a key derived from the server secret
(:attr:`~mapi_server.services.secrets.ServerSecrets.assistant_key`) with
``"<tenant_id>:<user_id>"`` as associated data: a row copied to another person or another
tenant does not open, and a database dump alone reveals no key.

Row-level security isolates tenants, not people, so the person is isolated here:

* every function that reads or changes a key takes the request's
  :class:`~mapi_server.auth.request.RequestAuth` and takes the tenant and the person from it
  (:func:`person_of`), never from an argument. An API token is refused outright: a token is a
  credential for programs, and its principal is the token, not its owner;
* :func:`open_for` is the only function that returns a key, and :func:`_unseal` is the only
  place a key is unsealed. Nothing else in the server opens the box with this purpose (a test
  reads the source tree for it).

Nothing here returns, logs or raises with a key or with its sealed form. A row that no longer
opens (the server secret was rotated, or the row was moved) reads as ``invalid``: the person
enters the key again.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Final, Literal

from mapi_spec.api import V024_SESSION_ONLY_OPERATIONS
from mapi_spec.assistant import AssistantKeyStatus, AssistantKeyView, key_hint
from mapi_spec.errors import ErrorCode, MapiError
from mapi_spec.tenancy import ProjectRole, UserPrincipal
from pydantic import SecretStr
from sqlalchemy import case, delete, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from mapi_server.auth.request import Credential, RequestAuth
from mapi_server.context import ServerContext
from mapi_server.db import models as m
from mapi_server.services.runs import now as utcnow
from mapi_server.services.webhooks.crypto import SealError, SecretBox

__all__ = [
    "KEY_SET_SUBJECT_PREFIX",
    "Person",
    "StoredStatus",
    "delete_for",
    "drop_departed",
    "key_set_subject",
    "mark_invalid",
    "mark_used",
    "mark_working",
    "open_for",
    "person_of",
    "set_for",
    "view_for",
]

StoredStatus = Literal["ok", "invalid", "unchecked"]
"""The status of a stored key (:data:`mapi_spec.assistant.AssistantKeyStatus` without
``none``, which is the absent row)."""

KEY_SET_SUBJECT_PREFIX: Final = "asstkey:"
"""Rate-counter subjects of the key-entry limit (``asstkey:<user_id>``, one-minute windows)."""

_PEOPLE: Final = (Credential.SESSION, Credential.LOCAL)
"""Credentials of a signed-in person (``LOCAL``: the single-tenant administrator)."""


@dataclass(frozen=True, slots=True)
class Person:
    """The signed-in person of a request, in the request's tenant."""

    tenant_id: str
    user_id: str

    @property
    def owner(self) -> str:
        """The associated data a key of this person in this tenant is sealed with."""
        return f"{self.tenant_id}:{self.user_id}"


def key_set_subject(user_id: str) -> str:
    """The rate-counter subject of one person's key entries (every tenant together)."""
    return KEY_SET_SUBJECT_PREFIX + user_id


def person_of(auth: RequestAuth) -> Person:
    """The person a key belongs to: the signed-in user of this request, in its tenant.

    Refused (``403``): an API token (whatever its owner or scopes), a caller that is not a
    person, a request without a tenant, and a person without at least the viewer role
    somewhere in the tenant (a client-portal user, or an operator who is not a member).

    Also refused: an identity that the server built to act for a person, not a request of
    that person. A dashboard's what-if runs as the dashboard's owner for a client or a
    share-link viewer (``services/dashboards/runas.py::owner_auth``); it has the owner's
    session credential and no token, so the credential cannot tell it from the owner. The
    operation can: a key is read, changed or used only by the assistant's own routes."""
    if auth.operation_id not in V024_SESSION_ONLY_OPERATIONS:
        raise MapiError(
            "a model API key is used only by the assistant's own requests",
            code=ErrorCode.FORBIDDEN,
        )
    if auth.credential not in _PEOPLE or auth.token is not None:
        raise MapiError(
            "a model API key belongs to a signed-in person; API tokens cannot read, change "
            "or use it",
            code=ErrorCode.FORBIDDEN,
        )
    principal = auth.principal
    tenant_id = auth.tenant_id
    if not isinstance(principal, UserPrincipal) or not tenant_id:
        raise MapiError(
            "a model API key belongs to a signed-in person in a workspace",
            code=ErrorCode.FORBIDDEN,
        )
    member = any(
        mm.tenant_id == tenant_id
        and mm.principal_id == principal.id
        and mm.role >= ProjectRole.VIEWER
        for mm in auth.memberships
    )
    if not member:
        raise MapiError(
            "you need at least the viewer role in this workspace", code=ErrorCode.FORBIDDEN
        )
    return Person(tenant_id=tenant_id, user_id=principal.id)


async def _row(session: AsyncSession, person: Person) -> m.AssistantKey | None:
    stmt = select(m.AssistantKey).where(
        m.AssistantKey.tenant_id == person.tenant_id, m.AssistantKey.user_id == person.user_id
    )
    return (await session.execute(stmt)).scalar_one_or_none()


def _unseal(ctx: ServerContext, person: Person, row: m.AssistantKey) -> SecretStr | None:
    """The key of ``row`` for ``person``, or ``None`` when the row does not open for them.
    The only place a key is unsealed."""
    try:
        plain = SecretBox(ctx.secrets.assistant_key).open(row.key_sealed, owner=person.owner)
    except (SealError, UnicodeDecodeError):
        return None
    return SecretStr(plain) if plain else None


async def _load(
    ctx: ServerContext, session: AsyncSession, person: Person
) -> tuple[m.AssistantKey | None, SecretStr | None]:
    """The person's row and its key. A row that does not open becomes ``invalid``."""
    row = await _row(session, person)
    if row is None:
        return None, None
    key = _unseal(ctx, person, row)
    if key is None and row.status != "invalid":
        row.status = "invalid"
        row.updated_at = utcnow()
        await session.flush()
    return row, key


async def open_for(
    ctx: ServerContext, session: AsyncSession, auth: RequestAuth
) -> SecretStr | None:
    """The stored key of the signed-in person of this request, to use for their own request.

    ``None``: no key is stored, the stored key was refused (``invalid``), or the row does not
    open. The person comes from ``auth`` only; an API token is refused (:func:`person_of`).
    ``session`` is a tenant session of the request's tenant."""
    person = person_of(auth)
    row, key = await _load(ctx, session, person)
    if row is None or row.status == "invalid":
        return None
    return key


def _view(row: m.AssistantKey | None) -> AssistantKeyView:
    if row is None:
        return AssistantKeyView(status="none")
    status: AssistantKeyStatus = "ok" if row.status == "ok" else (
        "unchecked" if row.status == "unchecked" else "invalid"
    )  # fmt: skip
    return AssistantKeyView(hint=row.key_hint, status=status, checked_at=row.checked_at)


async def view_for(
    ctx: ServerContext, session: AsyncSession, auth: RequestAuth
) -> AssistantKeyView:
    """What the app may show the signed-in person about their key: the last four characters,
    the status and when it was checked. Never the key. A row that no longer opens shows as
    ``invalid`` (enter the key again)."""
    row, _ = await _load(ctx, session, person_of(auth))
    return _view(row)


async def set_for(
    ctx: ServerContext,
    session: AsyncSession,
    auth: RequestAuth,
    key: SecretStr,
    *,
    status: Literal["ok", "unchecked"],
    at: datetime | None = None,
) -> AssistantKeyView:
    """Store ``key`` sealed for the signed-in person, in place of the one before (no previous
    key is kept). ``status``: what the check at entry said (``ok``: the provider accepted it
    at ``at``; ``unchecked``: the check could not tell)."""
    person = person_of(auth)
    at = at or utcnow()
    values = {
        "key_sealed": SecretBox(ctx.secrets.assistant_key).seal(
            key.get_secret_value(), owner=person.owner
        ),
        "key_hint": key_hint(key),
        "status": status,
        "checked_at": at if status == "ok" else None,
        "last_used_at": None,
        "created_at": at,
        "updated_at": at,
    }
    await session.execute(
        insert(m.AssistantKey)
        .values(tenant_id=person.tenant_id, user_id=person.user_id, **values)
        .on_conflict_do_update(index_elements=["tenant_id", "user_id"], set_=values)
    )
    session.expire_all()
    return _view(await _row(session, person))


async def delete_for(session: AsyncSession, auth: RequestAuth) -> StoredStatus | None:
    """Delete the signed-in person's key. Returns the status it had (``None``: none stored)."""
    person = person_of(auth)
    status = (
        await session.execute(
            delete(m.AssistantKey)
            .where(
                m.AssistantKey.tenant_id == person.tenant_id,
                m.AssistantKey.user_id == person.user_id,
            )
            .returning(m.AssistantKey.status)
            .execution_options(synchronize_session=False)
        )
    ).scalar_one_or_none()
    return _stored(status)


def _stored(status: str | None) -> StoredStatus | None:
    if status is None:
        return None
    return "ok" if status == "ok" else ("unchecked" if status == "unchecked" else "invalid")


async def _mark(
    session: AsyncSession,
    auth: RequestAuth,
    *,
    stored_before: datetime | None = None,
    **values: object,
) -> None:
    """Update the signed-in person's row. ``stored_before``: only a key that was stored at or
    before that time (``created_at`` is set anew each time a key is stored). A model call
    takes seconds, and the person can store another key in that time: the answer to a call
    says something about the key that made the call, not about the newer one."""
    person = person_of(auth)
    where = [
        m.AssistantKey.tenant_id == person.tenant_id,
        m.AssistantKey.user_id == person.user_id,
    ]
    if stored_before is not None:
        where.append(m.AssistantKey.created_at <= stored_before)
    await session.execute(
        update(m.AssistantKey)
        .where(*where)
        .values(**values)
        .execution_options(synchronize_session=False)
    )


async def mark_used(
    session: AsyncSession, auth: RequestAuth, *, at: datetime | None = None
) -> None:
    """The signed-in person's key was used for their own request at ``at``."""
    await _mark(session, auth, last_used_at=at or utcnow())


async def mark_working(
    session: AsyncSession,
    auth: RequestAuth,
    *,
    at: datetime | None = None,
    stored_before: datetime | None = None,
) -> None:
    """The provider answered a model call made with the signed-in person's key at ``at``:
    the key was used, and a key that was stored ``unchecked`` (the check at entry could not
    reach the provider) is now known to work, so it becomes ``ok`` with ``at`` as the time
    it was checked. A key that is ``ok`` keeps its time; a key that is ``invalid`` is not
    touched here (it is never used, see :func:`open_for`). Unseals nothing."""
    at = at or utcnow()
    table = m.AssistantKey
    unchecked = table.status == "unchecked"
    await _mark(
        session,
        auth,
        stored_before=stored_before,
        last_used_at=at,
        status=case((unchecked, "ok"), else_=table.status),
        checked_at=case((unchecked, at), else_=table.checked_at),
        updated_at=case((unchecked, at), else_=table.updated_at),
    )


async def mark_invalid(
    session: AsyncSession,
    auth: RequestAuth,
    *,
    at: datetime | None = None,
    stored_before: datetime | None = None,
) -> None:
    """The provider refused the signed-in person's key at ``at``: it stays stored, shows as
    ``invalid`` and is not used again (:func:`open_for` returns ``None``) until they enter a
    key again."""
    at = at or utcnow()
    await _mark(
        session, auth, stored_before=stored_before, status="invalid", checked_at=at, updated_at=at
    )


async def drop_departed(
    session: AsyncSession, tenant_id: str | None, user_id: str | None = None
) -> list[tuple[str, StoredStatus]]:
    """Delete the keys of people who no longer have a role of viewer or above anywhere in the
    key's tenant (``user_id``: only that person's). Called when a membership ends or becomes
    a client's, and when a project is deleted with its memberships: the person can no longer
    reach the key routes, so the key must not outlive their access. Returns ``(user_id,
    status it had)`` of each deleted key. Unseals nothing.

    ``session`` is a tenant session of ``tenant_id`` in which the membership change is
    already flushed. With ``tenant_id=None`` (housekeeping, a platform session) every tenant
    is swept."""
    still_member = (
        select(m.Membership.id)
        .where(
            m.Membership.tenant_id == m.AssistantKey.tenant_id,
            m.Membership.principal_id == m.AssistantKey.user_id,
            m.Membership.role != ProjectRole.CLIENT.value,
        )
        .exists()
    )
    stmt = delete(m.AssistantKey).where(~still_member)
    if tenant_id is not None:
        stmt = stmt.where(m.AssistantKey.tenant_id == tenant_id)
    if user_id is not None:
        stmt = stmt.where(m.AssistantKey.user_id == user_id)
    rows = await session.execute(
        stmt.returning(m.AssistantKey.user_id, m.AssistantKey.status).execution_options(
            synchronize_session=False
        )
    )
    out: list[tuple[str, StoredStatus]] = []
    for uid, status in rows.all():
        stored = _stored(str(status))
        assert stored is not None
        out.append((str(uid), stored))
    return sorted(out)
