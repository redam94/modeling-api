"""The look of a report (v0.24): key numbers as tiles, the summary and the recommendations as
cards, and the checks, the method notes and the caveats as an appendix at the end.

The rules are checked on the plan (:func:`build_plan`), on the pages cut to size
(:func:`paginate`) and on both files, opened again with python-pptx and pypdf. The three
jobs of this file (:func:`busy_job`, the same without a narrative, :func:`small_job`) are
also the jobs of the sample files that a person looks at."""

from __future__ import annotations

import io
import re
from dataclasses import replace
from typing import Any

import pytest
from mapi_runner.reports import builtin
from mapi_runner.reports.check import check_template
from mapi_runner.reports.content import (
    Budget,
    ChartPicture,
    ChartResult,
    Page,
    ReportPlan,
    build_plan,
    char_wrap,
    paginate,
)
from mapi_runner.reports.pdf_out import render_pdf
from mapi_runner.reports.pptx_out import budget_for, render_pptx
from mapi_runner.reports.render import pdf_options, render_report
from mapi_runner.reports.template import resolve_layouts
from mapi_spec.reports import NARRATIVE_AI_NOTICE, PdfOptions, ReportJob
from PIL import Image
from pptx import Presentation
from pptx.enum.shapes import MSO_SHAPE_TYPE
from pptx.util import Emu
from pypdf import PdfReader, PdfWriter

pytestmark = pytest.mark.unit

DATE = "2026-11-21"
LONG_LABEL = (
    "Average forecast error on the weeks that the model did not see when it was fitted to "
    "the weekly sales of all regions"
)
LONG_MEANING = (
    "How far the forecast was from what happened, as a share of the real value. A lower "
    "value is better. The check compares this number with the limit that your team set for "
    "a forecast that people can plan with, and it gives a warning above that limit."
)
SUMMARY = [
    "Sales grew in the last quarter, and TV explains most of the growth.",
    "The model did not pass all of its checks. Read the caveats before you plan with it.",
    "The largest caveat: on weeks the model did not see, the real value was inside the "
    "forecast range less often than the range promises.",
]
RECOMMENDATIONS = [
    "Forecast error: Add more history, or use the forecast as a range and not as one number.",
    "Forecast range: Fit the model again with a wider range before you plan stock with it.",
]


def _png(width: int = 1600, height: int = 800) -> ChartPicture:
    out = io.BytesIO()
    Image.new("RGB", (width, height), (0, 114, 178)).save(out, format="PNG")
    return ChartPicture(out.getvalue(), width, height)


def _check(code: str, status: str, title: str, category: str, metric: str | None) -> Any:
    return {
        "code": code,
        "status": status,
        "title": title,
        "message_plain": f"{title}: what the check found, in plain words.",
        "suggested_action": None if status == "pass" else "Fit the model again.",
        "category": category,
        "metric": metric,
    }


BUSY_METRICS: list[dict[str, Any]] = [
    # named by a check with a warning
    {"name": "mape", "label": LONG_LABEL, "text": "14.0%", "value": 14.0,
     "description": LONG_MEANING},
    # named by a check that failed
    {"name": "coverage", "label": "Weeks inside the forecast range", "text": "81.0%",
     "description": "How often the real value was inside the forecast range."},
    # named by a check that passed
    {"name": "r_hat_max", "label": "Agreement of the runs", "value": 1.004,
     "description": "A value near 1 means that every run of the model gave one answer."},
    # no check names these three
    {"name": "r2", "label": "R² (share of the variation that the model explains)",
     "value": -4.0,
     "description": "A negative value means that the model predicts worse than the average."},
    {"name": "n_obs", "label": "Weeks of data", "value": 156},
    {"name": "rmse", "value": 1234.5678},
]  # fmt: skip
BUSY_SIGNALS = ["warn", "fail", "pass", None, None, None]


def busy_job(fmt: str = "pptx", *, narrative: bool = True, **over: Any) -> ReportJob:
    """A model with a failed check and a warning, six key numbers (the most a report
    holds) with long names, three of them named by a check, a negative R² that no check
    names, two charts and one chart without a picture."""
    content: dict[str, Any] = {
        "title": "Weekly sales model",
        "model_ref": "sales-mmm v3",
        "data_description": "Weekly sales, 2023 to 2025, 12 regions",
        "date": DATE,
        "scorecard": {
            "overall": "fail",
            "items": [
                _check("RHAT_OK", "pass", "Chains agree", "convergence", "r_hat_max"),
                _check("ESS_OK", "pass", "Enough samples", "convergence", None),
                _check("MAPE_WARN", "warn", "Forecast error", "holdout", "mape"),
                _check("COVERAGE_FAIL", "fail", "Forecast range", "holdout", "coverage"),
                _check("SIGN_OK", "pass", "Price effect", "plausibility", None),
            ],
            "skipped": {"data.gaps": "The data has no dates."},
        },
        "metrics": BUSY_METRICS,
        "method": {"family": "Marketing mix", "inference": "MCMC", "spec_hash": "sha256:abc",
                   "fitted_at": DATE, "notes": ["Four runs of 1,000 draws each."]},
        **over.pop("content", {}),
    }  # fmt: skip
    if narrative:
        content["narrative"] = {
            "summary": SUMMARY,
            "chart_notes": [
                {"chart_id": "chart.0", "finding": "TV adds the most sales",
                 "so_what": "A cut of the TV budget costs more sales than any other cut."},
            ],
            "recommendations": RECOMMENDATIONS,
            "source": "assistant",
        }  # fmt: skip
    charts = [
        {"id": f"chart.{i}", "title": f"Drawn chart {i}", "kind": "plotly", "source": "image",
         "caption": f"Caption of chart {i}."}
        for i in range(2)
    ] + [{"id": "note.0", "title": "Missing chart", "kind": "plotly", "source": "none",
          "reason": "no_image", "caption": "What the chart would show."}]  # fmt: skip
    doc = {"format": fmt, "template": {"kind": "builtin", "name": "light"}, "content": content,
           "charts": charts, **over}  # fmt: skip
    return ReportJob.model_validate(doc)


