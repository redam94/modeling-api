"""Run submission: resolve, statically validate, pin inputs, then CREATED → QUEUED.

The API owns ``CREATED``/``REJECTED`` (plan §8.3). Requests that fail static validation are
refused with the first error's code (no run is created); accepted runs go straight to
``QUEUED`` for the dispatcher. Every input object is pinned to a generation here, so the
RunSpec built later signs exactly what was validated.
"""

from __future__ import annotations

import asyncio
import copy
from collections.abc import Sequence
from datetime import timedelta
from typing import Any, Final, NamedTuple

from mapi_spec._types import Duration
from mapi_spec.api import RunCreate, RunRetry
from mapi_spec.audit import AuditAction, AuditOutcome
from mapi_spec.capabilities import Capabilities
from mapi_spec.collection import (
    BASE_INFO_INPUT,
    BASE_MANIFEST_INPUT,
    COLLECTION_INFO,
    COLLECTION_MANIFEST,
    INGEST_MANIFEST_INPUT,
    PACK_OBJECT_PREFIX,
    CollectionInfo,
    CollectionIngest,
    CollectionOptions,
    info_input,
    pack_input,
    part_input,
)
from mapi_spec.coords import DataSummary
from mapi_spec.errors import ErrorCode, Issue, MapiError, ValidationFailed
from mapi_spec.executor import PLUGIN_KINDS, RunKind
from mapi_spec.guided import GUIDED_LABEL
from mapi_spec.ingest import IngestAssembly
from mapi_spec.jobs import (
    BUNDLE_MANIFEST_OUTPUT,
    DATATREE_OUTPUT,
    FIT_BUNDLE,
    INGEST_DATA,
    INPUT_BUNDLE,
    INPUT_BUNDLE_MANIFEST,
    INPUT_DATASET,
    INPUT_EXTEND_BASE,
    INPUT_HISTORY,
    INPUT_PLOTS,
    INPUT_SCENARIO,
    INPUT_UPLOAD,
    DeriveJob,
    DescribeJob,
    EvaluateJob,
    IngestJob,
    IngestSource,
    InspectJob,
    RenderJob,
    parse_model_job_params,
    side_table_input,
    upload_input,
)
from mapi_spec.library import LABEL_MODEL, LABEL_PREP, LABEL_TEMPLATE
from mapi_spec.loader import spec_hash
from mapi_spec.plugins import OverlayPin
from mapi_spec.quotas import QuotaDemand, default_priority
from mapi_spec.refs import DatasetRef
from mapi_spec.resources import RESOURCE_CLASSES, ResourceClass
from mapi_spec.run import Actor, RunState, RunTrigger
from mapi_spec.spec import DEFAULT_FIT_SEED, FutureCovariates, ModelSpec, ScoreRequest
from mapi_spec.storage import NotFound as StorageNotFound
from mapi_spec.tenancy import Action, ResourceKind, TrustTier, untrusted_placement_problem
from pydantic import JsonValue
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from mapi_server.context import ServerContext
from mapi_server.db import models as m
from mapi_server.errors import Conflict, NotFoundError, ProblemWithHeaders
from mapi_server.executors import PlacementRefused, placement_refusal, reported_caps
from mapi_server.services.audit import write_audit
from mapi_server.services.bundles import verified_bundle_object, verify_bundle_inputs
from mapi_server.services.cost import run_estimate
from mapi_server.services.evidence import placement_problem
from mapi_server.services.experiments import check_run_experiment
from mapi_server.services.plugins.gate import pins_problem
from mapi_server.services.plugins.refs import (
    document_ids,
    merge_pins,
    model_version_pins,
    spec_catalog_ids,
)
from mapi_server.services.plugins.view import pins_from, resolve_pins, view_catalogs
from mapi_server.services.quotas import admit_run
from mapi_server.services.runs import Scope, apply_transition, create_run, now
from mapi_server.services.runspec import StoredRef, run_pins
from mapi_server.services.specs import (
    COLLECTION_REFUSED,
    Validation,
    check_score_request,
    class_for_size,
    data_cap_issue,
    pin_document,
    resolve_dataset,
    score_draw_cap,
    validate_document,
)
from mapi_server.services.verification import require_uploaded_code_allowed
from mapi_server.settings import Profile

__all__ = [
    "COLLECTION_REFUSED",
    "DEFAULT_TIMEOUT_S",
    "LINEAGE_LABELS",
    "admit",
    "collection_ingest_timeout_s",
    "data_object_name",
    "data_ref",
    "dataset_inputs",
    "lineage_labels",
    "refuse_collection",
    "submit_collection_ingest",
    "submit_describe",
    "submit_ingest",
    "submit_inspect",
    "submit_model_run",
    "submit_retry",
    "submit_run",
    "submit_spec_run",
]

DEFAULT_TIMEOUT_S = 1800
BUNDLE_INPUT = INPUT_BUNDLE
COLLECTION_INGEST_BASE_S = 1800
COLLECTION_INGEST_BYTES_PER_S = 20 * 1000**2
"""A collection ingest streams its parts: 30 min plus 1 s per 20 MB of parts (max 24 h)."""
MAX_INGEST_TIMEOUT_S = 24 * 3600


def data_object_name(dv: m.DatasetVersion) -> str:
    """The data object of a dataset version: ``data.tree.zip`` for a tree version (M4),
    ``manifest.parquet`` for a collection (v0.15), else ``data.zarr.zip``."""
    if dv.layout == "collection":
        return COLLECTION_MANIFEST
    return DATATREE_OUTPUT if dv.layout == "tree" else INGEST_DATA


def refuse_collection(dv: m.DatasetVersion, pointer: str = "") -> None:
    """``SCHEMA_INVALID`` for a collection version where only a dataset (or tree) fits."""
    if dv.layout == "collection":
        raise MapiError(COLLECTION_REFUSED, code=ErrorCode.SCHEMA_INVALID, pointer=pointer)


def data_ref(dv: m.DatasetVersion, name: str | None = None) -> dict[str, Any]:
    """The generation-pinned input ref of a version's data (``name`` defaults to
    :func:`data_object_name`; the RunSpec then tells the runner its layout). A collection
    version is refused (:data:`COLLECTION_REFUSED`): its data is several objects, which
    :func:`dataset_inputs` names."""
    if name is None:
        refuse_collection(dv)
    name = name or data_object_name(dv)
    obj = dv.objects.get(name)
    if obj is None:
        raise MapiError(
            f"dataset version {dv.version} has no {name}", code=ErrorCode.REF_UNRESOLVED
        )
    return StoredRef(obj["bucket"], obj["name"], int(obj["generation"]))


