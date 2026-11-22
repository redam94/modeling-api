"""The check of a person's model API key when they enter it (v0.24).

A key that passed the contract's charset and length check
(:data:`mapi_spec.assistant.AssistantKey`) is tried once against the model provider before it
is stored: one ``generateContent`` call to the server's configured endpoint and assistant
model, with a fixed two-word prompt, one output token, the lowest thinking level, no tools and
nothing of any workspace. The request is built here, not by the dashboard chat's adapter:
that adapter always sends a sampling temperature, which Gemini 4 models do not take. The
transport rules are the chat adapter's (``services/chat/gemini.py``): the key travels in the
``x-goog-api-key`` header only (never in the URL, which spans record), redirects are not
followed, proxy variables are not read (``trust_env=False``), the answer is read up to a cap,
no body is logged, and nothing of the provider's answer leaves this module but an outcome.

:data:`OUTCOMES` is the one table that maps what happened to a verdict:

=========================================================  ==================  =============
What happened                                              outcome             verdict
=========================================================  ==================  =============
any ``2xx`` (also an answer cut at the token limit)        ``accepted``        ``ok``
``401``, ``403``, ``400`` with a ``details[].reason`` of   ``key_refused``     ``refused``
``API_KEY_INVALID``
``429``                                                    ``rate_limited``    ``unchecked``
any ``5xx``                                                ``provider_error``  ``unchecked``
no answer in time                                          ``timeout``         ``unchecked``
a network error                                            ``network``         ``unchecked``
a redirect, any other ``4xx`` (``400`` for another         ``other``           ``unchecked``
reason, ``404``, ...)
=========================================================  ==================  =============

``refused``: the key is not stored. ``unchecked``: the key is stored, because the check could
not tell (a good key may be out of quota, the provider may be down, and this server's request
may be what the provider did not like). Only an answer that says the key itself is wrong
refuses it. What Google documents for ``generateContent`` is the header, ``400
INVALID_ARGUMENT`` with ``details[].reason = API_KEY_INVALID`` for a bad key and ``403
PERMISSION_DENIED`` for a wrong, blocked or leaked key. The owner's live check
(``scripts/assistant_live_check.py``, 2026-11) saw that ``400`` with that reason for a wrong
key and a ``200`` for a good one. The rest of the table is this server's choice.

The check is a ``generateContent`` call and not the free ``models.get`` call, because a
``200`` from ``models.get`` does not show that the key may generate with the assistant's model
(Gemini 4 Neon is for paid-tier keys only). Thinking may use the one output token
(:data:`CHECK_MAX_OUTPUT_TOKENS`): the answer is then cut with no text, which is still a
``2xx`` and so ``ok``. The body of a ``2xx`` is never read.

:func:`key_message` is the plain wording for the person. For a model that only a paid-tier
key can use (:data:`PAID_TIER_MODELS`), the wording of a refused or unchecked key says so: the
provider's own error text is never read to find out why.
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
from collections.abc import Mapping
from typing import Any, Final, Literal, Protocol

import httpx
from pydantic import SecretStr

from mapi_server.services.chat.gemini import GEMINI_API_VERSION, MODEL_ID_RE
from mapi_server.settings import Settings

__all__ = [
    "CHECK_MAX_OUTPUT_TOKENS",
    "CHECK_PROMPT",
    "CHECK_THINKING_LEVEL",
    "KEY_CHECK_TIMEOUT_S",
    "MAX_CHECK_RESPONSE_BYTES",
    "OUTCOMES",
    "PAID_TIER_MODELS",
    "CheckOutcome",
    "FakeKeyValidator",
    "GeminiKeyValidator",
    "KeyValidator",
    "KeyVerdict",
    "build_key_validator",
    "check_request_body",
    "classify",
    "key_message",
]

log = logging.getLogger(__name__)

KeyVerdict = Literal["ok", "refused", "unchecked"]
CheckOutcome = Literal[
    "accepted", "key_refused", "rate_limited", "provider_error", "timeout", "network", "other"
]

OUTCOMES: Final[Mapping[CheckOutcome, KeyVerdict]] = {
    "accepted": "ok",
    "key_refused": "refused",
    "rate_limited": "unchecked",
    "provider_error": "unchecked",
    "timeout": "unchecked",
    "network": "unchecked",
    "other": "unchecked",
}
"""The verdict of each outcome of the check call (see the module text for what each is)."""

_KEY_REFUSED_STATUSES: Final = frozenset({401, 403})
_KEY_REFUSED_REASON: Final = "API_KEY_INVALID"

CHECK_PROMPT: Final = "Say OK"
"""The whole content of the check call: fixed text, nothing of a person or a workspace."""
CHECK_MAX_OUTPUT_TOKENS: Final = 1
"""The output limit of the check call: the call only has to be accepted, not to answer. If a
model ever answers ``400`` to this limit, every good key reads ``unchecked`` (stored and
usable, never refused): raise it here."""
CHECK_THINKING_LEVEL: Final = "low"
"""The lowest thinking level Gemini 4 models accept (``minimal`` answers ``400``, and thinking
cannot be turned off)."""
KEY_CHECK_TIMEOUT_S: Final = 10.0
"""Most seconds the check waits (less when the assistant's own call limit is lower): a person
is waiting on a settings page, and a key the check could not reach is stored ``unchecked``."""
MAX_CHECK_RESPONSE_BYTES: Final = 64 * 1024
"""Most bytes of the provider's answer that are read (only an error's reason is looked at)."""

PAID_TIER_MODELS: Final = frozenset({"gemini-4-neon"})
"""Models that Google serves to paid-tier keys only (from Google's model pages; a free-tier
key gets an error whose shape this server does not rely on)."""

_MESSAGES: Final[Mapping[KeyVerdict, str]] = {
    "ok": "The model provider accepted this API key.",
    "refused": (
        "The model provider did not accept this API key. Check that you copied the whole "
        "key and that it is active, then try again. Nothing was stored."
    ),
    "unchecked": (
        "The key is stored, but the model provider could not check it now. The assistant "
        "will try it when you next use it."
    ),
}
_PAID_TIER_NOTE: Final = (
    " The assistant uses the model {model}, which works only with a paid-tier Gemini API "
    "key: a free-tier key does not work."
)


def key_message(verdict: KeyVerdict, model_id: str | None) -> str:
    """The plain words for the person about the check of their key. Fixed text and the
    server's own model id only: never the provider's text, never the key."""
    text = _MESSAGES[verdict]
    if verdict != "ok" and model_id in PAID_TIER_MODELS:
        text += _PAID_TIER_NOTE.format(model=model_id)
    return text


def check_request_body() -> dict[str, Any]:
    """The ``generateContent`` body of the check: the prompt, one output token and the lowest
    thinking level. No system instruction, no tools, and no sampling parameter (Gemini 4
    models take no ``temperature``, ``topP`` or ``topK``)."""
    return {
        "contents": [{"role": "user", "parts": [{"text": CHECK_PROMPT}]}],
        "generationConfig": {
            "maxOutputTokens": CHECK_MAX_OUTPUT_TOKENS,
            "thinkingConfig": {"thinkingLevel": CHECK_THINKING_LEVEL},
        },
        "store": False,
    }


def _reasons(raw: bytes) -> set[str]:
    """Each ``error.details[].reason`` of an error body. Never raises; nothing is logged."""
    try:
        doc = json.loads(raw)
    except (ValueError, RecursionError):
        # RecursionError is not a ValueError: a body of very deep brackets raises it
        return set()
    err = doc.get("error") if isinstance(doc, dict) else None
    details = err.get("details") if isinstance(err, dict) else None
    if not isinstance(details, list):
        return set()
    return {
        d["reason"] for d in details if isinstance(d, dict) and isinstance(d.get("reason"), str)
    }


def classify(status: int, raw: bytes = b"") -> CheckOutcome:
    """The outcome of an answered check call, from its HTTP status and, for a ``400``, the
    documented reason of a bad key."""
    if 200 <= status < 300:
        return "accepted"
    if status in _KEY_REFUSED_STATUSES:
        return "key_refused"
    if status == 400 and _KEY_REFUSED_REASON in _reasons(raw):
        return "key_refused"
    if status == 429:
        return "rate_limited"
    if status >= 500:
        return "provider_error"
    return "other"


class KeyValidator(Protocol):
    """Checks one key at entry. Never raises for a provider answer and never logs the key."""

    @property
    def model_id(self) -> str | None:
        """The provider's model the check calls (``None``: no provider is called)."""
        ...

    async def check(self, key: SecretStr) -> KeyVerdict: ...


