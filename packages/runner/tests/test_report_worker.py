"""The ``report`` and ``template_check`` run kinds through the real ``mapi-runner`` process:
the job documents, the input names, the output names and the dispatch in ``worker/kinds.py``.
"""

from __future__ import annotations

import base64
import hashlib
import io
import json
from pathlib import Path
from typing import Any

import pyarrow as pa
import pytest
from mapi_runner.outputs import content_type_for
from mapi_runner.reports import builtin
from mapi_runner.reports.check import check_template
from mapi_spec.errors import ErrorCode
from mapi_spec.executor import RunKind
from mapi_spec.jobs import parse_job
from mapi_spec.reports import (
    REPORT_RESULT_OUTPUT,
    TEMPLATE_INSPECTION_OUTPUT,
    ReportJob,
    ReportResult,
    TemplateInspection,
)
from mapi_spec.run import ErrorPayload, RunnerExit
from PIL import Image
from pptx import Presentation
from pptx.enum.shapes import MSO_SHAPE_TYPE
from pypdf import PdfReader
from runner_helpers import make_run, run_supervisor
from test_report_corpus import MACRO_PRESENTATION, content_types
from test_report_corpus import pptx as minimal_package

pytest.importorskip("vl_convert", reason="vl-convert-python is not installed")

DOCS = Path(__file__).resolve().parents[3] / "docs" / "assets" / "report-templates"
GENERATED = "2026-10-15T09:40:00Z"
ROWS = [{"t": i, "y": float(i * i)} for i in range(10)]


def _arrow() -> bytes:
    table = pa.Table.from_pylist(ROWS)
    sink = io.BytesIO()
    with pa.ipc.new_stream(sink, table.schema) as writer:
        writer.write_table(table)
    return sink.getvalue()


def _png() -> bytes:
    out = io.BytesIO()
    Image.new("RGBA", (800, 400), (213, 94, 0, 255)).save(out, format="PNG")
    return out.getvalue()


def _plot(plot_id: str, datasets: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": plot_id,
        "title": "Forecast",
        "kind": "vega-lite",
        "schema_version": "v5",
        "spec": {
            "mark": "line",
            "data": {"name": "fan"},
            "encoding": {"x": {"field": "t", "type": "quantitative"},
                         "y": {"field": "y", "type": "quantitative"}},
        },
        "datasets": datasets,
        "provenance": {"recipe": "core.ppc_fan@1.0.0", "generated_at": GENERATED},
    }  # fmt: skip


PLOTS = [
    _plot("pinned", {"fan": {"kind": "data_ref", "path": "plotdata.0", "format": "arrow"}}),
    _plot("inline", {"fan": {"kind": "inline_arrow",
                             "data": base64.b64encode(_arrow()).decode()}}),
]  # fmt: skip


def _report(fmt: str, template: dict[str, Any]) -> dict[str, Any]:
    return {
        "kind": "report",
        "format": fmt,
        "template": template,
        "content": {"title": "Weekly sales model", "model_ref": "sales-mmm v3",
                    "date": "2026-11-21"},
        "charts": [
            {"id": "pinned", "title": "Forecast from pinned data", "kind": "vega-lite",
             "source": "spec", "data_inputs": 1},
            {"id": "inline", "title": "Forecast from inline data", "kind": "vega-lite",
             "source": "spec"},
            {"id": "attached", "title": "Map", "kind": "plotly", "source": "image"},
            {"id": "lost", "title": "Lost picture", "kind": "plotly", "source": "image"},
            {"id": "told", "title": "Network", "kind": "plotly", "source": "none",
             "reason": "no_image"},
        ],
    }  # fmt: skip


def _inputs(gcs: Any, job: dict[str, Any], **extra: bytes) -> dict[str, tuple[str, str]]:
    runs = gcs.buckets.runs
    blobs = {"plots": json.dumps(PLOTS).encode(), "chart.0.plotdata.0": _arrow(),
             "chart.2.png": _png(), **extra}  # fmt: skip
    names = ReportJob.model_validate(job).input_names()
    assert set(blobs) <= set(names)  # "chart.3.png" is named by the job and never stored
    out = {}
    for name, data in blobs.items():
        key = f"t/default/report-inputs/{name}"
        gcs.put(runs, key, data)
        out[name] = (runs, key)
    return out


