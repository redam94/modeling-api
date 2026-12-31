"""v0.23 resources of the asynchronous client (the twins of :mod:`mapi_client._v023`): report
templates (``client.report_templates``) and report exports (``client.reports``)."""

from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING, Any

from mapi_spec.api import (
    MAX_PREFER_WAIT_SECONDS,
    ReportExport,
    ReportTemplate,
    ReportTemplateCreate,
    ReportTemplateUploadTicket,
)
from mapi_spec.reports import PdfOptions, ReportFormat

from mapi_client import _calls_v023 as v23
from mapi_client._m3_async import _poll
from mapi_client._v023_common import (
    TemplateChoice,
    export_body,
    report_done,
    template_checked,
    upload_body,
)

if TYPE_CHECKING:
    from mapi_client._async import AsyncClient

__all__ = ["AsyncReportTemplates", "AsyncReports"]


class AsyncReportTemplates:
    """Report templates of the selected project (``client.report_templates``; v0.23): the
    built-in templates and the PowerPoint and PDF files that project members uploaded.

    To upload a file: :meth:`create_upload` gives a ticket; PUT the file to
    ``ticket.upload.url`` with ``ticket.upload.headers`` as given; :meth:`create` starts the
    check; :meth:`wait` returns the template when the check ended."""

    def __init__(self, client: AsyncClient) -> None:
        self._c = client

    async def list(self) -> list[ReportTemplate]:
        """The built-in templates and the templates of the project, newest first."""
        return await self._c.send(v23.list_report_templates())

    async def get(self, template_id: str) -> ReportTemplate:
        """One template. ``inspection`` holds the result of its check: the layouts, the
        warnings and, for a refused file, the problems in plain words."""
        return await self._c.send(v23.get_report_template(template_id))

    async def create_upload(
        self,
        name: str,
        *,
        format: ReportFormat,
        size_bytes: int,
        pdf: PdfOptions | Mapping[str, Any] | None = None,
    ) -> ReportTemplateUploadTicket:
        """A signed PUT for one template file (``size_bytes`` is its exact size). ``pdf``
        gives the margins and the text colour of a PDF template."""
        body = upload_body(name, format, size_bytes, pdf)
        return await self._c.send(v23.create_report_template_upload(body))

    async def create(
        self, template_id: str, *, idempotency_key: str | None = None
    ) -> ReportTemplate:
        """The file is uploaded: start its check (the template is in state ``checking``)."""
        body = ReportTemplateCreate(template_id=template_id)
        return await self._c.send(v23.create_report_template(body, idempotency_key))

    async def wait(
        self, template_id: str, *, timeout: float | None = None, poll_interval: float = 1.0
    ) -> ReportTemplate:
        """Poll until the check ended: the template is ``ready``, ``refused`` or ``failed``
        (``TimeoutError`` after ``timeout`` seconds)."""
        return await _poll(
            self._c,
            lambda: self.get(template_id),
            template_checked,
            what=f"the check of template {template_id}",
            timeout=timeout,
            poll_interval=poll_interval,
        )

    async def delete(self, template_id: str) -> None:
        """Delete an uploaded template and its files (reports made with it stay)."""
        await self._c.send(v23.delete_report_template(template_id))

    async def preview(self, template_id: str) -> bytes:
        """The sample report made with a ready template (``.pptx`` or ``.pdf`` bytes)."""
        return await self._c.send(v23.preview_report_template(template_id))


class AsyncReports:
    """Report exports (``client.reports``; v0.23): the report of a model version as a
    PowerPoint or PDF file."""

    def __init__(self, client: AsyncClient) -> None:
        self._c = client

    async def create(
        self,
        model_id: str,
        version: int,
        *,
        format: ReportFormat,
        template: TemplateChoice = "light",
        images: Mapping[str, bytes] | None = None,
        wait: int | None = None,
        idempotency_key: str | None = None,
    ) -> ReportExport:
        """Start an export and return it as it is now (``running``, or ``ready`` when it
        finished within ``wait`` seconds or an identical request was exported before).

        ``template``: the name of a built-in template, the id of an uploaded one
        (``rtp_...``) or its DTO. ``images``: PNG pictures of charts by chart id; a chart
        that the platform cannot draw and that has no picture becomes a note in the file."""
        body = export_body(format, template, images)
        call = v23.create_model_report(
            model_id, version, body, wait=wait, idempotency_key=idempotency_key
        )
        return await self._c.send(call)

    async def export(
        self,
        model_id: str,
        version: int,
        *,
        format: ReportFormat,
        template: TemplateChoice = "light",
        images: Mapping[str, bytes] | None = None,
        wait: int = MAX_PREFER_WAIT_SECONDS,
        timeout: float | None = None,
        idempotency_key: str | None = None,
        poll_interval: float = 1.0,
    ) -> ReportExport:
        """:meth:`create`, then :meth:`wait`: the export when it ended. Look at ``state``
        (``ready`` or ``failed``) and ``problem``; :meth:`download` gets the file."""
        report = await self.create(
            model_id, version, format=format, template=template, images=images, wait=wait,
            idempotency_key=idempotency_key,
        )  # fmt: skip
        if report_done(report):
            return report
        return await self.wait(report.id, timeout=timeout, poll_interval=poll_interval)

    async def get(self, report_id: str) -> ReportExport:
        """An export and, once it is ready, what is in the file (``charts`` says which
        charts are pictures and which are notes)."""
        return await self._c.send(v23.get_report(report_id))

    async def wait(
        self, report_id: str, *, timeout: float | None = None, poll_interval: float = 1.0
    ) -> ReportExport:
        """Poll until the export ended: it is ``ready``, ``failed`` or ``expired``
        (``TimeoutError`` after ``timeout`` seconds)."""
        return await _poll(
            self._c,
            lambda: self.get(report_id),
            report_done,
            what=f"report {report_id}",
            timeout=timeout,
            poll_interval=poll_interval,
        )

    async def download(self, report_id: str) -> bytes:
        """The exported file (``.pptx`` or ``.pdf`` bytes), until the export expires."""
        return await self._c.send(v23.download_report(report_id))
