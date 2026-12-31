"""v0.24 report narrative: its rules, where it travels (content, job, export request), and
that a report without one is what it was (same JSON; the request hash differs only through
the renderer version)."""

from __future__ import annotations

from typing import Any

import pytest
from mapi_spec.errors import MapiError
from mapi_spec.jobs import parse_job
from mapi_spec.reports import (
    MAX_REPORT_CHARTS,
    MAX_REPORT_NARRATIVE_POINTS,
    REPORT_RENDERER_VERSION,
    ReportContent,
    ReportExportRequest,
    ReportJob,
    ReportNarrative,
    report_request_hash,
)
from mapi_spec.run import RunKind
from pydantic import ValidationError

pytestmark = pytest.mark.unit

CONTENT: dict[str, Any] = {
    "title": "Weekly sales model",
    "model_ref": "sales-mmm v3",
    "data_description": "Weekly sales, 2023 to 2025, 12 regions",
    "date": "2026-11-21",
}
REPORT: dict[str, Any] = {
    "kind": "report",
    "format": "pptx",
    "template": {"kind": "builtin", "name": "light"},
    "content": CONTENT,
    "charts": [
        {"id": "core.ppc_fan", "title": "Forecast", "kind": "vega-lite", "source": "spec",
         "data_inputs": 2},
        {"id": "sci.map", "title": "Map", "kind": "plotly", "source": "image"},
        {"id": "net.graph", "title": "Network", "kind": "plotly", "source": "none",
         "reason": "no_image"},
    ],
}  # fmt: skip
NARRATIVE: dict[str, Any] = {
    "audience": "business",
    "length": "executive",
    "summary": ["Sales grew 4% last quarter.", "The checks passed."],
    "chart_notes": [
        {"chart_id": "core.ppc_fan", "finding": "Sales keep growing", "so_what": "Plan stock."},
        {"chart_id": "sci.map", "finding": "The north sells most"},
    ],
    "order": ["sci.map", "core.ppc_fan"],
    "leave_out": ["net.graph"],
    "recommendations": ["Keep the TV budget."],
    "source": "assistant",
}

# report_request_hash(parse_job(REPORT), {"plots": "gen:1"}) at 0446ab7f (v0.23), where the
# renderer version was "0.23.0": measured on that code, kept here as a fixed value
V023_HASH = "sha256:902a0eee2908ff02c0c89118cc1b37cbe3de3a4e952b65601fcc240ae35740da"


# ------------------------------------------------------------------------------------- rules


def test_a_narrative_has_the_fields_of_the_design() -> None:
    assert set(ReportNarrative.model_fields) == {
        "audience",
        "length",
        "summary",
        "chart_notes",
        "order",
        "leave_out",
        "recommendations",
        "source",
    }
    n = ReportNarrative.model_validate(NARRATIVE)
    assert n.chart_ids() == {"core.ppc_fan", "sci.map", "net.graph"}
    assert n.chart_notes[1].so_what is None
    empty = ReportNarrative(source="template")
    assert (empty.audience, empty.length) == ("business", "full")
    assert empty.summary == [] and empty.chart_ids() == set()


@pytest.mark.parametrize(
    "change",
    [
        {"summary": ["x"] * (MAX_REPORT_NARRATIVE_POINTS + 1)},
        {"recommendations": ["x"] * (MAX_REPORT_NARRATIVE_POINTS + 1)},
        {"summary": [""]},
        {"summary": ["\u200b"]},  # nothing is left after cleaning
        {"recommendations": [3]},
        {"chart_notes": [{"chart_id": "a", "finding": ""}]},
        {"chart_notes": [{"chart_id": "a b", "finding": "x"}]},
        {"chart_notes": [{"chart_id": "a", "finding": "x", "so_what": "y", "url": "http://x"}]},
        {
            "chart_notes": [
                {"chart_id": f"c{i}", "finding": "x"} for i in range(MAX_REPORT_CHARTS + 1)
            ]
        },
        {"order": [f"c{i}" for i in range(MAX_REPORT_CHARTS + 1)]},
        {"leave_out": ["../etc"]},
        {"audience": "everyone"},
        {"length": "long"},
        {"source": "google"},
        {"source": None},
        {"html": "<b>x</b>"},
    ],
    ids=lambda c: next(iter(c)),
)
def test_a_narrative_outside_its_limits_is_refused(change: dict[str, Any]) -> None:
    with pytest.raises(ValidationError):
        ReportNarrative.model_validate({**NARRATIVE, **change})


