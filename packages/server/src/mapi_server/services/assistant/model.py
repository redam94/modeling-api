"""The assistant's model for one request (v0.24): built with the signed-in person's own key.

The dashboard chat has one model for the whole process, built at start-up from the server's
own key (``app.state.chat_model``). The assistant has none: ``app.state.assistant_models`` is a
**factory** (:class:`AssistantModels`), and each turn asks it for a model for the person of the
request. :meth:`AssistantModels.for_person` opens the person's key through
:func:`~mapi_server.services.assistant.keys.open_for` (the only function that unseals a key)
and hands it to :meth:`AssistantModels.build`. The model object lives for one turn and is
never cached, logged or put on ``app.state``.

Nothing here reads ``Settings.gemini_api_key`` (the dashboard chat's key), and nothing in the
dashboard chat reads this module.

* :class:`GeminiAssistantModels` — ``MAPI_ASSISTANT_PROVIDER=gemini``: a
  :class:`~mapi_server.services.chat.gemini.GeminiChatModel` for ``assistant_model`` with the
  assistant's thinking level, **no sampling value** (Gemini 4 models take none), the
  ``VALIDATED`` function mode, the assistant's output limit and the strict reading of finish
  reasons;
* :class:`~mapi_server.services.assistant.fake.FakeAssistantModels` —
  ``MAPI_ASSISTANT_PROVIDER=fake``: a local model for development, browser tests and unit
  tests. It needs a stored key like the real one, so every "no key" state is the same.

:func:`build_assistant_models` returns ``None`` for ``off``: no turn reaches a model then.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Final, Protocol

from pydantic import SecretStr
from sqlalchemy.ext.asyncio import AsyncSession

from mapi_server.services.assistant import keys
from mapi_server.services.chat.gemini import FunctionMode, GeminiChatModel
from mapi_server.services.chat.model import ChatModel

if TYPE_CHECKING:
    import httpx

    from mapi_server.auth.request import RequestAuth
    from mapi_server.context import ServerContext
    from mapi_server.settings import Settings

__all__ = [
    "ASSISTANT_FUNCTION_MODE",
    "AssistantModels",
    "GeminiAssistantModels",
    "build_assistant_models",
    "model_for_person",
]

ASSISTANT_FUNCTION_MODE: Final[FunctionMode] = "VALIDATED"
"""The provider checks every call against the declared argument schemas (the owner's live
check saw ``VALIDATED`` accept every declared tool list on ``gemini-4-neon``)."""


class AssistantModels(Protocol):
    """Makes the model of one request. ``model_id`` is what ``GET /v1/assistant`` and the
    usage of a turn name."""

    model_id: str

    def build(self, key: SecretStr) -> ChatModel:
        """A model that calls the provider with ``key`` (no I/O)."""
        ...


async def model_for_person(
    models: AssistantModels, ctx: ServerContext, session: AsyncSession, auth: RequestAuth
) -> ChatModel | None:
    """The model for the signed-in person of this request, or ``None`` when they have no
    usable key (none stored, refused, or a row that no longer opens). The key is opened for
    ``auth``'s own person only and goes nowhere but into the model object. ``session`` is a
    tenant session of the request's tenant."""
    key = await keys.open_for(ctx, session, auth)
    if key is None:
        return None
    return models.build(key)


class GeminiAssistantModels:
    """``MAPI_ASSISTANT_PROVIDER=gemini``. Holds settings only, never a key."""

    def __init__(
        self, settings: Settings, *, transport: httpx.AsyncBaseTransport | None = None
    ) -> None:
        self.model_id = settings.assistant_model
        self._endpoint = settings.gemini_endpoint
        self._thinking_level = settings.assistant_thinking_level
        self._max_output_tokens = settings.assistant_max_output_tokens
        self._transport = transport

    def __repr__(self) -> str:
        return f"GeminiAssistantModels(model_id={self.model_id!r})"

    def build(self, key: SecretStr) -> ChatModel:
        return GeminiChatModel(
            key,
            self.model_id,
            endpoint=self._endpoint,
            thinking_level=self._thinking_level,
            function_mode=ASSISTANT_FUNCTION_MODE,
            max_output_tokens=self._max_output_tokens,
            temperature=None,
            strict_finish=True,
            transport=self._transport,
        )


def build_assistant_models(
    settings: Settings, *, transport: httpx.AsyncBaseTransport | None = None
) -> AssistantModels | None:
    """The factory for ``MAPI_ASSISTANT_PROVIDER`` (no I/O): ``None`` for ``off``, the fake
    for ``fake`` (the settings refuse it in cloud deployments), else Gemini with each
    person's own key. ``transport`` replaces the network (tests)."""
    if settings.assistant_provider == "off":
        return None
    if settings.assistant_provider == "fake":
        from mapi_server.services.assistant.fake import FakeAssistantModels

        # a development server runs for a long time: keep only the newest calls it records
        return FakeAssistantModels(keep=20)
    return GeminiAssistantModels(settings, transport=transport)