def small_job(fmt: str = "pptx", **over: Any) -> ReportJob:
    """A small model: three key numbers, every check passed, one chart, no narrative."""
    content = {
        "title": "Store demand",
        "model_ref": "store-demand v1",
        "date": DATE,
        "scorecard": {
            "overall": "pass",
            "items": [
                _check("RHAT_OK", "pass", "Chains agree", "convergence", "r_hat_max"),
                _check("MAPE_OK", "pass", "Forecast error", "holdout", "mape"),
            ],
        },
        "metrics": [
            {"name": "mape", "label": "Holdout error", "text": "2.8%", "value": 2.785},
            {"name": "r_hat_max", "label": "Agreement of the runs", "value": 1.004},
            {"name": "n_obs", "label": "Weeks of data", "value": 104},
        ],
    }
    charts = [{"id": "chart.0", "title": "Predicted vs actual", "kind": "plotly",
               "source": "image", "caption": "The forecast and what happened."}]  # fmt: skip
    doc = {"format": fmt, "template": {"kind": "builtin", "name": "light"}, "content": content,
           "charts": charts, **over}  # fmt: skip
    return ReportJob.model_validate(doc)


def results(job: ReportJob) -> list[ChartResult]:
    return [
        ChartResult(picture=_png()) if c.source == "image" else ChartResult(reason=c.reason)
        for c in job.charts
    ]


def many_tiles(count: int = 14) -> tuple[Any, ...]:
    """More tiles than a job can hold (a job has six key numbers at most): for the rule
    of the continuation pages."""
    from mapi_runner.reports.content import Tile

    signals = ("warn", None, "fail", None, "pass", None)
    return tuple(
        Tile(
            label=f"{LONG_LABEL} ({i + 1})" if i % 3 == 0 else f"Number {i + 1} of the model",
            value=f"{(i + 1) * 7.3:,.1f}%",
            meaning=LONG_MEANING if i % 2 == 0 else "",
            signal=signals[i % len(signals)],  # type: ignore[arg-type]
        )
        for i in range(count)
    )


def _templates() -> dict[str, tuple[bytes, dict[str, Any]]]:
    """PowerPoint templates by name: the two built-in ones, the two samples of the guide
    as uploads, and an upload with no fitting layout at all."""
    import hashlib

    def stored(data: bytes) -> dict[str, Any]:
        return {"kind": "stored", "template_id": "rtp_1", "format": "pptx",
                "sha256": "sha256:" + hashlib.sha256(data).hexdigest()}  # fmt: skip

    blank = Presentation()
    for layout in list(blank.slide_layouts):
        if layout.name != "Blank":
            blank.slide_layouts.remove(layout)
    buf = io.BytesIO()
    blank.save(buf)
    bare = check_template(buf.getvalue(), fmt="pptx", sample=False).normalized
    assert bare is not None
    out: dict[str, tuple[bytes, dict[str, Any]]] = {
        name: (builtin.builtin_pptx(name), {"kind": "builtin", "name": name})
        for name in ("light", "midnight")
    }
    uploads = {"sample": builtin.sample_pptx(), "sample-4x3": builtin.sample_pptx(wide=False)}
    for name, data in ({**uploads, "blank": bare}).items():
        out[name] = (data, stored(data))
    return out


TEMPLATES = ["light", "midnight", "sample", "sample-4x3", "blank"]


def _deck(job: ReportJob, name: str) -> Any:
    data, ref = _templates()[name]
    job = ReportJob.model_validate({**job.model_dump(mode="json"), "template": ref})
    stored = None if ref["kind"] == "builtin" else data
    out, _result = render_report(job, results(job), stored)
    return Presentation(io.BytesIO(out))


def _title(slide: Any) -> str:
    if slide.shapes.title is not None:
        return str(slide.shapes.title.text)
    # a template with no title placeholder: the title is the first text box
    return next((s.text_frame.text for s in slide.shapes if s.has_text_frame), "")


def _slide(deck: Any, title: str) -> Any:
    return next(s for s in deck.slides if _title(s).startswith(title))


def _box(shape: Any) -> tuple[int, int, int, int]:
    return (shape.left, shape.top, shape.left + shape.width, shape.top + shape.height)


def _inside(inner: tuple[int, int, int, int], outer: tuple[int, int, int, int]) -> bool:
    slack = Emu(12_700)  # one point
    return (
        inner[0] >= outer[0] - slack
        and inner[1] >= outer[1] - slack
        and inner[2] <= outer[2] + slack
        and inner[3] <= outer[3] + slack
    )


def _apart(a: tuple[int, int, int, int], b: tuple[int, int, int, int]) -> bool:
    return a[2] <= b[0] or b[2] <= a[0] or a[3] <= b[1] or b[3] <= a[1]


