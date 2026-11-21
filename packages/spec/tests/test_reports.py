"""v0.23 report export contracts: the two run kinds, their job documents, the template check
vocabulary, the built-in template registry and the request hash."""

from __future__ import annotations

from typing import Any, get_args

import pytest
from mapi_spec.errors import ErrorCode, MapiError
from mapi_spec.executor import PLUGIN_KINDS, RUN_KIND_MAX_LEN, RunKind
from mapi_spec.jobs import (
    INPUT_PLOTS,
    PluginInspectJob,
    RenderJob,
    ReportJob,
    TemplateCheckJob,
    parse_job,
)
from mapi_spec.quotas import PriorityClass, default_priority
from mapi_spec.reports import (
    BUILTIN_TEMPLATE_NAMES,
    BUILTIN_TEMPLATES,
    CHART_OMIT_MESSAGES,
    LAYOUT_NAMES,
    MAX_REPORT_CHARTS,
    MAX_REPORT_INPUTS,
    MAX_REPORT_JOB_BYTES,
    REPORT_PLOTS_INPUT,
    REPORT_RENDERER_VERSION,
    REPORT_RESULT_OUTPUT,
    TEMPLATE_INPUT,
    TEMPLATE_INSPECTION_OUTPUT,
    TEMPLATE_REFUSALS,
    ChartOmitReason,
    PdfMargins,
    ReportResult,
    TemplateCheck,
    TemplateInspection,
    TemplateLimits,
    TemplateProblem,
    builtin_template,
    chart_omit_message,
    report_chart_data_input,
    report_chart_image_input,
    report_output,
    report_request_hash,
    template_normalized_output,
    template_refusal,
    template_sample_output,
)
from pydantic import ValidationError

pytestmark = pytest.mark.unit

SHA = "sha256:" + "ab" * 32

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

CHECK: dict[str, Any] = {
    "kind": "template_check",
    "template_id": "rtp_01jbz3q2x8m9v7k5h4g3f2e1d1",
    "format": "pptx",
    "expected_sha256": SHA,
}


# ------------------------------------------------------------------------------ run kinds


def test_report_run_kinds() -> None:
    assert RunKind.TEMPLATE_CHECK.value == "template_check"
    assert RunKind.REPORT.value == "report"
    for kind in (RunKind.TEMPLATE_CHECK, RunKind.REPORT):
        assert len(kind.value) <= RUN_KIND_MAX_LEN
        assert not kind.is_parent
        assert kind not in PLUGIN_KINDS  # D5: an ordinary sandboxed run, not an untrusted one


def test_both_kinds_are_interactive() -> None:
    assert default_priority(RunKind.REPORT) is PriorityClass.INTERACTIVE
    assert default_priority("template_check") is PriorityClass.INTERACTIVE


@pytest.mark.parametrize(
    ("kind", "cls"),
    [
        (RunKind.SCORE, PriorityClass.INTERACTIVE),
        (RunKind.RENDER, PriorityClass.INTERACTIVE),
        (RunKind.INSPECT, PriorityClass.INTERACTIVE),
        (RunKind.FIT, PriorityClass.BATCH),
        (RunKind.INGEST, PriorityClass.BATCH),
        (RunKind.PLUGIN_INSPECT, PriorityClass.BATCH),
        (RunKind.GOVERNANCE, PriorityClass.BATCH),
    ],
)
def test_default_priority_of_the_existing_kinds_is_unchanged(
    kind: RunKind, cls: PriorityClass
) -> None:
    assert default_priority(kind) is cls


# ------------------------------------------------------------------------------ parse_job


def test_parse_job_report() -> None:
    job = parse_job(RunKind.REPORT, dict(REPORT))
    assert isinstance(job, ReportJob)
    assert job.format == "pptx" and job.template.kind == "builtin"
    assert job.pdf is None
    assert [c.source for c in job.charts] == ["spec", "image", "none"]
    # the plot documents are a run input (as for a render run), not a part of the job
    assert REPORT_PLOTS_INPUT == INPUT_PLOTS == "plots"
    assert job.input_names() == [
        "plots",
        report_chart_data_input(0, 0),
        report_chart_data_input(0, 1),
        report_chart_image_input(1),
    ]
    assert "plot" not in ReportJob.model_json_schema()["$defs"]["ReportChart"]["properties"]