def collection_info(dv: m.DatasetVersion) -> CollectionInfo:
    """The stored :class:`CollectionInfo` of a collection version."""
    if dv.layout != "collection" or not dv.collection:
        raise MapiError(
            f"dataset version {dv.version} is not an image collection",
            code=ErrorCode.REF_UNRESOLVED,
        )
    return CollectionInfo.model_validate(dv.collection)


def dataset_inputs(dv: m.DatasetVersion, prefix: str = INPUT_DATASET) -> dict[str, Any]:
    """The run inputs of a dataset version read as ``prefix``: ``{prefix: data}`` for a
    dataset or tree; for a collection (v0.15) ``{prefix: manifest.parquet,
    "<prefix>.info": collection.json, "<prefix>.pack.<i>": pack i}`` in the order of
    :attr:`CollectionInfo.packs` (the runner maps input ``i`` to ``packs[i].digest``)."""
    if dv.layout != "collection":
        return {prefix: data_ref(dv)}
    info = collection_info(dv)
    inputs: dict[str, Any] = {
        prefix: data_ref(dv, COLLECTION_MANIFEST),
        info_input(prefix): data_ref(dv, COLLECTION_INFO),
    }
    for i, pack in enumerate(info.packs):
        inputs[pack_input(i, prefix)] = data_ref(dv, PACK_OBJECT_PREFIX + pack.digest)
    return inputs


async def _accept(
    session: AsyncSession,
    ctx: ServerContext,
    run: m.Run,
    *,
    untrusted: bool = False,
    overlays: Sequence[OverlayPin] | None = None,
) -> m.Run:
    """Admit (priority, estimate, kill switches, quotas, uploaded code) and queue a
    ``CREATED`` run; ``overlays`` as in :func:`admit`."""
    await admit(session, ctx, run, untrusted=untrusted, overlays=overlays)
    await apply_transition(session, run, RunTrigger.ACCEPT, Actor.API)
    return run


_NO_OVERLAY_KINDS: Final = frozenset(
    {
        RunKind.INGEST,
        RunKind.INSPECT,
        RunKind.DESCRIBE,
        # v0.23: a template is read as data and a report is drawn from stored documents
        RunKind.TEMPLATE_CHECK,
        RunKind.REPORT,
    }
)
"""Kinds that never run plugin code (v0.19, D9): an overlay pin on them is refused."""


async def admit(
    session: AsyncSession,
    ctx: ServerContext,
    run: m.Run,
    *,
    untrusted: bool = False,
    overlays: Sequence[OverlayPin] | None = None,
    audit_action: AuditAction | None = AuditAction.RUN_CREATE,
) -> None:
    """Stamp scheduling and accounting fields, then check uploaded code, kill switches and
    quotas.

    v0.19 (D9): ``overlays`` are the pins of the uploaded plugin versions the run uses
    (computed from every catalog ref it resolved, and inherited from a model version's
    lineage). ``None`` keeps what the row holds (a resumed run; a pipeline run that set
    its own pin); a sequence replaces ``runs.overlays``. A run with pins, a plugin pipeline
    run or an ``untrusted`` caller is marked ``untrusted_code`` and must pass, before
    anything else and whether or not a request is behind it:

    * the tenant's uploaded-code rule (``IDENTITY_VERIFICATION_REQUIRED``; the public tier
      is refused in v0.19 whatever ``public_code_upload_enabled`` says);
    * every pin's gate (:func:`~mapi_server.services.plugins.gate.pins_problem`,
      ``PLUGIN_UNAVAILABLE``), checked for the person the run acts for: the caller of a
      new run or a retry, the original creator of a resumed run, the workflow run's creator
      for a node run;
    * the untrusted placement rule against the executors that reported recently
      (``UNTRUSTED_PLACEMENT_UNAVAILABLE``, 409).

    Runs created by a request are then checked against placement (an executor that reported
    recently must be able to take the tenant's tier: ``INFRA_ERROR``/503 otherwise), the kill
    switches and the token, tenant and global quotas (``QUOTA_EXCEEDED``/429, audited; no run
    is created). Platform runs (``describe``) are only stamped.
    """
    settings = ctx.settings
    kind = RunKind(run.kind)
    rc = ResourceClass(run.resource_class)
    auth = ctx.request
    # the person the pins are checked for: decided before created_by is stamped below
    acting_for = auth.user_id if overlays is not None and auth is not None else run.created_by
    if overlays is not None:
        if overlays and kind in _NO_OVERLAY_KINDS:
            raise MapiError(
                f"{kind.value} runs cannot use uploaded code. Use built-in steps only.",
                code=ErrorCode.PLUGIN_UNAVAILABLE,
            )
        run.overlays = [p.model_dump(mode="json") for p in merge_pins(overlays)]
    pins = run_pins(run)
    untrusted = untrusted or bool(pins) or kind in PLUGIN_KINDS
    run.priority = default_priority(kind).value
    run.untrusted_code = untrusted
    wall = min(settings.estimate_wall_s.get(kind.value, 300.0), float(run.timeout_s))
    estimate = run_estimate(ctx.price_table, rc, wall, max(1, run.task_count or 1))
    run.estimate = estimate.model_dump(mode="json") if estimate is not None else None
    if untrusted:  # cut line A: uploaded code needs a trusted tier or identity verification
        try:
            await require_uploaded_code_allowed(session, ctx, run.tenant_id)
            await _refuse_public_tier(session, run.tenant_id)
            if pins and kind not in PLUGIN_KINDS:
                refused = await pins_problem(
                    session, tenant_id=run.tenant_id, created_by=acting_for, pins=pins
                )
                if refused is not None:
                    raise MapiError(
                        refused.detail or refused.title, code=ErrorCode.PLUGIN_UNAVAILABLE
                    )
            elif pins and kind is RunKind.PLUGIN_DESCRIBE:
                # a describe run mounts the version it checks (not mountable for anyone
                # yet): its pin is checked against the version itself, for its uploader
                from mapi_server.services.plugins.pipeline import describe_pin_problem

                reason = await describe_pin_problem(session, run, pins, created_by=acting_for)
                if reason is not None:
                    raise MapiError(reason, code=ErrorCode.PLUGIN_UNAVAILABLE)
            await _check_untrusted_placement(ctx)
        except MapiError as exc:
            if auth is not None:
                await write_audit(
                    ctx.db,
                    [auth.audit(ctx, AuditAction.RUN_CREATE, ResourceKind.RUN,
                                AuditOutcome.DENIED, code=exc.code,
                                details=_untrusted_details(ctx, kind, pins))],
                )  # fmt: skip
            raise
    if auth is None:
        return
    run.token_id = auth.token.id if auth.token is not None else None
    run.created_by = auth.user_id
    await _check_placement(session, ctx, run, rc)
    demand = QuotaDemand(
        new_runs=1,
        vcpu_seconds=estimate.vcpu_seconds if estimate is not None else 0.0,
        fanout_tasks=max(1, run.task_count or 1),
        resource_class=rc,
    )
    tenant = await session.get(m.Tenant, run.tenant_id)
    async with ctx.db.session() as system:
        if tenant is not None:
            # refuse up front what no executor can place (trust tier, class, residency,
            # shared-tier evidence) instead of failing the run at lease
            problem = await placement_problem(
                system,
                tier=tenant.trust_tier,
                resource_class=rc,
                residency=tenant.data_residency,
                now=now(),
            )
            if problem is not None:
                detail = f"no executor can run {tenant.trust_tier}-tier work now ({problem})"
                raise MapiError(detail[:2000], code=ErrorCode.INFRA_ERROR)
        decision = await admit_run(
            session,
            system,
            tenant_id=run.tenant_id,
            token=auth.token,
            demand=demand,
            untrusted_code=untrusted,
            now=now(),
        )
    if not decision.allowed:
        assert decision.code is not None
        denied: dict[str, JsonValue] = {
            "kind": kind.value,
            "resource_class": rc.value,
            "scope": decision.scope.value if decision.scope else None,
            "limit_name": decision.limit_name.value if decision.limit_name else None,
        }
        await write_audit(
            ctx.db,
            [
                auth.audit(
                    ctx,
                    AuditAction.QUOTA_DENIED,
                    ResourceKind.RUN,
                    AuditOutcome.DENIED,
                    code=decision.code,
                    details=denied,
                )
            ],
        )
        raise ProblemWithHeaders(
            decision.message or "quota exceeded", code=decision.code, headers=decision.headers()
        )
    if audit_action is None:
        return
    details: dict[str, JsonValue] = {"kind": kind.value, "resource_class": rc.value}
    if untrusted:
        details.update(_untrusted_details(ctx, kind, pins))
    await write_audit(
        ctx.db,
        [auth.audit(ctx, audit_action, ResourceKind.RUN, resource_id=run.id, details=details)],
        session=session,
    )


