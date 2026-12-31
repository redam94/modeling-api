"""The narrative of a report (v0.24): the words that tell its story to a business reader.

A :class:`~mapi_spec.reports.ReportNarrative` has a summary, a finding and a "so what" for
each chart, the order of the charts and recommendations. Two writers fill the same fields,
and the report run draws both with the same code:

* :func:`template_narrative`, the deterministic writer. It is a pure function of what the
  platform stores for a model version (the scorecard, the key numbers, the diagnostics, the
  method facts, the title and the plain caption of each chart). It reads no clock and calls
  nothing, so the same model version always gives the same narrative, and an identical
  export is still reused. It never writes a number of its own: every sentence is a fixed
  sentence without digits, or a text that is stored;
* a language model, through :func:`assistant_candidate`. **This module does not call a
  model and imports nothing of the assistant.** That function is a port: the assistant
  registers its model path here (:func:`register_model_path`) when it is loaded, and
  without one the answer is that the assistant is not available. What a model returns is a
  *candidate*, and :func:`validate_candidate` decides whether a person ever sees it.

Rules for a candidate (:func:`validate_candidate`); one broken rule rejects the whole plan,
and the caller then returns the template's narrative with a fallback:

1. it is a JSON object with the fields of the contract, and its lists hold at most the
   numbers of items the contract allows;
2. every text goes through :func:`clean_text` (the chat post-filter, then the platform's
   rule for untrusted text): no HTML, no link, no URL, no control or direction character. A
   text that is empty after that, or longer than its limit, rejects the plan (a candidate
   is never cut to fit);
3. every chart id is one of the report's charts, each list names a chart at most once, and
   no chart is both ordered and left out;
4. every number in every text is in the grounding payloads (:func:`grounding_payloads`).

The number rule is the chat's :func:`~mapi_server.services.chat.postfilter.ungrounded_numbers`:
a number matches a stored value when it is equal after rounding to the digits it shows
(tolerance: half of the last digit shown); a number with ``%``, ``percent`` or ``pp`` matches
the stored value or 100 times the stored value; ``k``, ``m`` and ``bn`` scale; a whole number
up to 10 with no decimals, no unit and no currency is a counting word and is not checked; an
ISO date must be in a stored text as written. Stored values are fractions: a metric that the
platform stores in percent (:data:`~mapi_spec.scorecard.PERCENT_METRICS`) is divided by 100
first, and a percentage inside a stored sentence is read as its fraction. So a stored
``mape`` of 2.785 grounds "2.8%" and does not ground "278.5%".

It is a guard, not a proof: a narrative whose numbers are all stored can still say something
wrong about them. That is why a person reads the plan before the export, and why a report
with a model's narrative says so on its summary page.

After a person changes the text, :func:`check_edited` applies rules 1 to 3 only (shape,
ids, lengths as the contract cuts them, and the cleaning of the text): the person now owns
the numbers.
"""

from __future__ import annotations

import logging
import re
from collections.abc import Awaitable, Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Final, Literal

from mapi_spec.assistant import AssistantFallbackKind, AssistantUsage, ReportNarrativeRequest
from mapi_spec.errors import ErrorCode, MapiError
from mapi_spec.reports import (
    MAX_REPORT_CHARTS,
    MAX_REPORT_NARRATIVE_POINTS,
    ReportAudience,
    ReportContent,
    ReportNarrative,
)
from mapi_spec.scorecard import PERCENT_METRICS, Scorecard, ScorecardItem
from mapi_spec.text_safety import normalize_untrusted_text
from pydantic import JsonValue, ValidationError

from mapi_server.services.chat.postfilter import clean_reply, ungrounded_numbers

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncSession

    from mapi_server.auth.request import RequestAuth
    from mapi_server.context import ServerContext

