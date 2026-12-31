"""Explorers (M3.5): queue ``explore`` runs for datasets and model versions, compare model
versions, and read an exploration's index and view links.

The control plane never decodes the views: it pins the inputs, starts the sandboxed run,
reads ``ui/explore/index.json`` as size-capped JSON (validated as an
:class:`~mapi_spec.views.ExplorerIndex`) and mints signed links to the view objects the run
wrote. Asking again with the same request is answered from the last successful run of the
same target (``cached``), so explorers are instant once computed. v0.23: the finished
explore runs of a model version are also listed with their indexes (``saved_explorations``),
so the Model Explorer shows what was computed before without asking again.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any, Final, get_args

from mapi_spec.api import ArtifactLink
from mapi_spec.errors import ErrorCode, MapiError
from mapi_spec.executor import RunKind
from mapi_spec.explore import DataExploreRequest, ExploreJob, ModelExploreRequest
from mapi_spec.jobs import (
    BUNDLE_MANIFEST_OUTPUT,
    FIT_BUNDLE,
    INPUT_BUNDLE,
    INPUT_BUNDLE_MANIFEST,
    INPUT_COMPARE_PREFIX,
    INPUT_EVALUATION,
    INPUT_EVALUATION_MANIFEST,
    INPUT_METRICS_SUFFIX,
)
from mapi_spec.loader import spec_hash
from mapi_spec.refs import ModelVersionRef
from mapi_spec.resources import ResourceClass
from mapi_spec.run import RunState
from mapi_spec.storage import NotFound as StorageNotFound
from mapi_spec.views import EXPLORE_INDEX, EXPLORE_PREFIX, ExplorerIndex, ModelSection
from pydantic import ValidationError
from sqlalchemy import ColumnElement, Select, and_, select, tuple_
from sqlalchemy.ext.asyncio import AsyncSession

from mapi_server.context import ServerContext
from mapi_server.db import models as m
from mapi_server.errors import NotFoundError
from mapi_server.jsonlimits import JsonTooDeep, loads_limited
from mapi_server.services.bundles import artifact_link, verified_bundle_object
from mapi_server.services.governance import EVALUATION_BUNDLE, EVALUATION_MANIFEST
from mapi_server.services.runs import Scope, create_run
from mapi_server.services.runspec import StoredRef

__all__ = [
    "EXPLORER_VERSION",
    "EXPLORE_TIMEOUT_S",
    "INDEX_MAX_BYTES",
    "exploration_parts",
    "load_exploration",
    "resolve_model_ref",
    "saved_explorations",
    "submit_dataset_explore",
    "submit_model_explore",
]

EXPLORE_TIMEOUT_S: Final = 1800
EXPLORER_VERSION: Final = "0.10-charts.1"
"""The version of the explorer views, hashed with each request: an explore run from before
a change of the views (v0.10: the sections for scientific data; the comparison with the
fits' metrics and its elpd plot) is not reused. Change it when the runner changes what a
view means."""
INDEX_MAX_BYTES: Final = 256 * 1024
MAX_VIEW_LINKS: Final = 200
FIT_METRICS: Final = "metrics.json"
"""The fit sidecar pinned next to each bundle input (``<input>.metrics``)."""
SAVED_MAX: Final = 24
"""How many runs the saved list returns at most. A listed run holds the result that shows for
one section or more, so the list is never longer than the sections of a model."""
SAVED_PAGE: Final = 500
"""How many run rows the saved list reads from the database at a time (every finished explore
run of the version is looked at, newest first)."""
SAVED_READS: Final = 64
"""How many indexes one request for the saved list reads from the object store at most. An
index is read only for a run that asked for a section with no good result yet, so the bound
is met only when that many newer runs gave such a section no good result."""
MODEL_SECTIONS: Final = frozenset(str(s) for s in get_args(ModelSection)) - {"comparison"}
"""The sections of the Model Explorer (the comparison has its own page and its own runs)."""


def _explore_hash(payload: dict[str, Any]) -> str:
    """The cache key of an explore request: the job and :data:`EXPLORER_VERSION`."""
    return spec_hash({**payload, "explorer_version": EXPLORER_VERSION})


def _runs_of(
    scope: Scope,
    kind: RunKind,
    *,
    dataset: tuple[str, int] | None,
    model_version_id: str | None,
) -> Select[m.Run]:
    """The runs of ``kind`` in the caller's tenant and project for one target, newest first:
    the one scoping of every lookup of an earlier run (reuse by request and the saved list)."""
    stmt = select(m.Run).where(
        m.Run.tenant_id == scope.tenant_id,
        m.Run.project_id == scope.project_id,
        m.Run.kind == kind.value,
    )
    if dataset is not None:
        stmt = stmt.where(m.Run.dataset_id == dataset[0], m.Run.dataset_version == dataset[1])
    if model_version_id is not None:
        stmt = stmt.where(m.Run.model_version_id == model_version_id)
    return stmt.order_by(m.Run.created_at.desc(), m.Run.id.desc())


async def _cached(
    session: AsyncSession,
    scope: Scope,
    payload_hash: str,
    *,
    dataset: tuple[str, int] | None,
    model_version_id: str | None,
    kind: RunKind = RunKind.EXPLORE,
    also: Sequence[ColumnElement[bool]] = (),
) -> m.Run | None:
    """The newest run of ``kind`` that answered (or is still answering) the same request for
    the same target in the caller's tenant and project. v0.23: Guided score runs are looked up
    here too (:func:`mapi_server.services.submit.submit_model_run`), among the runs that meet
    the further conditions ``also`` (the options of the call; explore requests have none)."""
    stmt = _runs_of(scope, kind, dataset=dataset, model_version_id=model_version_id).where(
        m.Run.spec_hash == payload_hash,
        m.Run.state.in_([RunState.SUCCEEDED.value, *(s.value for s in RunState if not s.terminal)]),
        *also,
    )
    return (await session.execute(stmt.limit(1))).scalars().first()


async def _answered(
    session: AsyncSession,
    ctx: ServerContext,
    payload_hash: str,
    *,
    dataset: tuple[str, int] | None,
    model_version_id: str | None,
) -> m.Run | None:
    """The earlier explore run that answers the same request (dataset, model version or
    comparison), or ``None`` when the request has to be computed.

    It is the run :func:`_cached` finds, with two conditions (v0.23), so that "it does not
    need to be calculated again" never becomes "it cannot be calculated":

    * a finished run answers only while its index can still be read. The runs bucket deletes
      objects after a time while the run row stays ``succeeded``; such a run has nothing to
      show (its exploration is "not found"), so the request starts a run again;
    * a run that is being cancelled answers nobody.

    A run that is still going is joined, as before. The check is one metadata request, and
    only when a finished matching run was found."""
    hit = await _cached(
        session,
        ctx.scope,
        payload_hash,
        dataset=dataset,
        model_version_id=model_version_id,
        also=(m.Run.state != RunState.CANCELLING.value,),
    )
    if hit is None:
        return None
    if hit.state == RunState.SUCCEEDED.value and not await _index_is_kept(session, ctx, hit):
        return None
    return hit


async def _index_is_kept(session: AsyncSession, ctx: ServerContext, run: m.Run) -> bool:
    """Whether the index object of a finished explore run still exists in the store. A run
    that recorded no index is not an expired one: it answers as it always did (without an
    index)."""
    att = await session.get(m.RunAttempt, (run.id, run.attempt))
    meta = ((att.outputs if att is not None else None) or {}).get(EXPLORE_INDEX)
    if not isinstance(meta, dict):
        return True
    try:
        await ctx.store.stat(
            str(meta["bucket"]), str(meta["name"]), generation=int(meta["generation"])
        )
    except StorageNotFound:
        return False
    except (KeyError, TypeError, ValueError):
        return True  # a malformed entry reads as "no index", as in exploration_parts
    return True


def _check_explore_node(dv: m.DatasetVersion, node: str | None) -> None:
    """M4: the Data Explorer's ``node`` must be a node of the version (a plain dataset has
    only the root) - checked before a run is spent on it."""
    from mapi_spec.tree import ROOT

    from mapi_server.services.specs import tree_schema_of

    if node is None:
        return
    tree = tree_schema_of(dv)
    if tree is None and node != ROOT:
        raise MapiError(
            f"dataset version v{dv.version} is not a tree: it has no node {node!r}",
            code=ErrorCode.SCHEMA_INVALID,
            pointer="/node",
        )
    if tree is not None and node not in tree.nodes:
        raise MapiError(
            f"dataset version v{dv.version} has no node {node!r} "
            f"(nodes: {', '.join(list(tree.nodes)[:20])})",
            code=ErrorCode.SCHEMA_INVALID,
            pointer="/node",
        )


async def submit_dataset_explore(
    session: AsyncSession,
    ctx: ServerContext,
    ds: m.Dataset,
    dv: m.DatasetVersion,
    body: DataExploreRequest,
) -> tuple[m.Run, bool]:
    """``(run, cached)``: an ``explore`` run of a ready dataset version (or the last one
    that answered the same request)."""
    from mapi_server.services.submit import _accept, dataset_inputs

    if dv.status != "ready":
        raise MapiError(
            f"dataset version v{dv.version} is {dv.status}; only ready versions can be explored",
            code=ErrorCode.CONFLICT,
        )
    _check_explore_node(dv, body.node)
    ref = f"dataset://{ds.project_id}/{ds.name}@v{dv.version}"
    job = ExploreJob(target="dataset", ref=ref, data=body)
    payload = job.model_dump(mode="json", exclude_none=True)
    digest = _explore_hash(payload)
    scope = ctx.scope
    hit = await _answered(session, ctx, digest, dataset=(ds.id, dv.version), model_version_id=None)
    if hit is not None:
        return hit, True
    run = await create_run(
        session,
        scope,
        kind=RunKind.EXPLORE,
        resource_class=ResourceClass.S,
        timeout_s=EXPLORE_TIMEOUT_S,
        payload=payload,
        inputs=dataset_inputs(dv),  # v0.15: a collection's runner explores a sample
        spec_hash=digest,
        dataset_id=ds.id,
        dataset_version=dv.version,
    )
    return await _accept(session, ctx, run), False


async def resolve_model_ref(
    session: AsyncSession, scope: Scope, ref: str, pointer: str
) -> m.ModelVersion:
    """The model version a ``model://project/name@vN`` ref names in ``scope`` (404 else)."""
    from mapi_server.services.specs import resolve_model_version

    try:
        parsed = ModelVersionRef.parse(ref)
    except ValueError as exc:
        raise MapiError(
            f"{ref!r} is not a model reference",
            code=ErrorCode.SCHEMA_INVALID,
            pointer=pointer,
            untrusted_text=str(exc)[:2000],
        ) from None
    mv, why = await resolve_model_version(session, scope, parsed)
    if mv is None:
        raise NotFoundError("model version", f"{ref} ({why})")
    return mv