def test_a_report_run_writes_a_powerpoint_file_and_its_result(gcs: Any) -> None:
    job = _report("pptx", {"kind": "builtin", "name": "light"})
    parsed = parse_job(RunKind.REPORT, dict(job))
    assert isinstance(parsed, ReportJob)
    assert parsed.input_names() == ["plots", "chart.0.plotdata.0", "chart.2.png", "chart.3.png"]
    result = run_supervisor(make_run(gcs, RunKind.REPORT, job, inputs=_inputs(gcs, job)))
    assert result.code == RunnerExit.OK, result.stderr[-2000:]
    objects = result.manifest().objects
    assert {"report/report.pptx", REPORT_RESULT_OUTPUT} <= set(objects)
    # the supervisor names the type of the file from its extension (never the worker)
    assert objects["report/report.pptx"].content_type == content_type_for("x.pptx")
    assert content_type_for("x.pptx").endswith("presentationml.presentation")
    assert content_type_for("report.PDF") == "application/pdf"
    assert content_type_for("x.zarr.zip") == "application/zip"  # as before
    assert content_type_for("blob") == "application/octet-stream"
    doc = ReportResult.model_validate_json(result.output(REPORT_RESULT_OUTPUT))
    data = result.output("report/report.pptx")
    assert doc.sha256 == "sha256:" + hashlib.sha256(data).hexdigest()
    assert [(c.id, c.drawn, c.reason) for c in doc.charts] == [
        ("pinned", True, None),
        ("inline", True, None),
        ("attached", True, None),
        ("lost", False, "no_image"),
        ("told", False, "no_image"),
    ]
    slides = list(Presentation(io.BytesIO(data)).slides)
    assert len(slides) == doc.pages == 11
    assert slides[0].shapes.title is not None
    assert slides[0].shapes.title.text == "Weekly sales model"
    pictures = sum(1 for s in slides for sh in s.shapes if sh.shape_type == MSO_SHAPE_TYPE.PICTURE)
    assert pictures == 3
    notes = [e.payload for e in result.of("warning") if "REPORT_CHART_OMITTED" in str(e.payload)]
    assert len(notes) == 2  # one for each chart that became a note


def test_a_report_run_writes_a_pdf_file_on_a_stored_template(gcs: Any) -> None:
    checked = check_template((DOCS / "sample-backgrounds.pdf").read_bytes(), fmt="pdf")
    assert checked.normalized is not None
    template = {"kind": "stored", "template_id": "rtp_01jbz3q2x8m9v7k5h4g3f2e1d1",
                "format": "pdf", "sha256": checked.inspection.normalized_sha256}  # fmt: skip
    job = _report("pdf", template)
    inputs = _inputs(gcs, job, template=checked.normalized)
    result = run_supervisor(make_run(gcs, RunKind.REPORT, job, inputs=inputs))
    assert result.code == RunnerExit.OK, result.stderr[-2000:]
    doc = ReportResult.model_validate_json(result.output(REPORT_RESULT_OUTPUT))
    reader = PdfReader(io.BytesIO(result.output("report/report.pdf")))
    assert len(reader.pages) == doc.pages == 11 and (doc.drawn, doc.omitted) == (3, 2)
    assert "Weekly sales model" in reader.pages[0].extract_text()
    assert sum(len(p.images) for p in reader.pages) == 3


def test_a_report_run_draws_the_narrative_of_its_job(gcs: Any) -> None:
    """v0.24: the job's narrative through the real runner process: the summary page, the
    finding as the title of a chart page, the order, and a chart left out by choice (which
    the run does not draw and the result names)."""
    job = _report("pptx", {"kind": "builtin", "name": "light"})
    job["content"]["narrative"] = {
        "summary": ["Sales follow the season, and the forecast holds for the next quarter."],
        "chart_notes": [
            {"chart_id": "inline", "finding": "The forecast follows the season",
             "so_what": "Plan stock for the peak weeks."},
        ],
        "order": ["inline", "told"],
        "leave_out": ["attached", "lost"],
        "recommendations": ["Fit the model again when the next quarter of data is in."],
        "source": "assistant",
    }  # fmt: skip
    parsed = parse_job(RunKind.REPORT, dict(job))
    assert isinstance(parsed, ReportJob) and parsed.content.narrative is not None
    result = run_supervisor(make_run(gcs, RunKind.REPORT, job, inputs=_inputs(gcs, job)))
    assert result.code == RunnerExit.OK, result.stderr[-2000:]
    doc = ReportResult.model_validate_json(result.output(REPORT_RESULT_OUTPUT))
    # the result keeps the order of the job: every chart is drawn, a note, or left out
    assert [(c.id, c.drawn, c.reason) for c in doc.charts] == [
        ("pinned", True, None),
        ("inline", True, None),
        ("attached", False, "left_out"),
        ("lost", False, "left_out"),
        ("told", False, "no_image"),
    ]
    assert (doc.drawn, doc.omitted, doc.left_out) == (2, 1, 2)
    slides = list(Presentation(io.BytesIO(result.output("report/report.pptx"))).slides)
    titles = [s.shapes.title.text for s in slides if s.shapes.title is not None]
    assert len(slides) == doc.pages == 11
    assert (titles[0], titles[2]) == ("Weekly sales model", "Summary")
    assert titles[3:6] == [
        "The forecast follows the season", "Network", "Forecast from pinned data",
    ]  # fmt: skip
    assert titles[6:] == [
        "What to do next", "Appendix", "Method notes", "Caveats", "End of report",
    ]  # fmt: skip
    text = "\n".join(sh.text_frame.text for s in slides for sh in s.shapes if sh.has_text_frame)
    assert "Written with an AI model. Check the numbers against the pages that follow." in text
    assert "Plan stock for the peak weeks." in text
    assert "Charts left out of this report by choice" in text
    pictures = sum(1 for s in slides for sh in s.shapes if sh.shape_type == MSO_SHAPE_TYPE.PICTURE)
    assert pictures == 2
    # the picture nobody stored ("lost") is left out, so the run has nothing to say about it
    notes = [e.payload for e in result.of("warning") if "REPORT_CHART_OMITTED" in str(e.payload)]
    assert len(notes) == 1


