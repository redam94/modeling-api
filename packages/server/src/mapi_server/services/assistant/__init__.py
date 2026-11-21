"""The assistant across the app (v0.24): each person brings their own model API key.

* :mod:`.keys` — a person's own key in one tenant: stored sealed, read back only for the
  signed-in person of the request (:func:`~.keys.open_for` is the only place a key is
  unsealed), never returned, logged or raised;
* :mod:`.validate` — the check of a key when it is entered: one minimal call to the model
  provider with the key in a header, and the one table that maps the answer to ``ok``,
  ``refused`` or ``unchecked``.

Nothing in this package reads the server's own Gemini key (``MAPI_GEMINI_API_KEY``): that key
is the dashboard chat's only, and the dashboard chat never reads a person's key.
"""