def test_a_narrative_needs_to_say_who_wrote_it() -> None:
    with pytest.raises(ValidationError):
        ReportNarrative.model_validate({k: v for k, v in NARRATIVE.items() if k != "source"})


@pytest.mark.parametrize(
    ("change", "message"),
    [
        (
            {"chart_notes": [{"chart_id": "a", "finding": "x"}, {"chart_id": "a", "finding": "y"}]},
            "chart_notes names each chart at most once",
        ),
        ({"order": ["a", "b", "a"], "leave_out": []}, "order names each chart at most once"),
        ({"order": [], "leave_out": ["a", "a"]}, "leave_out names each chart at most once"),
        ({"order": ["a"], "leave_out": ["a"]}, "not in both"),
    ],
    ids=["chart_notes", "order", "leave_out", "order_and_leave_out"],
)
def test_each_list_names_a_chart_at_most_once(change: dict[str, Any], message: str) -> None:
    with pytest.raises(ValidationError, match=message):
        ReportNarrative.model_validate({**NARRATIVE, **change})


def test_every_text_is_cut_to_its_limit_and_cleaned() -> None:
    n = ReportNarrative.model_validate(
        {
            **NARRATIVE,
            "summary": ["a" * 1000, "Sales\u202e grew\x00"],
            "recommendations": ["b" * 1000],
            "chart_notes": [{"chart_id": "a", "finding": "c" * 1000, "so_what": "d" * 1000}],
            "order": [],
            "leave_out": [],
        }
    )
    assert [len(s) for s in n.summary] == [400, 10] and n.summary[1] == "Sales grew"
    assert len(n.recommendations[0]) == 400
    assert len(n.chart_notes[0].finding) == 200
    assert n.chart_notes[0].so_what is not None and len(n.chart_notes[0].so_what) == 400


# ------------------------------------------------------------------- where a narrative travels


def test_a_content_without_a_narrative_is_the_document_it_was() -> None:
    content = ReportContent.model_validate(CONTENT)
    assert content.narrative is None
    assert "narrative" not in content.model_dump(mode="json")
    assert "narrative" not in content.model_dump_json()
    told = ReportContent.model_validate({**CONTENT, "narrative": NARRATIVE})
    assert told.narrative is not None and told.narrative.source == "assistant"
    assert told.model_dump(mode="json")["narrative"]["order"] == ["sci.map", "core.ppc_fan"]
    assert ReportContent.model_validate_json(told.model_dump_json()) == told


def test_a_job_carries_the_narrative_and_refuses_charts_it_does_not_have() -> None:
    job = parse_job(RunKind.REPORT, {**REPORT, "content": {**CONTENT, "narrative": NARRATIVE}})
    assert isinstance(job, ReportJob) and job.content.narrative is not None
    assert parse_job(RunKind.REPORT, job.model_dump(mode="json")) == job
    for field, value in (
        ("order", ["not.a.chart"]),
        ("leave_out", ["not.a.chart"]),
        ("chart_notes", [{"chart_id": "not.a.chart", "finding": "x"}]),
    ):
        bad = {**NARRATIVE, "order": [], "leave_out": [], "chart_notes": [], field: value}
        doc = {**REPORT, "content": {**CONTENT, "narrative": bad}}
        with pytest.raises(ValidationError, match="not in the report"):
            ReportJob.model_validate(doc)
        with pytest.raises(MapiError):  # the runner's strict parse refuses it too
            parse_job(RunKind.REPORT, doc)


def test_an_export_request_carries_the_narrative_the_person_read() -> None:
    plain = ReportExportRequest.model_validate({"format": "pptx"})
    assert plain.narrative is None
    assert plain.model_dump(mode="json") == {
        "format": "pptx",
        "template": {"kind": "builtin", "name": "light"},
        "images": [],
    }
    req = ReportExportRequest.model_validate({"format": "pdf", "narrative": NARRATIVE})
    assert req.narrative is not None and req.narrative.leave_out == ["net.graph"]
    with pytest.raises(ValidationError):
        ReportExportRequest.model_validate(
            {"format": "pdf", "narrative": {**NARRATIVE, "order": ["a", "a"], "leave_out": []}}
        )


# -------------------------------------------------------------------------------------- hash


def test_the_renderer_version_changed_with_the_narrative() -> None:
    assert REPORT_RENDERER_VERSION == "0.24.1"  # .1: the look of cards and tiles


