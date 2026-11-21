"""Guided on a dataset that is already stored (v0.23): the draft binds the template to the
dataset's own dims and variables and carries no ingest mapping, a dataset that cannot answer
a required question is refused in plain words, and the upload path is unchanged."""

from __future__ import annotations

import hashlib
import json
from typing import Any

import pytest
from mapi_spec.errors import ErrorCode, MapiError, Severity
from mapi_spec.guided import (
    GUIDED_TEMPLATES,
    ColumnProfile,
    DetectRolesRequest,
    GuidedAnswers,
    GuidedDraft,
    GuidedTemplate,
    build_draft,
    draft_schema,
    guided_lock_issues,
    suggest_roles,
)
from mapi_spec.refs import DatasetRef
from mapi_spec.schema import DataSchema
from pydantic import ValidationError

pytestmark = pytest.mark.unit

TEMPLATE_IDS = sorted(GUIDED_TEMPLATES)


# ------------------------------------------------------------------- the upload path, pinned


def upload_request(
    template: GuidedTemplate, *, fmt: str = "csv", profiles: bool = True
) -> GuidedAnswers:
    """Answers to every question of ``template`` as an upload gives them: one made-up column
    for a ``column`` question, two for a ``columns`` question, the default (or the first
    choice, the lower bound, a date) for the rest."""
    answers: dict[str, Any] = {}
    columns: list[dict[str, Any]] = []
    for q in template.questions:
        if q.kind in ("column", "columns"):
            stem = q.keywords[0] if q.keywords else q.id
            names = (
                [f"{q.id.title()} Col"] if q.kind == "column" else [f"{stem}_alpha", f"{stem}_beta"]
            )
            answers[q.id] = names[0] if q.kind == "column" else names
            dtype = q.accepts[0] if q.accepts else "number"
            for n in names:
                col: dict[str, Any] = {"name": n, "dtype": dtype, "n_rows": 520}
                if dtype == "date":
                    col["detected_freq"] = "W-SUN"
                columns.append(col)
        elif q.default is not None:
            continue
        elif q.kind == "choice":
            answers[q.id] = q.choices[0].value
        elif q.kind == "number":
            answers[q.id] = q.minimum if q.minimum is not None else 1
        elif q.required:
            answers[q.id] = "north, south" if q.as_list else "2025-06-01"
    return GuidedAnswers.model_validate(
        {
            "template_id": template.id,
            "name": f"{template.id.replace('_', '-')}-draft",
            "dataset": "media",
            "format": fmt,
            "answers": answers,
            **({"columns": columns} if profiles else {}),
        }
    )


UPLOAD_CASES = [("csv", True), ("csv", False), ("mff", False)]


def upload_digests() -> dict[str, dict[str, str]]:
    """``{template: {"<format>/<profiles or names>": sha256}}`` of the upload drafts (mapping,
    spec, YAML and issues) as JSON."""
    out: dict[str, dict[str, str]] = {}
    for tid in TEMPLATE_IDS:
        for fmt, profiles in UPLOAD_CASES:
            req = upload_request(GUIDED_TEMPLATES[tid], fmt=fmt, profiles=profiles)
            draft = build_draft(GUIDED_TEMPLATES[tid], req, project="growth")
            text = json.dumps(draft.model_dump(mode="json"), sort_keys=True, separators=(",", ":"))
            case = f"{fmt}/{'profiles' if profiles else 'names'}"
            out.setdefault(tid, {})[case] = hashlib.sha256(text.encode()).hexdigest()
    return out


