"""A report job as pages, in plain words, the same for both file formats.

:func:`build_plan` turns a :class:`~mapi_spec.reports.ReportJob` and the picture (or the
reason there is none) of each of its charts into the pages of the report. The main part
comes first, in this order:

1. cover: title, model, data, date;
2. headline: the scorecard's result as one plain sentence, and under it one line that says
   how the checks went and that the details are in the appendix;
3. summary (a job with a narrative): what the report says, each point a **card**;
4. key numbers: up to six metrics, each a **tile** (the name, the value, one line of what
   it means). A tile has a signal (passed, warning, failed) only when a check of the
   scorecard names its metric; the signal is the status of that check (the worst one when
   several name it). No limit is made up here: a number that no check names has no signal;
5. one page per chart, in the job's order. A chart without a picture gets a page all the
   same, with its title, its caption and the reason. **No chart is ever left out
   silently**;
6. what to do next (a narrative with recommendations), each one a card.

The appendix follows, after a divider page ("Appendix"). It holds what a reader needs to
decide how far to trust the main part, and no page of the main part holds it:

7. "Can you trust this?": the checks, by category;
8. method notes;
9. caveats: every check that needs attention, every chart without a picture with its
   reason, the charts the narrative left out by choice and the charts the control plane
   left out of the job;
10. closing.

The narrative of a job (:class:`~mapi_spec.reports.ReportNarrative`, v0.24) changes four
things and nothing else. It adds the summary page and the page of recommendations. A chart
with a note of the narrative has the note's finding as the title of its page, the "so what"
under the picture and the chart's own title in the caption line. The charts come in the
narrative's order. A chart the narrative leaves out has no page, and the Caveats page and
the result name it. The template's narrative and a language model's are drawn by the same
code: the only difference is one line on the summary page that says a model wrote it.

:func:`paginate` then cuts one page to the room a file format has for it: text, tiles and
cards that do not fit go on continuation pages ("Key numbers (2 of 3)"), and titles and
captions are cut with an ellipsis. The room is a :class:`Budget`, measured by the writer of
the file: this module never guesses a font.
"""

from __future__ import annotations

import textwrap
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field, replace
from typing import Final, Literal

from mapi_spec.reports import (
    CHART_LEFT_OUT_MESSAGE,
    MAX_REPORT_CHARTS,
    MAX_REPORT_METRICS,
    NARRATIVE_AI_NOTICE,
    ChartOmitReason,
    ReportChart,
    ReportChartNote,
    ReportChartOutcome,
    ReportJob,
    ReportLayoutRole,
    ReportNarrative,
    chart_omit_message,
)
from mapi_spec.scorecard import ScorecardStatus, worst_status
from mapi_spec.text_safety import normalize_untrusted_text

__all__ = [
    "APPENDIX_POINTER",
    "APPENDIX_TITLE",
    "CHECKS_TITLE",
    "LEFT_OUT_HEADING",
    "NOTE_HEADING",
    "RECOMMENDATIONS_TITLE",
    "SIGNAL_WORDS",
    "SUMMARY_TITLE",
    "Budget",
    "Card",
    "ChartPicture",
    "ChartResult",
    "Page",
    "Para",
    "ReportPlan",
    "Tile",
    "build_plan",
    "char_wrap",
    "clip",
    "left_out_ids",
    "paginate",
]

ParaStyle = Literal["body", "heading", "item", "muted"]
Section = Literal[
    "cover", "headline", "summary", "numbers", "chart", "recommendations", "appendix", "checks",
    "method", "caveats", "closing",
]  # fmt: skip