__all__ = [
    "FINDING_CHARS",
    "NO_USAGE",
    "POINT_CHARS",
    "ChartFacts",
    "ModelAttempt",
    "NarrativeModelPath",
    "Rejection",
    "RejectionReason",
    "assistant_candidate",
    "check_edited",
    "clean_text",
    "grounding_payloads",
    "narrative_texts",
    "register_model_path",
    "template_narrative",
    "text_numbers",
    "validate_candidate",
]

log = logging.getLogger(__name__)

FINDING_CHARS: Final = 200
POINT_CHARS: Final = 400
"""The limits of the contract (:class:`~mapi_spec.reports.ReportChartNote`,
:class:`~mapi_spec.reports.ReportNarrative`): a finding, and a summary point, a "so what" or
a recommendation. A test compares them with the contract."""

NO_USAGE: Final = AssistantUsage(input_tokens=0, output_tokens=0, thought_tokens=0, total_tokens=0)
"""What a plan spent when no model was called."""


@dataclass(frozen=True, slots=True)
class ChartFacts:
    """What the platform stores about one chart of a report (a ``plots`` row)."""

    id: str
    title: str
    caption: str | None = None
    persona: str = "both"
    kind: str = ""


# ================================================================================= cleaning


def clean_text(text: str) -> str:
    """``text`` as a report may draw it: the chat post-filter (no HTML, no markdown link or
    picture, no URL, no control or direction character), then the platform's rule for
    untrusted text, on one line. May be empty."""
    cleaned = normalize_untrusted_text(clean_reply(text), max_len=20_000)
    return " ".join(cleaned.split())


_SENTENCE_END: Final = re.compile(r"(?<=[.!?])\s+(?=[A-Z0-9\"“(])")


def _sentences(text: str) -> list[str]:
    return [part.strip() for part in _SENTENCE_END.split(text) if part.strip()]


def _whole(sentences: Iterable[str], limit: int) -> str:
    """The first of ``sentences`` that fit in ``limit`` characters together, as one text:
    whole sentences only, never a cut one (empty when the first one is too long)."""
    out = ""
    for sentence in sentences:
        joined = f"{out} {sentence}" if out else sentence
        if len(joined) > limit:
            break
        out = joined
    return out


def _sentence(text: str) -> str:
    """``text`` with a full stop at its end (a stored title has none)."""
    text = text.strip()
    return text if text.endswith((".", "!", "?", ":")) else f"{text}."


def _name(text: str | None) -> str | None:
    """A stored name (of a model, a dataset, a chart) as a narrative may quote it: the name
    itself when the cleaning of the text leaves it whole, else ``None``. A name that looks
    like a web address ("sales.io") would lose a part, and half a name is worse than none:
    the sentence then does without it."""
    if not text:
        return None
    plain = " ".join(normalize_untrusted_text(text, max_len=20_000).split())
    return plain if plain and clean_text(plain) == plain else None


# ====================================================================== the template writer

_TRUST: Final[Mapping[str, str]] = {
    "pass": "The model passed all of its checks. You can use these results to plan.",
    "warn": "The model passed most of its checks, and some checks have a warning. You can "
    "use these results, but read the caveats first.",
    "fail": "The model did not pass all of its checks. Do not make a decision from these "
    "results before the failed checks are corrected.",
}
_INTRO: Final = "This report shows the results of one model."
_CHART: Final = "A chart of this model"
"""The finding of a chart whose title a report cannot quote (see :func:`_name`)."""
_NO_SCORECARD: Final = (
    "This model has no scorecard, so this report cannot say how far you can trust the results."
)
_NO_SCORECARD_PROBLEMS: Final = (
    "This model has no scorecard, and its fit reported problems. Read the caveats before "
    "you use these results."
)
_FOUND_CATEGORIES: Final = ("holdout", "plausibility")
"""The checks that say something about the result itself (how well the model predicts, and
whether its results are plausible), in the order the summary looks for one."""
_HAS_DIGIT: Final = re.compile(r"\d")
_DESCRIBES_PARTS: Final = re.compile(
    r"^(?:(?:The|Each|A|An) (?:[\w-]+ ){0,2}"
    r"(?:lines?|bands?|dots?|bars?|curves?|rows?|panels?|areas?|points?|columns?|cells?"
    r"|plots?|charts?|figures?|matrix|histograms?|diagonal)\b"
    r"|Dots\b|Bars\b|Lines\b)",
    re.IGNORECASE,
)
"""A caption sentence that tells how to read the chart ("The line is the mean estimate",
"Each dot compares ...", "The left plot shows ..."): never the finding of the chart. The
words are those of the platform's own plot recipes; a caption in another style falls back
to the title of the chart, which is always honest."""