async def _model_ref(session: AsyncSession, mv: m.ModelVersion) -> str:
    model = await session.get(m.Model, mv.model_id)
    return f"model://{mv.project_id}/{model.name if model else mv.model_id}@v{mv.version}"


async def submit_model_explore(
    session: AsyncSession,
    ctx: ServerContext,
    mv: m.ModelVersion,
    body: ModelExploreRequest,
) -> tuple[m.Run, bool]:
    """``(run, cached)``: an ``explore`` run of a model version with its fit data, its
    evaluation bundle (when the fit kept one) and the bundles it is compared with."""
    from mapi_server.services.plugins.refs import merge_pins, model_version_pins
    from mapi_server.services.plugins.view import resolve_pins
    from mapi_server.services.submit import _accept, dataset_inputs, fit_dataset_version

    scope = ctx.scope
    if mv.status != "ready":
        raise MapiError(
            f"model version v{mv.version} is {mv.status}; only ready versions can be explored",
            code=ErrorCode.CONFLICT,
        )
    ref = await _model_ref(session, mv)
    job = ExploreJob(target="model", ref=ref, model=body)
    payload = job.model_dump(mode="json", exclude_none=True)
    digest = _explore_hash(payload)
    hit = await _answered(session, ctx, digest, dataset=None, model_version_id=mv.id)
    if hit is not None:
        return hit, True
    dv = await fit_dataset_version(session, mv)
    inputs: dict[str, Any] = dataset_inputs(dv)
    objects = (mv.manifest or {}).get("objects") or {}

    async def pin(target: m.ModelVersion, name: str, manifest_name: str) -> None:
        bundle = await verified_bundle_object(ctx.store, ctx.signer, target, FIT_BUNDLE)
        inputs[name] = StoredRef(bundle.bucket, bundle.key, bundle.generation)
        if BUNDLE_MANIFEST_OUTPUT in ((target.manifest or {}).get("objects") or {}):
            sdk = await verified_bundle_object(
                ctx.store, ctx.signer, target, BUNDLE_MANIFEST_OUTPUT
            )
            inputs[manifest_name] = StoredRef(sdk.bucket, sdk.key, sdk.generation)
        if FIT_METRICS in ((target.manifest or {}).get("objects") or {}):
            # the holdout metrics and elpd estimates are a sidecar, not in the archive
            mt = await verified_bundle_object(ctx.store, ctx.signer, target, FIT_METRICS)
            inputs[f"{name}{INPUT_METRICS_SUFFIX}"] = StoredRef(mt.bucket, mt.key, mt.generation)

    await pin(mv, INPUT_BUNDLE, INPUT_BUNDLE_MANIFEST)
    if EVALUATION_BUNDLE in objects and EVALUATION_MANIFEST in objects:
        ev = await verified_bundle_object(ctx.store, ctx.signer, mv, EVALUATION_BUNDLE)
        evm = await verified_bundle_object(ctx.store, ctx.signer, mv, EVALUATION_MANIFEST)
        inputs[INPUT_EVALUATION] = StoredRef(ev.bucket, ev.key, ev.generation)
        inputs[INPUT_EVALUATION_MANIFEST] = StoredRef(evm.bucket, evm.key, evm.generation)
    # v0.19: the explorer loads every compared bundle: each one's uploaded code goes along
    inherited = [model_version_pins(mv.lineage)]
    for k, other_ref in enumerate(body.compare_with):
        other = await resolve_model_ref(session, scope, other_ref, f"/compare_with/{k}")
        inherited.append(model_version_pins(other.lineage))
        if other.status != "ready":
            raise MapiError(
                f"{other_ref} is {other.status}; only ready versions compare",
                code=ErrorCode.EXPLORE_INVALID,
                pointer=f"/compare_with/{k}",
            )
        name = f"{INPUT_COMPARE_PREFIX}{k}"
        await pin(other, name, f"{name}.manifest")
    run = await create_run(
        session,
        scope,
        kind=RunKind.EXPLORE,
        resource_class=ResourceClass.S,
        timeout_s=EXPLORE_TIMEOUT_S,
        payload=payload,
        inputs=inputs,
        spec_hash=digest,
        model_version_id=mv.id,
        dataset_id=dv.dataset_id,
        dataset_version=dv.version,
        catalog_digest=(mv.manifest or {}).get("catalog_digest"),
    )
    pins = await resolve_pins(ctx, session, inherited=merge_pins(*inherited))
    return await _accept(session, ctx, run, overlays=pins), False


