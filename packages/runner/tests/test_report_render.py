"""The report itself: its pages in order, the text budgets and continuation pages, the chart
pictures and the notes that stand in for them, and the two files (opened again with
python-pptx and pypdf)."""

from __future__ import annotations

import hashlib
import io
import time
from dataclasses import replace
from typing import Any, get_args

import pytest
from mapi_runner.reports import builtin
from mapi_runner.reports import render as render_mod
from mapi_runner.reports.check import check_template
from mapi_runner.reports.content import (
    NOTE_HEADING,
    Budget,
    ChartPicture,
    ChartResult,
    Page,
    Para,
    build_plan,
    char_wrap,
    clip,
    paginate,
)
from mapi_runner.reports.geometry import DEFAULT_BOXES, fit_inside
from mapi_runner.reports.pptx_out import budget_for
from mapi_runner.reports.render import pdf_options, render_report
from mapi_runner.reports.template import resolve_layouts
from mapi_spec.errors import ErrorCode, MapiError
from mapi_spec.reports import (
    MAX_REPORT_CHARTS,
    ChartOmitReason,
    ReportJob,
    ReportResult,
    chart_omit_message,
)
from PIL import Image
from pptx import Presentation
from pptx.enum.shapes import MSO_SHAPE_TYPE
from pypdf import PdfReader, PdfWriter

pytestmark = pytest.mark.unit

DATE = "2026-11-21"
OMITTED = ["no_image", "unsafe", "render_failed"]


def _png(width: int = 1600, height: int = 800) -> ChartPicture:
    out = io.BytesIO()
    Image.new("RGB", (width, height), (0, 114, 178)).save(out, format="PNG")
    return ChartPicture(out.getvalue(), width, height)


def _item(code: str, status: str, title: str, text: str, category: str | None = None) -> Any:
    action = "Fit it again." if status != "pass" else None
    return {"code": code, "status": status, "title": title, "message_plain": text,
            "category": category, "suggested_action": action}  # fmt: skip


def _job(fmt: str = "pptx", *, drawn: int = 2, notes: int = 3, **over: Any) -> ReportJob:
    charts = [
        {"id": f"chart.{i}", "title": f"Drawn chart {i}", "kind": "plotly", "source": "image",
         "caption": f"Caption of chart {i}."}
        for i in range(drawn)
    ] + [
        {"id": f"note.{i}", "title": f"Missing chart {i}", "kind": "plotly", "source": "none",
         "reason": OMITTED[i % len(OMITTED)], "caption": f"What chart {i} would show."}
        for i in range(notes)
    ]  # fmt: skip
    content = {
        "title": "Weekly sales model",
        "model_ref": "sales-mmm v3",
        "data_description": "Weekly sales, 2023 to 2025, 12 regions",
        "date": DATE,
        "scorecard": {
            "overall": "warn",
            "items": [
                _item("RHAT_OK", "pass", "Chains agree", "All runs gave one answer.",
                      "convergence"),
                _item("MAPE_WARN", "warn", "Forecast error", "The forecast was off by 14%.",
                      "holdout"),
                _item("SIGN_FAIL", "fail", "Price effect", "A higher price raised sales.",
                      "plausibility"),
            ],
            "skipped": {"data.gaps": "The data has no dates."},
        },
        "metrics": [{"name": "mape", "value": 0.14, "text": "14%"},
                    {"name": "r_hat_max", "value": 1.004}],
        "method": {"family": "Marketing mix", "inference": "MCMC", "spec_hash": "sha256:abc"},
        **over.pop("content", {}),
    }  # fmt: skip
    doc = {"format": fmt, "template": {"kind": "builtin", "name": "light"}, "content": content,
           "charts": charts, **over}  # fmt: skip
    return ReportJob.model_validate(doc)


def _results(job: ReportJob) -> list[ChartResult]:
    return [
        ChartResult(picture=_png()) if c.source == "image" else ChartResult(reason=c.reason)
        for c in job.charts
    ]


def _stored(fmt: str, data: bytes) -> dict[str, Any]:
    return {"kind": "stored", "template_id": "rtp_1", "format": fmt,
            "sha256": "sha256:" + hashlib.sha256(data).hexdigest()}  # fmt: skip