def _untrusted_details(
    ctx: ServerContext, kind: RunKind, pins: Sequence[OverlayPin]
) -> dict[str, JsonValue]:
    """Audit details of an untrusted run: ids and digests only, never uploaded text."""
    out: dict[str, JsonValue] = {"kind": kind.value, "untrusted_code": True}
    if pins:
        out["overlays"] = [p.plugin_version_id for p in pins]
    if ctx.settings.dev_untrusted_code:
        out["dev_untrusted"] = True
    return out


async def _refuse_public_tier(session: AsyncSession, tenant_id: str) -> None:
    """v0.19 (D1): public-tier tenants never run uploaded code, whatever cut line B says."""
    tenant = await session.get(m.Tenant, tenant_id)
    if tenant is not None and tenant.trust_tier == TrustTier.PUBLIC.value:
        raise MapiError(
            "Public workspaces cannot run uploaded code. Built-in models and declarative "
            "specs are always available.",
            code=ErrorCode.IDENTITY_VERIFICATION_REQUIRED,
        )


async def _check_untrusted_placement(ctx: ServerContext) -> None:
    """``UNTRUSTED_PLACEMENT_UNAVAILABLE`` (409) when no executor that reported recently may
    run uploaded code (D6; the dispatcher checks again at every pick). Without any report
    the dispatcher decides."""
    max_age = timedelta(seconds=6 * ctx.settings.executor_report_interval_s)
    async with ctx.db.session() as system:
        offered = await reported_caps(system, max_age=max_age)
    if not offered:
        return
    multi = ctx.settings.profile is Profile.MULTI_TENANT
    reasons = [untrusted_placement_problem(caps, multi_tenant=multi) for caps in offered]
    if all(r is not None for r in reasons):
        raise MapiError(str(reasons[0]), code=ErrorCode.UNTRUSTED_PLACEMENT_UNAVAILABLE)


async def _check_placement(
    session: AsyncSession, ctx: ServerContext, run: m.Run, rc: ResourceClass
) -> None:
    """Refuse at admission (403) what no running executor could place for good: the
    resource class or the tenant's residency. Executors are known from their dispatchers'
    recent reports; without any, the dispatcher decides. A trust tier no executor can take
    *now* (isolation, egress and DNS enforcement, shared-tier evidence) is a platform state,
    not the tenant's: :func:`mapi_server.services.evidence.placement_problem` refuses it with
    503."""
    tenant = await session.get(m.Tenant, run.tenant_id)
    if tenant is None:
        return
    max_age = timedelta(seconds=6 * ctx.settings.executor_report_interval_s)
    async with ctx.db.session() as system:
        offered = await reported_caps(system, max_age=max_age)
    why = placement_refusal(
        offered,
        trust_tier=TrustTier.INTERNAL.value,  # no isolation requirement: class and residency
        resource_class=rc,
        residency=tenant.data_residency,
    )
    if why is not None:
        raise PlacementRefused(
            f"no executor of this platform can run this tenant's work ({why}); "
            "an operator must change the tenant's residency"
        )


async def load_revision(
    session: AsyncSession, scope: Scope, spec_id: str, revision: int
) -> tuple[m.Spec, m.SpecRevision]:
    spec = await session.get(m.Spec, spec_id)
    if spec is None or spec.tenant_id != scope.tenant_id or spec.project_id != scope.project_id:
        raise NotFoundError("spec", spec_id)
    rev = await session.get(m.SpecRevision, (spec_id, revision))
    if rev is None:
        raise NotFoundError("spec revision", f"{spec_id}@r{revision}")
    return spec, rev


LINEAGE_LABELS: Final = (LABEL_MODEL, LABEL_PREP, LABEL_TEMPLATE)


def lineage_labels(spec: ModelSpec) -> dict[str, str]:
    """The library lineage labels (:data:`LINEAGE_LABELS`) of a spec's ``metadata.labels``."""
    return {k: v for k, v in spec.metadata.labels.items() if k in LINEAGE_LABELS}