def _worst(card: Scorecard) -> ScorecardItem | None:
    """The check that matters most for a reader: the first that failed, else the first with
    a warning (the order of the scorecard)."""
    for status in ("fail", "warn"):
        for item in card.items:
            if item.status == status:
                return item
    return None


def _summary(content: ReportContent, audience: ReportAudience) -> list[str]:
    points: list[str] = []
    model, data = _name(content.model_ref), _name(content.data_description)
    intro = f"This report shows the results of the model {model}." if model else _INTRO
    if data:
        intro += f" The model uses this data: {_sentence(data)}"
    points.append(intro)
    card = content.scorecard
    worst = _worst(card) if card is not None else None
    if card is not None:
        found = next(
            (
                item
                for category in _FOUND_CATEGORIES
                for item in card.items
                if item.category == category and item is not worst
            ),
            None,
        )
        if found is not None:
            points.append(_sentence(found.message_plain))
        points.append(_TRUST[card.overall])
        if worst is not None:
            # the message, not the title: the title of a check says what a good model does
            # ("Enough independent draws"), which reads wrongly as a caveat
            points.append(f"The largest caveat: {_sentence(worst.message_plain)}")
    else:
        problems = [d for d in content.diagnostics if d.severity != "info"]
        points.append(_NO_SCORECARD_PROBLEMS if problems else _NO_SCORECARD)
        if problems:
            first = next((d for d in problems if d.severity == "error"), problems[0])
            points.append(f"The largest caveat: {_sentence(first.message_plain)}")
    if audience == "analyst":
        method = content.method
        facts = []
        if method.family:
            facts.append(f"Type of model: {_sentence(method.family)}")
        if method.inference:
            facts.append(f"Fit method: {_sentence(method.inference)}")
        numbers = [
            f"{metric.label or metric.name} {metric.text}"
            for metric in content.metrics
            if metric.text
        ]
        if numbers:
            facts.append(f"Key numbers: {'; '.join(numbers[:3])}.")
        if facts:
            points.append(" ".join(facts))
    out: list[str] = []
    for point in points:
        # whole sentences only: a point that is too long loses its last sentences, not half
        # of one, and a point whose first sentence is too long is left out
        kept = _whole(_sentences(clean_text(point)), POINT_CHARS)
        if kept:
            out.append(kept)
    return out[:MAX_REPORT_NARRATIVE_POINTS]


def _chart_note(chart: ChartFacts) -> dict[str, Any]:
    """The finding and the "so what" of one chart, from its plain caption only.

    The finding is the first sentence of the caption that states a number and does not tell
    how to read the chart; the "so what" is the rest of the caption, as whole sentences.
    Without such a sentence the finding is the chart's own title and the caption is the
    "so what". Without a caption there is nothing honest to say: the finding is the title
    and there is no "so what". No sentence is written that is not stored."""
    title = (_name(chart.title) or _CHART)[:FINDING_CHARS].strip()
    sentences = _sentences(clean_text(chart.caption or ""))
    finding = next(
        (
            s
            for s in sentences
            if _HAS_DIGIT.search(s) and not _DESCRIBES_PARTS.match(s) and len(s) <= FINDING_CHARS
        ),
        None,
    )
    rest = [s for s in sentences if s is not finding]
    note: dict[str, Any] = {"chart_id": chart.id, "finding": title}
    if finding is not None:
        note["finding"] = finding.rstrip(".").strip() or title
    so_what = _whole(rest, POINT_CHARS)
    if so_what:
        note["so_what"] = so_what
    return note