def test_a_job_without_a_narrative_hashes_as_before_but_for_the_version() -> None:
    job = parse_job(RunKind.REPORT, REPORT)
    assert isinstance(job, ReportJob)
    inputs = {"plots": "gen:1"}
    # the job document is unchanged: with the old version the hash is the v0.23 hash
    assert report_request_hash(job, inputs, renderer_version="0.23.0") == V023_HASH
    # and the new version is the only reason an old export is not reused
    assert report_request_hash(job, inputs) != V023_HASH


def test_the_hash_covers_the_narrative() -> None:
    inputs = {"plots": "gen:1"}
    plain = ReportJob.model_validate(REPORT)
    told = ReportJob.model_validate({**REPORT, "content": {**CONTENT, "narrative": NARRATIVE}})
    other = {**NARRATIVE, "summary": ["Sales fell."]}
    retold = ReportJob.model_validate({**REPORT, "content": {**CONTENT, "narrative": other}})
    by_template = {**NARRATIVE, "source": "template"}
    resourced = ReportJob.model_validate(
        {**REPORT, "content": {**CONTENT, "narrative": by_template}}
    )
    hashes = {report_request_hash(j, inputs) for j in (plain, told, retold, resourced)}
    assert len(hashes) == 4
    assert report_request_hash(told, inputs) == report_request_hash(
        ReportJob.model_validate(told.model_dump(mode="json")), inputs
    )


# ------------------------------------------------------------- the charts a narrative leaves out


def test_left_out_is_a_reason_of_a_result_and_never_of_a_job() -> None:
    """A chart the narrative leaves out is named in the result with ``left_out``. The result
    knows every reason a chart is a note, plus that one; a job never gives it (a chart of a
    job is drawn, attached, or a note with the reason it has no picture)."""
    from typing import get_args

    from mapi_spec.reports import (
        CHART_LEFT_OUT_MESSAGE,
        CHART_OMIT_MESSAGES,
        ChartOmitReason,
        ChartOutcomeReason,
        ReportChart,
        ReportChartOutcome,
    )

    assert get_args(ChartOutcomeReason) == (*get_args(ChartOmitReason), "left_out")
    assert "left_out" not in CHART_OMIT_MESSAGES
    outcome = ReportChartOutcome(
        id="net.graph", title="Network", drawn=False, reason="left_out",
        message=CHART_LEFT_OUT_MESSAGE,
    )  # fmt: skip
    assert outcome.reason == "left_out" and "by choice" in CHART_LEFT_OUT_MESSAGE
    for reason in get_args(ChartOmitReason):  # what a run of before v0.24 wrote still parses
        ReportChartOutcome(id="a", title="A", drawn=False, reason=reason)
    with pytest.raises(ValidationError):
        ReportChartOutcome(id="a", title="A", drawn=True, reason="left_out")
    chart = {"id": "a", "title": "A", "kind": "plotly", "source": "none", "reason": "left_out"}
    with pytest.raises(ValidationError):
        ReportChart.model_validate(chart)
    with pytest.raises(ValidationError):
        ReportJob.model_validate({**REPORT, "charts": [chart]})


def test_a_result_counts_notes_and_charts_left_out_apart() -> None:
    from mapi_spec.reports import ReportResult

    result = ReportResult.model_validate(
        {
            "format": "pptx", "pages": 9, "size_bytes": 10, "sha256": "sha256:" + "ab" * 32,
            "charts": [
                {"id": "a", "title": "A", "drawn": True},
                {"id": "b", "title": "B", "drawn": False, "reason": "no_image"},
                {"id": "c", "title": "C", "drawn": False, "reason": "render_failed"},
                {"id": "d", "title": "D", "drawn": False, "reason": "left_out"},
            ],
        }
    )  # fmt: skip
    # a note is a page with a reason; a chart left out by choice is neither drawn nor a note
    assert (result.drawn, result.omitted, result.left_out) == (1, 2, 1)
    assert result.drawn + result.omitted + result.left_out == len(result.charts)


def test_the_words_a_report_adds_for_a_narrative_are_fixed() -> None:
    from mapi_spec.reports import LAYOUT_NAMES, NARRATIVE_AI_NOTICE, SUMMARY_LAYOUT_NAME

    assert NARRATIVE_AI_NOTICE == (
        "Written with an AI model. Check the numbers against the pages that follow."
    )
    # the summary layout is optional: it is not one of the four a template is checked for
    assert SUMMARY_LAYOUT_NAME == "MAPI Summary"
    assert SUMMARY_LAYOUT_NAME not in LAYOUT_NAMES.values() and len(LAYOUT_NAMES) == 4