async def submit_spec_run(
    session: AsyncSession,
    ctx: ServerContext,
    *,
    kind: RunKind,
    spec_id: str,
    revision: int,
    resource_class: ResourceClass | None = None,
    timeout: Duration | None = None,
    labels: dict[str, str] | None = None,
) -> m.Run:
    """``fit`` or ``validate`` (dry-run) from a stored revision, re-validated now.

    The revision's library lineage labels (``mapi.library/*`` in ``metadata.labels``, put
    there by "Use in Build") go on the run too, under the caller's own ``labels``, so a fit
    started from Build is labelled like one from "Fit now"."""
    scope = ctx.scope
    _, rev = await load_revision(session, scope, spec_id, revision)
    # v0.19: validated against the caller's tenant catalog view (their visible uploads)
    catalogs = await view_catalogs(ctx, session, tenant_id=scope.tenant_id, user_id=_caller(ctx))
    v: Validation = await validate_document(
        session,
        scope,
        catalogs,
        document=copy.deepcopy(rev.document),
        resource_class=resource_class,
    )
    if not isinstance(v.typed, ModelSpec):
        raise MapiError(
            f"{kind.value} runs need a ModelSpec revision", code=ErrorCode.SCHEMA_INVALID
        )
    # an upload the caller may not use is PLUGIN_UNAVAILABLE (409, with why), not an
    # unknown id; the pins of the run come from the same view
    pins = pins_from(catalogs, spec_catalog_ids(v.typed))
    if not v.valid or v.resolved is None or v.dataset is None:
        raise ValidationFailed(v.issues)
    spec = v.typed
    labels = {**lineage_labels(spec), **(labels or {})}
    caps: Capabilities = v.resolved.model.capabilities
    payload = pin_document(rev.document, v)
    if isinstance(payload.get("model"), dict):
        # pin the effective seed like `use:` ranges, so lineage and replays record what the
        # runner used (it falls back to DEFAULT_FIT_SEED when the spec omits one)
        fit = payload["model"].setdefault("fit", {})
        if isinstance(fit, dict) and fit.get("seed") is None:
            fit["seed"] = DEFAULT_FIT_SEED
    if kind is RunKind.FIT and spec.model.fit.checkpoint is not None:
        checkpointable = caps.checkpointable
    else:
        checkpointable = False
    inputs = dataset_inputs(v.dataset)
    for name, tv in v.side_tables.items():
        refuse_collection(tv, f"/data/side_tables/{name}/ref")
        inputs[side_table_input(name)] = data_ref(tv)
    run = await create_run(
        session,
        scope,
        kind=kind,
        resource_class=resource_class or spec.execution.resource_class,
        timeout_s=(timeout or spec.execution.timeout).seconds,
        payload=payload,
        inputs=inputs,
        labels=labels,
        spec_id=spec_id,
        spec_revision=revision,
        spec_hash=spec_hash(payload),
        dataset_id=v.dataset.dataset_id,
        dataset_version=v.dataset.version,
        catalog_digest=v.catalog.digest if v.catalog else None,
        checkpointable=checkpointable,
    )
    return await _accept(session, ctx, run, overlays=pins)


def _caller(ctx: ServerContext) -> str | None:
    """The person a request acts for (``None`` outside requests)."""
    return ctx.request.user_id if ctx.request is not None else None


async def _ready_model_version(session: AsyncSession, scope: Scope, mv_id: str) -> m.ModelVersion:
    mv = await session.get(m.ModelVersion, mv_id)
    if mv is None or mv.tenant_id != scope.tenant_id or mv.project_id != scope.project_id:
        raise NotFoundError("model version", mv_id)
    if mv.status != "ready":
        raise Conflict(f"model version {mv_id} is {mv.status}; only ready versions can be used")
    return mv


async def _model_ref(session: AsyncSession, mv: m.ModelVersion) -> str:
    model = await session.get(m.Model, mv.model_id)
    assert model is not None
    return f"model://{mv.project_id}/{model.name}@v{mv.version}"


async def _fit_dataset(session: AsyncSession, mv: m.ModelVersion) -> m.DatasetVersion:
    """The dataset version the model version was fitted on."""
    fit = await session.get(m.Run, mv.run_id)
    if fit is None or fit.dataset_id is None or fit.dataset_version is None:
        raise MapiError(
            f"model version {mv.id} has no recorded fit dataset; pass a dataset ref",
            code=ErrorCode.REF_UNRESOLVED,
        )
    dv = await session.get(m.DatasetVersion, (fit.dataset_id, fit.dataset_version))
    if dv is None or dv.status != "ready":
        raise MapiError(
            f"the fit dataset of model version {mv.id} is no longer available",
            code=ErrorCode.REF_UNRESOLVED,
        )
    return dv


async def fit_dataset_version(session: AsyncSession, mv: m.ModelVersion) -> m.DatasetVersion:
    """The ready dataset version ``mv`` was fitted on (``REF_UNRESOLVED`` otherwise)."""
    return await _fit_dataset(session, mv)


async def fit_dataset_ref(session: AsyncSession, mv: m.ModelVersion) -> str:
    """``dataset://<project>/<name>@v<n>``: the dataset version ``mv`` was fitted on
    (``REF_UNRESOLVED`` when it is not recorded or no longer ready)."""
    dv = await _fit_dataset(session, mv)
    ds = await session.get(m.Dataset, dv.dataset_id)
    if ds is None:
        raise MapiError(
            f"the fit dataset of model version {mv.id} is no longer available",
            code=ErrorCode.REF_UNRESOLVED,
        )
    return f"dataset://{ds.project_id}/{ds.name}@v{dv.version}"


async def _dataset_input(
    session: AsyncSession, scope: Scope, ref: str | DatasetRef | None, pointer: str
) -> m.DatasetVersion | None:
    if ref is None:
        return None
    if isinstance(ref, str):
        try:
            ref = DatasetRef.parse(ref)
        except ValueError as exc:
            raise MapiError(
                f"{ref!r} is not a dataset reference",
                code=ErrorCode.SCHEMA_INVALID,
                pointer=pointer,
                untrusted_text=str(exc)[:2000],
            ) from None
    dv, why = await resolve_dataset(session, scope, ref)
    if dv is None:
        raise MapiError(
            why or f"cannot resolve {ref}", code=ErrorCode.REF_UNRESOLVED, pointer=pointer
        )
    return dv