def _recommendations(content: ReportContent) -> list[str]:
    """What to do next: the suggested action of each check that did not pass, the failed
    ones first, in the order of the scorecard, each with its reason (the first sentence of
    the check's plain message). Nothing is invented: a check without a stored action gives
    no recommendation. Without a scorecard, the actions of the fit's own warnings and
    errors."""
    actions: list[tuple[str, str]] = []
    if content.scorecard is not None:
        for status in ("fail", "warn"):
            for item in content.scorecard.items:
                if item.status == status and item.suggested_action:
                    actions.append((item.suggested_action, item.message_plain))
    else:
        for severity in ("error", "warning"):
            for diagnostic in content.diagnostics:
                if diagnostic.severity == severity and diagnostic.suggested_action:
                    actions.append((diagnostic.suggested_action, diagnostic.message_plain))
    out: list[str] = []
    seen: set[str] = set()
    for action, message in actions:
        text = clean_text(action)
        if not text or text.casefold() in seen:
            continue
        seen.add(text.casefold())
        sentences = _sentences(_sentence(text))
        why = _sentences(clean_text(message))
        if why:
            sentences.append(f"Reason: {_sentence(why[0])}")
        kept = _whole(sentences, POINT_CHARS)  # an action that is too long loses its reason
        if kept:
            out.append(kept)
    return out[:MAX_REPORT_NARRATIVE_POINTS]


def template_narrative(
    content: ReportContent,
    charts: Sequence[ChartFacts],
    *,
    audience: ReportAudience = "business",
) -> ReportNarrative:
    """The narrative the template writes for a report with ``content`` and ``charts`` (the
    charts of the report, in report order). ``source`` is ``template``.

    * **Summary**, at most five points: (1) which model and which data the report is about;
      (2) one thing the model found: the plain message of a check on its predictions, else
      on the plausibility of its results; (3) how far to trust it: a fixed sentence for the
      overall result of the scorecard; (4) the largest caveat: the plain message of the
      first failed check, else of the first with a warning; (5) for
      ``audience="analyst"`` only, the type of model, the fit method and three key numbers.
    * **Chart notes**: one for every chart (:func:`_chart_note`).
    * **Order**: every chart, in the order given (the server puts the charts for business
      readers first). **Nothing is left out.**
    * **Recommendations**, at most five (:func:`_recommendations`).

    The template writes the ``full`` length only: choosing "the few charts that matter" is
    not something a fixed rule can do honestly, so its ``length`` says ``full`` whatever was
    asked for."""
    shown = list(charts)[:MAX_REPORT_CHARTS]
    return ReportNarrative.model_validate(
        {
            "audience": audience,
            "length": "full",
            "summary": _summary(content, audience),
            "chart_notes": [_chart_note(chart) for chart in shown],
            "order": [chart.id for chart in shown],
            "leave_out": [],
            "recommendations": _recommendations(content),
            "source": "template",
        }
    )


# ================================================================================ grounding

_TEXT_NUMBER: Final = re.compile(
    r"(?<![\w.])(?P<n>\d{1,3}(?:,\d{3})+(?:\.\d+)?|\d+(?:\.\d+)?)(?P<pct>\s?%|\s?percent\b)?"
)
_ISO_DAY: Final = re.compile(r"\b\d{4}-\d{2}-\d{2}\b")


def text_numbers(text: str, numbers: list[float], dates: list[str]) -> None:
    """The numbers a stored sentence states, as values: a percentage as its fraction. They
    are added to ``numbers``, and the ISO days the sentence names to ``dates``."""
    dates.extend(_ISO_DAY.findall(text))
    for found in _TEXT_NUMBER.finditer(_ISO_DAY.sub(" ", text)):
        try:
            value = float(found.group("n").replace(",", ""))
        except ValueError:  # pragma: no cover - the pattern is numeric
            continue
        numbers.append(value / 100.0 if found.group("pct") else value)


