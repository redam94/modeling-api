"""v0.23 from the client: report templates (upload ticket, check, list, one, delete, sample
report) and the export of a model version's report as a PowerPoint or PDF file - the request
builders, and the sync and async resources."""

from __future__ import annotations

import base64
import json
from collections.abc import AsyncIterator, Iterator
from typing import Any

import httpx
import pytest
import respx
from mapi_client import AsyncClient, Client, ClientConfig
from mapi_client import _calls_v023 as v23
from mapi_client._calls_v017 import parse_bytes
from mapi_client._v023_common import export_body, report_done, template_checked, upload_body
from mapi_client.errors import UnexpectedResponse
from mapi_spec.api import (
    ReportExport,
    ReportExportRequest,
    ReportTemplate,
    ReportTemplateCreate,
    ReportTemplateUploadRequest,
    ReportTemplateUploadTicket,
)
from mapi_spec.reports import PdfMargins, PdfOptions, UploadedTemplateChoice
from pydantic import ValidationError

from .conftest import _example as ex

BASE = "http://api.test"
V1 = f"{BASE}/v1"
PROJECT = "acme/growth"
TOKEN = "mapi_test_token"
RTP = "rtp_01jbz3q2x8m9v7k5h4g3f2e1d1"
RPT = "rpt_01jbz3q2x8m9v7k5h4g3f2e1d1"
MDL = "mdl_01jaf3q2x8m9v7k5h4g3f2e1d0"
PPTX = b"PK\x03\x04" + b"\x00" * 26
PDF = b"%PDF-1.7\n%%EOF\n"
PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 16


def body_of(request: httpx.Request) -> Any:
    return json.loads(request.content)


def _template(state: str = "ready", **changes: Any) -> dict[str, Any]:
    return ex(ReportTemplate, 1, state=state, **changes)


def _report(state: str = "ready", **changes: Any) -> dict[str, Any]:
    return ex(ReportExport, 0, state=state, **changes)


@pytest.fixture
def router() -> Iterator[respx.MockRouter]:
    with respx.mock(assert_all_called=False) as r:
        yield r


def _config() -> ClientConfig:
    return ClientConfig(
        base_url=BASE, token=TOKEN, project=PROJECT, max_retries=0, allow_insecure_token=True
    )


@pytest.fixture
def client(router: respx.MockRouter) -> Iterator[Client]:
    with Client(config=_config(), sleep=lambda _s: None) as c:
        yield c


@pytest.fixture
async def aclient(router: respx.MockRouter) -> AsyncIterator[AsyncClient]:
    async def nosleep(_s: float) -> None:
        return None

    async with AsyncClient(config=_config(), sleep=nosleep) as c:
        yield c


# ================================================================================ builders


def test_template_builders() -> None:
    ask = ReportTemplateUploadRequest(name="Brand deck", format="pptx", size_bytes=482133)
    call = v23.create_report_template_upload(ask)
    assert (call.method, call.path, call.expect) == (
        "POST",
        "/v1/report-templates/uploads",
        frozenset({201}),
    )
    assert call.json["name"] == "Brand deck" and call.json["format"] == "pptx"
    assert call.json["size_bytes"] == 482133
    assert call.headers == {} and not call.idempotent  # a resend would make a second ticket

    call = v23.create_report_template(ReportTemplateCreate(template_id=RTP), "key-1")
    assert (call.method, call.path) == ("POST", "/v1/report-templates")
    assert 202 in call.expect and call.json == {"template_id": RTP}
    assert call.headers == {"Idempotency-Key": "key-1"} and call.idempotent
    fresh = v23.create_report_template(ReportTemplateCreate(template_id=RTP))
    assert fresh.headers["Idempotency-Key"]  # a key is made when none is given

    call = v23.list_report_templates()
    assert (call.method, call.path, dict(call.params)) == ("GET", "/v1/report-templates", {})
    assert v23.get_report_template("light").path == "/v1/report-templates/light"
    assert v23.get_report_template(RTP).path == f"/v1/report-templates/{RTP}"
    call = v23.delete_report_template(RTP)
    assert (call.method, call.path, call.expect) == (
        "DELETE",
        f"/v1/report-templates/{RTP}",
        frozenset({204}),
    )
    call = v23.preview_report_template(RTP)
    assert (call.method, call.path) == ("GET", f"/v1/report-templates/{RTP}/preview")
    assert call.parse is parse_bytes
    for call in (
        v23.create_report_template_upload(ask),
        v23.list_report_templates(),
        v23.preview_report_template(RTP),
    ):
        assert call.scoped and not call.public  # project routes: X-Mapi-Project is sent
    for bad in ("", ".", ".."):
        with pytest.raises(ValueError):
            v23.get_report_template(bad)
    assert v23.get_report_template("a/b").path == "/v1/report-templates/a%2Fb"


