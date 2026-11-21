"""``mapi guided`` on a dataset that is already stored (v0.23), against a respx-mocked API:
``detect --stored`` asks for the dataset's own dims and variables, ``draft --stored-dataset``
drafts without an upload (no mapping), and the upload path keeps its requests."""

from __future__ import annotations

import json
from collections.abc import Callable
from pathlib import Path
from typing import Any

import respx
from mapi_spec.api import GuidedDraft, RoleSuggestions
from typer.testing import Result

Invoke = Callable[..., Result]
Ex = Callable[..., dict[str, Any]]

URL = "https://api.test"
V1 = f"{URL}/v1"
CONN = ("--url", URL, "--token", "tok-secret-value", "--project", "acme/growth")
REF = "dataset://growth/eu_media@v2"
CSV = "week,market,revenue_eur,tv_spend\n2026-01-05,de,1000.5,100\n2026-01-12,de,1100.0,120\n"


def body_of(route: respx.Route) -> Any:
    return json.loads(route.calls.last.request.content)


def _stored_suggestions(example: Ex) -> dict[str, Any]:
    return {
        "template_id": "geo_mmm",
        "questions": [
            {"question_id": "kpi", "answer": "net_sales", "options": ["net_sales", "media"],
             "candidates": [{"column": "net_sales", "confidence": 0.7,
                             "reason_plain": "stored as target"}]},
            {"question_id": "spend", "answer": ["media"], "options": ["media"], "candidates": []},
            {"question_id": "geo", "answer": None, "options": [], "candidates": []},
        ],
        "unassigned": [],
        "issues": [
            {"code": "GUIDED_ANSWERS_INVALID", "severity": "error", "pointer": "/answers/geo",
             "message": "the dataset has no dimension with text or numbers. It is needed for "
             'the question "Which column names the market or region?"',
             "suggested_action": "Use another dataset, or upload a file that has this column."}
        ],
        "columns": [{"name": "net_sales", "dtype": "number", "n_rows": 10, "origin": "variable"}],
    }  # fmt: skip


def test_detect_stored_asks_for_the_datasets_own_names(
    mapi: Invoke, api: respx.MockRouter, example: Ex
) -> None:
    detect = api.post(f"{V1}/guided/detect-roles").respond(200, json=_stored_suggestions(example))
    res = mapi(*CONN, "guided", "detect", "geo_mmm", "--dataset", REF, "--stored")
    assert res.exit_code == 0, res.output
    assert body_of(detect) == {"template_id": "geo_mmm", "dataset": REF, "stored": True}
    assert "net_sales" in res.stdout and "stored as target" in res.stdout
    # what the dataset lacks is shown, in the server's plain words
    assert "the dataset has no dimension with text or numbers" in res.output
    # --stored is about a stored dataset
    res = mapi(*CONN, "guided", "detect", "geo_mmm", "--columns", __file__, "--stored")
    assert res.exit_code == 1 and "--stored needs --dataset" in res.output
    # unchanged without the flag: the upload's columns, no 'stored' key
    api.post(f"{V1}/guided/detect-roles").respond(200, json=example(RoleSuggestions))
    res = mapi(*CONN, "guided", "detect", "geo_mmm", "--dataset", REF)
    assert res.exit_code == 0, res.output
    assert body_of(detect) == {"template_id": "geo_mmm", "dataset": REF}


def test_draft_on_a_stored_dataset_sends_no_upload_fields(
    mapi: Invoke, api: respx.MockRouter, example: Ex, tmp_path: Path
) -> None:
    detect = api.post(f"{V1}/guided/detect-roles").respond(200, json=_stored_suggestions(example))
    stored = {**example(GuidedDraft), "dataset_ref": REF, "mapping": None}
    draft = api.post(f"{V1}/guided/drafts").respond(200, json=stored)
    yaml_out = tmp_path / "spec.yaml"
    res = mapi(
        *CONN, "guided", "draft", "geo_mmm", "--name", "eu-geo-mmm", "--stored-dataset", REF,
        "--detect", "-a", "date=wk", "--yaml-out", str(yaml_out),
    )  # fmt: skip
    assert res.exit_code == 0, res.output
    # --detect reads the stored dataset, in its own names
    assert body_of(detect) == {"template_id": "geo_mmm", "dataset": REF, "stored": True}
    sent = body_of(draft)
    assert sent["stored_dataset"] == REF and sent["name"] == "eu-geo-mmm"
    assert sent["answers"] == {"kpi": "net_sales", "spend": ["media"], "date": "wk"}
    assert "dataset" not in sent and "columns" not in sent and sent.get("format", "csv") == "csv"
    assert REF in res.stdout and yaml_out.read_text().startswith("apiVersion: mapi/v1")
    assert "nothing to ingest" in res.output  # there is no mapping to write or to upload with


def test_draft_refuses_upload_options_with_a_stored_dataset(
    mapi: Invoke, api: respx.MockRouter, example: Ex, tmp_path: Path
) -> None:
    draft = api.post(f"{V1}/guided/drafts").respond(200, json=example(GuidedDraft))
    csv = tmp_path / "media.csv"
    csv.write_text(CSV)
    base = (*CONN, "guided", "draft", "geo_mmm", "--name", "eu-geo-mmm")
    # which data: a usage error (exit status 2), as a missing --dataset always was
    cases: list[tuple[tuple[str, ...], int, str]] = [
        ((), 2, "give --dataset"),
        (("--dataset", "eu_media", "--stored-dataset", REF), 2, "not both"),
        (("--stored-dataset", REF, "--csv", str(csv)), 1, "--csv is for an upload"),
        (("--stored-dataset", REF, "--format", "mff"), 1, "--format is for an upload"),
        (
            ("--stored-dataset", REF, "--mapping-out", str(tmp_path / "m.json")),
            1,
            "--mapping-out is for an upload",
        ),
    ]
    for extra, status, words in cases:
        res = mapi(*base, *extra)
        assert res.exit_code == status, (extra, res.output)
        assert words in " ".join(res.output.split()), (extra, res.output)
    assert not draft.called  # refused before any request


def test_draft_for_an_upload_is_unchanged(
    mapi: Invoke, api: respx.MockRouter, example: Ex, tmp_path: Path
) -> None:
    draft = api.post(f"{V1}/guided/drafts").respond(200, json=example(GuidedDraft))
    mapping_out = tmp_path / "mapping.json"
    res = mapi(
        *CONN, "guided", "draft", "geo_mmm", "--name", "eu-geo-mmm", "--dataset", "eu_media",
        "-a", "kpi=revenue_eur", "--mapping-out", str(mapping_out),
    )  # fmt: skip
    assert res.exit_code == 0, res.output
    assert body_of(draft) == {
        "template_id": "geo_mmm",
        "name": "eu-geo-mmm",
        "dataset": "eu_media",
        "format": "csv",
        "answers": {"kpi": "revenue_eur"},
        "lift_tests": [],
    }
    written = json.loads(mapping_out.read_text())
    want = example(GuidedDraft)["mapping"]
    assert written["wide"]["spend"]["columns"] == want["wide"]["spend"]["columns"]
    assert set(written["dims"]) == set(want["dims"])
    assert "nothing to ingest" not in res.output


def test_help_names_the_stored_options(mapi: Invoke) -> None:
    detect = mapi("guided", "detect", "--help").output
    assert "--stored" in detect and "own dims and variables" in " ".join(detect.split())
    draft = " ".join(mapi("guided", "draft", "--help").output.split())
    assert "--stored-dataset" in draft and "already stored" in draft