# Computed with this file's ``upload_digests`` against the code before v0.23 (the release that
# added stored datasets): an upload draft must stay the same, byte for byte.
UPLOAD_GOLDEN: dict[str, dict[str, str]] = {
    "campaign_impact": {
        "csv/names": "9e04ce441f6eaf708a79e62caaa1ebad9449d2292f40b8cba22e7709bd487d04",
        "csv/profiles": "2751f89e3b76efbb42fea73098b9fb2e5746da929cccb7feff2701890e533a17",
        "mff/names": "1bc4d3d56b9e89d7f4f9e8e220faef30c83198adecb002be46aa4ece1ce9a9cd",
    },
    "customer_choice": {
        "csv/names": "7a02ca1a8660bab1d7d8e29444bba7fb69f44ae93f937a3c7940993846fb2944",
        "csv/profiles": "7a02ca1a8660bab1d7d8e29444bba7fb69f44ae93f937a3c7940993846fb2944",
        "mff/names": "70135658c3a52d9818052bcdf492ce069bc12c5d114849b82a193505efb6602d",
    },
    "geo_lift": {
        "csv/names": "e34dfd8dd018c3e1d9842bb9a464d746db6d2eb3f02052c75732b78eb0ee1589",
        "csv/profiles": "afdf19b8e028fbcf9714fe0ab92f5bf6c41ab2c30c814c70eaee47a7d7299e8a",
        "mff/names": "74eb6af7f2fa79c0610e93ce0b7081a0e4c4661347b058f5fa1a0226363875b1",
    },
    "geo_mmm": {
        "csv/names": "976b51325df6c4d14e48a99322912b0c188609abd15993deec8c88110191221a",
        "csv/profiles": "399b816d82b0e2443d9d692ac3e708fd5a86b9bc0322da37026afd9b10b7df4b",
        "mff/names": "2b4f16c487a9f3d4b40cd2566446292257903a789af906bbd35b9285b902c9d4",
    },
    "mediated_mmm": {
        "csv/names": "56e33d9589d8003cb4e2e8faa80bc98a1d76a81a24afde55ce65737976f4d42f",
        "csv/profiles": "d0163d0895a8b86e30d3d4498030d00571dc17332c1ae2027447c1453757f37b",
        "mff/names": "716c2ae44ef301447818036a1c542902c1e65c85e618d20f4519a32e8ba4c9a1",
    },
    "multi_kpi_mmm": {
        "csv/names": "540ac06c5c73f2f1fa274bdf90d3e691f10c9e98e267c4d1a8724ac0c69da843",
        "csv/profiles": "cb56b52e0f9bec42972d66a631d332ff3628de6421e4bffd31239c883b666418",
        "mff/names": "2b18b8a5ba637acdcceba3a5ef959ad6282c74b41486b58b4aff1e49c0935826",
    },
    "store_demand": {
        "csv/names": "a4561ac4c45863930c693acd11fed02d57bb4efd51c5a5752248ce3b472c9443",
        "csv/profiles": "f290781ae439a3ddc26a00ac0b9d50eadec69ab1c28eba25ae15846391e425d7",
        "mff/names": "5e93f091c3de82f44e0fd6999dc1e248c9baea4bf12a3dae918881e91995acd4",
    },
    "weekly_forecast": {
        "csv/names": "4591436d97d83f7c7a9ce7da1ed5c7a417f4b8d4c346a371cb3c084318630c26",
        "csv/profiles": "5aa0f23d5be1870f3ec2479014e9451f1269fcb93da1f88a43d208f034485759",
        "mff/names": "f201c6a11fdebaf625b4423a58a41cebfb9d181d6b3083df866c54a642a6850b",
    },
}


def test_upload_drafts_are_byte_identical_to_the_release_before_stored_datasets() -> None:
    assert upload_digests() == UPLOAD_GOLDEN


def test_upload_requests_and_suggestions_carry_no_new_keys() -> None:
    req = upload_request(GUIDED_TEMPLATES["geo_mmm"])
    dumped = req.model_dump(mode="json")
    assert "stored_dataset" not in dumped and dumped["dataset"] == "media"
    detect = DetectRolesRequest.model_validate(
        {"template_id": "geo_mmm", "dataset": "dataset://growth/media@latest"}
    )
    assert set(detect.model_dump(mode="json")) == {"template_id", "dataset", "columns"}
    sug = suggest_roles(GUIDED_TEMPLATES["geo_mmm"], req.columns or []).model_dump(mode="json")
    assert set(sug) == {"template_id", "questions", "unassigned", "issues"}
    assert all(set(q) == {"question_id", "candidates", "answer"} for q in sug["questions"])


# ----------------------------------------------------------------------------- stored drafts


def stored_request(
    template: GuidedTemplate, upload: GuidedAnswers, draft: GuidedDraft, ref: str
) -> GuidedAnswers:
    """The same answers given against the dataset the upload became: a dim question names
    the dim, a wide question the one variable that holds every column, the rest the
    variables."""
    assert draft.mapping is not None
    by_column = {
        **{dm.column: name for name, dm in draft.mapping.dims.items()},
        **{vm.column: name for name, vm in draft.mapping.vars.items()},
    }
    answers: dict[str, Any] = {}
    for q in template.questions:
        value = upload.answers.get(q.id)
        if value is None:
            continue
        if q.kind == "column":
            answers[q.id] = by_column[str(value)]
        elif q.kind == "columns" and q.wide_dim is not None:
            answers[q.id] = [q.as_var]
        elif q.kind == "columns":
            assert isinstance(value, list)
            answers[q.id] = [by_column[str(v)] for v in value]
        else:
            answers[q.id] = value
    return GuidedAnswers.model_validate(
        {
            "template_id": template.id,
            "name": upload.name,
            "stored_dataset": ref,
            "answers": answers,
        }
    )