async def _model_job_inputs(
    session: AsyncSession,
    ctx: ServerContext,
    mv: m.ModelVersion,
    job: EvaluateJob | DeriveJob | RenderJob,
    read: list[m.DatasetVersion],
) -> dict[str, Any]:
    """Inputs of an ``evaluate``/``derive``/``render`` run besides the bundle (the dataset
    versions it reads are appended to ``read``)."""
    scope = ctx.scope
    if isinstance(job, RenderJob):
        if "plots.json" not in (mv.manifest.get("objects") or {}):
            raise MapiError(
                f"model version {mv.id} has no plots to render",
                code=ErrorCode.CAPABILITY_UNSUPPORTED,
            )
        plots = await verified_bundle_object(ctx.store, ctx.signer, mv, "plots.json")
        return {INPUT_PLOTS: StoredRef(plots.bucket, plots.key, plots.generation)}
    if isinstance(job, EvaluateJob):
        req = job.request
        dv = await _dataset_input(session, scope, req.data if req else None, "/params/request/data")
        tables: dict[str, Any] = dict(req.side_tables) if req else {}
    else:
        dv = await _dataset_input(session, scope, job.data, "/params/data")
        tables = {}
    if dv is None:
        dv = await _fit_dataset(session, mv)
    inputs = dataset_inputs(dv)
    read.append(dv)
    for name, ref in tables.items():
        pointer = f"/params/request/side_tables/{name}"
        tv = await _dataset_input(session, scope, ref, pointer)
        assert tv is not None
        refuse_collection(tv, pointer)
        inputs[side_table_input(name)] = data_ref(tv)
        read.append(tv)
    return inputs


async def submit_model_run(
    session: AsyncSession,
    ctx: ServerContext,
    *,
    kind: RunKind,
    model_version_id: str,
    request: ScoreRequest | None = None,
    params: dict[str, Any] | None = None,
    resource_class: ResourceClass | None = None,
    timeout: Duration | None = None,
    labels: dict[str, str] | None = None,
    extra_inputs: dict[str, Any] | None = None,
    inline_summary: DataSummary | None = None,
) -> m.Run:
    """``score``/``evaluate``/``derive``/``render`` against a verified model version.

    ``extra_inputs`` are further pinned run inputs (an endpoint call's inline payloads,
    already stored) and ``inline_summary`` summarises the one the score run reads."""
    scope = ctx.scope
    mv = await _ready_model_version(session, scope, model_version_id)
    ref = await _model_ref(session, mv)
    inputs: dict[str, Any] = dict(extra_inputs or {})
    read: list[m.DatasetVersion] = []
    payload: dict[str, Any]
    if kind is RunKind.SCORE:
        if request is None:
            raise MapiError("score runs need a request", code=ErrorCode.SCHEMA_INVALID)
        issues: list[Issue] = []
        datasets = await check_score_request(
            session, scope, request, mv, issues, inline=inline_summary, catalogs=ctx.catalogs
        )
        if any(i.severity == "error" for i in issues):
            raise ValidationFailed(issues)
        req_payload = request.model_dump(mode="json", by_alias=True, exclude_none=True)
        req_payload["model"] = ref
        # the runner enforces the tier's draw cap again (plan Q2)
        payload = {"request": req_payload, "max_draws": await score_draw_cap(session, scope)}
        for name, dv in datasets.items():
            if name in (INPUT_DATASET, INPUT_SCENARIO):
                inputs.update(dataset_inputs(dv, name))
            else:  # a side table
                refuse_collection(dv, f"/request/side_tables/{name}")
                inputs[name] = data_ref(dv)
            read.append(dv)
        if _needs_history(request):
            fit_dv = await _fit_dataset(session, mv)
            inputs[INPUT_HISTORY] = data_ref(fit_dv)
            read.append(fit_dv)
    else:
        job = parse_model_job_params(kind, dict(params or {}))
        payload = job.model_dump(mode="json", by_alias=True, exclude_none=True)
        inputs.update(await _model_job_inputs(session, ctx, mv, job, read))
    cap = data_cap_issue(resource_class or ResourceClass.S, read, "/resource_class")
    if cap is not None:
        raise ValidationFailed([cap])
    bundle = await verified_bundle_object(ctx.store, ctx.signer, mv, FIT_BUNDLE)
    inputs[BUNDLE_INPUT] = StoredRef(bundle.bucket, bundle.key, bundle.generation)
    if BUNDLE_MANIFEST_OUTPUT in (mv.manifest.get("objects") or {}):
        sdk_manifest = await verified_bundle_object(
            ctx.store, ctx.signer, mv, BUNDLE_MANIFEST_OUTPUT
        )
        inputs[INPUT_BUNDLE_MANIFEST] = StoredRef(
            sdk_manifest.bucket, sdk_manifest.key, sdk_manifest.generation
        )
    digest = spec_hash(payload)
    # what a run of this call is created with, and so what an earlier run must have to answer it
    made = _Made(
        resource_class=resource_class or ResourceClass.S,
        timeout_s=timeout.seconds if timeout else DEFAULT_TIMEOUT_S,
        labels=dict(labels or {}),
        inputs=inputs,
    )
    if kind is RunKind.SCORE and not extra_inputs and _asks_for_a_saved_score(ctx, labels):
        saved = await _saved_guided_score(session, ctx, digest, mv.id, made)
        if saved is not None:
            return saved
    run = await create_run(
        session,
        scope,
        kind=kind,
        resource_class=made.resource_class,
        timeout_s=made.timeout_s,
        payload=payload,
        inputs=made.inputs,
        labels=labels,
        spec_hash=digest,
        model_version_id=mv.id,
        catalog_digest=mv.manifest.get("catalog_digest"),
    )
    # v0.19: the version's code again (its lineage pins) plus any uploaded id the job names
    pins = await resolve_pins(
        ctx, session, ids=document_ids(payload), inherited=model_version_pins(mv.lineage)
    )
    return await _accept(session, ctx, run, overlays=pins)


class _Made(NamedTuple):
    """The options a model run is created with (what :func:`create_run` records of the call)."""

    resource_class: ResourceClass
    timeout_s: int
    labels: dict[str, str]
    inputs: dict[str, Any]


GUIDED_SCORE_OPERATION: Final = "score_model"
"""``POST /v1/models/{model_id}/versions/{version}:score``, the one operation that may answer a
Guided score request from an earlier run."""