def _body(deck: Any, slide: Any) -> tuple[int, int, int, int]:
    """The largest area that the layout of ``slide`` gives to content (the whole slide
    under the title when the layout has none)."""
    areas = [
        _box(ph)
        for ph in slide.slide_layout.placeholders
        if "BODY" in str(ph.placeholder_format.type) or "OBJECT" in str(ph.placeholder_format.type)
    ]
    if not areas:
        return (0, 0, deck.slide_width, deck.slide_height)
    return max(areas, key=lambda a: (a[2] - a[0]) * (a[3] - a[1]))


def _named(slide: Any, prefix: str) -> dict[str, Any]:
    return {s.name: s for s in slide.shapes if s.name.startswith(prefix)}


# ------------------------------------------------------------------------ S7: the appendix


def test_the_checks_the_method_and_the_caveats_are_an_appendix_at_the_end() -> None:
    job = busy_job()
    plan = build_plan(job, results(job))
    assert [p.section for p in plan.pages] == [
        "cover", "headline", "summary", "numbers", "chart", "chart", "chart",
        "recommendations", "appendix", "checks", "method", "caveats", "closing",
    ]  # fmt: skip
    by_section = {p.section: p for p in plan.pages}
    divider = by_section["appendix"]
    assert (divider.role, divider.title) == ("section", "Appendix")
    assert divider.second == "The checks of the model, the method notes and the caveats."
    assert by_section["checks"].title == "Can you trust this?"
    assert by_section["method"].title == "Method notes"
    assert by_section["caveats"].title == "Caveats"
    # no page of the main part holds the checks: the list of them starts after the divider
    main = plan.pages[: plan.pages.index(divider)]
    assert not any("Chains agree" in para.text for p in main for para in p.paras)
    assert {p.role for p in plan.pages} == {"cover", "section", "content", "closing"}
    # the same order without a narrative, less its two pages
    plain = busy_job(narrative=False)
    assert [p.section for p in build_plan(plain, results(plain)).pages] == [
        "cover", "headline", "numbers", "chart", "chart", "chart",
        "appendix", "checks", "method", "caveats", "closing",
    ]  # fmt: skip


def test_the_headline_says_how_the_checks_went_and_points_to_the_appendix() -> None:
    job = busy_job()
    headline = build_plan(job, results(job)).pages[1]
    assert headline.section == "headline" and headline.role == "section"
    assert headline.title.startswith("This model did not pass all of its checks.")
    assert headline.second.split("\n") == [
        "Checks: 3 passed, 1 with a warning, 1 failed.",
        "Details are in the appendix.",
    ]
    calm = small_job()
    assert build_plan(calm, results(calm)).pages[1].second.split("\n") == [
        "Checks: 2 passed.",
        "Details are in the appendix.",
    ]


def test_a_model_without_checks_has_an_appendix_of_method_notes_and_caveats() -> None:
    job = ReportJob.model_validate(
        {**small_job().model_dump(mode="json"), "charts": [],
         "content": {"title": "T", "model_ref": "m v1", "date": DATE}}
    )  # fmt: skip
    plan = build_plan(job, [])
    assert [p.section for p in plan.pages] == [
        "cover", "headline", "appendix", "method", "caveats", "closing",
    ]  # fmt: skip
    assert plan.pages[2].second == "The method notes and the caveats."
    # nothing in the appendix about checks, so the headline does not point there
    assert "appendix" not in plan.pages[1].second
    # a model with no scorecard whose fit left messages: the appendix lists the messages,
    # and the headline and the divider say so (they do not call them checks)
    told = busy_job(narrative=False, content={"scorecard": None, "diagnostics": [
        {"code": "MAPE_HIGH", "severity": "warning", "message_plain": "The error is high.",
         "message_expert": "High."}]})  # fmt: skip
    plan = build_plan(told, results(told))
    assert [p.section for p in plan.pages] == [
        "cover", "headline", "numbers", "chart", "chart", "chart",
        "appendix", "checks", "method", "caveats", "closing",
    ]  # fmt: skip
    assert plan.pages[1].second.split("\n") == [
        "This model has no scorecard. This report cannot show the results of its checks.",
        "The messages from the fit are in the appendix.",
    ]
    assert plan.pages[6].second == "The messages from the fit, the method notes and the caveats."
    assert [p.text for p in plan.pages[7].paras] == [
        "Messages from the fit", "Warning: The error is high.",
    ]  # fmt: skip


@pytest.mark.parametrize("fmt", ["pptx", "pdf"])
def test_no_page_of_checks_is_in_the_main_part_of_the_file(fmt: str) -> None:
    job = busy_job(fmt)
    data, result = render_report(job, results(job))
    if fmt == "pptx":
        deck = Presentation(io.BytesIO(data))
        texts = [
            "\n".join(s.text_frame.text for s in slide.shapes if s.has_text_frame)
            for slide in deck.slides
        ]
        titles = [_title(s) for s in deck.slides]
        assert titles[8:] == [
            "Appendix", "Can you trust this?", "Method notes", "Caveats", "End of report",
        ]  # fmt: skip
        assert deck.slides[8].slide_layout.name == "MAPI Section"
    else:
        texts = [p.extract_text() for p in PdfReader(io.BytesIO(data)).pages]
        assert [t.split("\n")[0] for t in texts[8:]] == [
            "Appendix", "Can you trust this?", "Method notes", "Caveats", "End of report",
        ]  # fmt: skip
    assert result.pages == len(texts) == 13
    flat = [" ".join(t.split()) for t in texts]
    at = next(i for i, t in enumerate(flat) if t.startswith("Appendix"))
    assert at == 8
    # the list of the checks ("Passed: Chains agree. ...") is on the page after the divider
    listed = [i for i, t in enumerate(flat) if "Passed: Chains agree." in t]
    assert listed == [at + 1]
    assert "Details are in the appendix." in flat[1]