def test_a_report_run_refuses_a_template_that_is_not_the_stored_one(gcs: Any) -> None:
    template = {"kind": "stored", "template_id": "rtp_01jbz3q2x8m9v7k5h4g3f2e1d1",
                "format": "pptx", "sha256": "sha256:" + "0" * 64}  # fmt: skip
    job = _report("pptx", template)
    inputs = _inputs(gcs, job, template=builtin.sample_pptx())
    result = run_supervisor(make_run(gcs, RunKind.REPORT, job, inputs=inputs))
    assert result.code == RunnerExit.USER_ERROR
    err = ErrorPayload.model_validate(result.of("error")[0].payload)
    # the supervisor never trusts the worker's own code; it names it in the message
    assert err.code is ErrorCode.USER_CODE_ERROR and "SCHEMA_INVALID" in err.message
    assert "sha_mismatch" in err.model_dump_json()


def _check(gcs: Any, data: bytes, fmt: str, **spec: Any) -> Any:
    runs = gcs.buckets.runs
    key = f"t/default/quarantine/upload.{fmt}"
    gcs.put(runs, key, data)
    job = {
        "kind": "template_check",
        "template_id": "rtp_01jbz3q2x8m9v7k5h4g3f2e1d1",
        "format": fmt,
        "expected_sha256": "sha256:" + hashlib.sha256(data).hexdigest(),
        **spec,
    }
    return run_supervisor(
        make_run(gcs, RunKind.TEMPLATE_CHECK, job, inputs={"template": (runs, key)})
    )


def test_a_template_check_run_accepts_the_sample_template(gcs: Any) -> None:
    upload = (DOCS / "sample.pptx").read_bytes()
    result = _check(gcs, upload, "pptx")
    assert result.code == RunnerExit.OK, result.stderr[-2000:]
    doc = TemplateInspection.model_validate_json(result.output(TEMPLATE_INSPECTION_OUTPUT))
    assert doc.ok and doc.problems == [] and doc.warnings == []
    assert doc.normalized == "template/template.pptx" and doc.sample == "template/sample.pptx"
    assert {doc.normalized, doc.sample, TEMPLATE_INSPECTION_OUTPUT} <= set(
        result.manifest().objects
    )
    copy = result.output("template/template.pptx")
    assert doc.normalized_sha256 == "sha256:" + hashlib.sha256(copy).hexdigest()
    assert len(Presentation(io.BytesIO(result.output("template/sample.pptx"))).slides) == 11


def test_a_template_check_run_accepts_a_pdf_and_places_its_sample(gcs: Any) -> None:
    upload = (DOCS / "sample-backgrounds.pdf").read_bytes()
    result = _check(gcs, upload, "pdf",
                    pdf={"margins": {"left": 25}, "text_tone": "light"})  # fmt: skip
    assert result.code == RunnerExit.OK, result.stderr[-2000:]
    doc = TemplateInspection.model_validate_json(result.output(TEMPLATE_INSPECTION_OUTPUT))
    assert doc.ok and doc.pages == 3
    sample = PdfReader(io.BytesIO(result.output("template/sample.pdf")))
    assert len(sample.pages) == 11
    assert b"0.96 0.96 0.97 rg" in sample.pages[0].get_contents().get_data()  # light text


def test_a_refused_template_is_a_successful_run_with_its_problems(gcs: Any) -> None:
    macro = minimal_package(types=content_types(MACRO_PRESENTATION))
    result = _check(gcs, macro, "pptx")
    assert result.code == RunnerExit.OK, result.stderr[-2000:]
    doc = TemplateInspection.model_validate_json(result.output(TEMPLATE_INSPECTION_OUTPUT))
    assert not doc.ok and [p.code for p in doc.problems] == ["macro_enabled"]
    assert "with macros" in doc.problems[0].message
    assert set(result.manifest().objects) == {TEMPLATE_INSPECTION_OUTPUT}  # no copy, no sample


def test_a_template_check_run_notices_a_changed_upload(gcs: Any) -> None:
    upload = (DOCS / "sample.pptx").read_bytes()
    result = _check(gcs, upload, "pptx", expected_sha256="sha256:" + "0" * 64)
    assert result.code == RunnerExit.OK, result.stderr[-2000:]
    doc = TemplateInspection.model_validate_json(result.output(TEMPLATE_INSPECTION_OUTPUT))
    assert [p.code for p in doc.problems] == ["sha_mismatch"]