def _asks_for_a_saved_score(ctx: ServerContext, labels: dict[str, str] | None) -> bool:
    """A score call opts in to the answer of an earlier run with the ``guided`` label, and only
    on ``…:score`` of a model version. An endpoint call, ``POST /v1/runs`` and a dashboard
    readout always start a run: each hangs its own record on the run it gets (the endpoint
    run, the experiment, the readout), so a run of another call is never theirs.

    The caller must also be one who could read the earlier run directly. ``GET
    /v1/runs/{run_id}`` asks for ``read`` on runs in the project, and whoever has it reads
    every run of the project; a caller who may score but may not read runs (a ``score:*``
    token) is handed no run of somebody else: its call starts a run, as before."""
    auth = ctx.request
    return (
        GUIDED_LABEL in (labels or {})
        and auth is not None
        and auth.operation_id == GUIDED_SCORE_OPERATION
        and auth.context is not None
        and auth.context.allows(Action.READ, ResourceKind.RUN)
    )


async def _saved_guided_score(
    session: AsyncSession,
    ctx: ServerContext,
    digest: str,
    model_version_id: str,
    made: _Made,
) -> m.Run | None:
    """v0.23: the earlier run of an identical Guided score request ("Run exact", a scenario or
    a forecast from a Guided analysis), so the same question is not computed twice.

    Only for a call that :func:`_asks_for_a_saved_score` and that has no inline payload; every
    other score call (endpoints, dashboards, ``POST /v1/runs``, ``:score`` without the label)
    starts a run as before. The lookup is the one explore runs use
    (:func:`mapi_server.services.explore._cached`: the caller's tenant and project, this model
    version, the same request hash, a run that succeeded or is still going), and the earlier
    run must be what this call would create in every respect (``made``):

    * the same pinned ``inputs``: a request names data by reference (``@latest`` may move), so
      the run must have read exactly the objects this one would;
    * the same ``resource_class``, ``timeout_s`` and ``labels``: no option of a call is
      accepted and then ignored. (A run's priority follows from its kind; it is not an option.)

    A run that is being cancelled answers nobody, and a finished run answers only while its
    result can still be served (:func:`_result_is_kept`). In each of these cases the call
    starts a run, as it did before reuse existed."""
    from mapi_server.services.explore import _cached

    hit = await _cached(
        session,
        ctx.scope,
        digest,
        dataset=None,
        model_version_id=model_version_id,
        kind=RunKind.SCORE,
        also=(
            m.Run.state != RunState.CANCELLING.value,
            m.Run.resource_class == made.resource_class.value,
            m.Run.timeout_s == made.timeout_s,
            m.Run.labels == made.labels,
            m.Run.inputs == made.inputs,
        ),
    )
    if hit is None:
        return None
    if hit.state == RunState.SUCCEEDED.value and not await _result_is_kept(session, ctx, hit):
        return None
    return hit


async def _result_is_kept(session: AsyncSession, ctx: ServerContext, run: m.Run) -> bool:
    """Whether the result of a finished score run can still be served: every object its score
    response links (the outputs of its attempt) exists at its generation.

    The runs bucket deletes objects after a time while the run row stays ``succeeded``. The
    check is one metadata request for each output object (a Guided score run writes a handful),
    sent together, and only when an earlier finished run was found."""
    att = await session.get(m.RunAttempt, (run.id, run.attempt))
    outputs = [meta for meta in ((att.outputs if att else None) or {}).values()]
    if not outputs:
        return False
    try:
        await asyncio.gather(
            *(
                ctx.store.stat(
                    str(meta["bucket"]), str(meta["name"]), generation=int(meta["generation"])
                )
                for meta in outputs
            )
        )
    except (StorageNotFound, KeyError, TypeError, ValueError):
        return False
    return True


def _needs_history(request: ScoreRequest) -> bool:
    """A forecast whose missing covariates are extended from the fitted series (M3)."""
    return request.mode == "forecast" and request.future_covariates in (
        FutureCovariates.CARRY_LAST,
        FutureCovariates.SEASONAL_NAIVE,
    )


async def submit_run(session: AsyncSession, ctx: ServerContext, body: RunCreate) -> m.Run:
    """``POST /v1/runs``. ``experiment_id`` (v0.14) must be an experiment of the project
    that is not archived (unknown: 422 at ``/experiment_id``; archived: 409)."""
    if body.experiment_id is not None:
        await check_run_experiment(session, ctx.scope, body.experiment_id)
    if body.kind in (RunKind.FIT, RunKind.VALIDATE):
        assert body.spec_id is not None and body.revision is not None
        run = await submit_spec_run(
            session,
            ctx,
            kind=body.kind,
            spec_id=body.spec_id,
            revision=body.revision,
            resource_class=body.resource_class,
            timeout=body.timeout,
            labels=dict(body.labels),
        )
    else:
        assert body.model_version_id is not None
        run = await submit_model_run(
            session,
            ctx,
            kind=body.kind,
            model_version_id=body.model_version_id,
            request=body.request,
            params=dict(body.params),
            resource_class=body.resource_class,
            timeout=body.timeout,
            labels=dict(body.labels),
        )
    if body.experiment_id is not None:
        run.experiment_id = body.experiment_id
        await session.flush()
    return run