@pytest.mark.parametrize("template_id", TEMPLATE_IDS)
def test_a_stored_draft_equals_the_upload_draft_of_the_same_data(template_id: str) -> None:
    """Every template: ingest what the upload draft promises, then ask the same questions of
    that dataset. The spec is the same document, and nothing is ingested."""
    template = GUIDED_TEMPLATES[template_id]
    upload = upload_request(template)
    first = build_draft(template, upload, project="growth")
    assert first.mapping is not None
    schema = draft_schema(first.mapping, upload.columns)
    again = build_draft(
        template,
        stored_request(template, upload, first, "dataset://growth/media@latest"),
        project="growth",
        stored=schema,
    )
    assert again.mapping is None
    assert again.dataset_ref == first.dataset_ref == "dataset://growth/media@latest"
    assert again.spec == first.spec and again.yaml == first.yaml
    assert [i for i in again.issues if i.severity is Severity.ERROR] == []
    # a project locked to Guided mode stores it like any other Guided spec
    assert guided_lock_issues(again.spec) == []


GEO = DataSchema.model_validate(
    {
        "dims": {
            "wk": {"kind": "time", "policy": "extend", "freq": "W-SUN"},
            "region": {"kind": "categorical"},
            "media_channel": {"kind": "categorical"},
        },
        "vars": {
            "net_sales": {"dims": ["wk", "region"], "dtype": "float64", "role": "target"},
            "media": {
                "dims": ["wk", "region", "media_channel"],
                "dtype": "float64",
                "role": "spend",
            },
            "avg_price": {"dims": ["wk", "region"], "dtype": "float64", "role": "control"},
            "note": {"dims": ["wk", "region"], "dtype": "str"},
        },
    }
)
GEO_ANSWERS: dict[str, Any] = {
    "kpi": "net_sales", "date": "wk", "geo": "region", "spend": ["media"],
    "controls": ["avg_price"],
}  # fmt: skip


def _stored(
    template_id: str,
    answers: dict[str, Any],
    schema: DataSchema,
    ref: str = "dataset://growth/eu_media@v3",
) -> GuidedDraft:
    template = GUIDED_TEMPLATES[template_id]
    req = GuidedAnswers.model_validate(
        {"template_id": template_id, "name": "reuse", "stored_dataset": ref, "answers": answers}
    )
    return build_draft(template, req, project="growth", stored=schema)


def _data(draft: GuidedDraft) -> dict[str, Any]:
    data = draft.spec["data"]
    assert isinstance(data, dict)
    return data


def test_a_stored_draft_binds_a_dataset_that_names_things_its_own_way() -> None:
    """A dataset ingested in Expert mode: the template's names (``spend`` by ``channel``) are
    bound to the dataset's (``media`` by ``media_channel``); the chosen version is kept."""
    draft = _stored("geo_mmm", GEO_ANSWERS, GEO)
    assert draft.mapping is None
    assert draft.dataset_ref == "dataset://growth/eu_media@v3"
    assert _data(draft)["dataset"] == "dataset://growth/eu_media@v3"
    assert _data(draft)["bind"] == {
        "dims": {"geo": "region", "channel": "media_channel", "time": "wk"},
        "vars": {"y": "net_sales", "spend": "media"},
    }
    assert "dataset: dataset://growth/eu_media@v3" in draft.yaml
    assert draft.issues == []
    assert guided_lock_issues(draft.spec) == []
    # no version named: the newest one, like an upload
    latest = _stored("geo_mmm", GEO_ANSWERS, GEO, "dataset://growth/eu_media")
    assert latest.dataset_ref == "dataset://growth/eu_media@latest"