# ------------------------------------------------------------------- S6: tiles and cards


def test_each_key_number_is_a_tile_with_the_value_formatted_as_before() -> None:
    from mapi_runner.reports.content import Tile

    job = busy_job()
    numbers = next(p for p in build_plan(job, results(job)).pages if p.section == "numbers")
    assert (numbers.role, numbers.title) == ("content", "Key numbers")
    assert numbers.table == () and numbers.paras == ()  # tiles, not a table and not a list
    assert [(t.label, t.value, t.meaning) for t in numbers.tiles] == [
        (LONG_LABEL, "14.0%", LONG_MEANING),  # the text of the metric, as given
        ("Weeks inside the forecast range", "81.0%",
         "How often the real value was inside the forecast range."),
        ("Agreement of the runs", "1.004",
         "A value near 1 means that every run of the model gave one answer."),
        ("R² (share of the variation that the model explains)", "-4",
         "A negative value means that the model predicts worse than the average."),
        ("Weeks of data", "156", ""),
        ("Rmse", "1,235", ""),  # no label: the name, made readable; the runner's format
    ]  # fmt: skip
    assert all(isinstance(t, Tile) for t in numbers.tiles)
    missing = busy_job(content={"metrics": [{"name": "mape"}, {"name": "big", "value": 2e6}]})
    tiles = next(p for p in build_plan(missing, results(missing)).pages if p.tiles).tiles
    assert [t.value for t in tiles] == ["not available", "2,000,000"]


def test_a_tile_has_a_signal_only_when_a_check_names_its_metric() -> None:
    job = busy_job()
    tiles = next(p for p in build_plan(job, results(job)).pages if p.section == "numbers").tiles
    assert [t.signal for t in tiles] == BUSY_SIGNALS
    # R² = -4 on a model that "passed all of its checks": no check names it, so no signal
    card = {"overall": "pass", "items": [_check("RHAT_OK", "pass", "Chains agree",
                                                "convergence", "r_hat_max")]}  # fmt: skip
    calm = busy_job(content={"scorecard": card})
    by_name = dict(
        zip(
            (m["name"] for m in BUSY_METRICS),
            next(p for p in build_plan(calm, results(calm)).pages if p.tiles).tiles,
            strict=True,
        )
    )
    assert by_name["r2"].value == "-4" and by_name["r2"].signal is None
    assert by_name["r_hat_max"].signal == "pass" and by_name["mape"].signal is None
    # two checks name one metric: the tile shows the worse of the two
    two = {"overall": "fail", "items": [
        _check("MAPE_OK", "pass", "Forecast error", "holdout", "mape"),
        _check("MAPE_FAIL", "fail", "Forecast error by region", "holdout", "mape"),
    ]}  # fmt: skip
    worst = busy_job(content={"scorecard": two})
    assert next(p for p in build_plan(worst, results(worst)).pages if p.tiles).tiles[0].signal == (
        "fail"
    )
    # no scorecard: no tile has a signal, whatever the fit reported
    bare = busy_job(content={"scorecard": None, "diagnostics": [
        {"code": "MAPE_HIGH", "severity": "error", "metric": "mape",
         "message_plain": "High.", "message_expert": "High."}]})  # fmt: skip
    assert {
        t.signal for t in next(p for p in build_plan(bare, results(bare)).pages if p.tiles).tiles
    } == {None}


def test_the_summary_and_the_recommendations_are_cards() -> None:
    job = busy_job()
    plan = build_plan(job, results(job))
    summary = next(p for p in plan.pages if p.section == "summary")
    assert (summary.role, summary.title) == ("content", "Summary")
    assert [(c.number, c.text) for c in summary.cards] == list(enumerate(SUMMARY, start=1))
    # the line that says a model wrote it stays, as a quiet line under the cards
    assert [(p.text, p.style) for p in summary.paras] == [(NARRATIVE_AI_NOTICE, "muted")]
    todo = next(p for p in plan.pages if p.section == "recommendations")
    assert todo.title == "What to do next"
    assert [(c.number, c.text) for c in todo.cards] == list(enumerate(RECOMMENDATIONS, start=1))
    assert todo.paras == ()


# ------------------------------------------------------------------ how many fit a page


def _budget(**over: Any) -> Budget:
    base = Budget(title_chars=40, second_chars=40, body_lines=8, caption_chars=40,
                  wrap=char_wrap(40))  # fmt: skip
    return replace(base, **over)


def test_tiles_continue_on_the_next_page_in_even_groups() -> None:
    tiles = many_tiles(14)
    page = Page("content", "numbers", "Key numbers", tiles=tiles)
    pages = paginate(page, _budget())  # six tiles on a page when the writer says nothing
    assert [p.title for p in pages] == [f"Key numbers ({i} of 3)" for i in (1, 2, 3)]
    assert [len(p.tiles) for p in pages] == [5, 5, 4]  # even groups, not 6 + 6 + 2
    assert tuple(t for p in pages for t in p.tiles) == tiles  # every tile once, in order
    assert [len(p.tiles) for p in paginate(page, _budget(tiles_per_page=4))] == [4, 4, 3, 3]
    assert [len(p.tiles) for p in paginate(page, _budget(tiles_per_page=1))] == [1] * 14
    few = paginate(replace(page, tiles=tiles[:6]), _budget())
    assert [p.title for p in few] == ["Key numbers"] and few[0].tiles == tiles[:6]
    seven = paginate(replace(page, tiles=tiles[:7]), _budget())
    assert [len(p.tiles) for p in seven] == [4, 3]  # never a page with one orphan tile