def test_report_builders() -> None:
    body = ReportExportRequest(format="pdf")
    call = v23.create_model_report("sales mmm", 3, body, wait=30, idempotency_key="key-2")
    assert (call.method, call.path) == ("POST", "/v1/models/sales%20mmm/versions/3/reports")
    assert call.expect == frozenset({200, 202})
    assert call.json == {
        "format": "pdf",
        "template": {"kind": "builtin", "name": "light"},
        "images": [],
    }
    assert call.headers == {"Idempotency-Key": "key-2", "Prefer": "wait=30"}
    assert call.server_wait == 30.0 and call.idempotent
    plain = v23.create_model_report(MDL, 3, body, wait=None)
    assert "Prefer" not in plain.headers and plain.server_wait is None
    assert plain.headers["Idempotency-Key"]
    with pytest.raises(ValueError):
        v23.create_model_report(MDL, 3, body, wait=61)

    assert v23.get_report(RPT).path == f"/v1/reports/{RPT}"
    call = v23.download_report(RPT)
    assert (call.method, call.path) == ("GET", f"/v1/reports/{RPT}/download")
    assert call.parse is parse_bytes
    for bad in ("", "../etc/passwd", "rpt_short", RTP):
        with pytest.raises(ValueError):
            v23.get_report(bad)
        with pytest.raises(ValueError):
            v23.download_report(bad)


# ================================================================================== bodies


def test_export_and_upload_bodies() -> None:
    assert export_body("pptx", "midnight", None).template.model_dump() == {
        "kind": "builtin",
        "name": "midnight",
    }
    uploaded = export_body("pdf", RTP, None).template
    assert isinstance(uploaded, UploadedTemplateChoice) and uploaded.template_id == RTP
    choice = UploadedTemplateChoice(template_id=RTP)
    assert export_body("pdf", choice, None).template is choice
    for unknown in ("no-such-template", "Light", "rtp_short", RPT):
        with pytest.raises(ValueError, match="not a built-in template"):
            export_body("pdf", unknown, None)
    with pytest.raises(ValidationError):
        export_body("docx", "light", None)  # type: ignore[arg-type]

    images = export_body("pptx", "light", {"mmm.response_curves": PNG}).images
    assert [i.plot_id for i in images] == ["mmm.response_curves"]
    assert base64.b64decode(images[0].png_base64) == PNG

    ask = upload_body("Brand deck", "pdf", 1200, {"margins": {"top": 12}, "text_tone": "light"})
    assert ask.pdf == PdfOptions(margins=PdfMargins(top=12), text_tone="light")
    assert upload_body("Brand deck", "pptx", 1200, None).pdf == PdfOptions()
    with pytest.raises(ValidationError):
        upload_body("Brand deck", "pptx", 0, None)

    states = {s: template_checked(ReportTemplate.model_validate(_template(s))) for s in
              ("uploading", "checking", "ready", "refused", "failed")}  # fmt: skip
    assert states == {
        "uploading": False,
        "checking": False,
        "ready": True,
        "refused": True,
        "failed": True,
    }
    done = {s: report_done(ReportExport.model_validate(_report(s))) for s in
            ("running", "ready", "failed", "expired")}  # fmt: skip
    assert done == {"running": False, "ready": True, "failed": True, "expired": True}


# =========================================================================== sync resources