def test_parse_job_template_check() -> None:
    job = parse_job(RunKind.TEMPLATE_CHECK, dict(CHECK))
    assert isinstance(job, TemplateCheckJob)
    assert job.limits == TemplateLimits()
    assert job.limits.max_bytes == 20 * 1024**2
    assert job.limits.max_uncompressed == 100 * 1024**2
    assert job.limits.max_member == 30 * 1024**2
    assert job.limits.max_members == 1000 and job.limits.max_ratio == 100
    assert job.limits.max_xml_part == 8 * 1024**2
    assert job.limits.max_image_pixels == 40_000_000
    assert job.limits.max_pdf_pages == 10
    assert job.pdf.margins == PdfMargins() and job.pdf.margins.top == 10
    assert job.pdf.text_tone == "dark" and job.sample


def test_parse_job_of_the_existing_kinds_is_unchanged() -> None:
    render = parse_job(RunKind.RENDER, {"plots": ["a"], "format": "pdf"})
    assert isinstance(render, RenderJob) and render.format == "pdf" and render.scale == 2.0
    with pytest.raises(NotImplementedError):
        parse_job(RunKind.SWEEP, {})
    inspect = parse_job(
        RunKind.PLUGIN_INSPECT,
        {"kind": "plugin_inspect", "plugin_version_id": "plv_01jbz3q2x8m9v7k5h4g3f2e1d1",
         "namespace": "t_k3vq7m_acme", "dist_name": "t-k3vq7m-acme", "version": "0.1.0",
         "expected_sha256": SHA},
    )  # fmt: skip
    assert isinstance(inspect, PluginInspectJob)


def _chart(**kw: Any) -> dict[str, Any]:
    return {"id": "c", "title": "C", "kind": "vega-lite", "source": "spec", **kw}


@pytest.mark.parametrize(
    ("kind", "spec"),
    [
        (RunKind.REPORT, {**REPORT, "format": "docx"}),
        (RunKind.REPORT, {**REPORT, "extra": 1}),
        (RunKind.REPORT, {**REPORT, "template": {"kind": "builtin", "name": "neon"}}),
        # a stored template is used for its own format only
        (RunKind.REPORT, {**REPORT, "template": {"kind": "stored", "template_id": "rtp_1",
                                                 "format": "pdf", "sha256": SHA}}),
        # the plot document is a run input, never a part of the job
        (RunKind.REPORT, {**REPORT, "charts": [_chart(plot={"id": "c"})]}),
        # an omitted chart needs its reason; only a drawn chart has a reason-free entry
        (RunKind.REPORT, {**REPORT, "charts": [_chart(source="none")]}),
        (RunKind.REPORT, {**REPORT, "charts": [_chart(reason="unsafe")]}),
        # only a chart drawn from a plot has pinned data
        (RunKind.REPORT, {**REPORT, "charts": [_chart(source="image", data_inputs=1)]}),
        (RunKind.REPORT, {**REPORT, "charts": [_chart(data_inputs=65)]}),
        (RunKind.REPORT, {**REPORT, "charts": [_chart(), _chart()]}),  # duplicate id
        (RunKind.REPORT, {**REPORT, "charts": [_chart(id=f"c{i}") for i in range(25)]}),
        # every number of the job is shown: more than the page holds is refused, not cut
        (RunKind.REPORT, {**REPORT, "content": {**CONTENT, "metrics": [
            {"name": f"m{i}", "value": 1.0} for i in range(7)]}}),
        (RunKind.REPORT, {**REPORT, "pdf": {"margins": {"top": 60}}}),
        (RunKind.REPORT, {**REPORT, "content": {**CONTENT, "date": "yesterday"}}),
        (RunKind.TEMPLATE_CHECK, {**CHECK, "format": "potx"}),
        (RunKind.TEMPLATE_CHECK, {**CHECK, "expected_sha256": "abc"}),
        (RunKind.TEMPLATE_CHECK, {**CHECK, "limits": {"max_members": 0}}),
        (RunKind.TEMPLATE_CHECK, {**CHECK, "kind": "report"}),
    ],
)  # fmt: skip
def test_parse_job_refuses_bad_specs(kind: RunKind, spec: dict[str, object]) -> None:
    with pytest.raises(MapiError) as exc:
        parse_job(kind, spec)
    assert exc.value.code is ErrorCode.SCHEMA_INVALID


