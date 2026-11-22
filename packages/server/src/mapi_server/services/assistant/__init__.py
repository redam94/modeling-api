"""The assistant across the app (v0.24): each person brings their own model API key.

* :mod:`.keys` — a person's own key in one tenant: stored sealed, read back only for the
  signed-in person of the request (:func:`~.keys.open_for` is the only place a key is
  unsealed), never returned, logged or raised;
* :mod:`.validate` — the check of a key when it is entered: one minimal call to the model
  provider with the key in a header, and the one table that maps the answer to ``ok``,
  ``refused`` or ``unchecked``;
* :mod:`.model` — the factory that builds one model per turn with the person's own key (the
  seam for the local fake, :mod:`.fake`);
* :mod:`.loop` — one turn: the gates, the model and tool calls, the structured result of the
  task, and a fallback for everything that cannot finish;
* :mod:`.tools` — what the model may read (as the signed-in person, in the request's project,
  at the project's data level) and what it may propose (never run);
* :mod:`.prompt` — the fixed instructions; :mod:`.history` — the signed, client-held
  conversation; :mod:`.budget` and :mod:`.usage` — the person's allowance and the counts.

Nothing in this package reads the server's own Gemini key (``MAPI_GEMINI_API_KEY``): that key
is the dashboard chat's only, and the dashboard chat never reads a person's key.
"""
