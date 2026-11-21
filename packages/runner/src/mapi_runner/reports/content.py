"""A report job as pages, in plain words, the same for both file formats.

:func:`build_plan` turns a :class:`~mapi_spec.reports.ReportJob` and the picture (or the
reason there is none) of each of its charts into the pages of the report, in this order:

1. cover: title, model, data, date;
2. summary (v0.24, a job with a narrative): what the report says, in a few points;
3. headline: the scorecard's result as one plain sentence;
4. key numbers: up to six metrics;
5. checks, by category;
6. one page per chart, in the job's order. A chart without a picture gets a page all the
   same, with its title, its caption and the reason. **No chart is ever left out
   silently**;
7. what to do next (v0.24, a narrative with recommendations);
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
the result name it. A job without a narrative gives the pages it gave before v0.24. The
template's narrative and a language model's are drawn by the same code: the only difference
is one line on the summary page that says a model wrote it.

:func:`paginate` then cuts one page to the room a file format has for it: text that does
not fit goes on continuation pages ("Checks (2 of 3)"), and titles and captions are cut
with an ellipsis. The room is a :class:`Budget` of lines and characters, measured by the
writer of the file: this module never guesses a font.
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
from mapi_spec.text_safety import normalize_untrusted_text

__all__ = [
    "LEFT_OUT_HEADING",
    "NOTE_HEADING",
    "RECOMMENDATIONS_TITLE",
    "SUMMARY_TITLE",
    "Budget",
    "ChartPicture",
    "ChartResult",
    "Page",
    "Para",
    "ReportPlan",
    "build_plan",
    "char_wrap",
    "clip",
    "left_out_ids",
    "paginate",
]

ParaStyle = Literal["body", "heading", "item", "muted"]
Section = Literal[
    "cover", "summary", "headline", "numbers", "checks", "chart", "recommendations", "method",
    "caveats", "closing",
]  # fmt: skip

NOTE_HEADING: Final = "This chart is not in this file"
"""The heading of the page that stands in for a chart without a picture."""
SUMMARY_TITLE: Final = "Summary"
RECOMMENDATIONS_TITLE: Final = "What to do next"
LEFT_OUT_HEADING: Final = "Charts left out of this report by choice"
"""The heading of the Caveats page over the charts the narrative left out."""
_ELLIPSIS: Final = "…"
_STATUS_WORDS: Final = {"pass": "Passed", "warn": "Warning", "fail": "Failed"}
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
class Page:
    """One page of the report before it is cut to size. ``second`` is the text under the
    title of a cover, headline or closing page; a content page holds ``paras``, or a
    ``table`` (a header row and rows), or a ``picture`` with its ``caption``. ``takeaway``
    (v0.24) is the "so what" of a chart: it stands under the picture, over the caption."""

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
        return (
            content.headline or f"These are the results of {content.model_ref}.",
            "This model has no scorecard. This report cannot show the results of its checks.",
        )
    counts = {s: sum(1 for item in card.items if item.status == s) for s in _STATUS_WORDS}
    parts = [f"{counts['pass']:,} passed"]
    if counts["warn"]:
        parts.append(f"{counts['warn']:,} with a warning")
    if counts["fail"]:
        parts.append(f"{counts['fail']:,} failed")
    total = sum(counts.values())
    second = f"Checks: {', '.join(parts)}." if total else "No check ran."
    return content.headline or _HEADLINES[card.overall], second


def _numbers_page(job: ReportJob) -> Page | None:
    metrics = job.content.metrics[:MAX_REPORT_METRICS]
    if not metrics:
        return None
    meaning = any(m.description for m in metrics)
    header: tuple[str, ...] = ("Number", "Value")
    if meaning:
        header = (*header, "What it means")
    rows = [header]
    for m in metrics:
        value = m.text or (_number(m.value) if m.value is not None else "not available")
        row: tuple[str, ...] = (m.label or _label(m.name), value)
        rows.append((*row, m.description or "") if meaning else row)
    return Page("content", "numbers", "Key numbers", table=tuple(rows))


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


def _summary_page(narrative: ReportNarrative) -> Page | None:
    """The summary page: the points of the narrative, and one line that says so when a
    language model wrote it (a report of a model's words always has this page)."""
    paras = [Para(point, "item") for point in narrative.summary]
    if narrative.source == "assistant":
        paras.append(Para(NARRATIVE_AI_NOTICE, "muted"))
    if not paras:
        return None
    return Page("content", "summary", SUMMARY_TITLE, paras=tuple(paras))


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
    summary_page = _summary_page(narrative) if narrative is not None else None
    if summary_page is not None:
        pages.append(summary_page)
    headline, summary = _headline(job)
    pages.append(Page("section", "headline", headline, second=summary))
    numbers = _numbers_page(job)
    if numbers is not None:
        pages.append(numbers)
    checks = _check_paras(job)
    if checks:
        pages.append(Page("content", "checks", "Checks", paras=tuple(checks)))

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
        todo = tuple(Para(text, "item") for text in narrative.recommendations)
        pages.append(Page("content", "recommendations", RECOMMENDATIONS_TITLE, paras=todo))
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


def _titles(title: str, count: int, budget: Budget) -> list[str]:
    """The title of each of ``count`` continuation pages ("Checks (2 of 3)")."""
    if count == 1:
        return [clip(title, budget.title_chars)]
    suffixes = [f" ({i} of {count})" for i in range(1, count + 1)]
    return [clip(title, max(budget.title_chars - len(s), 8)) + s for s in suffixes]


def paginate(page: Page, budget: Budget) -> list[Page]:
    """``page`` cut to ``budget``: one page, or several continuation pages when its text is
    or its table is longer than the body. Titles, the text under a title, captions and table
    cells are cut with an ellipsis; paragraphs and table rows are never left out."""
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
