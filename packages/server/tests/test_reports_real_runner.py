"""Report templates and report export end to end with the real runner: the server with the
real GCS shim, ``LocalProcessExecutor`` and the real ``mapi-runner`` supervisor + worker.

Nothing is faked: the sample templates of the guide are uploaded through a signed PUT and
checked by a ``template_check`` run (stage 1 with the standard library, stage 2 with
python-pptx and pypdf); a macro-enabled file is refused with its plain sentence; a model is
fitted; its report is exported as PowerPoint (a built-in and an uploaded template) and as
PDF (an uploaded template) by ``report`` runs that draw the Vega-Lite charts from pinned
bundle data; the finalizer copies each file into the data bucket; the downloads are opened
again with python-pptx and pypdf.
"""

from __future__ import annotations

import asyncio
import io
import sys
import zipfile
from pathlib import Path
from typing import Any

import httpx
import pytest
import yaml
from mapi_conformance.fixtures.xgb_store_demand import data as xgb
from mapi_gcs_shim.server import ShimServer
from mapi_server.context import ServerContext
from mapi_server.executors import LocalProcessExecutor
from mapi_server.orchestrator import Orchestrator
from mapi_server.settings import ObjectStoreKind, Settings
from mapi_spec.reports import template_refusal

pytestmark = [pytest.mark.integration, pytest.mark.slow]

DATASET = "store_sku_weekly"
DOCS = Path(__file__).resolve().parents[3] / "docs" / "assets" / "report-templates"
TEMPLATES = "/v1/report-templates"


@pytest.fixture
def settings(settings: Settings, gcs_shim: ShimServer) -> Settings:
    """The suite's settings, pointed at a real shim and without a pre-exported catalog."""
    return settings.model_copy(
        update={
            "object_store": ObjectStoreKind.SHIM,
            "gcs_endpoint": gcs_shim.endpoint,
            "gcs_root": gcs_shim.root,
            "exec_token": None,
            "catalog_path": None,
            "complete_event_grace_s": 30.0,
            "lost_execution_grace_s": 30.0,
            "reconcile_interval_s": 0.2,
        }
    )


def _spec_yaml() -> str:
    doc: dict[str, Any] = yaml.safe_load((Path(xgb.__file__).parent / "spec.yaml").read_text())
    doc["metadata"] = {"name": "store-demand", "project": "default"}
    doc["data"]["dataset"] = f"dataset://default/{DATASET}@latest"
    doc["model"]["settings"]["estimator"]["params"] = {"n_estimators": 20, "max_depth": 3}
    return yaml.safe_dump(doc, sort_keys=False)


def _macro_enabled_package() -> bytes:
    """The smallest package the first stage of the check reads: a ``.pptm`` by its content
    type (built here with the standard library; the control plane never opens it)."""
    main = "application/vnd.ms-powerpoint.presentation.macroEnabled.main+xml"
    parts = {
        "[Content_Types].xml": '<?xml version="1.0" encoding="UTF-8"?>'
        '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
        '<Default Extension="rels" '
        'ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
        '<Default Extension="xml" ContentType="application/xml"/>'
        f'<Override PartName="/ppt/presentation.xml" ContentType="{main}"/></Types>',
        "_rels/.rels": '<?xml version="1.0" encoding="UTF-8"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/'
        'relationships/officeDocument" Target="ppt/presentation.xml"/></Relationships>',
        "ppt/presentation.xml": '<?xml version="1.0" encoding="UTF-8"?><p:presentation '
        'xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main"/>',
    }
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for name, text in parts.items():
            zf.writestr(name, text)
    return buf.getvalue()


async def _poll(
    client: httpx.AsyncClient, url: str, busy: tuple[str, ...], timeout: float
) -> dict[str, Any]:
    loop = asyncio.get_running_loop()
    deadline = loop.time() + timeout
    while loop.time() < deadline:
        doc: dict[str, Any] = (await client.get(url)).json()
        if doc["state"] not in busy:
            return doc
        await asyncio.sleep(0.5)
    raise AssertionError(f"{url} did not finish in {timeout}s")


async def _catalog(client: httpx.AsyncClient, timeout: float) -> None:
    loop = asyncio.get_running_loop()
    deadline = loop.time() + timeout
    while loop.time() < deadline:
        if (await client.get("/v1/catalog")).status_code == 200:
            return
        await asyncio.sleep(0.5)
    raise AssertionError("the describe run did not produce a catalog in time")


