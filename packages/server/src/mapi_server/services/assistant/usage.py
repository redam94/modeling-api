"""What a person used of the assistant: counts only (v0.24, ``assistant_usage``).

One row for each person, tenant and UTC day, added to at the end of every turn: turns, tool
calls, input and output tokens, and how many turns ended in a fallback. Never a word of a
prompt or an answer, never a key or its hint, never a tool's name or arguments.

``assistant_usage`` has no column for thinking tokens. They are billed at the output price, so
they are counted in ``output_tokens`` here (the per-turn answer,
:class:`~mapi_spec.assistant.AssistantUsage`, shows them apart). ``input_tokens`` is everything
else that was billed.
"""

from __future__ import annotations

from datetime import UTC
from typing import TYPE_CHECKING

from mapi_spec.assistant import ASSISTANT_MAX_TOOL_CALLS
from sqlalchemy.dialects.postgresql import insert

from mapi_server.db import models as m
from mapi_server.services.chat.model import ModelUsage
from mapi_server.services.runs import now

if TYPE_CHECKING:
    from mapi_server.context import ServerContext
    from mapi_server.services.assistant.keys import Person

__all__ = ["record"]

_BIG = 2**62


async def record(
    ctx: ServerContext,
    person: Person,
    usage: ModelUsage,
    *,
    tool_calls: int,
    fallback: bool,
) -> None:
    """Add one turn to the person's row of today (in its own short transaction)."""
    at = now()
    output = max(0, usage.output) + max(0, usage.thoughts)
    billed_in = max(max(0, usage.input), max(0, usage.total) - output)
    calls = max(0, min(tool_calls, ASSISTANT_MAX_TOOL_CALLS))
    table = m.AssistantUsage
    stmt = insert(table).values(
        tenant_id=person.tenant_id,
        user_id=person.user_id,
        day=at.astimezone(UTC).date(),
        turns=1,
        tool_calls=calls,
        input_tokens=min(billed_in, _BIG),
        output_tokens=min(output, _BIG),
        fallbacks=1 if fallback else 0,
        updated_at=at,
    )
    stmt = stmt.on_conflict_do_update(
        index_elements=["tenant_id", "user_id", "day"],
        set_={
            "turns": table.turns + 1,
            "tool_calls": table.tool_calls + calls,
            "input_tokens": table.input_tokens + stmt.excluded.input_tokens,
            "output_tokens": table.output_tokens + stmt.excluded.output_tokens,
            "fallbacks": table.fallbacks + stmt.excluded.fallbacks,
            "updated_at": at,
        },
    )
    async with ctx.db.tenant_session(person.tenant_id) as s:
        await s.execute(stmt)