async def _refuse_orchestrated_retry(session: AsyncSession, old: m.Run) -> None:
    """Workflow runs, their node runs, governance runs, (M4) inspect runs and (v0.19) plugin
    check runs are driven by their owner (the workflow orchestrator, a validation, an
    upload): a stand-alone retry
    would be a run nobody collects, so it is refused (``CONFLICT``) with where to start
    again instead."""
    kind = RunKind(old.kind)
    if kind in (RunKind.WORKFLOW, RunKind.WORKFLOW_NODE):
        workflow_id: object = (old.payload or {}).get("workflow_id")
        if kind is RunKind.WORKFLOW_NODE:
            parent = (old.payload or {}).get("workflow_run_id") or old.parent_run_id
            wr = await session.get(m.WorkflowRunRow, str(parent)) if parent else None
            workflow_id = wr.workflow_id if wr is not None else None
        where = f"POST /v1/workflows/{workflow_id}/runs" if workflow_id else "the workflow"
        raise Conflict(
            f"{kind.value} runs are not retried one by one: start the workflow again "
            f"({where}); unchanged nodes are reused from the cache"
        )
    if kind is RunKind.INSPECT:
        # M4: the upload records its inspect run; ask the upload instead
        upload = (old.labels or {}).get("upload") or "{upload_id}"
        raise Conflict(
            "inspect runs are not retried one by one: inspect the upload again "
            f"(POST /v1/datasets/{old.dataset_id or '{dataset_id}'}/uploads/{upload}/inspect)"
        )
    if kind is RunKind.TEMPLATE_CHECK:
        # v0.23: the template records its check run; a second check would write a second copy
        raise Conflict(
            "template_check runs are not retried one by one: upload the report template "
            "again (POST /v1/report-templates/uploads)"
        )
    if kind is RunKind.REPORT:
        # v0.23: the export records its run and its request; ask for the export again
        raise Conflict(
            "report runs are not retried one by one: export the report again "
            "(POST /v1/models/{model_id}/versions/{version}/reports)"
        )
    if kind in (RunKind.PLUGIN_INSPECT, RunKind.PLUGIN_DESCRIBE):
        # v0.19: the pipeline queues these for the uploader (and the rekit sweep queues a
        # describe again by itself); a retry by anyone else would run the upload as theirs
        raise Conflict(
            f"{kind.value} runs are not retried one by one: upload the plugin again "
            "(a new version), or wait for the platform to check it again"
        )
    if kind is RunKind.GOVERNANCE:
        validation = (old.labels or {}).get("validation")
        raise Conflict(
            "governance runs are not retried one by one: resubmit the validation "
            f"(POST /v1/validations/{validation or '{validation_id}'}:resubmit)"
        )


async def submit_retry(
    session: AsyncSession, ctx: ServerContext, old: m.Run, body: RunRetry
) -> m.Run:
    """A *new* run from a failed one (same resolved payload and pinned inputs)."""
    if old.state != RunState.FAILED.value:
        raise Conflict(f"only failed runs can be retried (run is {old.state})")
    await _refuse_orchestrated_retry(session, old)
    if old.experiment_id is not None:  # the retry joins it: an archived one refuses (409)
        await check_run_experiment(session, ctx.scope, old.experiment_id)
    if old.model_version_id is not None:  # its pinned bundle inputs must still verify
        mv = await _ready_model_version(session, ctx.scope, old.model_version_id)
        await verify_bundle_inputs(ctx.store, ctx.signer, mv, old.inputs)
    payload = copy.deepcopy(old.payload)
    if body.seed is not None:
        if old.kind == RunKind.FIT.value and isinstance(payload.get("model"), dict):
            payload["model"].setdefault("fit", {})["seed"] = body.seed
        elif old.kind == RunKind.SCORE.value:
            payload["seed"] = body.seed
        else:
            raise MapiError(
                f"{old.kind} runs take no seed", code=ErrorCode.SCHEMA_INVALID, pointer="/seed"
            )
    labels = dict(old.labels)
    run = await create_run(
        session,
        ctx.scope,
        kind=RunKind(old.kind),
        resource_class=body.resource_class or ResourceClass(old.resource_class),
        timeout_s=old.timeout_s,
        payload=payload,
        inputs=old.inputs,
        labels=labels,
        spec_id=old.spec_id,
        spec_revision=old.spec_revision,
        spec_hash=spec_hash(payload),
        model_version_id=old.model_version_id,
        dataset_id=old.dataset_id,
        dataset_version=old.dataset_version,
        retry_of=old.id,
        catalog_digest=old.catalog_digest,
        checkpointable=old.checkpointable,
        experiment_id=old.experiment_id,  # v0.14: a retry stays in its run's experiment
    )
    # v0.19: the same pins, gated again for the person retrying (a teammate cannot retry
    # someone's run of a private upload)
    return await _accept(session, ctx, run, untrusted=old.untrusted_code, overlays=run_pins(old))


async def submit_ingest(
    session: AsyncSession,
    ctx: ServerContext,
    *,
    dataset: m.Dataset,
    version: int,
    uploads: list[tuple[m.Upload, int]],
    mapping: dict[str, Any] | None = None,
    assembly: IngestAssembly | None = None,
    extend: tuple[m.DatasetVersion, str] | None = None,
) -> m.Run:
    """One ``ingest`` run for a new dataset version: a single upload with its ``mapping``
    (input ``upload``) or, M4, the uploads of an ``assembly`` in source order (inputs
    ``upload.<i>``). ``uploads`` pairs each upload with the generation it is pinned to.

    v0.16 ``extend = (base version, dim)``: the new version is the base version's data
    (input ``base``) plus the upload's labels along ``dim``, with the base's schema."""
    if (mapping is None) == (assembly is None) or not uploads:
        raise ValueError("give a mapping (one upload) or an assembly")
    if extend is not None and (mapping is None or extend[0].layout != "dataset"):
        raise ValueError("only a plain dataset version is extended, with one mapped upload")
    total = sum(upload.size_bytes for upload, _ in uploads)
    if extend is not None:  # the base version is decoded in the same scratch
        base_obj = extend[0].objects.get(data_object_name(extend[0])) or {}
        total += int(base_obj.get("size") or 0)
    # plan §8.5: the smallest class whose dataset cap holds the upload(s) (the API caps the
    # total at class L's limit, so one always fits)
    resource_class = class_for_size(total) or ResourceClass.L
    # M3: whatever an upload decodes to must fit the class's scratch budget (Cloud Run's
    # filesystem lives in RAM), so a decompression bomb fails as PAYLOAD_TOO_LARGE first
    scratch = RESOURCE_CLASSES[resource_class].scratch_bytes
    caps: dict[str, Any] = {} if scratch is None else {"max_uncompressed_bytes": scratch}
    ref = f"dataset://{dataset.project_id}/{dataset.name}@v{version}"
    inputs: dict[str, Any]
    if assembly is not None:
        if len(uploads) != len(assembly.sources):
            raise ValueError("one upload per assembly source")
        job = IngestJob(assembly=assembly, dataset=ref, **caps)
        inputs = {
            upload_input(i): StoredRef(upload.bucket, upload.object_name, generation)
            for i, (upload, generation) in enumerate(uploads)
        }
    else:
        upload, generation = uploads[0]
        job = IngestJob(
            mapping=mapping,
            dataset=ref,
            source=IngestSource(
                filename=upload.filename,
                content_type=upload.content_type,
                size_bytes=upload.size_bytes,
            ),
            extend_dim=extend[1] if extend is not None else None,
            **caps,
        )
        inputs = {INPUT_UPLOAD: StoredRef(upload.bucket, upload.object_name, generation)}
        if extend is not None:
            inputs[INPUT_EXTEND_BASE] = data_ref(extend[0])
    payload = job.model_dump(mode="json", by_alias=True, exclude_none=True)
    snapshot = await ctx.catalogs.get(session)
    run = await create_run(
        session,
        ctx.scope,
        kind=RunKind.INGEST,
        resource_class=resource_class,
        timeout_s=DEFAULT_TIMEOUT_S,
        payload=payload,
        inputs=inputs,
        spec_hash=spec_hash(payload),
        dataset_id=dataset.id,
        dataset_version=version,
        catalog_digest=snapshot.digest if snapshot else None,
    )
    return await _accept(session, ctx, run)