class GeminiKeyValidator:
    """One minimal ``generateContent`` call with the person's key (see the module text). It
    holds no key: each call gets the person's."""

    def __init__(
        self,
        *,
        endpoint: str,
        model_id: str,
        timeout_s: float = KEY_CHECK_TIMEOUT_S,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        if not re.fullmatch(MODEL_ID_RE, model_id):
            raise ValueError("the assistant model id is not valid")
        self.model_id = model_id
        self._url = f"{endpoint.rstrip('/')}/{GEMINI_API_VERSION}/models/{model_id}:generateContent"
        self._timeout_s = timeout_s
        self._transport = transport

    def __repr__(self) -> str:
        return f"GeminiKeyValidator(model_id={self.model_id!r})"

    async def check(self, key: SecretStr) -> KeyVerdict:
        outcome, status = await self._call(key)
        if outcome != "accepted":
            # the outcome and the status only: never the answer, the key or a part of it
            log.warning(
                "assistant key check: model=%s outcome=%s status=%s",
                self.model_id, outcome, status,
            )  # fmt: skip
        return OUTCOMES[outcome]

    async def _call(self, key: SecretStr) -> tuple[CheckOutcome, int | None]:
        content = json.dumps(check_request_body(), separators=(",", ":")).encode()
        headers = {
            "x-goog-api-key": key.get_secret_value(),
            "Content-Type": "application/json",
            "Accept": "application/json",
        }
        try:
            async with (
                asyncio.timeout(self._timeout_s + 1.0),
                httpx.AsyncClient(
                    timeout=httpx.Timeout(self._timeout_s),
                    follow_redirects=False,
                    trust_env=False,
                    transport=self._transport,
                ) as client,
                client.stream("POST", self._url, content=content, headers=headers) as response,
            ):
                status = response.status_code
                raw = await _read_capped(response) if status == 400 else b""
        except (TimeoutError, httpx.TimeoutException):
            return "timeout", None
        except httpx.HTTPError:
            return "network", None
        return classify(status, raw), status


async def _read_capped(response: httpx.Response) -> bytes:
    """The answer's body, or nothing when it is larger than the cap."""
    chunks: list[bytes] = []
    size = 0
    async for chunk in response.aiter_bytes():
        size += len(chunk)
        if size > MAX_CHECK_RESPONSE_BYTES:
            return b""
        chunks.append(chunk)
    return b"".join(chunks)


class FakeKeyValidator:
    """``MAPI_ASSISTANT_PROVIDER=fake`` (development and tests; no network): a key that
    contains ``refused`` is refused, one that contains ``unchecked`` is stored unchecked, and
    any other key is accepted."""

    model_id: None = None

    def __repr__(self) -> str:
        return "FakeKeyValidator()"

    async def check(self, key: SecretStr) -> KeyVerdict:
        text = key.get_secret_value().lower()
        if "refused" in text:
            return "refused"
        if "unchecked" in text:
            return "unchecked"
        return "ok"


def build_key_validator(
    settings: Settings, *, transport: httpx.AsyncBaseTransport | None = None
) -> KeyValidator | None:
    """The validator for ``MAPI_ASSISTANT_PROVIDER`` (no I/O). ``None`` when the assistant is
    off: no key is taken then. ``transport`` replaces the network in tests."""
    if settings.assistant_provider == "off":
        return None
    if settings.assistant_provider == "fake":
        return FakeKeyValidator()
    return GeminiKeyValidator(
        endpoint=settings.gemini_endpoint,
        model_id=settings.assistant_model,
        timeout_s=min(KEY_CHECK_TIMEOUT_S, settings.assistant_request_timeout_s),
        transport=transport,
    )