def test_templates_sync(client: Client, router: respx.MockRouter) -> None:
    ticket = router.post(f"{V1}/report-templates/uploads").respond(
        201, json=ex(ReportTemplateUploadTicket)
    )
    got = client.report_templates.create_upload("Brand deck", format="pptx", size_bytes=482133)
    assert got.template_id == RTP and got.upload.headers == {"x-goog-if-generation-match": "0"}
    sent = ticket.calls.last.request
    assert body_of(sent)["name"] == "Brand deck" and body_of(sent)["size_bytes"] == 482133
    assert sent.headers["x-mapi-project"] == PROJECT
    assert sent.headers["authorization"] == f"Bearer {TOKEN}"
    assert "idempotency-key" not in sent.headers

    create = router.post(f"{V1}/report-templates").respond(202, json=_template("checking"))
    started = client.report_templates.create(RTP, idempotency_key="key-1")
    assert started.state == "checking"
    assert body_of(create.calls.last.request) == {"template_id": RTP}
    assert create.calls.last.request.headers["idempotency-key"] == "key-1"

    listing = router.get(f"{V1}/report-templates").respond(
        200, json=[ex(ReportTemplate, 0), _template("ready")]
    )
    templates = client.report_templates.list()
    assert [(t.id, t.builtin) for t in templates] == [("light", True), (RTP, False)]
    assert listing.calls.last.request.url.query == b""

    one = router.get(f"{V1}/report-templates/{RTP}")
    one.side_effect = [
        httpx.Response(200, json=_template("checking")),
        httpx.Response(200, json=_template("checking")),
        httpx.Response(200, json=_template("refused")),
    ]
    assert client.report_templates.wait(RTP).state == "refused"
    assert one.call_count == 3
    one.side_effect = None
    one.respond(200, json=_template("ready", has_sample=True))
    assert client.report_templates.get(RTP).has_sample

    router.get(f"{V1}/report-templates/{RTP}/preview").respond(
        200,
        content=PPTX,
        headers={
            "content-type": "application/vnd.openxmlformats-officedocument."
            "presentationml.presentation"
        },
    )
    assert client.report_templates.preview(RTP) == PPTX

    gone = router.delete(f"{V1}/report-templates/{RTP}").respond(204)
    assert client.report_templates.delete(RTP) is None
    assert gone.called


def test_a_list_that_is_not_a_list_is_an_unexpected_response(
    client: Client, router: respx.MockRouter
) -> None:
    router.get(f"{V1}/report-templates").respond(200, json={"items": []})
    with pytest.raises(UnexpectedResponse):
        client.report_templates.list()


def test_a_template_that_stays_in_the_check_times_out(
    client: Client, router: respx.MockRouter
) -> None:
    router.get(f"{V1}/report-templates/{RTP}").respond(200, json=_template("checking"))
    with pytest.raises(TimeoutError):
        client.report_templates.wait(RTP, timeout=0.0)


def test_reports_sync(client: Client, router: respx.MockRouter) -> None:
    create = router.post(f"{V1}/models/{MDL}/versions/3/reports").respond(
        202, json=_report("running")
    )
    running = client.reports.create(
        MDL, 3, format="pptx", template="midnight", images={"sci.map": PNG}, wait=20,
        idempotency_key="key-2",
    )  # fmt: skip
    assert running.state == "running" and running.id == RPT
    sent = create.calls.last.request
    assert body_of(sent) == {
        "format": "pptx",
        "template": {"kind": "builtin", "name": "midnight"},
        "images": [{"plot_id": "sci.map", "png_base64": base64.b64encode(PNG).decode()}],
    }
    assert sent.headers["prefer"] == "wait=20" and sent.headers["idempotency-key"] == "key-2"
    assert sent.headers["x-mapi-project"] == PROJECT

    create.respond(200, json=_report("ready", reused=True, pages=12, size_bytes=90210))
    again = client.reports.create(MDL, 3, format="pptx", template="midnight")
    assert again.state == "ready" and again.reused and again.pages == 12
    assert "prefer" not in create.calls.last.request.headers
    assert create.calls.last.request.headers["idempotency-key"]

    one = router.get(f"{V1}/reports/{RPT}")
    one.side_effect = [
        httpx.Response(200, json=_report("running")),
        httpx.Response(200, json=_report("ready", pages=12, size_bytes=90210)),
    ]
    assert client.reports.wait(RPT).state == "ready"
    assert one.call_count == 2
    one.side_effect = None
    one.respond(200, json=_report("failed"))
    assert client.reports.get(RPT).state == "failed"
    assert client.reports.wait(RPT).state == "failed"  # a failed export ends the wait

    router.get(f"{V1}/reports/{RPT}/download").respond(
        200, content=PDF, headers={"content-type": "application/pdf"}
    )
    assert client.reports.download(RPT) == PDF


