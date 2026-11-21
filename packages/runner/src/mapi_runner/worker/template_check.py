"""``template_check`` (v0.23): check an uploaded report template, never trusting it.

The run downloads the upload (input ``template``) and checks it in two stages:

1. :mod:`mapi_runner.template_inspect`: the bytes, with the standard library only;
2. :mod:`mapi_runner.reports.template`: python-pptx, pypdf and Pillow read the file. This
   stage runs only when stage 1 found no problem.

It writes ``template/inspection.json`` (:class:`~mapi_spec.reports.TemplateInspection`) and,
when there is no problem, the checked copy (``template/template.<format>``, the only copy an
export ever reads) and a sample report (``template/sample.<format>``). A template with
problems is still a successful run: the control plane reads the problems and marks the
template as refused. The run fails only when it cannot do the check.
"""

from __future__ import annotations

from mapi_spec.reports import (
    TEMPLATE_INPUT,
    TEMPLATE_INSPECTION_OUTPUT,
    TemplateCheckJob,
)
from mapi_spec.run import RunnerPhase

from mapi_runner.reports.check import check_template_file
from mapi_runner.worker.context import WorkerContext

__all__ = ["run_template_check"]


def run_template_check(ctx: WorkerContext, job: TemplateCheckJob) -> list[str]:
    """Check the uploaded template and write :data:`TEMPLATE_INSPECTION_OUTPUT`."""
    ctx.state(RunnerPhase.LOAD_INPUTS, "downloading the template")
    path = ctx.download(TEMPLATE_INPUT)
    assert path is not None
    ctx.state(RunnerPhase.VALIDATE, "checking the template")
    checked = check_template_file(
        path,
        fmt=job.format,
        limits=job.limits,
        expected_sha256=job.expected_sha256,
        pdf=job.pdf,
        sample=job.sample,
    )
    inspection = checked.inspection
    written = [TEMPLATE_INSPECTION_OUTPUT]
    if checked.normalized is not None and inspection.normalized is not None:
        ctx.write_output(inspection.normalized, checked.normalized)
        written.append(inspection.normalized)
    if checked.sample is not None and inspection.sample is not None:
        ctx.write_output(inspection.sample, checked.sample)
        written.append(inspection.sample)
    ctx.write_output(TEMPLATE_INSPECTION_OUTPUT, inspection.model_dump_json().encode("utf-8"))
    problems = len(inspection.problems)
    ctx.progress(
        1.0,
        "template checked: no problems"
        if inspection.ok
        else f"template checked: {problems} problem(s)",
        force=True,
    )
    return written