async def load_exploration(session: AsyncSession, scope: Scope, run_id: str) -> m.Run:
    from mapi_server.services.runs import load_run

    run = await load_run(session, scope, run_id)
    if run.kind != RunKind.EXPLORE.value:
        raise NotFoundError("exploration", run_id)
    return run


def _job(run: m.Run) -> tuple[str, str]:
    """``(target, ref)`` of an explore run."""
    try:
        job = ExploreJob.model_validate(run.payload)
        return job.target, job.ref
    except ValidationError:  # pragma: no cover - the server wrote the payload
        return "dataset", "dataset://unknown/unknown@latest"


async def _read_index(
    ctx: ServerContext, outputs: dict[str, Any], *, gone_ok: bool = False
) -> ExplorerIndex | None:
    """The index a finished explore run wrote (``None``: missing, too large or malformed).

    ``gone_ok``: an index object that no longer exists in the store is ``None`` too (the
    saved list leaves such a run out); else the store's "not found" is the caller's answer,
    as it always was for one exploration."""
    meta = outputs.get(EXPLORE_INDEX)
    if not isinstance(meta, dict) or int(meta.get("size") or 0) > INDEX_MAX_BYTES:
        return None
    try:
        raw = await ctx.store.get(
            str(meta["bucket"]),
            str(meta["name"]),
            generation=int(meta["generation"]),
            max_bytes=INDEX_MAX_BYTES,
        )
        return ExplorerIndex.model_validate(loads_limited(raw))
    except (JsonTooDeep, ValueError, ValidationError, KeyError):
        return None
    except StorageNotFound:
        if gone_ok:
            return None
        raise