def _slide_text(slide: Any) -> str:
    out = []
    for shape in slide.shapes:
        if shape.has_text_frame:
            out.append(shape.text_frame.text)
        if getattr(shape, "has_table", False) and shape.has_table:
            out.extend(c.text for row in shape.table.rows for c in row.cells)
    return "\n".join(out)


def _title(slide: Any) -> str:
    return slide.shapes.title.text if slide.shapes.title is not None else ""


# ------------------------------------------------------------------------------- the plan


def test_the_default_sections_are_in_the_order_of_the_design() -> None:
    job = _job()
    plan = build_plan(job, _results(job))
    assert [p.section for p in plan.pages] == [
        "cover", "headline", "numbers",
        "chart", "chart", "chart", "chart", "chart",
        "appendix", "checks", "method", "caveats", "closing",
    ]  # fmt: skip
    assert [p.role for p in plan.pages][:2] == ["cover", "section"]
    assert plan.pages[-1].role == "closing"
    assert [p.chart_id for p in plan.pages if p.section == "chart"] == [c.id for c in job.charts]
    cover = plan.pages[0]
    assert cover.title == "Weekly sales model"
    assert cover.second.split("\n") == [
        "sales-mmm v3",
        "Weekly sales, 2023 to 2025, 12 regions",
        DATE,
    ]


def test_sections_with_nothing_to_say_are_left_out_but_caveats_never() -> None:
    job = _job(drawn=0, notes=0, content={"scorecard": None, "metrics": []})
    plan = build_plan(job, [])
    assert [p.section for p in plan.pages] == [
        "cover", "headline", "appendix", "method", "caveats", "closing",
    ]  # fmt: skip
    assert plan.pages[-2].paras == (Para("All charts of this report are in this file."),)
    assert plan.pages[1].title == "These are the results of sales-mmm v3."


@pytest.mark.parametrize(
    ("overall", "start"),
    [("pass", "This model passed all"), ("warn", "This model passed most"),
     ("fail", "This model did not pass")],
)  # fmt: skip
def test_the_headline_says_the_scorecard_in_one_plain_sentence(overall: str, start: str) -> None:
    card = {"overall": overall, "items": [_item("A_B", overall, "T", "M")]}
    plan = build_plan(_job(drawn=0, notes=0, content={"scorecard": card}), [])
    assert plan.pages[1].title.startswith(start)
    assert plan.pages[1].second.startswith("Checks: ")
    given = build_plan(_job(drawn=0, notes=0, content={"headline": "Sales follow price."}), [])
    assert given.pages[1].title == "Sales follow price."


def test_every_chart_needs_a_picture_or_a_reason() -> None:
    job = _job()
    with pytest.raises(ValueError, match="every chart"):
        build_plan(job, _results(job)[:-1])
    with pytest.raises(ValueError):
        ChartResult()
    with pytest.raises(ValueError):
        ChartResult(picture=_png(), reason="unsafe")


def test_caveats_name_failed_checks_omitted_charts_and_charts_over_the_limit() -> None:
    job = _job(charts_left_out=["Extra A", "Extra B"])
    plan = build_plan(job, _results(job))
    caveats = [p.text for p in plan.pages[-2].paras]
    assert caveats[0] == "Checks with a warning or a failure"
    assert caveats[1] == (
        "Warning: Forecast error. The forecast was off by 14%. What to do: Fit it again."
    )
    assert caveats[2].startswith("Failed: Price effect.")
    assert caveats[3] == "Charts that are not in this file"
    for i, reason in enumerate(OMITTED):
        assert caveats[4 + i] == f"Missing chart {i}: {chart_omit_message(reason)}"  # type: ignore[arg-type]
    assert caveats[7] == (
        f"A report can have a maximum of {MAX_REPORT_CHARTS} charts. These charts are not "
        "in the report: Extra A; Extra B. Open the model in the app to see them."
    )
    assert [(c.id, c.drawn, c.reason) for c in plan.charts] == [
        ("chart.0", True, None), ("chart.1", True, None),
        ("note.0", False, "no_image"), ("note.1", False, "unsafe"),
        ("note.2", False, "render_failed"),
    ]  # fmt: skip


