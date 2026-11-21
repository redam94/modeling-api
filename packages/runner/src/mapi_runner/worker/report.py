"""``report`` (v0.23): write the report of a model version as a PowerPoint or PDF file.

The job (:class:`~mapi_spec.reports.ReportJob`) holds everything the report says; the run
reads only its inputs (the plot documents, the pinned data of each chart, the attached chart
pictures, the checked copy of a stored template) and never calls back. It writes
``report/report.<format>`` and ``report/report.json``
(:class:`~mapi_spec.reports.ReportResult`), which lists every chart of the job as drawn or
as a note with its reason. A chart that cannot be drawn does not fail the run.

Nothing is fetched: plots are drawn with no base URL allowed, no relationship of a template
is followed, and nothing from a template runs.
"""

from __future__ import annotations

from typing import Final

from mapi_spec.errors import ErrorCode, MapiError
from mapi_spec.reports import (
    MAX_REPORT_CHART_PNG_BYTES,
    REPORT_PLOTS_INPUT,
    REPORT_RESULT_OUTPUT,
    TEMPLATE_INPUT,
    ReportJob,
    StoredTemplateRef,
    TemplateLimits,
    report_output,
)
from mapi_spec.run import RunnerPhase

from mapi_runner.reports.content import ChartResult, left_out_ids
from mapi_runner.reports.render import render_report
from mapi_runner.worker.context import WorkerContext
from mapi_runner.worker.render import MAX_DATA_BYTES
from mapi_runner.worker.report_charts import chart_result, read_plots

__all__ = ["MAX_PLOTS_JSON_BYTES", "run_report"]

MAX_PLOTS_JSON_BYTES: Final = 64 * 1024 * 1024
"""The size of the ``plots`` input (as the ``plots.json`` of a ``render`` run)."""


def _read(ctx: WorkerContext, name: str, limit: int) -> bytes | None:
    if not ctx.has_input(name):
        return None
    path = ctx.download(name)
    assert path is not None
    if path.stat().st_size > limit:
        raise MapiError(f"input {name!r} is too large", code=ErrorCode.PAYLOAD_TOO_LARGE)
    return path.read_bytes()


def run_report(ctx: WorkerContext, job: ReportJob) -> list[str]:
    """Draw the charts, write the report and its result document."""
    ctx.state(RunnerPhase.LOAD_INPUTS, "reading the template")
    stored: bytes | None = None
    if isinstance(job.template, StoredTemplateRef):
        stored = _read(ctx, TEMPLATE_INPUT, TemplateLimits().max_bytes)
    plots = read_plots(_read(ctx, REPORT_PLOTS_INPUT, MAX_PLOTS_JSON_BYTES))
    ctx.state(RunnerPhase.PLOTS, f"drawing {len(job.charts)} chart(s)")
    results: list[ChartResult] = []

    def load(name: str) -> bytes | None:
        picture = name.endswith(".png")
        return _read(ctx, name, MAX_REPORT_CHART_PNG_BYTES if picture else MAX_DATA_BYTES)

    left_out = left_out_ids(job)
    for i, chart in enumerate(job.charts):
        ctx.cancel.check()
        if chart.id in left_out:
            # the narrative leaves this chart out: it has no page, so nothing draws it
            results.append(ChartResult(left_out=True))
            continue
        result = chart_result(chart, i, load, plots)
        if result.reason is not None:
            ctx.warning("REPORT_CHART_OMITTED", f"chart {i} is a note: {result.reason}")
        results.append(result)
        ctx.progress(0.8 * (i + 1) / len(job.charts), f"chart {i + 1} of {len(job.charts)}")
    ctx.cancel.check()
    ctx.state(RunnerPhase.UPLOAD, f"writing the {job.format} file")
    data, result_doc = render_report(job, results, stored)
    names = [report_output(job.format), REPORT_RESULT_OUTPUT]
    ctx.write_output(names[0], data)
    ctx.write_output(names[1], result_doc.model_dump_json().encode("utf-8"))
    done = f"report written: {result_doc.pages} page(s), {result_doc.omitted} chart(s) as notes"
    if result_doc.left_out:
        done += f", {result_doc.left_out} chart(s) left out by choice"
    ctx.progress(1.0, done, force=True)
    return names