def test_the_room_for_tiles_comes_from_the_body_of_the_page() -> None:
    wide = Presentation(io.BytesIO(builtin.builtin_pptx("light")))
    size = (int(wide.slide_width), int(wide.slide_height))
    assert budget_for(resolve_layouts(wide)["content"], size).tiles_per_page == 6
    narrow = Presentation(io.BytesIO(builtin.sample_pptx(wide=False)))
    size43 = (int(narrow.slide_width), int(narrow.slide_height))
    assert budget_for(resolve_layouts(narrow)["content"], size43).tiles_per_page == 6
    # the standard template of PowerPoint (a lower body, 32 point text): the tiles get a
    # smaller type, 12 points at the least, so that the six numbers are still one slide
    office = Presentation()
    for layout in office.slide_layouts:
        if layout.name == "Title and Content":
            layout.name = "MAPI Content"
    buf = io.BytesIO()
    office.save(buf)
    checked = check_template(buf.getvalue(), fmt="pptx", sample=False).normalized
    assert checked is not None
    import hashlib

    ref = {"kind": "stored", "template_id": "rtp_1", "format": "pptx",
           "sha256": "sha256:" + hashlib.sha256(checked).hexdigest()}  # fmt: skip
    job = busy_job(template=ref)
    data, _result = render_report(job, results(job), checked)
    deck = Presentation(io.BytesIO(data))
    slide = _slide(deck, "Key numbers")
    assert _title(slide) == "Key numbers"
    assert len([s for s in slide.shapes if re.fullmatch(r"Tile \d+", s.name)]) == 6
    sizes = {
        run.font.size.pt
        for s in slide.shapes if s.name.endswith(" label")
        for run in s.text_frame.paragraphs[0].runs
    }  # fmt: skip
    assert len(sizes) == 1 and 12 * 0.82 - 0.5 <= sizes.pop() <= 18 * 0.82
    # a page that is too small for six tiles holds fewer, and at least one
    tiny = PdfWriter()
    tiny.add_blank_page(400, 300)
    out = io.BytesIO()
    tiny.write(out)
    pages = check_template(out.getvalue(), fmt="pdf", sample=False).normalized
    assert pages is not None
    plan = ReportPlan("T", DATE, (Page("content", "numbers", "Key numbers", tiles=many_tiles(6)),))
    small, count = render_pdf(pages, plan, PdfOptions())
    texts = [" ".join(p.extract_text().split()) for p in PdfReader(io.BytesIO(small)).pages]
    assert count == 3 and [t[:20] for t in texts] == [f"Key numbers ({i} of 3)" for i in (1, 2, 3)]
    for i in (2, 3, 5, 6):  # every number is in the file once
        assert sum(f"Number {i} of the model" in t for t in texts) == 1


def _words(pages: list[Page]) -> list[str]:
    return [w for p in pages for c in p.cards for w in c.text.split()]


def test_cards_that_do_not_fit_continue_on_the_next_page_and_no_word_is_lost() -> None:
    from mapi_runner.reports.content import Card

    long = "This recommendation is long and it says what to do in full sentences. " * 5
    cards = tuple(Card(f"{i}. {long}".strip(), i) for i in range(1, 6))
    page = Page("content", "recommendations", "What to do next", cards=cards)
    deck = Presentation(io.BytesIO(builtin.sample_pptx(wide=False)))  # a 4:3 slide
    size = (int(deck.slide_width), int(deck.slide_height))
    budget = budget_for(resolve_layouts(deck)["content"], size)
    pages = paginate(page, budget)
    assert len(pages) > 1
    assert [p.title for p in pages] == [
        f"What to do next ({i} of {len(pages)})" for i in range(1, len(pages) + 1)
    ]
    assert _words(pages) == [w for c in cards for w in c.text.split()]
    assert [c.number for p in pages for c in p.cards] == [1, 2, 3, 4, 5]  # a card is whole
    assert max(len(p.cards) for p in pages) - min(len(p.cards) for p in pages) <= 1
    # the quiet line under the cards is on the last page only
    from mapi_runner.reports.content import Para

    noted = replace(page, paras=(Para(NARRATIVE_AI_NOTICE, "muted"),))
    cut = paginate(noted, budget)
    assert [bool(p.paras) for p in cut] == [False] * (len(cut) - 1) + [True]
    # short cards stay on one page, with the title as it is
    short = replace(page, cards=tuple(Card(text, i) for i, text in enumerate(SUMMARY, 1)))
    assert [p.title for p in paginate(short, budget)] == ["What to do next"]


def test_a_card_that_is_taller_than_a_page_continues_as_a_card() -> None:
    from mapi_runner.reports.content import Card

    writer = PdfWriter()
    writer.add_blank_page(300, 220)  # a very small page
    buf = io.BytesIO()
    writer.write(buf)
    template = check_template(buf.getvalue(), fmt="pdf", sample=False).normalized
    assert template is not None
    text = " ".join(f"word{i}" for i in range(140))
    page = Page("content", "summary", "Summary", cards=(Card(text, 1), Card("Short.", 2)))
    plan = ReportPlan("T", DATE, (page,))
    data, pages = render_pdf(template, plan, PdfOptions())
    texts = [" ".join(p.extract_text().split()) for p in PdfReader(io.BytesIO(data)).pages]
    assert pages == len(texts) > 1 and texts[0].startswith("Summary (1 of")
    found = re.findall(r"word\d+", " ".join(texts))
    assert found == text.split()  # every word once, in order
    assert sum("Short." in t for t in texts) == 1


