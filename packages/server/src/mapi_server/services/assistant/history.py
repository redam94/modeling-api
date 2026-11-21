"""Signed assistant history (v0.24; the pattern of the dashboard chat's v0.20 D5, with its own
key and a wider binding).

The server stores no conversation. The browser holds it as text and sends it back with each
message, so the assistant's own words in a request cannot be trusted as they come: each
assistant turn the server returns carries

    sig = base64url(HMAC-SHA256(k_assistant,
        tenant_id | project_id | user_id | conversation_id | index | sha256(text)))

without padding (43 characters). ``k_assistant`` is HKDF-SHA256 of the server's root-derived
keys with the purpose :data:`ASSISTANT_KEY_INFO` and its own salt, so a signature of the
dashboard chat never verifies here and the other way round. Rotating the server secret voids
every signed history.

:func:`verify_history` checks every assistant turn of a request for **this** person in
**this** tenant and project: a forged or edited turn, a turn moved to another position, a turn
of another conversation, and a turn another person (or the same person in another project or
tenant) was given all answer ``400 CHAT_HISTORY_INVALID``. User turns are the person's own
words and are not signed.

A ``conversation_id`` is accepted only with at least one signed assistant turn
(:func:`proven_conversation`); otherwise the server makes a new one.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
from dataclasses import dataclass
from typing import TYPE_CHECKING, Final

from mapi_spec._dto import new_id
from mapi_spec.assistant import AssistantTurnRequest
from mapi_spec.errors import ErrorCode, MapiError

from mapi_server.services.chat.history import _hkdf_sha256

if TYPE_CHECKING:
    from mapi_server.services.secrets import ServerSecrets

__all__ = [
    "ASSISTANT_KEY_INFO",
    "HistoryParty",
    "assistant_history_key",
    "history_invalid",
    "new_conversation_id",
    "proven_conversation",
    "sign_turn",
    "verify_history",
]

ASSISTANT_KEY_INFO: Final = b"mapi.assistant.history.v1"
_SALT: Final = b"mapi/assistant-history"


@dataclass(frozen=True, slots=True)
class HistoryParty:
    """Who a signature is bound to: one person in one project of one tenant. Built from the
    authenticated request only (never from the request body)."""

    tenant_id: str
    project_id: str
    user_id: str


def new_conversation_id() -> str:
    """A new conversation id ``acv_<26 base32 characters>``."""
    return new_id("acv")


def assistant_history_key(secrets: ServerSecrets) -> bytes:
    """The signing key of assistant histories. Every API instance derives the same key from
    the shared server secret; it is not the dashboard chat's key."""
    return _hkdf_sha256(secrets.token_pepper, salt=_SALT, info=ASSISTANT_KEY_INFO)


def _b64(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).decode().rstrip("=")


def sign_turn(key: bytes, party: HistoryParty, conversation_id: str, index: int, text: str) -> str:
    """The signature of the assistant turn ``text`` at position ``index`` of the conversation
    (43 base64url characters). No id of a party holds ``|`` (ids are slugs and ULIDs), so the
    joined message is unambiguous."""
    digest = hashlib.sha256(text.encode("utf-8")).hexdigest()
    message = "|".join(
        (
            party.tenant_id,
            party.project_id,
            party.user_id,
            conversation_id,
            str(int(index)),
            digest,
        )
    )
    return _b64(hmac.new(key, message.encode("utf-8"), hashlib.sha256).digest())


def history_invalid() -> MapiError:
    return MapiError(
        "The conversation could not be checked. Start a new conversation.",
        code=ErrorCode.CHAT_HISTORY_INVALID,
    )


def proven_conversation(req: AssistantTurnRequest) -> bool:
    """Whether the request continues a conversation (it holds an assistant turn)."""
    return any(t.role == "assistant" for t in req.messages)


def verify_history(key: bytes, party: HistoryParty, req: AssistantTurnRequest) -> None:
    """Check every assistant turn of ``req`` against its signature for this person, project
    and conversation: ``400 CHAT_HISTORY_INVALID`` when one does not match, or when assistant
    turns come without a ``conversation_id``. (The request model already refused turn shapes
    other than alternating user and assistant text.)"""
    if not proven_conversation(req):
        return
    if req.conversation_id is None:
        raise history_invalid()
    for index, turn in enumerate(req.messages):
        if turn.role != "assistant":
            continue
        if turn.sig is None:
            raise history_invalid()
        want = sign_turn(key, party, req.conversation_id, index, turn.text)
        if not hmac.compare_digest(want.encode(), turn.sig.encode()):
            raise history_invalid()