def test_a_stored_draft_adds_the_binding_a_template_leaves_out() -> None:
    """``customer_choice`` binds neither ``price`` nor ``promo`` (an upload names them so):
    a stored dataset's own names are added to the binding, on one shared product dim."""
    schema = DataSchema.model_validate(
        {
            "dims": {
                "household": {"kind": "categorical"},
                "visit": {"kind": "index", "policy": "extend"},
                "sku": {"kind": "categorical"},
            },
            "vars": {
                "bought": {"dims": ["household", "visit"], "dtype": "str", "role": "target"},
                "shelf_price": {"dims": ["household", "visit", "sku"], "dtype": "float64"},
                "on_deal": {"dims": ["household", "visit", "sku"], "dtype": "bool"},
            },
        }
    )
    answers = {"choice": "bought", "customer": "household", "occasion": "visit",
               "prices": ["shelf_price"], "promos": ["on_deal"]}  # fmt: skip
    bind = _data(_stored("customer_choice", answers, schema))["bind"]
    assert bind == {
        "dims": {"hh": "household", "trip": "visit", "product": "sku"},
        "vars": {"y": "bought", "price": "shelf_price", "promo": "on_deal"},
    }


def test_wide_answers_must_agree_about_the_dim_they_share() -> None:
    """Price and promotion are both per product: two variables along different dims cannot
    both be it. And two wide dims of a template are never the same dataset dim."""
    choice = DataSchema.model_validate(
        {
            "dims": {
                "household": {"kind": "categorical"},
                "visit": {"kind": "index", "policy": "extend"},
                "sku": {"kind": "categorical"},
                "shop": {"kind": "categorical"},
            },
            "vars": {
                "bought": {"dims": ["household", "visit"], "dtype": "str", "role": "target"},
                "shelf_price": {"dims": ["household", "visit", "sku"], "dtype": "float64"},
                "on_deal": {"dims": ["household", "visit", "shop"], "dtype": "bool"},
            },
        }
    )
    answers = {"choice": "bought", "customer": "household", "occasion": "visit",
               "prices": ["shelf_price"], "promos": ["on_deal"]}  # fmt: skip
    with pytest.raises(MapiError) as exc:
        _stored("customer_choice", answers, choice)
    assert exc.value.pointer == "/answers/promos"
    assert "varies by 'shop', which does not agree with the other answers about product" in str(
        exc.value
    )
    national = DataSchema.model_validate(
        {
            "dims": {"wk": {"kind": "time", "policy": "extend"}, "line": {"kind": "categorical"}},
            "vars": {
                "sales": {"dims": ["wk", "line"], "dtype": "float64", "role": "target"},
                "media": {"dims": ["wk", "line"], "dtype": "float64", "role": "spend"},
            },
        }
    )
    with pytest.raises(MapiError) as exc:
        _stored("multi_kpi_mmm", {"kpis": ["sales"], "date": "wk", "spend": ["media"]}, national)
    assert exc.value.pointer == "/answers/spend"
    assert "does not agree with the other answers about channel" in str(exc.value)


@pytest.mark.parametrize(
    ("change", "pointer", "words"),
    [
        ({"kpi": "nope"}, "/answers/kpi", "no variable 'nope'"),
        ({"kpi": "region", "geo": None}, "/answers/kpi", "no variable 'region'"),
        ({"date": "avg_price", "controls": []}, "/answers/date", "no dimension 'avg_price'"),
        ({"date": "region", "geo": "media_channel"}, "/answers/date", "holds text"),
        ({"kpi": "note"}, "/answers/kpi", "holds text"),
        ({"spend": ["media", "avg_price"]}, "/answers/spend", "one variable"),
        ({"spend": ["avg_price"], "controls": []}, "/answers/spend", "channel"),
        ({"kpi": "media", "spend": ["net_sales"]}, "/answers/kpi", "media_channel"),
        ({"controls": ["net_sales"]}, "/answers/controls", "already the answer"),
        ({"kpi": None}, "/answers/kpi", "Which column is the result"),
    ],
)
def test_stored_answers_that_the_dataset_cannot_give_are_refused(
    change: dict[str, Any], pointer: str, words: str
) -> None:
    answers = {k: v for k, v in {**GEO_ANSWERS, **change}.items() if v is not None}
    with pytest.raises(MapiError) as exc:
        _stored("geo_mmm", answers, GEO)
    assert exc.value.code is ErrorCode.GUIDED_ANSWERS_INVALID
    assert exc.value.pointer == pointer
    assert words in str(exc.value)


