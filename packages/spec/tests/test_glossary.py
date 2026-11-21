"""The server's definitions of the words on the model and run pages are the web app's
(v0.24): ``mapi_spec.glossary`` against ``apps/web/src/features/models/terms.ts``, and the
dashboard glossary against ``apps/web/src/lib/glossary.ts``.

The two sides are kept equal by these tests: they read the TypeScript files as text, resolve
what the web file composes (``${LOWER}``, ``${HIGHER}``, ``GLOSSARY.<key>``) and compare every
key, label and text. A change of a wording on one side alone fails here.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest
from mapi_spec._types import SLUG_RE
from mapi_spec.dashboards import GLOSSARY
from mapi_spec.glossary import (
    AMBIGUOUS_WITH_DASHBOARD,
    MODEL_TERM_ALIAS_LABELS,
    MODEL_TERM_ALIASES,
    MODEL_TERMS,
    ModelTerm,
    coverage_term,
    model_term,
    model_term_key,
)

WEB = Path(__file__).resolve().parents[3] / "apps" / "web" / "src"
TERMS_TS = WEB / "features" / "models" / "terms.ts"
GLOSSARY_TS = WEB / "lib" / "glossary.ts"

pytestmark = pytest.mark.skipif(
    not TERMS_TS.is_file(), reason="the web app is not in this checkout"
)

_ENTRY = re.compile(
    r"""^\s*(?:"(?P<quoted>[^"]+)"|(?P<bare>[A-Za-z_]\w*)):\s*"""
    r"""\{\s*label:\s*"(?P<label>[^"]*)",\s*text:\s*(?P<text>.+?)\s*\},\s*$"""
)
_PAIR = re.compile(r"""^\s*(?P<key>[A-Za-z_]\w*):\s*"(?P<value>[^"]*)",\s*$""")


def _block(source: str, name: str) -> list[str]:
    """The lines of ``const <name> ... = {`` up to its closing ``};``."""
    lines = source.splitlines()
    start = next(
        i for i, line in enumerate(lines) if re.match(rf"(?:export )?const {name}\b", line)
    )
    end = next(i for i in range(start + 1, len(lines)) if lines[i].startswith("};"))
    return lines[start + 1 : end]


def _constant(source: str, name: str) -> str:
    found = re.search(rf'^const {name} = "([^"]*)";$', source, re.MULTILINE)
    assert found is not None, name
    return found.group(1)


def _text(expr: str, constants: dict[str, str]) -> str:
    """The value of a ``text:`` expression of the web file: a string, ``GLOSSARY.<key>`` or
    a template literal that composes them."""
    if expr.startswith('"') and expr.endswith('"'):
        return expr[1:-1]
    if found := re.fullmatch(r"GLOSSARY\.(\w+)", expr):
        return str(GLOSSARY[found.group(1)])  # type: ignore[index]
    assert expr.startswith("`") and expr.endswith("`"), expr

    def resolve(mt: re.Match[str]) -> str:
        inner = mt.group(1)
        if inner in constants:
            return constants[inner]
        glossary = re.fullmatch(r"GLOSSARY\.(\w+)", inner)
        assert glossary is not None, inner
        return str(GLOSSARY[glossary.group(1)])  # type: ignore[index]

    return re.sub(r"\$\{([^}]+)\}", resolve, expr[1:-1])


def _web_terms() -> dict[str, ModelTerm]:
    source = TERMS_TS.read_text("utf-8")
    constants = {"LOWER": _constant(source, "LOWER"), "HIGHER": _constant(source, "HIGHER")}
    out: dict[str, ModelTerm] = {}
    for line in _block(source, "TERMS"):
        if not line.strip() or line.strip().startswith("//"):
            continue
        found = _ENTRY.match(line)
        assert found is not None, f"a line of TERMS this test cannot read: {line.strip()[:60]}"
        key = found.group("quoted") or found.group("bare")
        assert key not in out, key
        out[key] = ModelTerm(found.group("label"), _text(found.group("text"), constants))
    return out


def _web_pairs(name: str) -> dict[str, str]:
    out: dict[str, str] = {}
    for line in _block(TERMS_TS.read_text("utf-8"), name):
        if not line.strip() or line.strip().startswith("//"):
            continue
        found = _PAIR.match(line)
        assert found is not None, f"a line of {name} this test cannot read: {line.strip()[:60]}"
        out[found.group("key")] = found.group("value")
    return out