# ---------------------------------------------------------------------------- PowerPoint


SHAPE_OF_SIGNAL = {"pass": "OVAL", "warn": "ISOSCELES_TRIANGLE", "fail": "DIAMOND"}
WORD_OF_SIGNAL = {"pass": "Passed", "warn": "Warning", "fail": "Failed"}


@pytest.mark.parametrize("name", TEMPLATES)
def test_the_tiles_of_a_slide_are_shapes_inside_the_body_of_its_layout(name: str) -> None:
    deck = _deck(busy_job(), name)
    slide = _slide(deck, "Key numbers")
    assert _title(slide) == "Key numbers"  # six tiles are one slide on every template
    assert not [s for s in slide.shapes if getattr(s, "has_table", False) and s.has_table]
    body = _body(deck, slide)
    whole = (0, 0, deck.slide_width, deck.slide_height)
    surfaces = [s for s in slide.shapes if re.fullmatch(r"Tile \d+", s.name)]
    assert [s.name for s in surfaces] == [f"Tile {i}" for i in range(1, 7)]
    for i, surface in enumerate(surfaces):
        assert surface.shape_type == MSO_SHAPE_TYPE.AUTO_SHAPE
        assert "ROUNDED_RECTANGLE" in str(surface.auto_shape_type)
        assert _inside(_box(surface), body) and _inside(_box(surface), whole)
        for other in surfaces[i + 1 :]:
            assert _apart(_box(surface), _box(other)), (surface.name, other.name)
        parts = _named(slide, f"{surface.name} ")
        for part in parts.values():  # the texts and the signal of a tile are inside it
            assert _inside(_box(part), _box(surface)), part.name
        metric = BUSY_METRICS[i]
        tile = f"Tile {i + 1}"
        value = metric.get("text") or {"r_hat_max": "1.004", "r2": "-4", "n_obs": "156",
                                       "rmse": "1,235"}[metric["name"]]  # fmt: skip
        assert parts[f"{tile} value"].text_frame.text == value
        label = parts[f"{tile} label"].text_frame.text
        wanted = metric.get("label") or "Rmse"
        assert label == wanted or (label.endswith("…") and wanted.startswith(label[:-1].rstrip()))
        signal = BUSY_SIGNALS[i]
        marks = [n for n in parts if "signal" in n]
        if signal is None:
            assert marks == []
            continue
        # a word and a shape, never the colour alone
        assert sorted(marks) == [f"{tile} signal", f"{tile} signal word"]
        assert parts[f"{tile} signal word"].text_frame.text == WORD_OF_SIGNAL[signal]
        assert SHAPE_OF_SIGNAL[signal] in str(parts[f"{tile} signal"].auto_shape_type)
    # the values of a row stand at one height
    assert len({_named(slide, f"Tile {i} value")[f"Tile {i} value"].top for i in (1, 2, 3)}) == 1


@pytest.mark.parametrize("name", TEMPLATES)
def test_the_cards_of_a_slide_are_shapes_inside_the_body_of_its_layout(name: str) -> None:
    deck = _deck(busy_job(), name)
    for title, texts in (("Summary", SUMMARY), ("What to do next", RECOMMENDATIONS)):
        slides = [s for s in deck.slides if _title(s).startswith(title)]
        found: list[str] = []
        for slide in slides:
            body = _body(deck, slide)
            surfaces = [s for s in slide.shapes if re.fullmatch(r"Card \d+", s.name)]
            assert surfaces
            for i, surface in enumerate(surfaces):
                assert surface.shape_type == MSO_SHAPE_TYPE.AUTO_SHAPE
                assert _inside(_box(surface), body)
                for other in surfaces[i + 1 :]:
                    assert _apart(_box(surface), _box(other))
                parts = _named(slide, f"{surface.name} ")
                assert sorted(parts) == [f"{surface.name} number", f"{surface.name} text"]
                for part in parts.values():
                    assert _inside(_box(part), _box(surface)), part.name
                number = surface.name.split()[1]
                assert parts[f"{surface.name} number"].text_frame.text == number
                found.append(parts[f"{surface.name} text"].text_frame.text)
        assert found == texts  # each point is one card, whole, in order
    summary = _slide(deck, "Summary")
    notice = [s for s in summary.shapes if s.has_text_frame
              and s.text_frame.text == NARRATIVE_AI_NOTICE]  # fmt: skip
    assert len(notice) == 1 and notice[0].top >= max(
        s.top + s.height for s in summary.shapes if re.fullmatch(r"Card \d+", s.name)
    )


@pytest.mark.parametrize("name", TEMPLATES)
def test_no_slide_keeps_an_empty_placeholder_and_nothing_leaves_the_slide(name: str) -> None:
    for job in (busy_job(), busy_job(narrative=False), small_job()):
        deck = _deck(job, name)
        for slide in deck.slides:
            for shape in slide.shapes:
                assert shape.left >= 0 and shape.top >= 0, (name, _title(slide), shape.name)
                assert shape.left + shape.width <= deck.slide_width, (_title(slide), shape.name)
                assert shape.top + shape.height <= deck.slide_height, (_title(slide), shape.name)
                assert shape.shape_type in (
                    MSO_SHAPE_TYPE.PLACEHOLDER, MSO_SHAPE_TYPE.TEXT_BOX, MSO_SHAPE_TYPE.PICTURE,
                    MSO_SHAPE_TYPE.AUTO_SHAPE,
                )  # fmt: skip
            for holder in slide.placeholders:
                if holder.has_text_frame:
                    assert holder.text_frame.text.strip(), (name, _title(slide), holder.name)
            assert "Click to add" not in "".join(
                s.text_frame.text for s in slide.shapes if s.has_text_frame
            )