def test_a_dataset_that_does_not_fit_the_template_is_refused_by_name() -> None:
    """A weekly series has no market dim and no variable by channel: the draft says which
    question the dataset cannot answer before it looks at any answer."""
    series = DataSchema.model_validate(
        {
            "dims": {"t": {"kind": "time", "policy": "extend"}},
            "vars": {"y": {"dims": ["t"], "dtype": "float64", "role": "target"}},
        }
    )
    with pytest.raises(MapiError) as exc:
        _stored("geo_mmm", {"kpi": "y", "date": "t"}, series)
    assert exc.value.code is ErrorCode.GUIDED_ANSWERS_INVALID
    assert exc.value.pointer == "/answers/geo"
    assert str(exc.value) == (
        "the dataset has no dimension with text or numbers. It is needed for the question "
        '"Which column names the market or region?"'
    )
    # the same dataset fits the weekly forecast
    draft = _stored("weekly_forecast", {"kpi": "y", "date": "t"}, series)
    assert _data(draft)["bind"] == {"dims": {"t": "t"}, "vars": {"y": "y"}}


def test_variables_no_answer_uses_stay_in_a_stored_dataset() -> None:
    """``controls`` only decides which columns an upload ingests; a stored dataset keeps
    every variable, so the draft says which ones the model still reads."""
    answers = {**GEO_ANSWERS, "controls": []}
    draft = _stored("geo_mmm", answers, GEO)
    [issue] = draft.issues
    assert issue.severity is Severity.WARNING and issue.pointer == "/answers/controls"
    assert "'avg_price'" in issue.message and "note" not in issue.message
    # campaign_impact names its controls in the settings: leaving one out is the user's choice
    series = DataSchema.model_validate(
        {
            "dims": {"day": {"kind": "time", "policy": "extend"}},
            "vars": {
                "sales": {"dims": ["day"], "dtype": "float64", "role": "target"},
                "search": {"dims": ["day"], "dtype": "float64"},
            },
        }
    )
    draft = _stored("campaign_impact", {"kpi": "sales", "date": "day", "start": "2025-06-01"},
                    series)  # fmt: skip
    assert draft.issues == []


# --------------------------------------------------------------------------- stored detection


def test_stored_detection_offers_the_datasets_own_names() -> None:
    from mapi_spec.guided import suggest_stored_roles

    sug = suggest_stored_roles(GUIDED_TEMPLATES["geo_mmm"], GEO)
    by_q = {q.question_id: q for q in sug.questions}
    assert {q: by_q[q].answer for q in GEO_ANSWERS} == GEO_ANSWERS
    # every name that can answer, whatever it is called
    assert by_q["date"].options == ["wk"]
    assert by_q["geo"].options == ["region", "media_channel"]
    assert by_q["kpi"].options == ["net_sales", "media", "avg_price"]
    assert by_q["spend"].options == ["net_sales", "media", "avg_price"]  # two dims or more
    assert by_q["frequency"].options is None and by_q["frequency"].answer == "weekly"
    assert "stored as spend" in by_q["spend"].candidates[0].reason_plain
    assert sug.columns is not None
    assert [(c.name, c.origin) for c in sug.columns][:4] == [
        ("wk", "dim"), ("region", "dim"), ("media_channel", "dim"), ("net_sales", "variable"),
    ]  # fmt: skip
    assert sug.issues == []


def test_stored_detection_finds_a_variable_by_its_role_alone() -> None:
    """Expert names say nothing (``y``, ``x``): the stored roles still pre-fill the answers."""
    from mapi_spec.guided import suggest_stored_roles

    schema = DataSchema.model_validate(
        {
            "dims": {"t": {"kind": "time", "policy": "extend"}, "g": {"kind": "categorical"},
                     "c": {"kind": "categorical"}},
            "vars": {
                "y": {"dims": ["t", "g"], "dtype": "float64", "role": "target"},
                "x": {"dims": ["t", "g", "c"], "dtype": "float64", "role": "spend"},
            },
        }
    )  # fmt: skip
    sug = suggest_stored_roles(GUIDED_TEMPLATES["geo_mmm"], schema)
    by_q = {q.question_id: q.answer for q in sug.questions}
    assert by_q["kpi"] == "y" and by_q["spend"] == ["x"] and by_q["date"] == "t"


