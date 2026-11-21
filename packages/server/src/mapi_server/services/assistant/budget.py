"""What a person may spend on the assistant (v0.24): tokens per UTC day and turns per minute.

Both are ``rate_counters`` rows, counted with the dashboard chat's own functions
(:func:`~mapi_server.services.quotas.charge_daily`, ``peek_daily`` and ``count_requests``):

* ``asstok:<tenant>:<user>`` — the model tokens the person spent in the tenant today
  (thinking tokens included: they are billed). :func:`charge` adds each model call's total;
  once the counter reached ``assistant_tokens_per_day`` the next model call is not made and
  the turn answers the fallback ``budget`` (code ``ASSISTANT_BUDGET_EXHAUSTED``);
* ``asst:<tenant>:<user>`` — the turns the person started this minute. :func:`count_turn`
  answers ``429 RATE_LIMITED`` with ``Retry-After`` at ``assistant_turns_per_minute``.

The subject column holds 96 characters, and a tenant id may have 64 and a user id 64. The
dashboard chat's subjects (``services/chat/budget.py::_subject``) replace everything after the
first part with a digest when a subject is too long. That cannot be done here: the purge of a
tenant deletes its assistant counters by the prefix ``<kind>:<tenant>:``
(:data:`mapi_server.services.deletion.ASSISTANT_COUNTER_PREFIXES`), and housekeeping ages
them by the prefix ``asstok:``. So :func:`subject` keeps ``<kind>:<tenant>:`` whole and, only
when the subject would be too long, replaces the **user** part with as many hexadecimal
characters of its SHA-256 as fit (at least 24: 96 bits).

The person and the tenant come from :func:`~mapi_server.services.assistant.keys.person_of`
only: no function here takes an id from a request body.
"""

from __future__ import annotations

import hashlib
import math
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Final

from mapi_spec.errors import ErrorCode

from mapi_server.errors import ProblemWithHeaders
from mapi_server.services.chat.model import ModelUsage
from mapi_server.services.quotas import charge_daily, count_requests, peek_daily
from mapi_server.services.runs import now

if TYPE_CHECKING:
    from mapi_server.context import ServerContext
    from mapi_server.services.assistant.keys import Person

__all__ = [
    "SUBJECT_MAX",
    "TOKENS_PREFIX",
    "TURNS_PREFIX",
    "charge",
    "count_turn",
    "exhausted",
    "seconds_to_midnight",
    "subject",
    "tokens_subject",
    "turns_subject",
    "used_today",
]

SUBJECT_MAX: Final = 96
"""``rate_counters.subject`` is ``String(96)``."""
TOKENS_PREFIX: Final = "asstok"
TURNS_PREFIX: Final = "asst"


def subject(kind: str, tenant_id: str, user_id: str) -> str:
    """``<kind>:<tenant_id>:<user_id>``, at most :data:`SUBJECT_MAX` characters. The tenant
    part is never changed (the purge of a tenant matches on it); a user id that does not fit
    is replaced by the start of its SHA-256."""
    head = f"{kind}:{tenant_id}:"
    full = head + user_id
    if len(full) <= SUBJECT_MAX:
        return full
    room = SUBJECT_MAX - len(head)
    if room < 24:  # a tenant id has at most 64 characters, so this never happens
        raise ValueError("the tenant id leaves no room for a counter subject")
    return head + hashlib.sha256(user_id.encode()).hexdigest()[:room]


def tokens_subject(person: Person) -> str:
    return subject(TOKENS_PREFIX, person.tenant_id, person.user_id)


def turns_subject(person: Person) -> str:
    return subject(TURNS_PREFIX, person.tenant_id, person.user_id)


async def used_today(ctx: ServerContext, person: Person) -> int:
    """The model tokens the person spent in the tenant today (UTC)."""
    async with ctx.db.session() as s:  # platform table (the gateway role inside a request)
        return await peek_daily(s, tokens_subject(person), now())


async def exhausted(ctx: ServerContext, person: Person) -> bool:
    """Is today's allowance of the person spent? Checked before every model call."""
    return await used_today(ctx, person) >= ctx.settings.assistant_tokens_per_day


async def charge(ctx: ServerContext, person: Person, usage: ModelUsage) -> None:
    """Add one model call's total tokens to the person's counter of the day."""
    if usage.total <= 0:
        return
    async with ctx.db.session() as s:
        await charge_daily(s, tokens_subject(person), usage.total, now())


def seconds_to_midnight(at: datetime) -> int:
    """Seconds until the next UTC midnight (when the daily allowance starts again)."""
    day = at.astimezone(UTC).replace(hour=0, minute=0, second=0, microsecond=0)
    return max(1, math.ceil((day + timedelta(days=1) - at.astimezone(UTC)).total_seconds()))


async def count_turn(ctx: ServerContext, person: Person) -> None:
    """Count one turn of the person's minute: ``429 RATE_LIMITED`` with ``Retry-After`` once
    ``assistant_turns_per_minute`` turns were started. Called once per turn, and only for a
    turn that would reach the model (a turn that takes a fallback before that costs nothing
    and is not counted)."""
    settings = ctx.settings
    if not settings.rate_limits_enabled:
        return
    at = now()
    async with ctx.db.session() as s:
        before = await count_requests(s, turns_subject(person), now=at)
    if before >= settings.assistant_turns_per_minute:
        raise ProblemWithHeaders(
            "You asked the assistant many times in a short time. Wait a minute and ask again.",
            code=ErrorCode.RATE_LIMITED,
            headers={"Retry-After": str(max(1, 60 - at.second))},
        )