def collection_ingest_timeout_s(part_bytes: int) -> int:
    """Timeout of a collection ingest: ``min(24 h, 1800 s + part bytes / 20 MB/s)``."""
    return min(
        MAX_INGEST_TIMEOUT_S,
        COLLECTION_INGEST_BASE_S + -(-part_bytes // COLLECTION_INGEST_BYTES_PER_S),
    )


async def submit_collection_ingest(
    session: AsyncSession,
    ctx: ServerContext,
    *,
    dataset: m.Dataset,
    version: int,
    manifest: tuple[m.Upload, int],
    parts: list[tuple[m.Upload, int]],
    base: m.DatasetVersion | None,
    options: CollectionOptions,
) -> m.Run:
    """One ``ingest`` run for a new collection version (v0.15): inputs ``manifest``,
    ``part.<i>`` (the part uploads in order) and, with a ``base`` collection version,
    ``base.manifest``, ``base.info`` and ``base.pack.<i>`` (in the base's pack order). Each
    upload is paired with the generation it is pinned to.

    The run streams parts with range reads instead of decoding them in scratch, so it
    always gets class ``M`` (never :func:`class_for_size`) and a timeout that grows with
    the part bytes (:func:`collection_ingest_timeout_s`)."""
    resource_class = ResourceClass.M
    scratch = RESOURCE_CLASSES[resource_class].scratch_bytes
    caps: dict[str, Any] = {} if scratch is None else {"max_uncompressed_bytes": scratch}
    upload, generation = manifest
    inputs: dict[str, Any] = {
        INGEST_MANIFEST_INPUT: StoredRef(upload.bucket, upload.object_name, generation)
    }
    for i, (part, gen) in enumerate(parts):
        inputs[part_input(i)] = StoredRef(part.bucket, part.object_name, gen)
    base_packs = 0
    if base is not None:
        info = collection_info(base)
        inputs[BASE_MANIFEST_INPUT] = data_ref(base, COLLECTION_MANIFEST)
        inputs[BASE_INFO_INPUT] = data_ref(base, COLLECTION_INFO)
        for i, pack in enumerate(info.packs):
            inputs[pack_input(i, "base")] = data_ref(base, PACK_OBJECT_PREFIX + pack.digest)
        base_packs = len(info.packs)
    job = IngestJob(
        collection=CollectionIngest(
            options=options,
            parts=len(parts),
            base_version=base.version if base is not None else None,
            base_packs=base_packs,
        ),
        dataset=f"dataset://{dataset.project_id}/{dataset.name}@v{version}",
        source=IngestSource(
            filename=upload.filename,
            content_type=upload.content_type,
            size_bytes=upload.size_bytes,
        ),
        **caps,
    )
    payload = job.model_dump(mode="json", by_alias=True, exclude_none=True)
    snapshot = await ctx.catalogs.get(session)
    run = await create_run(
        session,
        ctx.scope,
        kind=RunKind.INGEST,
        resource_class=resource_class,
        timeout_s=collection_ingest_timeout_s(sum(p.size_bytes for p, _ in parts)),
        payload=payload,
        inputs=inputs,
        spec_hash=spec_hash(payload),
        dataset_id=dataset.id,
        dataset_version=version,
        catalog_digest=snapshot.digest if snapshot else None,
    )
    return await _accept(session, ctx, run)


async def submit_inspect(
    session: AsyncSession,
    ctx: ServerContext,
    *,
    dataset: m.Dataset,
    upload: m.Upload,
    generation: int,
) -> m.Run:
    """An ``inspect`` run (M4) listing the groups and arrays of ``upload`` from its metadata:
    the short ``inspect_timeout_s``, interactive priority, and the resource class an ingest
    of the upload would get (its whole file is downloaded and its declared arrays must fit
    the same scratch budget, so a file ingest accepts is never refused here). The caller
    records the run on the upload (``inspect_run_id``)."""
    resource_class = class_for_size(upload.size_bytes) or ResourceClass.L
    scratch = RESOURCE_CLASSES[resource_class].scratch_bytes
    caps: dict[str, Any] = {} if scratch is None else {"max_uncompressed_bytes": scratch}
    job = InspectJob(
        source=IngestSource(
            filename=upload.filename,
            content_type=upload.content_type,
            size_bytes=upload.size_bytes,
        ),
        **caps,
    )
    payload = job.model_dump(mode="json", by_alias=True, exclude_none=True)
    run = await create_run(
        session,
        ctx.scope,
        kind=RunKind.INSPECT,
        resource_class=resource_class,
        timeout_s=ctx.settings.inspect_timeout_s,
        payload=payload,
        inputs={INPUT_UPLOAD: StoredRef(upload.bucket, upload.object_name, generation)},
        labels={"upload": upload.id},
        spec_hash=spec_hash(payload),
        dataset_id=dataset.id,
    )
    return await _accept(session, ctx, run)


async def submit_describe(session: AsyncSession, ctx: ServerContext) -> m.Run | None:
    """Queue one ``describe`` run for the current image digest (unless one is pending)."""
    image = ctx.catalogs.image_digest
    pending = (
        await session.execute(
            select(m.Run.id).where(
                m.Run.kind == RunKind.DESCRIBE.value,
                m.Run.payload["image_digest"].astext == image,
                m.Run.state.notin_(
                    [s.value for s in RunState if s.terminal and s is not RunState.SUCCEEDED]
                ),
            )
        )
    ).first()
    if pending is not None:
        return None
    payload = DescribeJob(image_digest=image).model_dump(mode="json", exclude_none=True)
    run = await create_run(
        session,
        ctx.scope,
        kind=RunKind.DESCRIBE,
        resource_class=ResourceClass.S,
        timeout_s=600,
        payload=payload,
        spec_hash=spec_hash(payload),
    )
    return await _accept(session, ctx, run)