def test_tiles_and_cards_take_their_colours_from_the_template() -> None:
    """The surfaces and the texts name the text colour of the theme (so a dark template
    gets light tiles text and a light one dark text, with no colour of ours); only the
    signal of a tile has a colour of its own, the same on every template."""
    seen = {}
    for name in ("light", "midnight", "sample"):
        slide = _slide(_deck(busy_job(), name), "Key numbers")
        tile = _named(slide, "Tile 1")
        xml = tile["Tile 1"]._element.xml
        assert '<a:schemeClr val="tx1">' in xml and "<a:alpha" in xml and "srgbClr" not in xml
        assert "<p:style>" not in xml  # no fill, line, shadow or text colour from a style
        for part in ("Tile 1 label", "Tile 1 value", "Tile 1 meaning", "Tile 1 signal word"):
            text = tile[part]._element.xml
            assert '<a:schemeClr val="tx1"' in text and "srgbClr" not in text, part
            assert "latin" not in text  # the font of the theme
        signal = tile["Tile 1 signal"]._element.xml
        seen[name] = re.findall(r'<a:srgbClr val="([0-9A-Fa-f]{6})"', signal)
        card = _named(_slide(_deck(busy_job(), name), "Summary"), "Card 1")
        number = card["Card 1 number"]._element.xml  # a tint of the text colour, and text
        assert number.count('<a:schemeClr val="tx1"') == 2 and number.count("<a:alpha") == 1
        assert "srgbClr" not in number and "bg1" not in number
    assert seen["light"] == seen["midnight"] == seen["sample"] and len(seen["light"]) == 1


def test_a_long_name_is_cut_with_an_ellipsis_and_a_value_never_is() -> None:
    long_value = "1,234,567,890.12 units of the product in each week of the year"
    assert len(long_value) <= 64
    metrics = [
        {"name": "a", "label": LONG_LABEL + " " + LONG_LABEL[:20], "text": long_value,
         "description": LONG_MEANING},
        {"name": "b", "label": "Short", "text": "not available"},
        {"name": "c", "label": "W" * 110, "value": 3.5, "description": "M" * 290},
    ]  # fmt: skip
    for name in ("light", "sample-4x3"):
        slide = _slide(_deck(busy_job(content={"metrics": metrics}), name), "Key numbers")
        parts = _named(slide, "Tile ")
        assert parts["Tile 1 value"].text_frame.text == long_value  # whole: it is a number
        assert parts["Tile 2 value"].text_frame.text == "not available"
        label = parts["Tile 1 label"].text_frame.text
        assert label.endswith("…") and LONG_LABEL.startswith(label[:-1].rstrip()[:60])
        meaning = parts["Tile 1 meaning"].text_frame.text
        assert meaning.endswith("…") and LONG_MEANING.startswith(meaning[:-1].rstrip())
        assert parts["Tile 3 label"].text_frame.text.endswith("…")
        for part in parts.values():
            surface = parts[" ".join(part.name.split()[:2])]
            assert _inside(_box(part), _box(surface)), part.name
    job = busy_job("pdf", content={"metrics": metrics})
    data, _result = render_report(job, results(job))
    page = next(
        " ".join(t.split())
        for t in (p.extract_text() for p in PdfReader(io.BytesIO(data)).pages)
        if t.startswith("Key numbers")
    )
    assert long_value in page or long_value.replace(" ", "") in page.replace(" ", "")
    assert "not available" in page and "…" in page


# ----------------------------------------------------------------------------------- PDF


def _pdf_pages(job: ReportJob) -> tuple[list[str], Any]:
    data, _result = render_report(job, results(job))
    reader = PdfReader(io.BytesIO(data))
    return [" ".join(p.extract_text().split()) for p in reader.pages], reader


@pytest.mark.parametrize("name", ["light", "midnight"])
def test_a_pdf_page_of_key_numbers_holds_the_same_tiles(name: str) -> None:
    job = busy_job("pdf", template={"kind": "builtin", "name": name})
    texts, reader = _pdf_pages(job)
    at = next(i for i, t in enumerate(texts) if t.startswith("Key numbers"))
    page = texts[at]
    assert at == 3
    # the name of a number, then its value, then what it means, then its signal
    order = [
        "Weeks inside the forecast range", "81.0%",
        "How often the real value was inside the forecast range.", "Failed",
        "Agreement of the runs", "1.004", "A value near 1", "Passed",
        "R² (share of the variation", "-4", "A negative value means",
        "Weeks of data", "156", "Rmse", "1,235",
    ]  # fmt: skip
    places = [page.index(text) for text in order]
    assert places == sorted(places), page
    assert page.count("Passed") == 1 and page.count("Warning") == 1 and page.count("Failed") == 1
    assert "Number Value" not in page  # no table header
    stream = reader.pages[at].get_contents().get_data()
    ink = b"0.96 0.96 0.97 rg" if name == "midnight" else b"0.11 0.11 0.12 rg"
    assert ink in stream  # the tone of the template, on the tiles too
    assert b" c\n" in stream  # rounded corners: the tiles are drawn, not typed
    # the three colours of the signals, the same on both templates
    for colour in (b"0.047059 0.639216 0.047059 rg", b"0.980392 0.698039 0.098039 rg",
                   b"0.815686 0.231373 0.231373 rg"):  # fmt: skip
        assert stream.count(colour) == 1, colour