def grounding_payloads(
    metrics: Mapping[str, Any] | None, scorecard: Scorecard | None
) -> list[JsonValue]:
    """What a candidate's numbers are checked against: the stored metrics of the model
    version and its scorecard, and nothing else (not the captions of the charts, not the
    name of the model or of the dataset).

    Every value is in the unit the scorecard uses, a fraction: a metric stored in percent
    is divided by 100, and a percentage inside a sentence of the scorecard is read as its
    fraction. Sentences are not passed as text, because the number rule also accepts a
    percentage that is 100 times a stored value: "14%" as text would ground "1,400%"."""
    values: dict[str, JsonValue] = {}
    for name, value in (metrics or {}).items():
        if isinstance(value, bool) or not isinstance(value, int | float):
            continue
        number = float(value)
        if number != number or number in (float("inf"), float("-inf")):
            continue
        values[str(name)] = number / 100.0 if name in PERCENT_METRICS else number
    stated: list[float] = []
    dates: list[str] = []
    if scorecard is not None:
        for item in scorecard.items:
            stated.extend(v for v in (item.value, item.threshold) if v is not None)
            for text in (
                item.title, item.message_plain, item.message_expert, item.suggested_action,
            ):  # fmt: skip
                if text:
                    text_numbers(text, stated, dates)
        for why in scorecard.skipped.values():
            text_numbers(why, stated, dates)
    numbers: list[JsonValue] = [v for v in stated if v == v and abs(v) != float("inf")]
    days: list[JsonValue] = list(dict.fromkeys(dates))
    return [{"metrics": values}, {"scorecard": numbers}, {"dates": days}]


def narrative_texts(narrative: ReportNarrative) -> list[str]:
    """Every text of ``narrative`` that a report draws."""
    texts = [*narrative.summary, *narrative.recommendations]
    for note in narrative.chart_notes:
        texts.append(note.finding)
        if note.so_what:
            texts.append(note.so_what)
    return texts


# =============================================================================== candidates

RejectionReason = Literal["shape", "text", "length", "chart_ids", "numbers"]


@dataclass(frozen=True, slots=True)
class Rejection:
    """Why a candidate narrative is not shown. ``detail`` is platform-authored and holds
    field names, ids and counts only, never a text of the candidate (it goes to a log)."""

    reason: RejectionReason
    detail: str


class _Refused(Exception):
    def __init__(self, reason: RejectionReason, detail: str) -> None:
        super().__init__(detail)
        self.rejection = Rejection(reason, detail)


def _candidate_text(value: Any, where: str, limit: int) -> str:
    if not isinstance(value, str):
        raise _Refused("shape", f"{where} is not a text")
    cleaned = clean_text(value)
    if not cleaned:
        raise _Refused("text", f"{where} is empty after cleaning")
    if len(cleaned) > limit:
        raise _Refused("length", f"{where} has more than {limit} characters")
    return cleaned


def _candidate_list(doc: Mapping[str, Any], name: str, most: int) -> list[Any]:
    value = doc.get(name, [])
    if not isinstance(value, list):
        raise _Refused("shape", f"{name} is not a list")
    if len(value) > most:
        raise _Refused("length", f"{name} has more than {most} items")
    return value