def test_stored_detection_says_what_a_dataset_lacks() -> None:
    from mapi_spec.guided import suggest_stored_roles

    series = DataSchema.model_validate(
        {
            "dims": {"t": {"kind": "time", "policy": "extend"}},
            "vars": {"y": {"dims": ["t"], "dtype": "float64", "role": "target"}},
        }
    )
    sug = suggest_stored_roles(GUIDED_TEMPLATES["geo_mmm"], series)
    errors = [i for i in sug.issues if i.severity is Severity.ERROR]
    assert [i.pointer for i in errors] == ["/answers/geo", "/answers/spend"]
    assert errors[0].message == (
        "the dataset has no dimension with text or numbers. It is needed for the question "
        '"Which column names the market or region?"'
    )
    assert errors[1].message == (
        "the dataset has no variable with numbers for each channel. It is needed for the "
        'question "Which columns are media spend (one per channel)?"'
    )
    assert all(i.suggested_action for i in errors)
    # no second, vaguer message for the same question
    assert [i.pointer for i in sug.issues] == ["/answers/geo", "/answers/spend"]
    assert suggest_stored_roles(GUIDED_TEMPLATES["weekly_forecast"], series).issues == []


# ---------------------------------------------------------------------------------- requests


def test_a_request_names_an_upload_or_a_stored_dataset_never_both() -> None:
    base = {"template_id": "geo_mmm", "name": "x", "answers": {}}
    stored = GuidedAnswers.model_validate({**base, "stored_dataset": "dataset://growth/media@v2"})
    assert stored.dataset is None and str(stored.stored_dataset) == "dataset://growth/media@v2"
    for bad in (
        base,
        {**base, "dataset": "media", "stored_dataset": "dataset://growth/media"},
        {**base, "stored_dataset": "dataset://growth/media", "format": "parquet"},
        {**base, "stored_dataset": "dataset://growth/media",
         "columns": [{"name": "a", "dtype": "number", "n_rows": 1}]},
    ):  # fmt: skip
        with pytest.raises(ValidationError):
            GuidedAnswers.model_validate(bad)
    with pytest.raises(ValidationError):
        DetectRolesRequest.model_validate(
            {"template_id": "geo_mmm", "stored": True,
             "columns": [ColumnProfile(name="a", dtype="number", n_rows=1).model_dump()]}
        )  # fmt: skip
    ok = DetectRolesRequest.model_validate(
        {"template_id": "geo_mmm", "stored": True, "dataset": "dataset://growth/media"}
    )
    assert ok.stored is True
    assert DetectRolesRequest.model_validate(ok.model_dump(mode="json")) == ok


@pytest.mark.parametrize(
    "dump",
    [
        {},  # every field, defaults included
        {"exclude_none": True},  # how mapi_client serialises a request body
        {"exclude_unset": True},
    ],
)
def test_a_stored_request_survives_being_serialised(dump: dict[str, bool]) -> None:
    """A client that sends a model with its defaults (``format: csv``, ``columns: null``)
    still sends a correct stored request."""
    stored = GuidedAnswers.model_validate(
        {"template_id": "geo_mmm", "name": "x", "answers": GEO_ANSWERS,
         "stored_dataset": "dataset://growth/media@v2"}
    )  # fmt: skip
    wire = stored.model_dump(mode="json", by_alias=True, **dump)
    assert "dataset" not in wire and wire["stored_dataset"] == "dataset://growth/media@v2"
    again = GuidedAnswers.model_validate(wire)
    assert again == stored
    draft = build_draft(GUIDED_TEMPLATES["geo_mmm"], again, project="growth", stored=GEO)
    assert draft.mapping is None and draft.dataset_ref == "dataset://growth/media@v2"


def test_a_stored_draft_needs_the_datasets_schema_and_project() -> None:
    template = GUIDED_TEMPLATES["geo_mmm"]
    req = GuidedAnswers.model_validate(
        {"template_id": "geo_mmm", "name": "x", "answers": GEO_ANSWERS,
         "stored_dataset": "dataset://other/eu_media"}
    )  # fmt: skip
    with pytest.raises(MapiError) as exc:
        build_draft(template, req, project="growth", stored=GEO)
    assert exc.value.pointer == "/stored_dataset" and "another project" in str(exc.value)
    here = req.model_copy(update={"stored_dataset": DatasetRef.parse("dataset://growth/eu_media")})
    with pytest.raises(ValueError, match="schema"):
        build_draft(template, here, project="growth")
    upload = upload_request(template)
    with pytest.raises(ValueError, match="stored_dataset"):
        build_draft(template, upload, project="growth", stored=GEO)