# ------------------------------------------------------------------------- text budgets


def _budget(lines: int = 6, chars: int = 30) -> Budget:
    return Budget(title_chars=24, second_chars=20, body_lines=lines, caption_chars=20,
                  wrap=char_wrap(chars), cell_chars=(8, 4, 12))  # fmt: skip


def test_clip_cuts_at_a_word_and_says_so() -> None:
    assert clip("short", 20) == "short"
    assert clip("The quick brown fox jumps over the lazy dog", 20) == "The quick brown fox…"
    assert len(clip("x" * 500, 40)) == 40
    assert clip("  many   spaces\nand lines ", 40) == "many spaces and lines"


def test_long_text_continues_on_the_next_page_and_no_word_is_lost() -> None:
    words = [f"word{i}" for i in range(400)]
    paras = tuple(Para(" ".join(words[i : i + 40]), "item") for i in range(0, 400, 40))
    page = Page("content", "checks", "Checks", paras=(Para("First heading", "heading"), *paras))
    pages = paginate(page, _budget(lines=6, chars=30))
    assert len(pages) > 5
    assert [p.title for p in pages][:2] == [
        f"Checks (1 of {len(pages)})",
        f"Checks (2 of {len(pages)})",
    ]
    out = " ".join(para.text for p in pages for para in p.paras if para.style == "item")
    assert out.split() == words
    wrap = char_wrap(30)
    for p in pages:
        used = sum(len(wrap(para.text, para.style)) for para in p.paras)
        assert 0 < used <= 6  # the fixed budget of a page is never exceeded


def test_a_heading_is_never_the_last_line_of_a_page() -> None:
    paras = (
        Para("alpha " * 22, "item"),  # five lines of the six
        Para("Second heading", "heading"),
        Para("beta " * 10, "item"),
    )
    pages = paginate(Page("content", "checks", "Checks", paras=paras), _budget(lines=6, chars=30))
    assert len(pages) == 2
    assert pages[1].paras[0] == Para("Second heading", "heading")


def test_titles_captions_and_cells_are_cut_with_an_ellipsis() -> None:
    budget = _budget()
    long = "A very long title that does not fit on one line of a slide at all"
    cover = paginate(Page("cover", "cover", long, second="one\n" + "two " * 30), budget)[0]
    assert cover.title.endswith("…") and len(cover.title) <= 24
    assert [len(x) <= 20 for x in cover.second.split("\n")] == [True, True]
    chart = paginate(Page("content", "chart", "T", picture=_png(), caption="word " * 40), budget)[0]
    assert chart.caption.endswith("…") and len(chart.caption) <= 20
    table = Page("content", "numbers", "T", table=(("Number", "Value"), ("x" * 50, "1,234,567")))
    cells = paginate(table, budget)[0].table
    assert cells[1] == ("x" * 7 + "…", "1,2…")


def test_a_table_that_is_too_tall_continues_on_the_next_page() -> None:
    rows = (("Number", "Value"), *((f"metric {i}", str(i)) for i in range(5)))
    table = Page("content", "numbers", "Key numbers", table=rows)
    roomy = replace(_budget(), cell_chars=(20, 20, 20))
    assert len(paginate(table, roomy)) == 1  # no row limit given: one page
    tight = replace(roomy, table_rows=lambda rows: 3)  # the header and two rows fit
    pages = paginate(table, tight)
    assert [p.title for p in pages] == [f"Key numbers ({i} of 3)" for i in (1, 2, 3)]
    assert [p.table[0] for p in pages] == [("Number", "Value")] * 3  # the header again
    assert [row for p in pages for row in p.table[1:]] == list(rows[1:])  # every row, once