async def _template(
    client: httpx.AsyncClient, name: str, fmt: str, content: bytes, **body: Any
) -> dict[str, Any]:
    """Upload ``content`` as a template and wait for its check."""
    r = await client.post(
        TEMPLATES + "/uploads",
        json={"name": name, "format": fmt, "size_bytes": len(content), **body},
    )
    assert r.status_code == 201, r.text
    ticket = r.json()
    async with httpx.AsyncClient() as http:
        put = await http.put(
            ticket["upload"]["url"], content=content, headers=ticket["upload"]["headers"]
        )
        assert put.status_code == 200, put.text
    r = await client.post(TEMPLATES, json={"template_id": ticket["template_id"]})
    assert r.status_code == 202 and r.json()["state"] == "checking", r.text
    return await _poll(client, f"{TEMPLATES}/{ticket['template_id']}", ("checking",), 300)


async def _fitted_model(client: httpx.AsyncClient) -> str:
    data, _ = xgb.generate(0, "tiny")
    schema = xgb.schema()
    csv = data.to_dataframe().reset_index().to_csv(index=False).encode()
    ds = (await client.post("/v1/datasets", json={"name": DATASET})).json()
    up = await client.post(
        f"/v1/datasets/{ds['id']}/uploads",
        json={"filename": "weekly.csv", "content_type": "text/csv", "size_bytes": len(csv)},
    )
    assert up.status_code == 201, up.text
    session = up.json()
    async with httpx.AsyncClient() as http:
        put = await http.put(
            session["upload"]["url"], content=csv, headers=session["upload"]["headers"]
        )
        assert put.status_code == 200, put.text
    mapping = {
        "format": "csv",
        "dims": {
            d: {"column": d, "spec": s.model_dump(mode="json", exclude_none=True)}
            for d, s in schema.dims.items()
        },
        "vars": {
            v: {"column": v, "role": s.role.value, "missing": s.missing}
            for v, s in schema.vars.items()
        },
    }
    dv = await client.post(
        f"/v1/datasets/{ds['id']}/versions", json={"upload_id": session["id"], "mapping": mapping}
    )
    assert dv.status_code == 202, dv.text
    ingest = await _poll(
        client, f"/v1/runs/{dv.json()['ingest_run_id']}", ("created", "queued", "provisioning",
                                                            "running", "finalizing"), 300
    )  # fmt: skip
    assert ingest["state"] == "succeeded", ingest
    spec = await client.post("/v1/specs", json={"yaml": _spec_yaml()})
    assert spec.status_code == 201 and spec.json()["latest"]["valid"], spec.text
    run = await client.post(
        "/v1/runs", json={"kind": "fit", "spec_id": spec.json()["id"], "revision": 1}
    )
    assert run.status_code == 201, run.text
    fit = await _poll(
        client, f"/v1/runs/{run.json()['id']}", ("created", "queued", "provisioning", "running",
                                                  "finalizing"), 600
    )  # fmt: skip
    assert fit["state"] == "succeeded", fit
    return str((await client.get("/v1/models")).json()["items"][0]["id"])


async def _export(client: httpx.AsyncClient, model_id: str, **body: Any) -> dict[str, Any]:
    r = await client.post(f"/v1/models/{model_id}/versions/1/reports", json=body)
    assert r.status_code in (200, 202), r.text
    export = await _poll(client, f"/v1/reports/{r.json()['id']}", ("running",), 600)
    assert export["state"] == "ready", export
    return export