def test_the_cards_of_a_pdf_page_hold_each_point_once() -> None:
    texts, _reader = _pdf_pages(busy_job("pdf"))
    summary = next(t for t in texts if t.startswith("Summary"))
    for number, point in enumerate(SUMMARY, start=1):
        assert f"{number} {point}" in summary
    assert summary.index(SUMMARY[-1]) < summary.index(NARRATIVE_AI_NOTICE)
    todo = next(t for t in texts if t.startswith("What to do next"))
    assert all(text in todo for text in RECOMMENDATIONS)


def test_everything_on_a_pdf_page_of_tiles_and_cards_is_inside_the_margins() -> None:
    writer = PdfWriter()
    writer.add_blank_page(595, 842)  # portrait A4
    buf = io.BytesIO()
    writer.write(buf)
    template = check_template(buf.getvalue(), fmt="pdf", sample=False).normalized
    assert template is not None
    import hashlib

    ref = {"kind": "stored", "template_id": "rtp_1", "format": "pdf",
           "sha256": "sha256:" + hashlib.sha256(template).hexdigest()}  # fmt: skip
    margins = {"top": 12, "right": 10, "bottom": 12, "left": 14}
    job = busy_job("pdf", template=ref, pdf={"margins": margins, "text_tone": "dark"})
    data, _result = render_report(job, results(job), template)
    seen: list[tuple[float, float]] = []

    def visit(text: str, _cm: Any, tm: Any, _font: Any, _size: Any) -> None:
        if text.strip():
            seen.append((float(tm[4]), float(tm[5])))

    for page in PdfReader(io.BytesIO(data)).pages:
        text = page.extract_text()
        if text.startswith(("Key numbers", "Summary", "What to do next")):
            page.extract_text(visitor_text=visit)
    assert len(seen) > 30
    assert min(x for x, _y in seen) >= 595 * 0.14 - 0.5
    assert max(x for x, _y in seen) <= 595 * 0.90
    assert min(y for _x, y in seen) >= 842 * 0.12 - 0.5
    assert max(y for _x, y in seen) <= 842 * 0.88 + 0.5


def test_one_plan_gives_the_same_tiles_and_cards_in_both_files() -> None:
    job = busy_job()
    plan = build_plan(job, results(job))
    deck_data, slides = render_pptx(builtin.builtin_pptx("light"), plan)
    pdf_data, pages = render_pdf(builtin.builtin_pdf("light"), plan, pdf_options(job))
    assert slides == pages == 13
    deck = Presentation(io.BytesIO(deck_data))
    reader = PdfReader(io.BytesIO(pdf_data))
    for index, slide in enumerate(deck.slides):
        page = " ".join(reader.pages[index].extract_text().split())
        assert page.startswith(_title(slide)[:30])
        for shape in slide.shapes:
            if re.fullmatch(r"(Tile \d+ (value|signal word)|Card \d+ (text|number))", shape.name):
                assert " ".join(shape.text_frame.text.split()) in page, shape.name


# ------------------------------------------------------------------ the layout by itself


def test_the_layout_keeps_every_tile_and_card_inside_its_area() -> None:
    from mapi_runner.reports.content import Card
    from mapi_runner.reports.layout import Area, Block, lay_cards, lay_tiles, tiles_per_page

    def measure(text: str, size: float, _bold: bool, width: float) -> list[str]:
        return char_wrap(max(int(width / (size * 0.55)), 4))(text, "body")

    tiles = many_tiles(6)
    cards = tuple(Card(text, i) for i, text in enumerate(SUMMARY, 1))
    for width, height, body in ((864, 375, 16), (648, 375, 16), (357, 374, 9.5), (320, 178, 9.5),
                                (432, 63, 18), (1728, 720, 28), (200, 600, 12)):  # fmt: skip
        area = Area(40.0, 100.0, float(width), float(height))
        per_page = tiles_per_page(area, body)
        assert 1 <= per_page <= 6
        for count in range(1, per_page + 1):
            drawn = lay_tiles(tiles[:count], area, body, measure)
            surfaces = [d for d in drawn if isinstance(d, Block) and d.kind == "surface"]
            assert len(surfaces) == count
            for i, s in enumerate(surfaces):
                for o in surfaces[i + 1 :]:
                    assert (s.x + s.w <= o.x + 0.01 or o.x + o.w <= s.x + 0.01
                            or s.y + s.h <= o.y + 0.01 or o.y + o.h <= s.y + 0.01)  # fmt: skip
            for d in drawn:
                assert d.x >= area.x - 0.01 and d.x + d.w <= area.x + area.w + 0.01, d
                assert d.y >= area.y - 0.01 and d.y + d.h <= area.y + area.h + 0.01, d
            # each row of tiles is as wide as the area: an even grid with no hole
            rows: dict[float, float] = {}
            for s in surfaces:
                rows[round(s.y, 2)] = max(rows.get(round(s.y, 2), 0.0), s.x + s.w)
            assert all(abs(right - (area.x + area.w)) < 0.01 for right in rows.values())
        for d in lay_cards(cards[:1], (), area, body, measure):
            assert d.x >= area.x - 0.01 and d.x + d.w <= area.x + area.w + 0.01