def test_no_number_is_left_out_of_a_pdf_when_the_page_is_small() -> None:
    writer = PdfWriter()
    writer.add_blank_page(400, 300)
    buf = io.BytesIO()
    writer.write(buf)
    checked = check_template(buf.getvalue(), fmt="pdf", sample=False)
    assert checked.normalized is not None
    metrics = [{"name": f"m{i}", "label": f"Number {i} of the model", "value": i,
                "description": "This sentence says what the number means. " * 5}
               for i in range(6)]  # fmt: skip
    job = _job("pdf", drawn=0, notes=0, template=_stored("pdf", checked.normalized),
               content={"metrics": metrics})  # fmt: skip
    data, _result = render_report(job, [], checked.normalized)
    pages = [p.extract_text() for p in PdfReader(io.BytesIO(data)).pages]
    numbers = [t for t in pages if t.startswith("Key numbers")]
    assert len(numbers) > 1 and numbers[0].startswith("Key numbers (1 of")
    for i in range(6):
        assert sum(f"Number {i} of the model" in " ".join(t.split()) for t in numbers) == 1


def test_the_budget_of_a_slide_comes_from_its_placeholders() -> None:
    prs = Presentation(io.BytesIO(builtin.builtin_pptx("light")))
    size = (int(prs.slide_width), int(prs.slide_height))
    content = budget_for(resolve_layouts(prs)["content"], size)
    # the body is 864 x 375 points at 16 points: 864 / (16 x 0.55) characters, 375 / (16 x 1.45)
    assert content.body_lines == 16
    assert len(content.wrap("x " * 400, "body")[0]) in range(90, 99)
    narrow = Presentation(io.BytesIO(builtin.sample_pptx(wide=False)))
    size43 = (int(narrow.slide_width), int(narrow.slide_height))
    assert (
        len(budget_for(resolve_layouts(narrow)["content"], size43).wrap("x " * 400, "body")[0]) < 75
    )


def test_fit_inside_never_stretches_or_cuts() -> None:
    assert fit_inside(1600, 800, 800, 800) == (800, 400)
    assert fit_inside(400, 1200, 800, 600) == (200, 600)
    assert fit_inside(100, 100, 800, 600) == (600, 600)
    assert fit_inside(0, 100, 800, 600) == (0.0, 0.0)


# ------------------------------------------------------------------------------ PowerPoint


def test_a_pptx_report_opens_again_with_its_slides_and_titles() -> None:
    job = _job()
    data, result = render_report(job, _results(job))
    assert isinstance(result, ReportResult) and result.format == "pptx"
    assert result.size_bytes == len(data)
    assert result.sha256 == "sha256:" + hashlib.sha256(data).hexdigest()
    prs = Presentation(io.BytesIO(data))
    assert len(prs.slides) == result.pages == 13
    titles = [_title(s) for s in prs.slides]
    assert titles[0] == "Weekly sales model"
    assert titles[2] == "Key numbers"
    assert titles[-5:] == [
        "Appendix", "Can you trust this?", "Method notes", "Caveats", "End of report",
    ]  # fmt: skip
    assert [s.slide_layout.name for s in prs.slides][:3] == ["MAPI Cover", "MAPI Section",
                                                             "MAPI Content"]  # fmt: skip
    assert prs.slides[-1].slide_layout.name == "MAPI Closing"
    assert "sales-mmm v3" in _slide_text(prs.slides[0]) and DATE in _slide_text(prs.slides[0])
    numbers = _slide_text(prs.slides[2])
    assert "Mape" in numbers and "14%" in numbers and "1.004" in numbers
    assert prs.core_properties.title == "Weekly sales model"
    assert prs.core_properties.created is not None
    assert prs.core_properties.created.isoformat().startswith(DATE)