def test_every_model_term_has_the_web_apps_key_label_and_text() -> None:
    web = _web_terms()
    assert len(web) >= 30  # the parser read the table, not a part of it
    assert set(MODEL_TERMS) == set(web)
    for key, term in web.items():
        assert MODEL_TERMS[key] == term, key


def test_the_aliases_and_their_labels_are_the_web_apps() -> None:
    assert _web_pairs("ALIASES") == MODEL_TERM_ALIASES
    assert _web_pairs("ALIAS_LABEL") == MODEL_TERM_ALIAS_LABELS
    assert set(MODEL_TERM_ALIASES.values()) <= set(MODEL_TERMS)
    assert set(MODEL_TERM_ALIAS_LABELS) <= set(MODEL_TERM_ALIASES)


def test_a_coverage_name_is_explained_with_its_level_as_in_the_web_app() -> None:
    source = TERMS_TS.read_text("utf-8")
    # the two templates of the web's coverageTerm, with ${level} where this module has {level}
    assert "/^(?:one_step_)?coverage_(\\d{2})$/" in source
    assert "label: `Coverage of the ${level}% range`," in source
    assert (
        "text: `The part of the actual numbers that were in the ${level}% range of the model. "
        "A value near ${level}% shows that the ranges are correct.`," in source
    )
    for key in ("coverage_90", "one_step_coverage_80"):
        term = coverage_term(key)
        level = key[-2:]
        assert term == ModelTerm(
            f"Coverage of the {level}% range",
            f"The part of the actual numbers that were in the {level}% range of the model. A "
            f"value near {level}% shows that the ranges are correct.",
        )
        assert model_term(key) == term and model_term_key(key) == key
    for key in ("coverage_9", "coverage_100", "coverage_ab", "two_step_coverage_90"):
        assert coverage_term(key) is None and model_term(key) is None


def test_the_dashboard_glossary_is_the_web_apps_too() -> None:
    """``GLOSSARY.<key>`` in the web's terms file is ``lib/glossary.ts``: the same texts as
    ``mapi_spec.dashboards.GLOSSARY``, or the composed texts above would differ."""
    web: dict[str, str] = {}
    for line in _block(GLOSSARY_TS.read_text("utf-8"), "GLOSSARY"):
        found = _PAIR.match(line)
        assert found is not None, f"a line of GLOSSARY this test cannot read: {line.strip()[:60]}"
        web[found.group("key")] = found.group("value")
    assert web == {str(k): v for k, v in GLOSSARY.items()}


def test_lookup_follows_aliases_and_spellings() -> None:
    assert model_term("r_hat") == MODEL_TERMS["rhat"] and model_term_key("r_hat") == "rhat"
    assert model_term("  MAPE ") == MODEL_TERMS["mape"]
    bulk = model_term("ess_bulk")
    assert bulk is not None
    assert bulk == ModelTerm("Effective sample size (bulk)", MODEL_TERMS["ess"].text)
    assert model_term_key("ess_bulk") == "ess"
    # a row of the Capabilities card has a dot in its key, which a slug cannot hold
    assert not re.match(SLUG_RE, "capability.owns")
    for spelling in ("capability.owns", "capability_owns", "capability-owns"):
        assert model_term(spelling) == MODEL_TERMS["capability.owns"], spelling
        assert model_term_key(spelling) == "capability.owns"
    for unknown in ("", None, "nope", "capability_nope", "__proto__", "constructor"):
        assert model_term(unknown) is None and model_term_key(unknown) is None


def test_the_words_that_mean_something_else_on_a_dashboard_are_known() -> None:
    assert {"accuracy", "bias"} == AMBIGUOUS_WITH_DASHBOARD
    # the others the web file warns about have no model definition, so nothing is confused
    for key in ("share", "range", "index", "map", "batch"):
        assert key in GLOSSARY and model_term(key) is None
    # where a model word reuses a dashboard text, the text is that very text
    assert MODEL_TERMS["band_hit_rate"].text == GLOSSARY["band_hit_rate"]
    assert MODEL_TERMS["roi"].text == GLOSSARY["return_on_media"]


def test_no_text_states_markup_or_a_link() -> None:
    for key, term in MODEL_TERMS.items():
        for text in term:
            assert text == text.strip() and text, key
            assert not re.search(r"[<>\[\]`]|https?://", text), key