NOTE_HEADING: Final = "This chart is not in this file"
"""The heading of the page that stands in for a chart without a picture."""
SUMMARY_TITLE: Final = "Summary"
RECOMMENDATIONS_TITLE: Final = "What to do next"
APPENDIX_TITLE: Final = "Appendix"
CHECKS_TITLE: Final = "Can you trust this?"
"""The title of the page of checks, the first page of the appendix."""
APPENDIX_POINTER: Final = "Details are in the appendix."
"""The line of the headline page that sends the reader to the checks."""
_MESSAGES_POINTER: Final = "The messages from the fit are in the appendix."
LEFT_OUT_HEADING: Final = "Charts left out of this report by choice"
"""The heading of the Caveats page over the charts the narrative left out."""
_ELLIPSIS: Final = "…"
SIGNAL_WORDS: Final[dict[str, str]] = {"pass": "Passed", "warn": "Warning", "fail": "Failed"}
"""A status in a word: before each check in a list, and on a tile with the shape of its
signal (a signal is never a colour alone)."""
_STATUS_WORDS: Final = SIGNAL_WORDS
_TILES_PER_PAGE: Final = MAX_REPORT_METRICS
_SEVERITY_STATUS: Final = {"info": "pass", "warning": "warn", "error": "fail"}
_CATEGORY_TITLES: Final = {
    "convergence": "Did the model find one stable answer?",
    "holdout": "How well does the model predict data that it did not see?",
    "plausibility": "Are the results plausible?",
    "data": "Is the data sufficient?",
    None: "Other checks",
}
_HEADLINES: Final = {
    "pass": "This model passed all of its checks.",
    "warn": "This model passed most of its checks. Look at the results that have a "
    "warning before you use them.",
    "fail": "This model did not pass all of its checks. Read the caveats before you use "
    "these results.",
}


@dataclass(frozen=True, slots=True)
class ChartPicture:
    """A chart as a PNG picture, with its size in pixels."""

    png: bytes
    width: int
    height: int


@dataclass(frozen=True, slots=True)
class ChartResult:
    """What the worker has for one chart of the job: its picture, or why there is none.
    ``left_out`` (v0.24): the narrative leaves the chart out, so nobody drew it."""

    picture: ChartPicture | None = None
    reason: ChartOmitReason | None = None
    left_out: bool = False

    def __post_init__(self) -> None:
        if self.left_out:
            if self.picture is not None or self.reason is not None:
                raise ValueError("a chart that is left out has no picture and no reason")
        elif (self.picture is None) == (self.reason is None):
            raise ValueError("a chart has a picture, or the reason it has none")


@dataclass(frozen=True, slots=True)
class Para:
    """One paragraph: plain text, a heading, a list item or a quiet remark."""

    text: str
    style: ParaStyle = "body"


@dataclass(frozen=True, slots=True)
class Tile:
    """One key number: its plain name, the value as the reader sees it and one short line
    of what it means. ``signal`` is the status of the check of the scorecard that names the
    metric, and ``None`` when no check names it."""

    label: str
    value: str
    meaning: str = ""
    signal: ScorecardStatus | None = None


@dataclass(frozen=True, slots=True)
class Card:
    """One point of the summary or one recommendation, with its number on the page."""

    text: str
    number: int


@dataclass(frozen=True, slots=True)
class Page:
    """One page of the report before it is cut to size. ``second`` is the text under the
    title of a cover, headline, divider or closing page. A content page holds one of:
    ``paras``; ``tiles`` (the key numbers); ``cards``, with ``paras`` as quiet lines under
    the last card; a ``table`` (a header row and rows); a ``picture`` with its ``caption``.
    ``takeaway`` is the "so what" of a chart: it stands under the picture, over the
    caption."""

    role: ReportLayoutRole
    section: Section
    title: str
    second: str = ""
    paras: tuple[Para, ...] = ()
    table: tuple[tuple[str, ...], ...] = ()
    picture: ChartPicture | None = None
    caption: str = ""
    chart_id: str | None = None
    note: bool = False
    takeaway: str = ""
    tiles: tuple[Tile, ...] = ()
    cards: tuple[Card, ...] = ()