@pytest.mark.parametrize("fmt", ["pptx", "pdf"])
def test_every_chart_of_the_job_is_in_the_file_as_a_picture_or_a_note(fmt: str) -> None:
    template = builtin.sample_pptx() if fmt == "pptx" else builtin.sample_backgrounds_pdf()
    job = _job(fmt, drawn=3, notes=4, template=_stored(fmt, template))
    data, result = render_report(job, _results(job), template)
    assert len(result.charts) == len(job.charts) == 7
    assert (result.drawn, result.omitted) == (3, 4)
    if fmt == "pptx":
        slides = list(Presentation(io.BytesIO(data)).slides)
        texts = [_slide_text(s) for s in slides]
        pictures = [
            sum(1 for sh in s.shapes if sh.shape_type == MSO_SHAPE_TYPE.PICTURE) for s in slides
        ]
    else:
        pages = PdfReader(io.BytesIO(data)).pages
        texts = [p.extract_text() for p in pages]
        pictures = [len(p.images) for p in pages]  # the sample backgrounds hold no picture
    assert sum(pictures) == 3 and max(pictures) == 1
    notes = [t for t in texts if NOTE_HEADING in t]
    assert len(notes) == 4
    caveats = "\n".join(t for t in texts if t.lstrip().startswith("Caveats"))
    flat = " ".join(caveats.split())
    for chart in job.charts:
        page = next(i for i, t in enumerate(texts) if chart.title in t)
        if chart.source == "image":
            assert pictures[page] == 1 and NOTE_HEADING not in texts[page]
            continue
        assert chart.reason is not None
        # a visible note with the reason on the chart's own page, and a line in Caveats
        assert NOTE_HEADING in texts[page] and pictures[page] == 0
        reason = " ".join(chart_omit_message(chart.reason).split())
        assert reason in " ".join(texts[page].split())
        assert f"{chart.title}: {reason}" in flat
    assert flat.count("Missing chart") == 4


@pytest.mark.parametrize("fmt", ["pptx", "pdf"])
def test_the_note_page_of_each_reason_a_chart_has_no_picture(fmt: str) -> None:
    reasons = list(get_args(ChartOmitReason))
    assert len(reasons) == 7
    charts = [
        {"id": f"c{i}", "title": f"Chart about {reason}", "kind": "plotly", "source": "none",
         "reason": reason}
        for i, reason in enumerate(reasons)
    ]  # fmt: skip
    job = ReportJob.model_validate({**_job(fmt, drawn=0, notes=0).model_dump(mode="json"),
                                    "charts": charts})  # fmt: skip
    data, result = render_report(job, _results(job))
    if fmt == "pptx":
        texts = [_slide_text(s) for s in Presentation(io.BytesIO(data)).slides]
    else:
        texts = [p.extract_text() for p in PdfReader(io.BytesIO(data)).pages]
    flat = [" ".join(t.split()) for t in texts]
    for reason, outcome in zip(reasons, result.charts, strict=True):
        message = chart_omit_message(reason)
        assert (outcome.drawn, outcome.reason, outcome.message) == (False, reason, message)
        page = next(t for t in flat if f"Chart about {reason}" in t and NOTE_HEADING in t)
        assert message in page


def test_a_chart_picture_is_fitted_inside_its_area() -> None:
    job = _job(drawn=2, notes=0)
    wide, tall = _png(2000, 400), _png(500, 1500)
    data, _result = render_report(job, [ChartResult(picture=wide), ChartResult(picture=tall)])
    prs = Presentation(io.BytesIO(data))
    width, height = int(prs.slide_width), int(prs.slide_height)
    x, y, w, h = DEFAULT_BOXES["content"]["body"]
    area = (x * width, y * height, (x + w) * width, (y + h) * height)
    found = []
    for slide in prs.slides:
        for shape in slide.shapes:
            if shape.shape_type != MSO_SHAPE_TYPE.PICTURE:
                continue
            found.append(shape.width / shape.height)
            assert shape.left >= area[0] - 2 and shape.top >= area[1] - 2
            assert shape.left + shape.width <= area[2] + 2
            assert shape.top + shape.height <= area[3] + 2
            assert not any((shape.crop_left, shape.crop_right, shape.crop_top, shape.crop_bottom))
            caption = next(
                s for s in slide.shapes if s.has_text_frame and "Caption of" in s.text_frame.text
            )
            assert caption.top >= shape.top + shape.height - 2  # the caption is under it
    assert found == [pytest.approx(5.0, rel=0.01), pytest.approx(1 / 3, rel=0.01)]