async def exploration_parts(
    session: AsyncSession, ctx: ServerContext, run: m.Run
) -> tuple[str, str, ExplorerIndex | None, list[ArtifactLink]]:
    """``(target, ref, index, view links)`` of an exploration; the index and links only
    once it succeeded."""
    target, ref = _job(run)
    views: list[ArtifactLink] = []
    if run.state != RunState.SUCCEEDED.value:
        return target, ref, None, views
    att = await session.get(m.RunAttempt, (run.id, run.attempt))
    outputs = (att.outputs if att is not None else {}) or {}
    index = await _read_index(ctx, outputs)
    for name, obj in sorted(outputs.items()):
        if not name.startswith(EXPLORE_PREFIX) or not isinstance(obj, dict):
            continue
        if len(views) >= MAX_VIEW_LINKS:
            break
        views.append(
            await artifact_link(
                ctx.store,
                name=name,
                bucket=str(obj["bucket"]),
                key=str(obj["name"]),
                generation=int(obj["generation"]),
            )
        )
    return target, ref, index, views


def _asked(payload: Any) -> set[str]:
    """The sections an explore run of a model was asked for."""
    model = payload.get("model") if isinstance(payload, dict) else None
    sections = model.get("sections") if isinstance(model, dict) else None
    return {str(s) for s in sections} if isinstance(sections, list) else set()