def validate_candidate(
    candidate: Any,
    *,
    chart_ids: Sequence[str],
    payloads: Sequence[JsonValue],
    request: ReportNarrativeRequest | None = None,
) -> ReportNarrative | Rejection:
    """The narrative of ``candidate`` (what a language model returned for the plan of a
    report with the charts ``chart_ids``) when it passes every rule of this module, else why
    it does not. A candidate is taken whole or not at all: it is never repaired, cut or
    shown in part. The result has ``source: "assistant"`` and the audience and the length of
    ``request``, whatever the candidate says about them."""
    if isinstance(candidate, ReportNarrative):
        candidate = candidate.model_dump(mode="json")
    if not isinstance(candidate, Mapping):
        return Rejection("shape", "the candidate is not an object")
    try:
        points = MAX_REPORT_NARRATIVE_POINTS
        doc: dict[str, Any] = {
            "audience": request.audience if request is not None else "business",
            "length": request.length if request is not None else "full",
            "source": "assistant",
            "summary": [
                _candidate_text(text, f"summary[{i}]", POINT_CHARS)
                for i, text in enumerate(_candidate_list(candidate, "summary", points))
            ],
            "recommendations": [
                _candidate_text(text, f"recommendations[{i}]", POINT_CHARS)
                for i, text in enumerate(_candidate_list(candidate, "recommendations", points))
            ],
            "order": _candidate_list(candidate, "order", MAX_REPORT_CHARTS),
            "leave_out": _candidate_list(candidate, "leave_out", MAX_REPORT_CHARTS),
            "chart_notes": [],
        }
        if not doc["summary"]:
            raise _Refused("shape", "the candidate has no summary")
        for i, note in enumerate(_candidate_list(candidate, "chart_notes", MAX_REPORT_CHARTS)):
            if not isinstance(note, Mapping):
                raise _Refused("shape", f"chart_notes[{i}] is not an object")
            checked: dict[str, Any] = {
                "chart_id": note.get("chart_id"),
                "finding": _candidate_text(
                    note.get("finding"), f"chart_notes[{i}].finding", FINDING_CHARS
                ),
            }
            if note.get("so_what") is not None:
                checked["so_what"] = _candidate_text(
                    note["so_what"], f"chart_notes[{i}].so_what", POINT_CHARS
                )
            doc["chart_notes"].append(checked)
        try:
            narrative = ReportNarrative.model_validate(doc)
        except ValidationError as exc:
            where = ", ".join(sorted({".".join(str(p) for p in e["loc"]) for e in exc.errors()}))
            raise _Refused("shape", f"not a narrative: {where[:300]}") from None
        unknown = sorted(narrative.chart_ids() - set(chart_ids))
        if unknown:
            raise _Refused("chart_ids", f"{len(unknown)} chart id(s) are not in the report")
        for i, text in enumerate(narrative_texts(narrative)):
            loose = ungrounded_numbers(text, payloads)
            if loose:
                raise _Refused("numbers", f"text {i} has {len(loose)} number(s) not stored")
    except _Refused as refused:
        return refused.rejection
    return narrative


def check_edited(narrative: ReportNarrative, chart_ids: Sequence[str]) -> ReportNarrative:
    """``narrative`` as an export draws it, after a person read it and maybe changed it:
    its shape is the contract's already, every chart id must be a chart of the report
    (``422`` with the place of the first one that is not), and every text is cleaned
    (:func:`clean_text`). A summary point, a recommendation or a "so what" that is empty
    after cleaning is dropped; a finding that is empty is refused, because a chart page
    needs a title. **The numbers are not checked here**: they were checked when the plan
    was made, and the person who changed the text answers for the text."""
    allowed = set(chart_ids)
    places = [
        *((f"chart_notes/{i}/chart_id", n.chart_id) for i, n in enumerate(narrative.chart_notes)),
        *((f"order/{i}", cid) for i, cid in enumerate(narrative.order)),
        *((f"leave_out/{i}", cid) for i, cid in enumerate(narrative.leave_out)),
    ]
    for place, chart_id in places:
        if chart_id not in allowed:
            raise MapiError(
                f'"{chart_id}" is not a chart of this report. A narrative can name only the '
                f"charts that the report shows (the first {MAX_REPORT_CHARTS} charts of the "
                "model version).",
                code=ErrorCode.SCHEMA_INVALID,
                pointer=f"/body/narrative/{place}",
            )
    notes: list[dict[str, Any]] = []
    for i, note in enumerate(narrative.chart_notes):
        finding = clean_text(note.finding)[:FINDING_CHARS].strip()
        if not finding:
            raise MapiError(
                f'The finding of the chart "{note.chart_id}" has no text that a report can '
                "show. Write the finding in plain words, without links or markup.",
                code=ErrorCode.SCHEMA_INVALID,
                pointer=f"/body/narrative/chart_notes/{i}/finding",
            )
        so_what = clean_text(note.so_what or "")[:POINT_CHARS].strip()
        notes.append(
            {"chart_id": note.chart_id, "finding": finding}
            | ({"so_what": so_what} if so_what else {})
        )

    def points(texts: Sequence[str]) -> list[str]:
        cleaned = (clean_text(text)[:POINT_CHARS].strip() for text in texts)
        return [text for text in cleaned if text]

    return ReportNarrative.model_validate(
        {
            "audience": narrative.audience,
            "length": narrative.length,
            "summary": points(narrative.summary),
            "chart_notes": notes,
            "order": list(narrative.order),
            "leave_out": list(narrative.leave_out),
            "recommendations": points(narrative.recommendations),
            "source": narrative.source,
        }
    )