def test_slides_carry_the_footer_the_date_and_the_slide_number_and_no_empty_placeholder() -> None:
    job = _job(drawn=1, notes=0)
    data, _result = render_report(job, _results(job))
    for slide in Presentation(io.BytesIO(data)).slides:
        kinds = {}
        for shape in slide.placeholders:
            kinds[shape.placeholder_format.type.name] = shape
            if shape.has_text_frame:
                assert shape.text_frame.text.strip(), (slide.slide_id, shape.name)
        assert kinds["FOOTER"].text_frame.text == "Weekly sales model"
        assert kinds["DATE"].text_frame.text == DATE
        assert 'type="slidenum"' in kinds["SLIDE_NUMBER"]._element.xml


def test_long_checks_continue_on_more_slides() -> None:
    items = [_item(f"C_{i}", "warn", f"Check {i}", "It needs a look. " * 12, "data")
             for i in range(40)]  # fmt: skip
    job = _job(drawn=0, notes=0, content={"scorecard": {"overall": "warn", "items": items}})
    data, result = render_report(job, [])
    titles = [_title(s) for s in Presentation(io.BytesIO(data)).slides]
    checks = [t for t in titles if t.startswith("Can you trust this?")]
    assert len(checks) > 3 and checks[0] == f"Can you trust this? (1 of {len(checks)})"
    assert titles.index("Appendix") + 1 == titles.index(checks[0])  # all after the divider
    text = "\n".join(_slide_text(s) for s in Presentation(io.BytesIO(data)).slides)
    for i in range(40):
        assert text.count(f"Warning: Check {i}.") == 2  # with the checks and on Caveats
    assert result.pages == len(titles)


def test_a_template_with_no_fitting_layout_still_makes_a_report() -> None:
    blank = Presentation()
    for layout in list(blank.slide_layouts):
        if layout.name != "Blank":
            blank.slide_layouts.remove(layout)
    buf = io.BytesIO()
    blank.save(buf)
    checked = check_template(buf.getvalue(), fmt="pptx", sample=False)
    assert checked.normalized is not None
    job = _job(template=_stored("pptx", checked.normalized))
    data, result = render_report(job, _results(job), checked.normalized)
    slides = list(Presentation(io.BytesIO(data)).slides)
    assert len(slides) == result.pages == 13 and result.drawn == 2
    assert "Weekly sales model" in _slide_text(slides[0])
    assert "• Passed: Chains agree." in _slide_text(slides[9])
    assert {s.slide_layout.name for s in slides} == {"Blank"}


def test_a_4_by_3_template_keeps_its_shape() -> None:
    template = builtin.sample_pptx(wide=False)
    job = _job(template=_stored("pptx", template))
    data, _result = render_report(job, _results(job), template)
    prs = Presentation(io.BytesIO(data))
    assert (prs.slide_width, prs.slide_height) == builtin.STANDARD
    for slide in prs.slides:
        for shape in slide.shapes:
            assert shape.left + shape.width <= prs.slide_width
            assert shape.top + shape.height <= prs.slide_height


def test_unusual_text_does_not_break_the_file() -> None:
    odd = "Résumé <b>&amp;</b> Ελληνικά \x0b\x00 \U0001f4c8"
    job = _job(drawn=0, notes=1, content={"title": odd, "headline": odd})
    for fmt in ("pptx", "pdf"):
        data, _result = render_report(job.model_copy(update={"format": fmt}), _results(job))
        assert len(data) > 1000
    slide = Presentation(io.BytesIO(render_report(job, _results(job))[0])).slides[0]
    assert "<b>&amp;</b>" in _title(slide) and "\x0b" not in _title(slide)


# ------------------------------------------------------------------------------------ PDF