async def test_templates_and_reports_with_the_real_runner(
    client: httpx.AsyncClient, ctx: ServerContext
) -> None:
    from pptx import Presentation
    from pptx.enum.shapes import MSO_SHAPE_TYPE
    from pypdf import PdfReader

    executor = LocalProcessExecutor(
        command=[sys.executable, "-m", "mapi_runner"],
        bootstrap_url_template=ctx.settings.bootstrap_url_template(),
        workdir=ctx.settings.workdir,
        exec_token=ctx.settings.resolved_exec_token(),
    )
    orch = Orchestrator(ctx, executor, use_procrastinate=False)
    task = asyncio.create_task(orch.run())
    try:
        await _catalog(client, 300)

        # ------------------------------------------- the guide's sample templates: ready
        deck = await _template(client, "Sample deck", "pptx", (DOCS / "sample.pptx").read_bytes())
        assert deck["state"] == "ready", deck
        assert deck["inspection"]["ok"] and deck["inspection"]["problems"] == []
        assert [x["found_by"] for x in deck["inspection"]["layouts"]] == ["name"] * 4
        assert deck["has_sample"]
        preview = await client.get(f"{TEMPLATES}/{deck['id']}/preview")
        assert preview.status_code == 200, preview.text
        assert len(Presentation(io.BytesIO(preview.content)).slides) == 11

        pages = await _template(
            client, "Sample pages", "pdf", (DOCS / "sample-backgrounds.pdf").read_bytes(),
            pdf={"margins": {"top": 8, "right": 8, "bottom": 8, "left": 8}, "text_tone": "dark"},
        )  # fmt: skip
        assert pages["state"] == "ready" and pages["inspection"]["pages"] == 3, pages
        sample = await client.get(f"{TEMPLATES}/{pages['id']}/preview")
        assert len(PdfReader(io.BytesIO(sample.content)).pages) == 11

        # ------------------------------------ a macro-enabled file: refused, with its reason
        refused = await _template(client, "With macros", "pptx", _macro_enabled_package())
        assert refused["state"] == "refused" and not refused["has_sample"], refused
        problems = refused["inspection"]["problems"]
        assert [p["code"] for p in problems] == ["macro_enabled"]
        assert problems[0]["message"] == template_refusal("macro_enabled")
        assert (await client.get(f"{TEMPLATES}/{refused['id']}/preview")).status_code == 409

        # ---------------------------------------------------------- a fitted model version
        model_id = await _fitted_model(client)
        mv = (await client.get(f"/v1/models/{model_id}/versions/1")).json()
        plots = (await client.get(f"/v1/models/{model_id}/versions/1/plots")).json()["items"]
        assert plots, "the fit registered no plots"
        drawable = [p for p in plots if p["kind"] == "vega-lite"]

        # a refused template cannot be used
        r = await client.post(
            f"/v1/models/{model_id}/versions/1/reports",
            json={"format": "pptx", "template": {"kind": "uploaded", "template_id": refused["id"]}},
        )
        assert r.status_code == 409, r.text

        # ----------------------------------------------- PowerPoint on a built-in template
        export = await _export(client, model_id, format="pptx")
        assert len(export["charts"]) == len(plots)
        assert sum(c["drawn"] for c in export["charts"]) == len(drawable), export["charts"]
        for chart in export["charts"]:
            assert chart["drawn"] or chart["message"], chart  # a note always says why
        file = await client.get(f"/v1/reports/{export['id']}/download")
        assert file.status_code == 200 and len(file.content) == export["size_bytes"]
        assert file.headers["content-disposition"].endswith(f'{export["filename"]}"')
        slides = list(Presentation(io.BytesIO(file.content)).slides)
        assert len(slides) == export["pages"]
        assert slides[0].shapes.title is not None
        assert slides[0].shapes.title.text == "store-demand"
        pictures = sum(
            1 for s in slides for shape in s.shapes if shape.shape_type == MSO_SHAPE_TYPE.PICTURE
        )
        assert pictures == len(drawable)
        text = "\n".join(
            shape.text_frame.text for s in slides for shape in s.shapes if shape.has_text_frame
        )
        assert "Method notes" in text and "Caveats" in text and "store-demand v1" in text
        # the checks, the method notes and the caveats are an appendix at the end
        titles = [s.shapes.title.text if s.shapes.title is not None else "" for s in slides]
        assert titles.index("Appendix") < titles.index("Method notes") < titles.index("Caveats")
        assert not [t for t in titles[: titles.index("Appendix")] if t.startswith("Can you trust")]
        assert mv["spec_hash"] in text

        # an identical request returns the stored export: nothing runs
        again = await client.post(
            f"/v1/models/{model_id}/versions/1/reports", json={"format": "pptx"}
        )
        assert again.status_code == 200 and again.json()["id"] == export["id"]
        assert again.json()["reused"] and again.json()["state"] == "ready"

        # ------------------------------------ v0.24: every export has a narrative
        # the request above sent none, so the template wrote it: a summary after the cover
        # and the headline
        assert titles[2] == "Summary", titles
        assert "This report shows the results of the model store-demand v1." in text
        assert "Written with an AI model" not in text
        planned = await client.post(
            f"/v1/models/{model_id}/versions/1/report-narrative", json={"use_assistant": False}
        )
        assert planned.status_code == 200, planned.text
        narrative = planned.json()["narrative"]
        assert narrative["source"] == "template" and planned.json().get("fallback") is None
        assert narrative["order"] == [c["id"] for c in export["charts"]]
        # the template's narrative, sent back unchanged, is the same request
        same = await client.post(
            f"/v1/models/{model_id}/versions/1/reports",
            json={"format": "pptx", "narrative": narrative},
        )
        assert same.status_code == 200 and same.json()["id"] == export["id"], same.text

        # a narrative that a person changed: another export, drawn by the real runner
        gone, first = drawable[0]["id"], drawable[-1]["id"]
        assert gone != first, "the fit must register two charts that the platform draws"
        narrative |= {
            "summary": ["Demand follows the weather: plan stock for the warm weeks."],
            "chart_notes": [
                {"chart_id": first, "finding": "Demand follows the weather",
                 "so_what": "Order more before a warm week."},
            ],
            "order": [first],
            "leave_out": [gone],
            "recommendations": ["Fit the model again after the summer."],
            "source": "assistant",
        }  # fmt: skip
        told = await _export(client, model_id, format="pptx", narrative=narrative)
        assert told["id"] != export["id"] and not told["reused"]
        by_id = {c["id"]: c for c in told["charts"]}
        assert len(by_id) == len(plots)  # every chart: drawn, a note, or left out by choice
        assert (by_id[gone]["drawn"], by_id[gone]["reason"]) == (False, "left_out")
        assert sum(c["drawn"] for c in told["charts"]) == len(drawable) - 1
        file = await client.get(f"/v1/reports/{told['id']}/download")
        deck_told = list(Presentation(io.BytesIO(file.content)).slides)
        assert len(deck_told) == told["pages"]
        told_titles = [s.shapes.title.text if s.shapes.title is not None else "" for s in deck_told]
        assert told_titles[2] == "Summary" and "What to do next" in told_titles
        charts_at = told_titles.index("Demand follows the weather")
        assert told_titles.index("Summary") < charts_at < told_titles.index("What to do next")
        told_text = "\n".join(
            shape.text_frame.text for s in deck_told for shape in s.shapes if shape.has_text_frame
        )
        assert "Demand follows the weather: plan stock for the warm weeks." in told_text
        assert "Order more before a warm week." in told_text
        assert "Written with an AI model. Check the numbers against the pages that follow." in (
            told_text
        )
        assert "Charts left out of this report by choice" in told_text
        assert (
            sum(1 for s in deck_told for sh in s.shapes if sh.shape_type == MSO_SHAPE_TYPE.PICTURE)
            == len(drawable) - 1
        )
        # a chart that the report does not have is refused, and nothing runs
        bad = await client.post(
            f"/v1/models/{model_id}/versions/1/reports",
            json={"format": "pptx", "narrative": {**narrative, "leave_out": ["no.such.chart"]}},
        )
        assert bad.status_code == 422, bad.text

        # ------------------------------------------- PowerPoint on the uploaded template
        mine = await _export(
            client, model_id, format="pptx",
            template={"kind": "uploaded", "template_id": deck["id"]},
        )  # fmt: skip
        file = await client.get(f"/v1/reports/{mine['id']}/download")
        own = Presentation(io.BytesIO(file.content))
        assert len(own.slides) == mine["pages"]
        assert {s.slide_layout.name for s in own.slides} == {
            "MAPI Cover", "MAPI Section", "MAPI Content", "MAPI Closing",
        }  # fmt: skip

        # ---------------------------------------------------- PDF on the uploaded pages
        pdf = await _export(
            client, model_id, format="pdf",
            template={"kind": "uploaded", "template_id": pages["id"]},
        )  # fmt: skip
        file = await client.get(f"/v1/reports/{pdf['id']}/download")
        assert file.headers["content-type"] == "application/pdf"
        reader = PdfReader(io.BytesIO(file.content))
        assert len(reader.pages) == pdf["pages"]
        assert "store-demand" in reader.pages[0].extract_text()
        assert sum(len(p.images) for p in reader.pages) == len(drawable)

        # a PowerPoint template makes PowerPoint reports only
        r = await client.post(
            f"/v1/models/{model_id}/versions/1/reports",
            json={"format": "pdf", "template": {"kind": "uploaded", "template_id": deck["id"]}},
        )
        assert r.status_code == 409, r.text
    finally:
        orch.stop.set()
        await asyncio.wait_for(task, 60)