def test_export_waits_for_the_file(client: Client, router: respx.MockRouter) -> None:
    create = router.post(f"{V1}/models/{MDL}/versions/3/reports").respond(
        202, json=_report("running")
    )
    one = router.get(f"{V1}/reports/{RPT}")
    one.side_effect = [
        httpx.Response(200, json=_report("running")),
        httpx.Response(200, json=_report("ready", pages=9, size_bytes=4096)),
    ]
    done = client.reports.export(MDL, 3, format="pdf", template=RTP)
    assert done.state == "ready" and done.pages == 9
    assert create.call_count == 1, "the request (and its pictures) is sent one time"
    assert body_of(create.calls.last.request)["template"] == {
        "kind": "uploaded",
        "template_id": RTP,
    }
    assert create.calls.last.request.headers["prefer"] == "wait=60"
    assert one.call_count == 2

    # ready in the first answer: no poll
    create.respond(200, json=_report("ready", reused=True))
    one.side_effect = None
    one.reset()
    assert client.reports.export(MDL, 3, format="pdf").reused
    assert one.call_count == 0


def test_an_export_that_still_runs_times_out(client: Client, router: respx.MockRouter) -> None:
    router.post(f"{V1}/models/{MDL}/versions/3/reports").respond(202, json=_report("running"))
    router.get(f"{V1}/reports/{RPT}").respond(200, json=_report("running"))
    with pytest.raises(TimeoutError):
        client.reports.export(MDL, 3, format="pdf", wait=0, timeout=0.0)


# ========================================================================== async resources


async def test_templates_async(aclient: AsyncClient, router: respx.MockRouter) -> None:
    router.post(f"{V1}/report-templates/uploads").respond(201, json=ex(ReportTemplateUploadTicket))
    ticket = await aclient.report_templates.create_upload(
        "Pages", format="pdf", size_bytes=1200, pdf=PdfOptions(text_tone="light")
    )
    assert ticket.template_id == RTP

    create = router.post(f"{V1}/report-templates").respond(202, json=_template("checking"))
    assert (await aclient.report_templates.create(RTP)).state == "checking"
    assert create.calls.last.request.headers["idempotency-key"]

    router.get(f"{V1}/report-templates").respond(200, json=[ex(ReportTemplate, 0)])
    assert [t.id for t in await aclient.report_templates.list()] == ["light"]

    one = router.get(f"{V1}/report-templates/{RTP}")
    one.side_effect = [
        httpx.Response(200, json=_template("checking")),
        httpx.Response(200, json=_template("ready")),
    ]
    assert (await aclient.report_templates.wait(RTP)).state == "ready"
    one.side_effect = None
    one.respond(200, json=_template("ready"))
    assert (await aclient.report_templates.get(RTP)).id == RTP

    router.get(f"{V1}/report-templates/{RTP}/preview").respond(200, content=PDF)
    assert await aclient.report_templates.preview(RTP) == PDF
    router.delete(f"{V1}/report-templates/{RTP}").respond(204)
    assert await aclient.report_templates.delete(RTP) is None


async def test_reports_async(aclient: AsyncClient, router: respx.MockRouter) -> None:
    create = router.post(f"{V1}/models/{MDL}/versions/3/reports").respond(
        202, json=_report("running")
    )
    running = await aclient.reports.create(MDL, 3, format="pdf", wait=5)
    assert running.state == "running"
    assert create.calls.last.request.headers["prefer"] == "wait=5"

    one = router.get(f"{V1}/reports/{RPT}")
    one.side_effect = [
        httpx.Response(200, json=_report("running")),
        httpx.Response(200, json=_report("ready", pages=3, size_bytes=2048)),
    ]
    done = await aclient.reports.export(MDL, 3, format="pdf", images={"sci.map": PNG})
    assert done.state == "ready" and one.call_count == 2
    assert body_of(create.calls.last.request)["images"][0]["plot_id"] == "sci.map"
    one.side_effect = None
    one.respond(200, json=_report("ready"))
    assert (await aclient.reports.get(RPT)).state == "ready"
    assert (await aclient.reports.wait(RPT)).state == "ready"

    router.get(f"{V1}/reports/{RPT}/download").respond(200, content=PPTX)
    assert await aclient.reports.download(RPT) == PPTX
    one.respond(200, json=_report("running"))
    with pytest.raises(TimeoutError):
        await aclient.reports.wait(RPT, timeout=0.0)