@dataclass(frozen=True, slots=True)
class ReportPlan:
    """The pages of a report and what became of each chart of the job."""

    title: str
    date: str
    pages: tuple[Page, ...]
    charts: tuple[ReportChartOutcome, ...] = field(default=())


@dataclass(frozen=True, slots=True)
class Budget:
    """The room one page has, as the writer of the file measured it."""

    title_chars: int
    second_chars: int
    body_lines: int
    caption_chars: int
    wrap: Callable[[str, ParaStyle], list[str]]
    """One paragraph as the lines it takes in the body."""
    cell_chars: tuple[int, ...] = (48, 24, 120)
    """Characters per column of a table."""
    table_rows: Callable[[Sequence[tuple[str, ...]]], int] | None = None
    """How many of the given rows fit on one page, the header row first (default: all)."""
    takeaway_chars: int = 400
    """Characters of the "so what" under a chart picture (default: the most a narrative
    holds)."""
    tiles_per_page: int = _TILES_PER_PAGE
    """How many tiles the body of one page holds (at least one is put on a page)."""
    card_pages: Callable[[Sequence[Card], Sequence[Para]], list[list[Card]]] | None = None
    """The cards of each page, for the given cards and the quiet lines under the last one
    (default: one page). A card that is taller than a whole page comes back as several
    cards with its number, one for each page."""


def _t(text: object, limit: int = 2000) -> str:
    return normalize_untrusted_text(str(text), max_len=limit) if text is not None else ""