def test_a_pdf_report_opens_again_with_its_pages_and_titles() -> None:
    job = _job("pdf")
    data, result = render_report(job, _results(job))
    reader = PdfReader(io.BytesIO(data))
    assert len(reader.pages) == result.pages == 13
    assert [float(v) for v in reader.pages[0].mediabox] == [0, 0, 960, 540]  # the template's
    texts = [p.extract_text() for p in reader.pages]
    assert "Weekly sales model" in texts[0] and "sales-mmm v3" in texts[0]
    assert texts[2].startswith("Key numbers") and "14%" in texts[2]
    assert texts[8].startswith("Appendix") and texts[9].startswith("Can you trust this?")
    assert "Passed: Chains agree. All runs gave one answer." in texts[9]
    assert "Model: sales-mmm v3" in texts[-3] and "Type of model: Marketing mix" in texts[-3]
    assert texts[-1].startswith("End of report")
    assert "3 / 13" in texts[2] and "Weekly sales model" in texts[2]  # the footer
    assert reader.metadata is not None and reader.metadata.title == "Weekly sales model"
    # each page lies over its background: the cover, the content and the closing picture
    assert [len(p.images) for p in reader.pages][:2] == [1, 1]
    assert len(reader.pages[4].images) == 2  # the background and the chart


def test_a_pdf_report_takes_the_page_size_and_the_margins_of_its_template() -> None:
    writer = PdfWriter()
    writer.add_blank_page(595, 842)  # portrait A4, one page: the background of every page
    buf = io.BytesIO()
    writer.write(buf)
    checked = check_template(buf.getvalue(), fmt="pdf", sample=False)
    assert checked.normalized is not None
    margins = {"top": 20, "right": 10, "bottom": 20, "left": 30}
    job = _job("pdf", template=_stored("pdf", checked.normalized),
               pdf={"margins": margins, "text_tone": "dark"})  # fmt: skip
    data, result = render_report(job, _results(job), checked.normalized)
    reader = PdfReader(io.BytesIO(data))
    assert result.pages == len(reader.pages) >= 12
    for page in reader.pages:
        assert [float(v) for v in page.mediabox] == [0, 0, 595, 842]
    seen: list[tuple[float, float]] = []

    def visit(text: str, _cm: Any, tm: Any, _font: Any, _size: Any) -> None:
        if text.strip():
            seen.append((float(tm[4]), float(tm[5])))

    for page in reader.pages:
        page.extract_text(visitor_text=visit)
    assert seen
    assert min(x for x, _y in seen) >= 595 * 0.30 - 0.5  # nothing left of the left margin
    assert min(y for _x, y in seen) >= 842 * 0.20 - 0.5
    assert max(y for _x, y in seen) <= 842 * 0.80 + 0.5


def test_the_type_of_a_pdf_report_grows_with_its_page() -> None:
    """A background exported at one point for each pixel (1920 x 1080 points) gets text of
    the same share of the page as a 960 x 540 one, not text of half the size."""
    sizes = {}
    for width, height in ((960, 540), (1920, 1080)):
        writer = PdfWriter()
        writer.add_blank_page(width, height)
        buf = io.BytesIO()
        writer.write(buf)
        template = check_template(buf.getvalue(), fmt="pdf", sample=False).normalized
        assert template is not None
        job = _job("pdf", drawn=0, notes=0, template=_stored("pdf", template))
        data, result = render_report(job, [], template)
        found: list[float] = []
        PdfReader(io.BytesIO(data)).pages[3].extract_text(
            visitor_text=lambda t, _cm, _tm, _f, size, found=found: found.append(float(size))
        )
        sizes[width] = (max(found), result.pages)
    assert sizes[1920][0] == pytest.approx(2 * sizes[960][0], rel=0.01)
    assert sizes[1920][1] == sizes[960][1]  # the same pages, twice as large


def test_light_text_for_a_dark_template() -> None:
    job = _job("pdf", drawn=0, notes=0, template={"kind": "builtin", "name": "midnight"})
    assert pdf_options(job).text_tone == "light" and pdf_options(job).margins.left == 5
    assert pdf_options(_job("pdf")).text_tone == "dark"
    data, _result = render_report(job, [])
    stream = PdfReader(io.BytesIO(data)).pages[0].get_contents().get_data()
    assert b"0.96 0.96 0.97 rg" in stream  # near-white text on the black cover
    dark, _r = render_report(_job("pdf", drawn=0, notes=0), [])
    assert b"0.11 0.11 0.12 rg" in PdfReader(io.BytesIO(dark)).pages[0].get_contents().get_data()