def test_a_stored_template_names_its_input_and_format() -> None:
    stored = {"kind": "stored", "template_id": "rtp_1", "format": "pdf", "sha256": SHA}
    job = ReportJob.model_validate({**REPORT, "format": "pdf", "template": stored, "charts": []})
    assert job.input_names() == [TEMPLATE_INPUT]


def test_the_inputs_of_a_report_fit_one_run() -> None:
    charts = [_chart(id=f"c{i}", data_inputs=40) for i in range(6)]
    with pytest.raises(ValueError, match=str(MAX_REPORT_INPUTS)):
        ReportJob.model_validate({**REPORT, "charts": charts})
    fits = ReportJob.model_validate({**REPORT, "charts": charts[:4]})
    assert len(fits.input_names()) == 1 + 4 * 40


def test_a_job_document_stays_small() -> None:
    """The job is stored with the run and sent in the bootstrap document of the runner."""
    assert MAX_REPORT_JOB_BYTES == 2 * 1024**2
    wordy = [{"code": "MAPE_OK", "severity": "info", "message_expert": "e" * 2000,
              "message_plain": "p" * 2000} for _ in range(500)]  # fmt: skip
    ReportJob.model_validate({**REPORT, "content": {**CONTENT, "diagnostics": wordy}})
    captions = [_chart(id=f"c{i}", caption="c" * 4000) for i in range(24)]
    with pytest.raises(ValueError, match="bytes of JSON"):
        ReportJob.model_validate(
            {**REPORT, "charts": captions, "content": {**CONTENT, "diagnostics": wordy}}
        )


def test_untrusted_text_is_normalized() -> None:
    job = ReportJob.model_validate(
        {**REPORT, "content": {**CONTENT, "title": "  Sales‮ model\x00\x0b "}, "charts": []}
    )
    assert job.content.title == "Sales model"


def test_more_charts_than_the_cap_are_named_not_dropped() -> None:
    job = ReportJob.model_validate({**REPORT, "charts": [], "charts_left_out": ["A", "B"]})
    assert job.charts_left_out == ["A", "B"] and MAX_REPORT_CHARTS == 24


# ------------------------------------------------------------------------ names and registry


def test_object_names() -> None:
    assert TEMPLATE_INPUT == "template"
    assert TEMPLATE_INSPECTION_OUTPUT == "template/inspection.json"
    assert template_normalized_output("pptx") == "template/template.pptx"
    assert template_sample_output("pdf") == "template/sample.pdf"
    assert report_output("pdf") == "report/report.pdf"
    assert REPORT_RESULT_OUTPUT == "report/report.json"
    assert report_chart_data_input(3, 0) == "chart.3.plotdata.0"
    assert report_chart_image_input(23) == "chart.23.png"
    with pytest.raises(ValueError):
        report_chart_image_input(MAX_REPORT_CHARTS)


def test_builtin_templates() -> None:
    assert BUILTIN_TEMPLATE_NAMES == ("light", "midnight")
    assert [t.name for t in BUILTIN_TEMPLATES] == ["light", "midnight"]
    assert builtin_template("light").text_tone == "dark"
    assert builtin_template("midnight").text_tone == "light"
    assert builtin_template("midnight").title == "Midnight"
    with pytest.raises(KeyError):
        builtin_template("neon")
    assert LAYOUT_NAMES == {
        "cover": "MAPI Cover",
        "section": "MAPI Section",
        "content": "MAPI Content",
        "closing": "MAPI Closing",
    }


def test_every_refusal_code_has_a_plain_sentence() -> None:
    codes = set(get_args(TemplateCheck))
    assert codes == set(TEMPLATE_REFUSALS)
    limits = TemplateLimits()
    for code in sorted(codes):
        text = template_refusal(code, limits)
        assert text.endswith(".") and "{" not in text and len(text) <= 500, code
    assert "20 MB" in template_refusal("file_too_large", limits)
    assert "1,000" in template_refusal("too_many_files", limits)
    assert "5 MB" in template_refusal("file_too_large", TemplateLimits(max_bytes=5 * 1024**2))