def clip(text: str, limit: int) -> str:
    """``text`` cut to ``limit`` characters at a word, with an ellipsis when it was cut."""
    text = " ".join(text.split())
    if len(text) <= limit:
        return text
    cut = text[: max(limit - 1, 1)]
    if text[len(cut)] != " " and " " in cut[len(cut) // 2 :]:
        cut = cut[: cut.rindex(" ")]  # the cut fell inside a word: go back to its start
    return cut.rstrip(" ,;:.-") + _ELLIPSIS


def char_wrap(chars: int) -> Callable[[str, ParaStyle], list[str]]:
    """A :attr:`Budget.wrap` that counts characters: for a file format whose fonts are not
    known when the file is written (a PowerPoint file is laid out by the program that opens
    it). List items are a little narrower."""

    def wrap(text: str, style: ParaStyle) -> list[str]:
        width = max(chars - 4, 8) if style == "item" else max(chars, 8)
        lines: list[str] = []
        for piece in text.split("\n"):
            lines.extend(textwrap.wrap(piece, width=width, break_long_words=True) or [""])
        return lines

    return wrap


def _number(value: float) -> str:
    if value != value or value in (float("inf"), float("-inf")):
        return "not available"
    if value == int(value) and abs(value) < 1e15:
        return f"{int(value):,}"
    return f"{value:,.4g}" if abs(value) < 1e6 else f"{value:,.0f}"


def _label(name: str) -> str:
    words = name.replace("_", " ").replace(".", " ").strip()
    return words[:1].upper() + words[1:] if words else name


def _headline(job: ReportJob) -> tuple[str, str]:
    content = job.content
    card = content.scorecard
    if card is None:
        second = "This model has no scorecard. This report cannot show the results of its checks."
        if content.diagnostics:  # the appendix lists them in place of the checks
            second += f"\n{_MESSAGES_POINTER}"
        return content.headline or f"These are the results of {content.model_ref}.", second
    counts = {s: sum(1 for item in card.items if item.status == s) for s in _STATUS_WORDS}
    parts = [f"{counts['pass']:,} passed"]
    if counts["warn"]:
        parts.append(f"{counts['warn']:,} with a warning")
    if counts["fail"]:
        parts.append(f"{counts['fail']:,} failed")
    total = sum(counts.values())
    # the line of the checks, then where to read them: two lines, each cut by itself
    second = f"Checks: {', '.join(parts)}.\n{APPENDIX_POINTER}" if total else "No check ran."
    return content.headline or _HEADLINES[card.overall], second


def _signals(job: ReportJob) -> dict[str, ScorecardStatus]:
    """Metric name to the status of the check of the scorecard that names it: the worst
    status when several checks name one metric. A job without a scorecard has no signal."""
    card = job.content.scorecard
    named: dict[str, list[ScorecardStatus]] = {}
    for item in card.items if card is not None else ():
        if item.metric:
            named.setdefault(item.metric, []).append(item.status)
    return {metric: worst_status(statuses) for metric, statuses in named.items()}


def _numbers_page(job: ReportJob) -> Page | None:
    metrics = job.content.metrics[:MAX_REPORT_METRICS]
    if not metrics:
        return None
    signals = _signals(job)
    tiles = tuple(
        Tile(
            label=m.label or _label(m.name),
            value=m.text or (_number(m.value) if m.value is not None else "not available"),
            meaning=m.description or "",
            signal=signals.get(m.name),
        )
        for m in metrics
    )
    return Page("content", "numbers", "Key numbers", tiles=tiles)


def _check_paras(job: ReportJob) -> list[Para]:
    content = job.content
    paras: list[Para] = []
    if content.scorecard is not None:
        card = content.scorecard
        for category, heading in _CATEGORY_TITLES.items():
            items = [i for i in card.items if i.category == category]
            if not items:
                continue
            paras.append(Para(heading, "heading"))
            for item in items:
                paras.append(
                    Para(
                        f"{_STATUS_WORDS[item.status]}: {_t(item.title, 200)}. "
                        f"{_t(item.message_plain)}",
                        "item",
                    )
                )
        if card.skipped:
            paras.append(Para("Checks that did not run", "heading"))
            for check, why in sorted(card.skipped.items()):
                paras.append(Para(f"{_t(check, 100)}: {_t(why, 500)}", "item"))
    elif content.diagnostics:
        paras.append(Para("Messages from the fit", "heading"))
        for d in content.diagnostics:
            status = _STATUS_WORDS[_SEVERITY_STATUS[d.severity]]
            paras.append(Para(f"{status}: {_t(d.message_plain)}", "item"))
    return paras


def _method_paras(job: ReportJob) -> list[Para]:
    content, method = job.content, job.content.method
    rows = [
        ("Model", content.model_ref),
        ("Data", content.data_description),
        ("Type of model", method.family),
        ("Fit method", method.inference),
        ("Date of the fit", method.fitted_at),
        ("Spec hash", method.spec_hash),
    ]
    paras = [Para(f"{label}: {value}") for label, value in rows if value]
    paras.extend(Para(note, "item") for note in method.notes if note)
    return paras


def _caveat_paras(
    job: ReportJob,
    omitted: Sequence[tuple[str, ChartOmitReason]],
    left_out: Sequence[str] = (),
) -> tuple[list[Para], bool]:
    """The paragraphs of the Caveats page, and whether there is any caveat at all.
    ``left_out``: the titles of the charts the narrative left out by choice."""
    content = job.content
    paras: list[Para] = []
    attention: list[Para] = []
    if content.scorecard is not None:
        for item in content.scorecard.items:
            if item.status == "pass":
                continue
            text = f"{_STATUS_WORDS[item.status]}: {_t(item.title, 200)}. {_t(item.message_plain)}"
            if item.suggested_action:
                text += f" What to do: {_t(item.suggested_action)}"
            attention.append(Para(text, "item"))
    else:
        for d in content.diagnostics:
            if d.severity == "info":
                continue
            text = f"{_STATUS_WORDS[_SEVERITY_STATUS[d.severity]]}: {_t(d.message_plain)}"
            if d.suggested_action:
                text += f" What to do: {_t(d.suggested_action)}"
            attention.append(Para(text, "item"))
    if attention:
        paras.append(Para("Checks with a warning or a failure", "heading"))
        paras.extend(attention)
    if omitted or job.charts_left_out:
        paras.append(Para("Charts that are not in this file", "heading"))
        for title, reason in omitted:
            paras.append(Para(f"{title}: {chart_omit_message(reason)}", "item"))
        if job.charts_left_out:
            names = "; ".join(job.charts_left_out)
            paras.append(
                Para(
                    f"A report can have a maximum of {MAX_REPORT_CHARTS} charts. These "
                    f"charts are not in the report: {names}. Open the model in the app to "
                    "see them.",
                    "item",
                )
            )
    if left_out:
        paras.append(Para(LEFT_OUT_HEADING, "heading"))
        paras.extend(Para(title, "item") for title in left_out)
        paras.append(Para("Open the model in the app to see these charts.", "muted"))
    if paras:
        return paras, True
    calm = "All charts of this report are in this file."
    if content.scorecard is not None:
        calm = "All checks passed. " + calm
    return [Para(calm)], False


def left_out_ids(job: ReportJob) -> frozenset[str]:
    """The ids of the charts the narrative of ``job`` leaves out (none without one). The
    worker does not draw them."""
    narrative = job.content.narrative
    return frozenset(narrative.leave_out) if narrative is not None else frozenset()


def _cards(texts: Sequence[str]) -> tuple[Card, ...]:
    return tuple(Card(text, number) for number, text in enumerate(texts, start=1))


def _summary_page(narrative: ReportNarrative) -> Page | None:
    """The summary page: each point of the narrative as a card, and one quiet line under
    them that says so when a language model wrote it (a report of a model's words always
    has this page)."""
    cards = _cards(narrative.summary)
    notice = (Para(NARRATIVE_AI_NOTICE, "muted"),) if narrative.source == "assistant" else ()
    if not cards and not notice:
        return None
    return Page("content", "summary", SUMMARY_TITLE, cards=cards, paras=notice)


def _page_order(job: ReportJob, narrative: ReportNarrative | None) -> list[int]:
    """The charts that get a page, as indexes into ``job.charts``, in page order: the charts
    the narrative orders first, then the others in the job's order; never one it leaves
    out. The job itself is never reordered: its inputs and its result go by its order."""
    if narrative is None:
        return list(range(len(job.charts)))
    index = {chart.id: i for i, chart in enumerate(job.charts)}
    left = set(narrative.leave_out)
    first = [index[cid] for cid in narrative.order if cid in index and cid not in left]
    placed = set(first)
    rest = [i for i, chart in enumerate(job.charts) if i not in placed and chart.id not in left]
    return first + rest


def _chart_page(
    chart: ReportChart, result: ChartResult, note: ReportChartNote | None
) -> tuple[Page, ReportChartOutcome, ChartOmitReason | None]:
    caption = chart.caption or ""
    if result.picture is not None:
        outcome = ReportChartOutcome(id=chart.id, title=chart.title, drawn=True)
        if note is None:
            page = Page(
                "content", "chart", chart.title,
                picture=result.picture, caption=caption, chart_id=chart.id,
            )  # fmt: skip
        else:
            # the chart's own title goes to the caption line, unless it is the finding
            # itself (the template has nothing better to say about some charts)
            same = " ".join(note.finding.split()) == " ".join(chart.title.split())
            page = Page(
                "content", "chart", note.finding,
                picture=result.picture, caption="" if same else chart.title,
                chart_id=chart.id, takeaway=note.so_what or "",
            )  # fmt: skip
        return page, outcome, None
    if result.reason is None:
        raise ValueError(f"chart {chart.id!r} has no picture and no reason")
    message = chart_omit_message(result.reason)
    paras = [Para(NOTE_HEADING, "heading"), Para(message)]
    if caption:
        paras.append(Para(f"What it shows: {caption}", "muted"))
    page = Page("content", "chart", chart.title, paras=tuple(paras), chart_id=chart.id, note=True)
    outcome = ReportChartOutcome(
        id=chart.id, title=chart.title, drawn=False, reason=result.reason, message=message
    )
    return page, outcome, result.reason


def build_plan(job: ReportJob, charts: Sequence[ChartResult]) -> ReportPlan:
    """The pages of the report of ``job``; ``charts`` has one result per chart of the job,
    in the same order. Every chart of the job is a picture page, a note page with its
    reason, or (a chart the narrative leaves out) a line of the Caveats page."""
    if len(charts) != len(job.charts):
        raise ValueError("every chart of the job needs a picture or a reason")
    content = job.content
    narrative = content.narrative
    left = left_out_ids(job)
    for chart, result in zip(job.charts, charts, strict=True):
        if result.left_out and chart.id not in left:
            raise ValueError(f"chart {chart.id!r} is not left out by the narrative")
    cover_lines = [content.subtitle, content.model_ref, content.data_description, content.date]
    pages: list[Page] = [
        Page("cover", "cover", content.title, second="\n".join(x for x in cover_lines if x))
    ]
    headline, how_the_checks_went = _headline(job)
    pages.append(Page("section", "headline", headline, second=how_the_checks_went))
    summary_page = _summary_page(narrative) if narrative is not None else None
    if summary_page is not None:
        pages.append(summary_page)
    numbers = _numbers_page(job)
    if numbers is not None:
        pages.append(numbers)

    notes = {n.chart_id: n for n in narrative.chart_notes} if narrative is not None else {}
    by_index: dict[int, ReportChartOutcome] = {}
    omitted: list[tuple[str, ChartOmitReason]] = []
    for i in _page_order(job, narrative):
        chart = job.charts[i]
        page, outcome, reason = _chart_page(chart, charts[i], notes.get(chart.id))
        pages.append(page)
        by_index[i] = outcome
        if reason is not None:
            omitted.append((chart.title, reason))
    left_titles: list[str] = []
    for i, chart in enumerate(job.charts):
        if i in by_index:
            continue
        left_titles.append(chart.title)
        by_index[i] = ReportChartOutcome(
            id=chart.id, title=chart.title, drawn=False, reason="left_out",
            message=CHART_LEFT_OUT_MESSAGE,
        )  # fmt: skip
    outcomes = [by_index[i] for i in range(len(job.charts))]

    if narrative is not None and narrative.recommendations:
        todo = _cards(narrative.recommendations)
        pages.append(Page("content", "recommendations", RECOMMENDATIONS_TITLE, cards=todo))

    # the appendix: what tells a reader how far to trust the pages before it
    checks = _check_paras(job)
    holds = "The method notes"
    if checks:
        first = "checks of the model" if content.scorecard is not None else "messages from the fit"
        holds = f"The {first}, the method notes"
    pages.append(Page("section", "appendix", APPENDIX_TITLE, second=f"{holds} and the caveats."))
    if checks:
        pages.append(Page("content", "checks", CHECKS_TITLE, paras=tuple(checks)))
    pages.append(Page("content", "method", "Method notes", paras=tuple(_method_paras(job))))
    caveats, _any = _caveat_paras(job, omitted, left_titles)
    pages.append(Page("content", "caveats", "Caveats", paras=tuple(caveats)))
    closing = content.closing_note or f"{content.model_ref} · {content.date}"
    pages.append(Page("closing", "closing", "End of report", second=closing))
    return ReportPlan(content.title, content.date, tuple(pages), tuple(outcomes))


def _chunks(paras: Sequence[Para], budget: Budget) -> list[list[Para]]:
    """``paras`` as the paragraphs of each continuation page."""
    room = max(budget.body_lines, 3)
    pages: list[list[Para]] = []
    current: list[Para] = []
    used = 0

    def flush() -> None:
        nonlocal current, used
        if current:
            pages.append(current)
        current, used = [], 0

    for para in paras:
        lines = budget.wrap(para.text, para.style) or [""]
        heading = para.style == "heading"
        while lines:
            gap = 1 if heading and current else 0
            free = room - used - gap
            # a heading is never the last line of a page: it stays with what it is about
            if free <= 0 or (heading and current and free < len(lines) + 1):
                flush()
                continue
            take, lines = lines[:free], lines[free:]
            current.append(Para(" ".join(take), para.style))
            used += gap + len(take)
            if lines:
                flush()
    flush()
    return pages or [[]]


def _even(items: Sequence[Tile], most: int) -> list[tuple[Tile, ...]]:
    """``items`` as the groups of the fewest pages that hold ``most`` each, with the groups
    as even as they can be (seven tiles are four and three, never six and one)."""
    count = -(-len(items) // max(most, 1))
    size, extra = divmod(len(items), count)
    groups: list[tuple[Tile, ...]] = []
    start = 0
    for i in range(count):
        end = start + size + (1 if i < extra else 0)
        groups.append(tuple(items[start:end]))
        start = end
    return groups


def _titles(title: str, count: int, budget: Budget) -> list[str]:
    """The title of each of ``count`` continuation pages ("Checks (2 of 3)")."""
    if count == 1:
        return [clip(title, budget.title_chars)]
    suffixes = [f" ({i} of {count})" for i in range(1, count + 1)]
    return [clip(title, max(budget.title_chars - len(s), 8)) + s for s in suffixes]


def paginate(page: Page, budget: Budget) -> list[Page]:
    """``page`` cut to ``budget``: one page, or several continuation pages when its text,
    its tiles, its cards or its table take more room than the body. Titles, the text under a
    title, captions and table cells are cut with an ellipsis; paragraphs, tiles, cards and
    table rows are never left out. The writer of the file fits the texts of a tile into the
    tile."""
    title = clip(page.title, budget.title_chars)
    if page.role != "content":
        lines = [clip(line, budget.second_chars) for line in page.second.split("\n") if line]
        return [replace(page, title=title, second="\n".join(lines))]
    if page.picture is not None:
        takeaway = clip(page.takeaway, budget.takeaway_chars) if page.takeaway else ""
        return [
            replace(
                page,
                title=title,
                caption=clip(page.caption, budget.caption_chars),
                takeaway=takeaway,
            )
        ]
    if page.tiles:
        groups = _even(page.tiles, budget.tiles_per_page)
        return [
            replace(page, title=head, tiles=group)
            for head, group in zip(_titles(page.title, len(groups), budget), groups, strict=True)
        ]
    if page.cards:
        cut = budget.card_pages(page.cards, page.paras) if budget.card_pages else []
        held = [tuple(group) for group in cut if group] or [page.cards]
        heads = _titles(page.title, len(held), budget)
        last = len(held) - 1
        return [
            # the quiet lines stand under the last card of the last page
            replace(page, title=head, cards=cards, paras=page.paras if i == last else ())
            for i, (head, cards) in enumerate(zip(heads, held, strict=True))
        ]
    if page.table:
        widths = budget.cell_chars
        rows = tuple(
            tuple(clip(cell, widths[min(i, len(widths) - 1)]) for i, cell in enumerate(row))
            for row in page.table
        )
        header, rest = rows[0], list(rows[1:])
        tables: list[tuple[tuple[str, ...], ...]] = []
        while rest:  # every row is on a page: a table that is too tall continues
            fit = budget.table_rows((header, *rest)) if budget.table_rows else len(rest) + 1
            take = max(min(fit - 1, len(rest)), 1)
            tables.append((header, *rest[:take]))
            rest = rest[take:]
        tables = tables or [rows]
        return [
            replace(page, title=head, table=table)
            for head, table in zip(_titles(page.title, len(tables), budget), tables, strict=True)
        ]
    chunks = _chunks(page.paras, budget)
    return [
        replace(page, title=head, paras=tuple(chunk))
        for head, chunk in zip(_titles(page.title, len(chunks), budget), chunks, strict=True)
    ]