def test_pdf_text_in_other_scripts_is_kept() -> None:
    title = "Μοντέλο продаж — Zoë €"  # Greek, Cyrillic, Latin
    job = _job("pdf", drawn=0, notes=0, content={"title": title})
    data, _result = render_report(job, [])
    page = PdfReader(io.BytesIO(data)).pages[0]
    assert title in page.extract_text()
    fonts = {str(f.get_object()["/BaseFont"]) for f in page["/Resources"]["/Font"].values()}
    assert any("Inter-SemiBold" in f for f in fonts)  # the bundled Unicode font, embedded


def test_a_page_background_is_chosen_by_the_number_of_template_pages() -> None:
    def marked(pages: int) -> bytes:
        return builtin.build_pdf_backgrounds(
            [lambda pdf, w, h, i=i: pdf.drawString(10, 10, f"BG{i}") for i in range(pages)]
        )

    job = _job("pdf", drawn=0, notes=0)
    for pages, expected in (
        (1, ["BG0"] * 3),
        (2, ["BG0", "BG1", "BG1"]),
        (3, ["BG0", "BG1", "BG2"]),
    ):
        template = marked(pages)
        stored = job.model_copy(
            update={
                "template": ReportJob.model_validate(
                    {**job.model_dump(mode="json"), "template": _stored("pdf", template)}
                ).template
            }
        )
        data, _result = render_report(stored, [], template)
        texts = [p.extract_text() for p in PdfReader(io.BytesIO(data)).pages]
        got = [
            next(m for m in ("BG0", "BG1", "BG2") if m in t)
            for t in (texts[0], texts[2], texts[-1])
        ]
        assert got == expected, pages


# ----------------------------------------------------------------------- the job and the file


@pytest.mark.parametrize("fmt", ["pptx", "pdf"])
def test_one_job_gives_one_file(fmt: str, monkeypatch: pytest.MonkeyPatch) -> None:
    job = _job(fmt)
    first, result = render_report(job, _results(job))
    real = time.time
    monkeypatch.setattr(time, "time", lambda: real() + 400 * 86_400)  # another day, another year
    builtin.builtin_pptx.cache_clear()
    builtin.builtin_pdf.cache_clear()
    second, again = render_report(_job(fmt), _results(job))
    assert first == second and result == again
    other, _r = render_report(_job(fmt, content={"title": "Another title"}), _results(job))
    assert other != first


def test_a_stored_template_must_be_the_file_the_job_names() -> None:
    template = builtin.sample_pptx()
    job = _job(template=_stored("pptx", template))
    with pytest.raises(MapiError) as missing:
        render_report(job, _results(job), None)
    assert missing.value.code is ErrorCode.SCHEMA_INVALID
    with pytest.raises(MapiError) as changed:
        render_report(job, _results(job), builtin.sample_pptx(wide=False))
    assert "sha_mismatch" in changed.value.detail


def test_a_stored_template_goes_through_stage_1_before_a_library_opens_it(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from test_report_corpus import pptx as minimal

    bad = minimal({"ppt/vbaProject.bin": b"x"})
    job = _job(template=_stored("pptx", bad))

    def never(*_a: Any, **_k: Any) -> Any:
        raise AssertionError("python-pptx opened a refused template")

    monkeypatch.setattr("pptx.Presentation", never)
    with pytest.raises(MapiError) as refused:
        render_report(job, _results(job), bad)
    assert "macro_project" in refused.value.detail


def test_a_report_over_the_size_limit_is_refused(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(render_mod, "MAX_REPORT_BYTES", 10_000)
    job = _job()
    with pytest.raises(MapiError) as too_big:
        render_report(job, _results(job))
    assert too_big.value.code is ErrorCode.PAYLOAD_TOO_LARGE


def test_a_pdf_background_is_stored_once_however_many_pages_use_it() -> None:
    few = _job("pdf", drawn=0, notes=0)
    many = _job("pdf", drawn=0, notes=20)
    small, _a = render_report(few, [])
    large, result = render_report(many, _results(many))
    assert result.pages >= 25
    assert len(large) - len(small) < 80_000  # twenty more pages of text, no picture copied