def test_the_limits_that_keep_the_check_quick_and_a_report_clean() -> None:
    """The numbers are far over what a presentation or PDF program writes for a template
    (PowerPoint's own template has 1 slide master, 11 layouts and at most 5 placeholders
    on a layout), and each one is in the sentence that refuses a file over it."""
    limits = TemplateLimits()
    assert (limits.max_slide_masters, limits.max_slide_layouts) == (20, 200)
    assert (limits.max_layout_placeholders, limits.max_layout_shapes) == (100, 500)
    assert limits.max_xml_elements == 2_000_000
    assert (limits.max_pdf_stream, limits.max_pdf_unpacked) == (64 * 1024**2, 256 * 1024**2)
    assert "more than 20 slide masters" in template_refusal("too_many_masters")
    assert "more than 200 slide layouts" in template_refusal("too_many_layouts")
    assert "more than 100 placeholders" in template_refusal("too_many_placeholders")
    assert "more than 500 shapes" in template_refusal("too_many_shapes")
    assert "more than 2,000,000 elements" in template_refusal("too_many_elements")
    words = template_refusal("pdf_part_too_large")
    assert "larger than 64 MB" in words and "a maximum of 256 MB" in words
    small = TemplateLimits(max_layout_placeholders=7, max_pdf_stream=3 * 1024**2)
    assert "more than 7 placeholders" in template_refusal("too_many_placeholders", small)
    assert "larger than 3 MB" in template_refusal("pdf_part_too_large", small)
    with pytest.raises(ValidationError):
        TemplateLimits(max_layout_placeholders=0)


def test_every_chart_omit_reason_has_a_plain_sentence() -> None:
    assert set(get_args(ChartOmitReason)) == set(CHART_OMIT_MESSAGES)
    assert chart_omit_message("no_image").endswith(".")


def test_inspection_is_consistent() -> None:
    problem = TemplateProblem(
        code="macro_enabled", message=template_refusal("macro_enabled"), path="ppt/x‮.bin"
    )
    assert problem.path == "ppt/x.bin"
    doc = TemplateInspection(ok=False, format="pptx", sha256=SHA, size_bytes=10,
                             problems=[problem])  # fmt: skip
    assert TemplateInspection.model_validate_json(doc.model_dump_json()) == doc
    with pytest.raises(ValueError):
        TemplateInspection(ok=True, format="pptx", sha256=SHA, size_bytes=10, problems=[problem])
    with pytest.raises(ValueError):
        TemplateInspection(ok=False, format="pptx", sha256=SHA, size_bytes=10)


def test_report_result_counts_every_chart() -> None:
    result = ReportResult.model_validate(
        {
            "format": "pdf",
            "pages": 9,
            "size_bytes": 1000,
            "sha256": SHA,
            "charts": [
                {"id": "a", "title": "A", "drawn": True},
                {"id": "b", "title": "B", "drawn": False, "reason": "no_image",
                 "message": chart_omit_message("no_image")},
            ],
        }
    )  # fmt: skip
    assert result.drawn == 1 and result.omitted == 1
    assert result.renderer_version == REPORT_RENDERER_VERSION
    with pytest.raises(ValueError):  # an omitted chart always says why
        ReportResult.model_validate(
            {"format": "pdf", "pages": 1, "size_bytes": 1, "sha256": SHA,
             "charts": [{"id": "b", "title": "B", "drawn": False}]}
        )  # fmt: skip


# ---------------------------------------------------------------------------- request hash


def test_request_hash() -> None:
    job = ReportJob.model_validate(REPORT)
    inputs = {"chart.0.plotdata.0": "gen:3", "chart.1.png": "gen:9"}
    first = report_request_hash(job, inputs)
    assert first.startswith("sha256:") and len(first) == 71
    assert first == report_request_hash(ReportJob.model_validate(REPORT), dict(inputs))
    assert first == report_request_hash(job, dict(reversed(list(inputs.items()))))
    # the format, the template, the content, a pinned input and the renderer all count
    assert first != report_request_hash(job.model_copy(update={"format": "pdf"}), inputs)
    other = ReportJob.model_validate({**REPORT, "template": {"kind": "builtin",
                                                             "name": "midnight"}})  # fmt: skip
    assert first != report_request_hash(other, inputs)
    renamed = ReportJob.model_validate({**REPORT, "content": {**CONTENT, "title": "Other"}})
    assert first != report_request_hash(renamed, inputs)
    assert first != report_request_hash(job, {**inputs, "chart.1.png": "gen:10"})
    assert first != report_request_hash(job, inputs, renderer_version="0.0.0")