# ============================================================================ the model path


@dataclass(frozen=True, slots=True)
class ModelAttempt:
    """What the model path returned: a ``candidate`` narrative (a JSON object, unchecked) or
    the reason there is none (``failure``), and what the attempt spent."""

    candidate: Mapping[str, Any] | None = None
    failure: AssistantFallbackKind | None = None
    usage: AssistantUsage = field(default=NO_USAGE)

    def __post_init__(self) -> None:
        if (self.candidate is None) == (self.failure is None):
            raise ValueError("an attempt has a candidate, or the reason it has none")


NarrativeModelPath = Callable[..., Awaitable[ModelAttempt]]
"""The signature of :func:`assistant_candidate` (tests pass their own)."""

_MODEL_PATH: NarrativeModelPath | None = None


def register_model_path(path: NarrativeModelPath | None) -> NarrativeModelPath | None:
    """Make ``path`` the model path of :func:`assistant_candidate` (``None``: no model path,
    the answer is ``off``). Returns the path that was registered before. The assistant calls
    this once, when it is loaded
    (:func:`mapi_server.services.assistant.tasks.report_plan_candidate`); this module never
    imports it."""
    global _MODEL_PATH
    before, _MODEL_PATH = _MODEL_PATH, path
    return before


async def assistant_candidate(
    ctx: ServerContext,
    session: AsyncSession | None,
    auth: RequestAuth,
    request: ReportNarrativeRequest,
    *,
    chart_ids: Sequence[str],
    grounding: Sequence[JsonValue],
    **more: Any,
) -> ModelAttempt:
    """Ask the assistant for the narrative of a report: **the one function of the model
    path**.

    It takes the person's ``request`` (audience, length), the ids of the charts the
    narrative may name (``chart_ids``: the charts of the report, in report order) and the
    ``grounding`` payloads its numbers must come from, for the caller ``auth`` in the
    project of ``ctx``. ``more`` is what the route of a report adds for the assistant's
    loop: the web request (``http``), the app's model factory (``models``), the model
    version (``model_id``, ``version``) and the facts of the charts (``charts``).

    It returns a :class:`ModelAttempt`: a candidate narrative as a JSON object, or the kind
    of fallback (no key, a refused key, the project's data switch, a budget, a timeout, an
    answer that is not a narrative). It never raises for a failure of the model; it raises
    ``429`` for too many requests of one person in a minute and ``403`` for a caller who is
    not a signed-in person. The caller validates the candidate
    (:func:`validate_candidate`) and falls back to the template.

    The work is done by the path the assistant registered
    (:func:`register_model_path`). Without one this function calls nothing and answers
    ``off``."""
    path = _MODEL_PATH
    if path is None:
        return ModelAttempt(failure="off")
    return await path(ctx, session, auth, request, chart_ids=chart_ids, grounding=grounding, **more)