def _is_comparison(payload: Any) -> bool:
    model = payload.get("model") if isinstance(payload, dict) else None
    return isinstance(model, dict) and bool(model.get("compare_with"))


async def saved_explorations(
    session: AsyncSession, ctx: ServerContext, mv: m.ModelVersion, *, limit: int = SAVED_MAX
) -> list[tuple[m.Run, str, str, ExplorerIndex]]:
    """``(run, target, ref, index)`` of the finished explore runs of a model version in the
    caller's tenant and project that hold a result the Model Explorer shows, newest first.

    The reader shows, for each section, the first good result in list order and, with no good
    result, the first result (it says why). So the list has exactly the runs that hold the
    newest good result of a section or, for a section with no good result, its newest result;
    a run that could not show is left out. Which result shows stays the reader's decision
    (it also has the run in the address and the views of the fit).

    * Every finished explore run of the version is looked at, newest first, however many
      there are. An index is read from the store only for a run that asked for a section
      with no good result so far, and at most :data:`SAVED_READS` are read: past that the
      list is what was found (the newest results).
    * Only runs of the current :data:`EXPLORER_VERSION` (a run's request is hashed with the
      version, so a run whose stored hash is no longer the hash of its request was made by
      another version): a view of an older shape is never listed.
    * No comparison runs (``compare_with``): they belong to the comparison page.
    * A run whose index is gone from the store (the runs bucket deletes objects after a
      time; the run row stays), or cannot be read, is left out; the others are listed.
    * At most ``limit`` runs, the newest of them, and never more than :data:`SAVED_MAX`.
    """
    rows_of = (
        _runs_of(ctx.scope, RunKind.EXPLORE, dataset=None, model_version_id=mv.id)
        .where(m.Run.state == RunState.SUCCEEDED.value)
        .with_only_columns(
            m.Run.id,
            m.Run.created_at,
            m.Run.spec_hash,
            m.Run.payload,
            m.RunAttempt.outputs[EXPLORE_INDEX],
        )
        .join(
            m.RunAttempt,
            and_(m.RunAttempt.run_id == m.Run.id, m.RunAttempt.attempt == m.Run.attempt),
            isouter=True,
        )
        .limit(SAVED_PAGE)
    )
    shows: dict[str, tuple[str, bool]] = {}  # section -> (the run whose result shows, good)
    indexes: dict[str, ExplorerIndex] = {}  # in the order read: newest first
    good: set[str] = set()
    reads = 0
    page = rows_of
    while reads < SAVED_READS and not good.issuperset(MODEL_SECTIONS):
        rows = (await session.execute(page)).all()
        for run_id, _created, digest, payload, meta in rows:
            asked = _asked(payload)
            if asked and asked <= good:
                continue  # every section it has is already shown from a newer run
            if digest != _explore_hash(dict(payload or {})) or _is_comparison(payload):
                continue
            if not isinstance(meta, dict):
                continue  # the run wrote no index: nothing to read
            if reads >= SAVED_READS:
                break
            reads += 1
            index = await _read_index(ctx, {EXPLORE_INDEX: meta}, gone_ok=True)
            if index is None:
                continue
            indexes[run_id] = index
            for ref in index.sections:
                if ref.status == "ok" and ref.section not in good:
                    shows[ref.section] = (run_id, True)
                    good.add(ref.section)
                elif ref.section not in shows:
                    shows[ref.section] = (run_id, False)
        if len(rows) < SAVED_PAGE:
            break
        last = rows[-1]
        page = rows_of.where(tuple_(m.Run.created_at, m.Run.id) < tuple_(last[1], last[0]))
    showing = {run_id for run_id, _ in shows.values()}
    listed = [run_id for run_id in indexes if run_id in showing][: max(1, min(limit, SAVED_MAX))]
    if not listed:
        return []
    runs = {
        run.id: run
        for run in (await session.execute(select(m.Run).where(m.Run.id.in_(listed)))).scalars()
    }
    return [(runs[i], *_job(runs[i]), indexes[i]) for i in listed if i in runs]
