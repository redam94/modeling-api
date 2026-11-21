"""FINALIZING (plan §8.6): verify the runner's claim, copy, sign, register.

1. **Metadata only.** Stat + read the (small, size-capped) ``manifest.json``, check its HMAC
   with the attempt key and its identity (tenant, run, attempt, kind, prefix, spec hash,
   catalog digest, input generations), then list the attempt prefix and compare every
   claimed object's size/CRC32C/MD5 with the *server-computed* metadata
   (:func:`~mapi_spec.run.verify_output_objects`). Unexpected objects, mismatches or a bad
   manifest → ``FAILED(integrity)`` plus a security alert. No object content is decoded
   except small JSON sidecars, validated with Pydantic under size caps (plots are sanitized).
2. **Server-side copy** of verified objects (generation-pinned, write-once) into the bundles
   bucket (fit) or the content-addressed data bucket (ingest).
3. **Sign** a :class:`~mapi_spec.run.BundleManifest` bound to the destination generations
   and register the model version / dataset version / catalog in one transaction with the
   ``verified`` (or ``verified_partial``) transition.

Transient storage errors propagate so the job is retried; after
``finalize_max_attempts`` the run fails as ``infra``. Every step is idempotent.

v0.19 (D10): the uploaded code a run mounted is the control plane's ``runs.overlays``. The
supervisor's ``overlay_hashes`` (what it verified and mounted) must equal those pins' sha256
(order-insensitive), else ``FAILED(integrity)``; a model version's ``Lineage.overlays`` and
its bundle manifest's ``overlay_hashes`` come from ``runs.overlays``, never from the runner.
The two plugin check kinds (``plugin_inspect``, ``plugin_describe``) hand their size-capped
JSON to :mod:`mapi_server.services.plugins.finalize`, which is also told about every other
way such a run ends (integrity failure, too many finalize attempts): a version never stays
``inspecting``/``describing`` after its run is over. A ``plugin_describe`` never writes the
platform-wide ``catalogs`` table.
"""

from __future__ import annotations

import contextlib
import logging
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from mapi_plots.sanitize import SanitizeError, sanitize_plot
from mapi_spec._types import MetricName
from mapi_spec.actuals import DataSpace, data_space_of
from mapi_spec.api import Lineage, ObjectRef, Scorecard, ScorecardItem, new_id
from mapi_spec.audit import SYSTEM_ACTOR_ID, AuditAction, AuditOutcome, make_audit_event
from mapi_spec.calibration import PRIOR_TRANSLATION_OUTPUT
from mapi_spec.capabilities import Diagnostic
from mapi_spec.catalog import Catalog
from mapi_spec.collection import (
    COLLECTION_INFO,
    COLLECTION_MANIFEST,
    COLLECTION_MEMBERS,
    PACK_OBJECT_PREFIX,
    CollectionInfo,
    pack_digest,
    pack_object_name,
)
from mapi_spec.coords import CoordSummary, DataSummary
from mapi_spec.errors import ErrorCode, MapiError, Problem
from mapi_spec.executor import RunEventType, RunKind
from mapi_spec.guided import ColumnProfile
from mapi_spec.ingest import MAX_INSPECTION_BYTES, UploadInspection
from mapi_spec.jobs import (
    DATATREE_OUTPUT,
    DESCRIBE_OUTPUT,
    FIT_BUNDLE,
    FIT_SIDECARS,
    INGEST_COLUMNS,
    INGEST_DATA,
    INGEST_SCHEMA,
    INSPECT_OUTPUT,
    PLOT_EXAMPLES_OUTPUT,
    SIDE_TABLE_PREFIX,
    TREE_SCHEMA_OUTPUT,
    DescribeJob,
    MetricsSidecar,
)
from mapi_spec.loader import canonical_json, spec_hash
from mapi_spec.optimize import OPTIMIZE_OUTPUT
from mapi_spec.plots import MAX_PLOT_EXAMPLES, PlotExamples, PlotSpec
from mapi_spec.reports import MAX_REPORT_BYTES
from mapi_spec.run import (
    MANIFEST_OBJECT_NAME,
    Actor,
    BundleManifest,
    BundleObject,
    CompletePayload,
    ErrorPayload,
    FailureClass,
    ManifestSignature,
    OutputManifest,
    RunState,
    RunTrigger,
    verify_output_manifest,
    verify_output_objects,
)
from mapi_spec.schema import DataSchema
from mapi_spec.scorecard import SCORECARD_OUTPUT
from mapi_spec.storage import (
    NotFound,
    ObjectMeta,
    PreconditionFailed,
    bundle_prefix,
    dataset_prefix,
    run_prefix,
)
from mapi_spec.tenancy import PrincipalKind, ResourceKind
from mapi_spec.tree import MAX_TREE_NODES, NodePath, TreeSchema
from mapi_spec.validate import ResolvedSpec, ScoreMetadata
from mapi_spec.views import EXPLORE_PREFIX
from pydantic import TypeAdapter, ValidationError
from sqlalchemy import or_, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from mapi_server.context import ServerContext
from mapi_server.db import models as m
from mapi_server.jsonlimits import JsonTooDeep, loads_limited
from mapi_server.observability import metrics as obs_metrics
from mapi_server.observability.tracing import run_span
from mapi_server.services.audit import add_audit
from mapi_server.services.optimize import parse_optimize_result
from mapi_server.services.prior_translations import parse_prior_translation
from mapi_server.services.runs import append_event, apply_transition, now
from mapi_server.services.runspec import EMPTY_CATALOG_DIGEST, MANIFEST_MAX_BYTES, run_pins
from mapi_server.storage import list_all

__all__ = [
    "DESCRIBE_OUTPUT",
    "FIT_BUNDLE",
    "FIT_SIDECARS",
    "INGEST_DATA",
    "INGEST_SCHEMA",
    "Finalizer",
    "IntegrityError",
    "build_scorecard",
    "parse_data_summary",
]

log = logging.getLogger(__name__)

# Output names the runner writes (relative to the attempt prefix) come from mapi_spec.jobs.

_DIAGNOSTICS = TypeAdapter(list[Diagnostic])
_METRIC_NAMES = TypeAdapter(dict[MetricName, float])
_COORDS = TypeAdapter(dict[str, dict[str, CoordSummary]])
_NODE_SUMMARIES = TypeAdapter(dict[NodePath, DataSummary])
_MAX_PLOTS = 200


class IntegrityError(MapiError):
    """The runner's claim does not match what storage holds (→ ``FAILED(integrity)``)."""

    default_code = ErrorCode.INTEGRITY_FAILURE


_Sidecars = tuple[
    list[Diagnostic], dict[str, float], list[PlotSpec], dict[str, Any], Scorecard | None
]
"""``(diagnostics, metrics, plots, coords, scorecard)`` of a fit."""


@dataclass
class _Verified:
    run: m.Run
    attempt: m.RunAttempt
    manifest: OutputManifest
    manifest_meta: ObjectMeta
    objects: dict[str, ObjectMeta]
    partial: bool
    warnings: list[str] = field(default_factory=list)


def build_scorecard(diagnostics: list[Diagnostic]) -> Scorecard | None:
    """Roll diagnostics up into the sanity scorecard (``info``→pass, ``warning``→warn,
    ``error``→fail; overall is the worst item).

    The fallback for fits without the runner's ``scorecard.json`` (bundles of v0.3
    runners); from M3 the runner measures the check catalog itself."""
    if not diagnostics:
        return None
    status_of = {"info": "pass", "warning": "warn", "error": "fail"}
    items = [
        ScorecardItem(
            code=d.code,
            status=status_of[d.severity],
            title=d.code.replace("_", " ").capitalize()[:200],
            message_plain=d.message_plain,
            message_expert=d.message_expert,
            metric=d.metric,
            value=d.value,
            threshold=d.threshold,
            suggested_action=d.suggested_action,
        )
        for d in diagnostics
    ]
    rank = {"pass": 0, "warn": 1, "fail": 2}
    overall = max((i.status for i in items), key=lambda s: rank[s])
    return Scorecard(overall=overall, items=items)


def dataset_sha(meta: ObjectMeta) -> str:
    """Content address of a dataset version: SHA-256 over the *server-computed* digests
    (size, CRC32C, MD5) of ``data.zarr.zip`` (``manifest.parquet`` for a collection) — no
    uploader-supplied hash is trusted. The same basis addresses image packs
    (:func:`mapi_spec.collection.pack_digest`)."""
    if meta.md5_hash is None:
        raise IntegrityError(f"{meta.name!r} has no server-computed MD5")
    return pack_digest(meta.size, meta.crc32c, meta.md5_hash)


class Finalizer:
    def __init__(self, ctx: ServerContext) -> None:
        self.ctx = ctx

    # ------------------------------------------------------------------ entry point
    async def finalize(self, run_id: str, attempt: int) -> RunState | None:
        """Finalize one attempt. Returns the new state, or ``None`` if nothing to do."""
        ctx = self.ctx
        async with ctx.db.session() as session:
            run = await self._lock(session, run_id)
            if run.state != RunState.FINALIZING.value or run.attempt != attempt:
                return None
            run.finalize_attempts += 1
            if run.finalize_attempts > ctx.settings.finalize_max_attempts:
                await apply_transition(
                    session,
                    run,
                    RunTrigger.FAIL_INFRA,
                    Actor.FINALIZER,
                    problem=Problem.from_code(
                        ErrorCode.INFRA_ERROR, "finalization kept failing; giving up"
                    ),
                )
                await self._plugin_run_ended(session, run)
                obs_metrics.record_finalize_outcome(run.kind, "infra")
                return RunState.FAILED
            att = await session.get(m.RunAttempt, (run_id, attempt))
            assert att is not None
            session.expunge_all()
        with run_span("finalize", run_id=run_id, attempt=attempt, kind=run.kind):
            try:
                verified = await self._verify(run, att)
                state = await self._dispatch(verified)
            except IntegrityError as exc:
                obs_metrics.record_integrity_failure(run.tenant_id)
                obs_metrics.record_finalize_outcome(run.kind, "integrity")
                return await self._integrity_failure(run, exc)
            if state is RunState.SUCCEEDED:
                obs_metrics.record_finalize_outcome(run.kind, "succeeded")
            elif state is RunState.PARTIAL:
                obs_metrics.record_finalize_outcome(run.kind, "partial")
            return state

    async def _lock(self, session: AsyncSession, run_id: str) -> m.Run:
        return (
            await session.execute(select(m.Run).where(m.Run.id == run_id).with_for_update())
        ).scalar_one()

    # ------------------------------------------------------------------ verification
    async def _read_json(self, bucket: str, meta: ObjectMeta, cap: int) -> Any:
        if meta.size > cap:
            raise IntegrityError(f"{meta.name!r} exceeds the {cap}-byte sidecar limit")
        raw = await self.ctx.store.get(bucket, meta.name, generation=meta.generation, max_bytes=cap)
        name = meta.name.rsplit("/", 1)[-1]
        try:
            return loads_limited(raw)
        except JsonTooDeep as exc:
            raise IntegrityError(f"{name!r}: {exc}") from None
        except ValueError as exc:
            raise IntegrityError(f"{name!r} is not valid JSON") from exc

    async def _verify(self, run: m.Run, att: m.RunAttempt) -> _Verified:
        store, runs_bucket = self.ctx.store, self.ctx.buckets.runs
        prefix = run_prefix(run.tenant_id, run.id, att.attempt)
        try:
            manifest_meta = await store.stat(runs_bucket, prefix + MANIFEST_OBJECT_NAME)
        except NotFound as exc:
            raise IntegrityError("the run's manifest.json does not exist") from exc
        raw = await self._read_json(runs_bucket, manifest_meta, MANIFEST_MAX_BYTES)
        try:
            manifest = OutputManifest.model_validate(raw)
        except ValidationError as exc:
            raise IntegrityError(
                "manifest.json is not a valid output manifest", untrusted_text=str(exc)[:8000]
            ) from exc
        if not verify_output_manifest(manifest, att.hmac_key):
            raise IntegrityError("manifest.json HMAC verification failed")
        expected = {
            "tenant_id": run.tenant_id,
            "project_id": run.project_id,
            "run_id": run.id,
            "attempt": att.attempt,
            "kind": run.kind,
            "prefix": prefix,
            "spec_hash": run.spec_hash or spec_hash(run.payload),
            "catalog_digest": run.catalog_digest or EMPTY_CATALOG_DIGEST,
        }
        claimed = manifest.model_dump(mode="json")
        for key, value in expected.items():
            if claimed[key] != value:
                raise IntegrityError(f"manifest {key} does not match the run", pointer=f"/{key}")
        if att.complete_payload is None:
            raise IntegrityError("no verified 'complete' event was received")
        complete = CompletePayload.model_validate(att.complete_payload)
        if complete.manifest_crc32c != manifest_meta.crc32c:
            raise IntegrityError("manifest.json changed after the 'complete' event")
        if complete.status != manifest.status:
            raise IntegrityError("manifest status does not match the 'complete' event")
        self._check_overlays(run, manifest)
        for name, ref in run.inputs.items():
            digest = manifest.inputs.get(name)
            if digest is None or digest.generation != int(ref["generation"]):
                raise IntegrityError(
                    f"input {name!r} was not read at its pinned generation",
                    pointer=f"/inputs/{name}",
                )
        listing = await list_all(store, runs_bucket, prefix)
        result = verify_output_objects(manifest, listing, expected_prefix=prefix)
        if not result.ok:
            raise IntegrityError(
                f"{len(result.issues)} output object(s) failed verification: "
                f"{result.issues[0].message}"[:2000],
                issues=result.issues,
            )
        return _Verified(
            run=run,
            attempt=att,
            manifest=manifest,
            manifest_meta=manifest_meta,
            objects=result.verified,
            partial=manifest.status == "partial",
        )

    @staticmethod
    def _check_overlays(run: m.Run, manifest: OutputManifest) -> None:
        """D10: the overlays the supervisor verified and mounted are exactly the run's pins."""
        try:
            pins = run_pins(run)
        except MapiError as exc:
            raise IntegrityError(exc.detail) from None
        expected = sorted(p.sha256 for p in pins)
        claimed = sorted(str(h) for h in manifest.overlay_hashes)
        if claimed != expected:
            raise IntegrityError(
                "the uploaded code the run mounted does not match the code the platform "
                "pinned for it",
                pointer="/overlay_hashes",
            )
        if manifest.overlay_hash is not None and manifest.overlay_hash not in expected:
            raise IntegrityError(
                "manifest overlay_hash names uploaded code the platform did not pin",
                pointer="/overlay_hash",
            )

    async def _plugin_run_ended(self, session: AsyncSession, run: m.Run) -> None:
        """A plugin check run ended without a result: end its version's check too."""
        if run.kind not in (RunKind.PLUGIN_INSPECT.value, RunKind.PLUGIN_DESCRIBE.value):
            return
        from mapi_server.services.plugins.finalize import plugin_run_ended

        await plugin_run_ended(session, self.ctx, run)

    async def _integrity_failure(self, run: m.Run, exc: IntegrityError) -> RunState | None:
        log.error(
            "SECURITY ALERT: integrity failure finalizing run %s attempt %s: %s",
            run.id,
            run.attempt,
            exc.detail,
            extra={"security_alert": True, "run_id": run.id, "tenant_id": run.tenant_id},
        )
        issues = exc.issues or [exc.to_issue()]
        async with self.ctx.db.session() as session:
            row = await self._lock(session, run.id)
            if row.state != RunState.FINALIZING.value or row.attempt != run.attempt:
                return None
            await apply_transition(
                session,
                row,
                RunTrigger.FAIL_INTEGRITY,
                Actor.FINALIZER,
                problem=Problem.from_code(
                    ErrorCode.INTEGRITY_FAILURE,
                    exc.detail,
                    errors=issues[:100],
                    untrusted_text=exc.untrusted_text,
                ),
            )
            payload = ErrorPayload(
                code=ErrorCode.INTEGRITY_FAILURE,
                failure_class=FailureClass.INTEGRITY,
                message=exc.detail[:2000],
            )
            await append_event(
                session, row, type=RunEventType.ERROR, payload=payload.model_dump(mode="json")
            )
            await self._plugin_run_ended(session, row)
        return RunState.FAILED

    # ------------------------------------------------------------------ per kind
    async def _dispatch(self, v: _Verified) -> RunState | None:
        kind = RunKind(v.run.kind)
        if kind is RunKind.FIT:
            return await self._fit(v)
        if kind is RunKind.INGEST:
            return await self._ingest(v)
        if kind is RunKind.DESCRIBE:
            return await self._describe(v)
        if kind is RunKind.TRANSLATE_PRIORS:
            return await self._translate_priors(v)
        if kind is RunKind.OPTIMIZE:
            return await self._optimize(v)
        if kind is RunKind.GOVERNANCE:
            return await self._governance(v)
        if kind is RunKind.INSPECT:
            return await self._inspect(v)
        if kind is RunKind.PLUGIN_INSPECT or kind is RunKind.PLUGIN_DESCRIBE:
            return await self._plugin_check(v)
        if kind is RunKind.TEMPLATE_CHECK:
            return await self._template_check(v)
        if kind is RunKind.REPORT:
            return await self._report(v)
        return await self._outputs_only(v)

    # ............................................................ report templates (v0.23)
    async def _template_check(self, v: _Verified) -> RunState | None:
        """A ``template_check`` run must upload a valid ``template/inspection.json``
        (size-capped JSON, validated as :class:`TemplateInspection`). The run decided; this
        stores its decision on the template in the transaction that marks the run
        succeeded. For a template without problems the checked copy and the sample report
        are copied (server side, write-once) from the run's scratch to the data bucket
        first: the scratch is deleted with the run. The files are never opened here."""
        from mapi_spec.reports import TEMPLATE_INSPECTION_OUTPUT, TemplateInspection

        from mapi_server.services import reports

        meta = v.objects.get(TEMPLATE_INSPECTION_OUTPUT)
        if meta is None:
            if v.partial:
                return await self._commit(v)
            raise IntegrityError(f"a template_check run must upload {TEMPLATE_INSPECTION_OUTPUT}")
        cap = min(self.ctx.settings.max_sidecar_bytes, 1024 * 1024)
        try:
            inspection = TemplateInspection.model_validate(
                await self._read_json(run_bucket(v), meta, cap)
            )
        except ValidationError as exc:
            raise IntegrityError(
                f"{TEMPLATE_INSPECTION_OUTPUT} does not match the TemplateInspection schema",
                untrusted_text=str(exc)[:8000],
            ) from exc
        run = v.run
        template_id = (run.labels or {}).get(reports.LABEL_TEMPLATE)
        # the template may have been deleted while its check ran: then nothing is copied
        # (a copy in the data bucket that no row names would stay for ever)
        upload: tuple[str, str] | None = None
        if isinstance(template_id, str):
            async with self.ctx.db.session() as session:
                waiting = await session.get(m.ReportTemplate, template_id)
                if (
                    waiting is not None
                    and waiting.tenant_id == run.tenant_id
                    and waiting.check_run_id == run.id
                    and waiting.state == "checking"
                ):
                    upload = (waiting.bucket, waiting.object_name)
        copy: ObjectMeta | None = None
        sample: ObjectMeta | None = None
        if inspection.ok and upload is not None and isinstance(template_id, str) and not v.partial:
            source = v.objects.get(inspection.normalized or "")
            if source is None or inspection.normalized_sha256 is None:
                raise IntegrityError("an accepted template must come with its checked copy")
            if source.size > self.ctx.settings.report_template_max_bytes * 2:
                raise IntegrityError("the checked copy of the template is too large")
            fmt = inspection.format
            data = self.ctx.buckets.data
            copy = await self._copy(
                source,
                data,
                reports.template_copy_key(run.tenant_id, run.project_id, template_id, fmt),
            )
            made = v.objects.get(inspection.sample or "")
            if made is not None and made.size <= MAX_REPORT_BYTES:
                sample = await self._copy(
                    made,
                    data,
                    reports.template_sample_key(run.tenant_id, run.project_id, template_id, fmt),
                )
        doc = inspection.model_dump(mode="json")
        codes: list[Any] = sorted({str(p.code) for p in inspection.problems})[:50]

        async def apply(session: AsyncSession, row: m.Run) -> None:
            # the run names its template (a label set at submit): a primary-key read, and
            # the template must still point at this run
            if not isinstance(template_id, str):
                return
            template = await session.get(m.ReportTemplate, template_id, with_for_update=True)
            if (
                template is None  # deleted meanwhile: nothing to store
                or template.tenant_id != row.tenant_id
                or template.check_run_id != row.id
                or template.state != "checking"
            ):
                return
            template.inspection = doc
            template.updated_at = now()
            if copy is not None:
                template.state = "ready"
                template.template_object = copy.name
                template.template_generation = copy.generation
                template.template_sha256 = inspection.normalized_sha256
                if sample is not None:
                    template.sample_object = sample.name
                    template.sample_generation = sample.generation
                return
            template.state = "refused" if inspection.problems else "failed"
            await add_audit(
                session,
                [
                    make_audit_event(
                        action=AuditAction.REPORT_TEMPLATE_REFUSE,
                        resource_kind=ResourceKind.LIBRARY,
                        outcome=AuditOutcome.SUCCESS,
                        ts=now(),
                        fingerprint_key=b"",
                        tenant_id=template.tenant_id,
                        project_id=template.project_id,
                        actor_kind=PrincipalKind.SERVICE,
                        actor_id=SYSTEM_ACTOR_ID,
                        resource_id=template.id,
                        details={
                            "state": template.state,
                            "codes": codes,
                        },
                    )
                ],
            )

        state = await self._commit(v, apply)
        if state is not None and upload is not None:
            # the check is over: the upload itself (with its slides and its author details)
            # is not needed any more. Housekeeping deletes it if this delete fails.
            with contextlib.suppress(Exception):
                await self.ctx.store.delete(*upload)
        return state

    async def _report(self, v: _Verified) -> RunState | None:
        """A ``report`` run must upload ``report/report.json`` (a :class:`ReportResult`) and
        the file it names. The file is copied (server side, write-once) from the run's
        scratch to the data bucket and the export becomes ``ready`` in the transaction that
        marks the run succeeded. A run that ended partial has no complete report: its export
        is marked ``failed``, so it is never served and never reused. The file is never
        opened here."""
        from mapi_spec.reports import REPORT_RESULT_OUTPUT, ReportJob, ReportResult, report_output

        from mapi_server.services import reports

        run = v.run
        report_id = (run.labels or {}).get(reports.LABEL_REPORT)
        result: ReportResult | None = None
        stored: ObjectMeta | None = None
        if not v.partial:
            try:
                job = ReportJob.model_validate(run.payload)
            except ValidationError as exc:
                raise IntegrityError("the report run's job is not a ReportJob") from exc
            meta = v.objects.get(REPORT_RESULT_OUTPUT)
            file_meta = v.objects.get(report_output(job.format))
            if meta is None or file_meta is None:
                raise IntegrityError(
                    f"a report run must upload {REPORT_RESULT_OUTPUT} and its report file"
                )
            try:
                result = ReportResult.model_validate(
                    await self._read_json(run_bucket(v), meta, 1024 * 1024)
                )
            except ValidationError as exc:
                raise IntegrityError(
                    f"{REPORT_RESULT_OUTPUT} does not match the ReportResult schema",
                    untrusted_text=str(exc)[:8000],
                ) from exc
            if result.format != job.format or len(result.charts) != len(job.charts):
                raise IntegrityError("the report result does not match the report job")
            if not 0 < file_meta.size <= MAX_REPORT_BYTES:
                raise IntegrityError("the report file is empty or larger than the limit")
            if isinstance(report_id, str):
                stored = await self._copy(
                    file_meta,
                    self.ctx.buckets.data,
                    reports.report_key(run.tenant_id, run.project_id, report_id, job.format),
                )

        async def apply(session: AsyncSession, row: m.Run) -> None:
            if not isinstance(report_id, str):
                return
            export = await session.get(m.ReportExport, report_id, with_for_update=True)
            if (
                export is None
                or export.tenant_id != row.tenant_id
                or export.run_id != row.id
                or export.state != "running"
            ):
                return
            if result is None or stored is None:
                export.state = "failed"
                export.problem = Problem.from_code(
                    ErrorCode.INTERNAL_ERROR,
                    "The platform could not write the complete report. Export the report again.",
                ).model_dump(mode="json")
                return
            export.state = "ready"
            export.object_name = stored.name
            export.object_generation = stored.generation
            export.size_bytes = stored.size
            export.pages = result.pages
            export.charts = [c.model_dump(mode="json") for c in result.charts]

        return await self._commit(v, apply)

    # ................................................................... plugin checks
    async def _plugin_check(self, v: _Verified) -> RunState | None:
        """v0.19: a plugin check run's result is data about an upload. A bad result fails
        the version's check (``inspect_failed``/``kit_failed``), not the run: the run did
        what it was asked to. The describe result goes to ``plugin_describes`` only."""
        from mapi_server.services.plugins.finalize import (
            finalize_plugin_describe,
            finalize_plugin_inspect,
        )

        handler = (
            finalize_plugin_inspect
            if v.run.kind == RunKind.PLUGIN_INSPECT.value
            else finalize_plugin_describe
        )
        objects = dict(v.objects)

        async def apply(session: AsyncSession, row: m.Run) -> None:
            await handler(session, self.ctx, row, objects)

        return await self._commit(v, apply)

    # ....................................................................... governance
    async def _governance(self, v: _Verified) -> RunState | None:
        """A governance run must upload a valid ``governance.json``; its results are stored
        on the validation in the transaction that marks the run succeeded (M3.5)."""
        from mapi_spec.governance import GOVERNANCE_OUTPUT

        from mapi_server.services.governance import (
            REPORT_MAX_BYTES,
            parse_report,
            record_report,
        )

        meta = v.objects.get(GOVERNANCE_OUTPUT)
        if meta is None:
            if v.partial:
                return await self._commit(v)
            raise IntegrityError(f"a governance run must upload {GOVERNANCE_OUTPUT}")
        cap = min(self.ctx.settings.max_sidecar_bytes, REPORT_MAX_BYTES)
        if meta.size > cap:
            raise IntegrityError(f"{GOVERNANCE_OUTPUT} exceeds the {cap}-byte limit")
        raw = await self.ctx.store.get(
            meta.bucket, meta.name, generation=meta.generation, max_bytes=cap
        )
        try:
            report = parse_report(raw)
        except MapiError as exc:
            raise IntegrityError(exc.detail, untrusted_text=exc.untrusted_text) from None

        async def apply(session: AsyncSession, row: m.Run) -> None:
            await record_report(session, row, report)

        return await self._commit(v, apply)

    async def _commit(
        self,
        v: _Verified,
        apply: Any = None,
    ) -> RunState | None:
        """Lock the run, run ``apply(session, run)`` and fire ``verified``/``verified_partial``."""
        async with self.ctx.db.session() as session:
            run = await self._lock(session, v.run.id)
            if run.state != RunState.FINALIZING.value or run.attempt != v.attempt.attempt:
                return None
            att = await session.get(m.RunAttempt, (run.id, v.attempt.attempt))
            assert att is not None
            att.outputs = {k: meta.model_dump(mode="json") for k, meta in v.objects.items()}
            if apply is not None:
                await apply(session, run)
            for text in v.warnings:
                await append_event(
                    session,
                    run,
                    type=RunEventType.WARNING,
                    payload={"code": "OUTPUT_DROPPED", "message": text[:2000]},
                )
            trigger = RunTrigger.VERIFIED_PARTIAL if v.partial else RunTrigger.VERIFIED
            rule = await apply_transition(session, run, trigger, Actor.FINALIZER)
            return rule.target

    async def _outputs_only(self, v: _Verified) -> RunState | None:
        return await self._commit(v)

    async def _copy(self, src: ObjectMeta, dst_bucket: str, dst_name: str) -> ObjectMeta:
        """Copy once (``if_generation_match=0``); an existing destination must hold the same
        content."""
        store = self.ctx.store
        try:
            return await store.copy(
                src.bucket,
                src.name,
                dst_bucket,
                dst_name,
                source_generation=src.generation,
                if_generation_match=0,
            )
        except PreconditionFailed:
            existing = await store.stat(dst_bucket, dst_name)
            if not existing.same_content(src):
                raise IntegrityError(
                    f"destination {dst_name!r} already holds different content"
                ) from None
            return existing

    async def _put_once(self, bucket: str, name: str, data: bytes) -> ObjectMeta:
        store = self.ctx.store
        try:
            return await store.put(
                bucket, name, data, content_type="application/json", if_generation_match=0
            )
        except PreconditionFailed:
            existing = await store.stat(bucket, name)
            body = await store.get(bucket, name, generation=existing.generation)
            if body != data:
                raise IntegrityError(f"{name!r} already exists with different content") from None
            return existing

    # .............................................................................. fit
    async def _sidecars(
        self, v: _Verified
    ) -> tuple[
        list[Diagnostic], dict[str, float], list[PlotSpec], dict[str, Any], Scorecard | None
    ]:
        cap = self.ctx.settings.max_sidecar_bytes
        diagnostics: list[Diagnostic] = []
        metrics: dict[str, float] = {}
        plots: list[PlotSpec] = []
        coords: dict[str, Any] = {}
        scorecard: Scorecard | None = None
        try:
            if (meta := v.objects.get(SCORECARD_OUTPUT)) is not None:
                scorecard = Scorecard.model_validate(await self._read_json(meta.bucket, meta, cap))
            if (meta := v.objects.get("diagnostics.json")) is not None:
                diagnostics = _DIAGNOSTICS.validate_python(
                    await self._read_json(meta.bucket, meta, cap)
                )
            if (meta := v.objects.get("metrics.json")) is not None:
                report = MetricsSidecar.model_validate(
                    await self._read_json(meta.bucket, meta, cap)
                )
                metrics = _METRIC_NAMES.validate_python(report.finite())
            if (meta := v.objects.get("coords.json")) is not None:
                coords = _COORDS.validate_python(await self._read_json(meta.bucket, meta, cap))
        except ValidationError as exc:
            raise IntegrityError(
                "a JSON sidecar does not match its schema", untrusted_text=str(exc)[:8000]
            ) from exc
        if (meta := v.objects.get("plots.json")) is not None:
            raw = await self._read_json(meta.bucket, meta, cap)
            if not isinstance(raw, list):
                raise IntegrityError("plots.json must be a JSON array of plot specs")
            for i, doc in enumerate(raw[:_MAX_PLOTS]):
                try:
                    plots.append(sanitize_plot(doc).plot)
                except SanitizeError as exc:
                    v.warnings.append(f"plot #{i} was dropped by the plot sanitizer: {exc.detail}")
            if len(raw) > _MAX_PLOTS:
                v.warnings.append(f"only the first {_MAX_PLOTS} plots were kept")
        return diagnostics, metrics, plots, coords, scorecard

    async def _reserve_model(self, run: m.Run) -> tuple[str, int, str]:
        """Allocate (model_id, version, model_version_id) once per run (idempotent)."""
        async with self.ctx.db.session() as session:
            row = await self._lock(session, run.id)
            res = row.finalize.get("model")
            if res:
                return str(res["model_id"]), int(res["version"]), str(res["model_version_id"])
            name = str(row.payload.get("metadata", {}).get("name") or f"run-{row.id}")
            # get-or-create without a race: concurrent first fits of one spec both try the
            # insert, one wins, and both then lock the same row (versions 1, 2, ...)
            await session.execute(
                pg_insert(m.Model)
                .values(
                    id=new_id("mdl"),
                    tenant_id=row.tenant_id,
                    project_id=row.project_id,
                    name=name,
                    next_version=1,
                )
                .on_conflict_do_nothing(
                    index_elements=[m.Model.tenant_id, m.Model.project_id, m.Model.name]
                )
            )
            model = (
                await session.execute(
                    select(m.Model)
                    .where(
                        m.Model.tenant_id == row.tenant_id,
                        m.Model.project_id == row.project_id,
                        m.Model.name == name,
                    )
                    .with_for_update()
                    .execution_options(populate_existing=True)
                )
            ).scalar_one()
            version = model.next_version
            model.next_version += 1
            mv_id = new_id("mv")
            row.finalize = {
                **row.finalize,
                "model": {"model_id": model.id, "version": version, "model_version_id": mv_id},
            }
            return model.id, version, mv_id

    async def _fit(self, v: _Verified) -> RunState | None:
        run = v.run
        if FIT_BUNDLE not in v.objects:
            if not v.partial:
                raise IntegrityError(f"a complete fit must upload {FIT_BUNDLE}")
            return await self._commit(v)  # partial without a bundle: checkpoints only
        diagnostics, metrics, plots, coords, scorecard = await self._sidecars(v)
        model_id, version, mv_id = await self._reserve_model(run)
        dst_prefix = bundle_prefix(run.tenant_id, model_id, version)
        bundles = self.ctx.buckets.bundles
        objects: dict[str, BundleObject] = {}
        for name, meta in sorted(v.objects.items()):
            copied = await self._copy(meta, bundles, dst_prefix + name)
            objects[name] = BundleObject(
                bucket=bundles,
                key=copied.name,
                generation=copied.generation,
                size=copied.size,
                crc32c=copied.crc32c,
                md5=_md5(copied, meta),
                content_type=copied.content_type,
            )
        data_hash = await self._data_hash(run)
        manifest = BundleManifest(
            tenant_id=run.tenant_id,
            project_id=run.project_id,
            model_id=model_id,
            model_version=version,
            run_id=run.id,
            attempt=v.attempt.attempt,
            kind=RunKind.FIT,
            status=v.manifest.status,
            spec_hash=v.manifest.spec_hash,
            data_hash=data_hash,
            catalog_digest=v.manifest.catalog_digest,
            base_image=v.manifest.base_image,
            # D10: the control plane's pins, never the runner's word (checked equal above)
            overlay_hashes=[p.sha256 for p in run_pins(run)],
            objects=objects,
            source_manifest_crc32c=v.manifest_meta.crc32c,
            signed_at=now(),
        )
        signed = await self._sign_once(bundles, dst_prefix, manifest)

        async def apply(session: AsyncSession, row: m.Run) -> None:
            await self._register_model_version(
                session,
                row,
                v,
                signed,
                mv_id,
                model_id,
                version,
                diagnostics,
                metrics,
                plots,
                coords,
                scorecard,
            )

        return await self._commit(v, apply)

    async def _stored_json(self, bucket: str, name: str) -> Any | None:
        try:
            meta = await self.ctx.store.stat(bucket, name)
        except NotFound:
            return None
        return await self._read_json(bucket, meta, MANIFEST_MAX_BYTES)

    async def _sign_once(
        self, bucket: str, prefix: str, manifest: BundleManifest
    ) -> BundleManifest:
        """Sign ``manifest`` and store ``manifest.json`` + ``manifest.sig`` write-once.

        Idempotent across retries: a finalization that stopped after storing them (a crash,
        a lost database connection) finds them on the next attempt and reuses them — the
        signature is randomized and ``signed_at`` is a timestamp, so re-signing would never
        match the write-once objects. Whatever is reused must be the same manifest (apart
        from ``signed_at``) and must verify.
        """
        stored = await self._stored_json(bucket, prefix + "manifest.json")
        if stored is not None:
            try:
                previous = BundleManifest.model_validate(stored)
            except ValidationError as exc:
                raise IntegrityError("the stored bundle manifest is malformed") from exc
            if previous.model_copy(update={"signed_at": manifest.signed_at}) != manifest:
                raise IntegrityError(
                    "a different manifest was already stored for this model version"
                )
            manifest = previous
        sig_doc = await self._stored_json(bucket, prefix + "manifest.sig")
        if sig_doc is not None and stored is not None:
            try:
                signature = ManifestSignature.model_validate(sig_doc)
            except ValidationError as exc:
                raise IntegrityError("the stored manifest signature is malformed") from exc
            signed = manifest.model_copy(update={"signature": signature})
            if not self.ctx.signer.verify(signed):
                raise IntegrityError("the stored manifest signature does not verify")
            return signed
        signed = await self.ctx.signer.sign_manifest(manifest)
        assert signed.signature is not None
        unsigned_json = canonical_json(signed.model_copy(update={"signature": None}))
        await self._put_once(bucket, prefix + "manifest.json", unsigned_json.encode())
        await self._put_once(
            bucket, prefix + "manifest.sig", signed.signature.model_dump_json().encode()
        )
        return signed

    async def _side_table_shas(self, session: AsyncSession, run: m.Run) -> dict[str, str]:
        """``{name: sha256}`` of the side-table versions the run read (lineage, plan §8.6)."""
        out: dict[str, str] = {}
        for key, ref in sorted((run.inputs or {}).items()):
            if not key.startswith(SIDE_TABLE_PREFIX) or not isinstance(ref, dict):
                continue
            # a side table may be a tree version (M4): its data object is data.tree.zip
            matches = [
                (stored["bucket"].astext == str(ref.get("bucket")))
                & (stored["name"].astext == str(ref.get("name")))
                for stored in (
                    m.DatasetVersion.objects[INGEST_DATA],
                    m.DatasetVersion.objects[DATATREE_OUTPUT],
                )
            ]
            stmt = select(m.DatasetVersion).where(
                m.DatasetVersion.tenant_id == run.tenant_id, or_(*matches)
            )
            dv = (await session.execute(stmt)).scalars().first()
            if dv is not None and dv.sha256:
                out[key.removeprefix(SIDE_TABLE_PREFIX)] = dv.sha256
        return out

    async def _data_hash(self, run: m.Run) -> str | None:
        if run.dataset_id is None or run.dataset_version is None:
            return None
        async with self.ctx.db.session() as session:
            dv = await session.get(m.DatasetVersion, (run.dataset_id, run.dataset_version))
            return dv.sha256 if dv is not None else None

    async def _register_model_version(
        self,
        session: AsyncSession,
        run: m.Run,
        v: _Verified,
        signed: BundleManifest,
        mv_id: str,
        model_id: str,
        version: int,
        diagnostics: list[Diagnostic],
        metrics: dict[str, float],
        plots: list[PlotSpec],
        coords: dict[str, Any],
        runner_scorecard: Scorecard | None = None,
    ) -> None:
        existing = (
            await session.execute(select(m.ModelVersion).where(m.ModelVersion.run_id == run.id))
        ).scalar_one_or_none()
        if existing is not None:
            run.output_model_version_id = existing.id
            return
        # Lock the model first: inserting a version takes FOR KEY SHARE on the model row
        # (the foreign key), and upgrading that to FOR UPDATE afterwards deadlocks against a
        # concurrent finalization of another version of the same model.
        model = await session.get(m.Model, model_id, with_for_update=True)
        assert model is not None
        resolved: ResolvedSpec | None = None
        data_space: DataSpace | None = None
        if run.spec_id is not None and run.spec_revision is not None:
            rev = await session.get(m.SpecRevision, (run.spec_id, run.spec_revision))
            if rev is not None and rev.resolved:
                resolved = ResolvedSpec.model_validate(rev.resolved)
            if rev is not None and isinstance(rev.document, dict):
                meta_doc = rev.document.get("metadata")
                labels = meta_doc.get("labels") if isinstance(meta_doc, dict) else None
                data_space = data_space_of(labels if isinstance(labels, dict) else None)
        fit = (run.payload.get("model") or {}).get("fit") or {}
        lineage = Lineage(
            run_id=run.id,
            attempt=v.attempt.attempt,
            spec_hash=signed.spec_hash,
            dataset_sha=signed.data_hash,
            plugin=resolved.model.resolved if resolved else None,
            base_image=signed.base_image,
            overlay_hash=None,  # deprecated: Lineage.overlays names the uploaded code
            overlays=run_pins(run),
            catalog_digest=signed.catalog_digest,
            seed=fit.get("seed") if isinstance(fit.get("seed"), int) else None,
            engine=fit.get("engine") if isinstance(fit.get("engine"), str) else None,
            executor=run.executor,
            resource_class=run.resource_class,
            lib_versions=v.manifest.lib_versions,
            side_tables=await self._side_table_shas(session, run),
        )
        artifacts = [
            ObjectRef(name=name, size=o.size, content_type=o.content_type, crc32c=o.crc32c)
            for name, o in sorted(signed.objects.items())
        ]
        score_meta = (
            ScoreMetadata(resolved=resolved, fit_coords=coords, data_space=data_space).model_dump(
                mode="json"
            )
            if resolved is not None
            else None
        )
        scorecard = runner_scorecard or build_scorecard(diagnostics)
        session.add(
            m.ModelVersion(
                id=mv_id,
                model_id=model_id,
                tenant_id=run.tenant_id,
                project_id=run.project_id,
                version=version,
                status="partial" if v.partial else "ready",
                run_id=run.id,
                attempt=v.attempt.attempt,
                spec_hash=signed.spec_hash,
                manifest=signed.model_dump(mode="json"),
                capabilities=resolved.model.capabilities.model_dump(mode="json")
                if resolved
                else None,
                diagnostics=[d.model_dump(mode="json") for d in diagnostics],
                scorecard=scorecard.model_dump(mode="json") if scorecard else None,
                lineage=lineage.model_dump(mode="json"),
                metrics=dict(metrics),
                artifacts=[a.model_dump(mode="json", exclude_none=True) for a in artifacts],
                score_meta=score_meta,
            )
        )
        await session.flush()
        for plot in plots:
            session.add(
                m.Plot(
                    model_version_id=mv_id,
                    plot_id=plot.id,
                    tenant_id=run.tenant_id,
                    project_id=run.project_id,
                    title=plot.title,
                    kind=plot.kind,
                    persona=plot.persona,
                    recipe=plot.provenance.recipe if plot.provenance else None,
                    caption_plain=plot.caption_plain,
                    spec=plot.model_dump(mode="json", by_alias=True),
                )
            )
        model.latest_version = max(model.latest_version or 0, version)
        model.updated_at = now()
        run.output_model_version_id = mv_id

    # ........................................................................... ingest
    async def _ingest(self, v: _Verified) -> RunState | None:
        """Register the dataset version an ingest run wrote: ``data.zarr.zip`` +
        ``schema.json`` (dataset layout) or, M4, ``data.tree.zip`` + ``tree_schema.json``
        (+ ``schema.json``, the root node's schema) for a tree version."""
        if COLLECTION_INFO in v.objects:
            return await self._ingest_collection(v)
        tree_data = v.objects.get(DATATREE_OUTPUT)
        flat_data = v.objects.get(INGEST_DATA)
        if tree_data is not None and flat_data is not None:
            raise IntegrityError(
                f"an ingest run uploads {INGEST_DATA} or {DATATREE_OUTPUT}, not both"
            )
        layout = "tree" if tree_data is not None else "dataset"
        data = tree_data if tree_data is not None else flat_data
        data_name = DATATREE_OUTPUT if tree_data is not None else INGEST_DATA
        schema_meta = v.objects.get(INGEST_SCHEMA)
        tree_meta = v.objects.get(TREE_SCHEMA_OUTPUT)
        if data is None or schema_meta is None:
            raise IntegrityError(f"an ingest run must upload {INGEST_DATA} and {INGEST_SCHEMA}")
        if layout == "tree" and tree_meta is None:
            raise IntegrityError(
                f"a tree ingest ({DATATREE_OUTPUT}) must upload {TREE_SCHEMA_OUTPUT}"
            )
        if layout == "dataset" and tree_meta is not None:
            raise IntegrityError(f"{TREE_SCHEMA_OUTPUT} belongs to a {DATATREE_OUTPUT} ingest")
        if data.md5_hash is None:
            raise IntegrityError(f"{data_name} has no server-computed MD5")
        cap = self.ctx.settings.max_sidecar_bytes
        tree: TreeSchema | None = None
        try:
            schema = DataSchema.model_validate(
                await self._read_json(run_bucket(v), schema_meta, cap)
            )
            if tree_meta is not None:
                tree = TreeSchema.model_validate(
                    await self._read_json(run_bucket(v), tree_meta, cap)
                )
            summary = (
                parse_data_summary(
                    await self._read_json(run_bucket(v), v.objects["summary.json"], cap)
                )
                if "summary.json" in v.objects
                else None
            )
            columns = (
                await self._columns(run_bucket(v), v.objects[INGEST_COLUMNS], cap)
                if INGEST_COLUMNS in v.objects
                else None
            )
        except ValidationError as exc:
            raise IntegrityError(
                "an ingest sidecar does not match its schema", untrusted_text=str(exc)[:8000]
            ) from exc
        if tree is not None and schema != tree.root:
            raise IntegrityError(
                f"{INGEST_SCHEMA} of a tree ingest must be the root node's schema of "
                f"{TREE_SCHEMA_OUTPUT}"
            )
        sha_hex = dataset_sha(data)
        stored = await self._store_version(v, sha_hex)

        def fill(dv: m.DatasetVersion) -> None:
            dv.size_bytes = data.size
            dv.layout = layout
            dv.tree_schema = tree.model_dump(mode="json") if tree is not None else None

        return await self._register_version(
            v, sha_hex, stored, schema=schema, summary=summary, columns=columns, fill=fill
        )

    async def _store_version(
        self, v: _Verified, sha_hex: str, *, shared: frozenset[str] | None = None
    ) -> dict[str, Any]:
        """Copy every verified output of an ingest under the version's content-addressed
        prefix; returns the stored refs by output name. With ``shared``, only those outputs
        are content-addressed; the others are this ingest's own (under the run)."""
        run = v.run
        prefix = dataset_prefix(run.tenant_id, sha_hex)
        data_bucket = self.ctx.buckets.data
        stored: dict[str, Any] = {}
        for name, meta in sorted(v.objects.items()):
            # The prefix is the data's content hash: identical data uploaded again (the next
            # version, another dataset or project) lands on the objects already there, which
            # it must match exactly. The Data Explorer views are this ingest's own (computed
            # by its runner, with timestamps): they live under the run, beside the data.
            own = name.startswith(EXPLORE_PREFIX) or (shared is not None and name not in shared)
            dst = prefix + (f"runs/{run.id}/{name}" if own else name)
            stored[name] = _stored(await self._copy(meta, data_bucket, dst))
        return stored

    async def _register_version(
        self,
        v: _Verified,
        sha_hex: str,
        stored: dict[str, Any],
        *,
        schema: DataSchema,
        summary: DataSummary | None,
        columns: list[dict[str, Any]] | None,
        fill: Callable[[m.DatasetVersion], None],
    ) -> RunState | None:
        """Mark the ingest's dataset version ready (``fill`` sets the layout fields) in the
        transaction that marks the run succeeded."""

        def ref(name: str) -> dict[str, Any] | None:
            o = stored.get(name)
            if o is None:
                return None
            return ObjectRef(
                name=name, size=o["size"], content_type=o["content_type"], crc32c=o["crc32c"]
            ).model_dump(mode="json", exclude_none=True)

        async def apply(session: AsyncSession, row: m.Run) -> None:
            if row.dataset_id is None or row.dataset_version is None:
                raise IntegrityError("the ingest run is not linked to a dataset version")
            dv = await session.get(
                m.DatasetVersion, (row.dataset_id, row.dataset_version), with_for_update=True
            )
            ds = await session.get(m.Dataset, row.dataset_id, with_for_update=True)
            if dv is None or ds is None:
                raise IntegrityError("the dataset version of this ingest run is gone")
            dv.status = "ready"
            dv.sha256 = f"sha256:{sha_hex}"
            fill(dv)
            dv.data_schema = schema.model_dump(mode="json")
            dv.summary = summary.model_dump(mode="json") if summary else None
            dv.profile = ref("profile.json")
            dv.preview = ref("preview.json")
            dv.columns = columns
            dv.objects = stored
            dv.ready_at = now()
            ds.latest_version = max(ds.latest_version or 0, dv.version)
            ds.updated_at = now()
            # M3.5: dataset.version.created webhooks and workflow triggers
            from mapi_server.services.workflows.automation import dataset_version_ready

            await dataset_version_ready(session, ds, dv)

        return await self._commit(v, apply)

    async def _ingest_collection(self, v: _Verified) -> RunState | None:
        """Register an image collection version (v0.15): ``manifest.parquet`` +
        ``collection.json`` + ``members.bin`` + ``schema.json`` (+ the usual summaries and
        explorer views). The manifest is never parsed here (no parquet reader in the control
        plane): its server digests address the version.

        Each pack ``collection.json`` lists is checked against the store, never the runner:
        an uploaded part's digest is recomputed from the store's metadata of the generation
        the run was pinned to, then the part is copied (create-only) to its shared address
        :func:`~mapi_spec.collection.pack_object_name`; a base pack must be one the base
        version already references."""
        run = v.run
        for name in (INGEST_DATA, DATATREE_OUTPUT, TREE_SCHEMA_OUTPUT):
            if name in v.objects:
                raise IntegrityError(f"a collection ingest does not upload {name}")
        missing = [
            n
            for n in (COLLECTION_MANIFEST, COLLECTION_MEMBERS, INGEST_SCHEMA)
            if n not in v.objects
        ]
        if missing:
            raise IntegrityError(f"a collection ingest must upload {', '.join(missing)}")
        job = (run.payload or {}).get("collection")
        if not isinstance(job, dict):
            raise IntegrityError("collection.json comes only from a collection ingest run")
        cap = self.ctx.settings.max_sidecar_bytes
        try:
            info = CollectionInfo.model_validate(
                await self._read_json(
                    run_bucket(v), v.objects[COLLECTION_INFO], min(cap, MAX_COLLECTION_INFO)
                )
            )
            schema = DataSchema.model_validate(
                await self._read_json(run_bucket(v), v.objects[INGEST_SCHEMA], cap)
            )
            summary = (
                parse_data_summary(
                    await self._read_json(run_bucket(v), v.objects["summary.json"], cap)
                )
                if "summary.json" in v.objects
                else None
            )
            columns = (
                await self._columns(run_bucket(v), v.objects[INGEST_COLUMNS], cap)
                if INGEST_COLUMNS in v.objects
                else None
            )
        except ValidationError as exc:
            raise IntegrityError(
                "an ingest sidecar does not match its schema", untrusted_text=str(exc)[:8000]
            ) from exc
        members = v.objects[COLLECTION_MEMBERS]
        # one 32-byte digest per distinct image: at least one, at most one per manifest row
        if (
            members.size % 32
            or members.size > MAX_MEMBERS_BYTES
            or not 32 <= members.size <= 32 * info.n_images
            or members.size // 32 > sum(p.images for p in info.packs)
        ):
            raise IntegrityError(
                f"{COLLECTION_MEMBERS} ({members.size} bytes) does not hold one 32-byte "
                f"digest per image of the collection ({info.n_images} images)"
            )
        # The runner writes no base version when the version uses none of the base's packs
        # (all images new, or every one also in a part); base packs then fail below.
        if info.base_version is not None and info.base_version != job.get("base_version"):
            raise IntegrityError("collection.json names another base version than the run")
        manifest = v.objects[COLLECTION_MANIFEST]
        sha_hex = dataset_sha(manifest)
        packs = await self._collection_packs(v, info)
        # The manifest addresses the version, and members.bin follows from it. The other
        # outputs depend on more than the manifest (collection.json names the base version,
        # the new and reused images and the packs; the options change the schema): the same
        # manifest uploaded again with another base or other options must not collide.
        stored = await self._store_version(
            v, sha_hex, shared=frozenset({COLLECTION_MANIFEST, COLLECTION_MEMBERS})
        )
        stored.update(packs)

        # Charge the stored packs, not only the images the manifest references: a part is
        # kept whole, so its unreferenced entries must count against the storage quota.
        size_bytes = max(info.total_bytes, sum(p.size for p in info.packs))

        def fill(dv: m.DatasetVersion) -> None:
            dv.size_bytes = size_bytes
            dv.layout = "collection"
            dv.tree_schema = None
            dv.collection = info.model_dump(mode="json")

        return await self._register_version(
            v, sha_hex, stored, schema=schema, summary=summary, columns=columns, fill=fill
        )

    async def _collection_packs(self, v: _Verified, info: CollectionInfo) -> dict[str, Any]:
        """``{"pack/<digest>": stored ref}`` of every pack of ``info`` (uploads copied to
        their shared address; base packs taken from the base version)."""
        run = v.run
        base: dict[str, Any] = {}
        if any(p.source == "base" for p in info.packs):
            base = await self._base_objects(run, info.base_version)
        data_bucket = self.ctx.buckets.data
        used: set[str] = set()
        out: dict[str, Any] = {}
        for pack in info.packs:
            key = PACK_OBJECT_PREFIX + pack.digest
            if pack.source == "base":
                obj = base.get(key)
                if not isinstance(obj, dict):
                    raise IntegrityError(
                        f"pack {pack.digest} is not a pack of base version v{info.base_version}"
                    )
                out[key] = obj
                continue
            name = pack.input or ""
            ref = run.inputs.get(name) if name.startswith("part.") else None
            if not isinstance(ref, dict) or name in used:
                raise IntegrityError(f"pack {pack.digest} names no part input of this run")
            used.add(name)
            try:
                meta = await self.ctx.store.stat(
                    ref["bucket"], ref["name"], generation=int(ref["generation"])
                )
            except NotFound:
                raise IntegrityError(f"the upload of input {name} is gone") from None
            if meta.md5_hash is None:
                raise IntegrityError(f"the upload of input {name} has no server-computed MD5")
            digest = pack_digest(meta.size, meta.crc32c, meta.md5_hash)
            if digest != pack.digest or (pack.size, pack.crc32c, pack.md5) != (
                meta.size,
                meta.crc32c,
                meta.md5_hash,
            ):
                raise IntegrityError(
                    f"pack {pack.digest} does not match the upload of input {name}"
                )
            copied = await self._copy(meta, data_bucket, pack_object_name(run.tenant_id, digest))
            out[key] = _stored(copied)
        return out

    async def _base_objects(self, run: m.Run, base_version: int | None) -> dict[str, Any]:
        """The objects of the ready collection version ``base_version`` of the run's
        dataset (``IntegrityError`` when there is none)."""
        if base_version is None or run.dataset_id is None:
            raise IntegrityError("base packs need a base version")
        async with self.ctx.db.session() as session:
            base = await session.get(m.DatasetVersion, (run.dataset_id, base_version))
            if (
                base is None
                or base.tenant_id != run.tenant_id
                or base.status != "ready"
                or base.layout != "collection"
            ):
                raise IntegrityError(
                    f"base version v{base_version} is not a ready collection version"
                )
            return dict(base.objects)

    async def _columns(self, bucket: str, meta: ObjectMeta, cap: int) -> list[dict[str, Any]]:
        """``columns.json`` (Guided role detection): a list of ``ColumnProfile``."""
        raw = await self._read_json(bucket, meta, cap)
        if not isinstance(raw, list) or len(raw) > MAX_COLUMN_PROFILES:
            raise IntegrityError(
                f"{INGEST_COLUMNS} must be a list of at most {MAX_COLUMN_PROFILES} profiles"
            )
        return [ColumnProfile.model_validate(c).model_dump(mode="json") for c in raw]

    # .......................................................................... inspect
    async def _inspect(self, v: _Verified) -> RunState | None:
        """An inspect run must upload a valid ``inspection.json`` (M4; size-capped JSON,
        validated as :class:`UploadInspection`); it is stored on the upload in the
        transaction that marks the run succeeded."""
        meta = v.objects.get(INSPECT_OUTPUT)
        if meta is None:
            if v.partial:
                return await self._commit(v)
            raise IntegrityError(f"an inspect run must upload {INSPECT_OUTPUT}")
        cap = min(self.ctx.settings.max_sidecar_bytes, MAX_INSPECTION_BYTES)
        try:
            inspection = UploadInspection.model_validate(
                await self._read_json(run_bucket(v), meta, cap)
            )
        except ValidationError as exc:
            raise IntegrityError(
                f"{INSPECT_OUTPUT} does not match the UploadInspection schema",
                untrusted_text=str(exc)[:8000],
            ) from exc
        doc = inspection.model_dump(mode="json")

        async def apply(session: AsyncSession, row: m.Run) -> None:
            # the run names its upload (labels, set by submit_inspect): a primary-key read,
            # then the upload must still point at this run (never a scan of all uploads)
            upload_id = (row.labels or {}).get("upload")
            if not isinstance(upload_id, str):
                return
            upload = await session.get(m.Upload, upload_id, with_for_update=True)
            if (
                upload is not None  # an upload deleted meanwhile keeps nothing
                and upload.tenant_id == row.tenant_id
                and upload.inspect_run_id == row.id
            ):
                upload.inspection = doc

        return await self._commit(v, apply)

    # .................................................................. translate_priors
    async def _translate_priors(self, v: _Verified) -> RunState | None:
        """A translation must upload a valid ``priors.json`` (read as size-capped JSON)."""
        meta = v.objects.get(PRIOR_TRANSLATION_OUTPUT)
        if meta is None:
            if v.partial:
                return await self._commit(v)
            raise IntegrityError(f"a translate_priors run must upload {PRIOR_TRANSLATION_OUTPUT}")
        cap = self.ctx.settings.max_sidecar_bytes
        if meta.size > cap:
            raise IntegrityError(f"{PRIOR_TRANSLATION_OUTPUT} exceeds the {cap}-byte limit")
        raw = await self.ctx.store.get(
            meta.bucket, meta.name, generation=meta.generation, max_bytes=cap
        )
        try:
            parse_prior_translation(raw)
        except MapiError as exc:
            raise IntegrityError(exc.detail, untrusted_text=exc.untrusted_text) from None
        return await self._commit(v)

    # ......................................................................... optimize
    async def _optimize(self, v: _Verified) -> RunState | None:
        """An optimize run must upload a valid ``optimize.json`` (size-capped JSON)."""
        meta = v.objects.get(OPTIMIZE_OUTPUT)
        if meta is None:
            if v.partial:
                return await self._commit(v)
            raise IntegrityError(f"an optimize run must upload {OPTIMIZE_OUTPUT}")
        cap = self.ctx.settings.max_sidecar_bytes
        if meta.size > cap:
            raise IntegrityError(f"{OPTIMIZE_OUTPUT} exceeds the {cap}-byte limit")
        raw = await self.ctx.store.get(
            meta.bucket, meta.name, generation=meta.generation, max_bytes=cap
        )
        try:
            parse_optimize_result(raw)
        except MapiError as exc:
            raise IntegrityError(exc.detail, untrusted_text=exc.untrusted_text) from None
        return await self._commit(v)

    # ......................................................................... describe
    async def _describe(self, v: _Verified) -> RunState | None:
        meta = v.objects.get(DESCRIBE_OUTPUT)
        if meta is None:
            raise IntegrityError(f"a describe run must upload {DESCRIBE_OUTPUT}")
        raw = await self._read_json(meta.bucket, meta, 16 * 1024 * 1024)
        try:
            catalog = Catalog.model_validate(raw)
        except ValidationError as exc:
            raise IntegrityError(
                "catalog.json does not match the Catalog schema", untrusted_text=str(exc)[:8000]
            ) from exc
        examples = await self._plot_examples(v)
        try:
            job = DescribeJob.model_validate(v.run.payload)
        except ValidationError:
            job = DescribeJob()
        image = job.image_digest or self.ctx.catalogs.image_digest

        async def apply(session: AsyncSession, row: m.Run) -> None:
            await self.ctx.catalogs.store(
                session,
                catalog,
                source="describe",
                tenant_id=row.tenant_id,
                project_id=row.project_id,
                describe_run_id=row.id,
                image_digest=str(image),
                plot_examples=examples,
            )

        return await self._commit(v, apply)

    async def _plot_examples(self, v: _Verified) -> PlotExamples | None:
        """The run's optional ``plot_examples.json``. Examples only illustrate the catalog,
        so a bad file is dropped (with a log line) instead of failing the describe run."""
        meta = v.objects.get(PLOT_EXAMPLES_OUTPUT)
        if meta is None:
            return None
        try:
            raw = await self._read_json(meta.bucket, meta, MAX_PLOT_EXAMPLES_BYTES)
            plots = raw.get("plots") if isinstance(raw, dict) else None
            if not isinstance(plots, dict):
                raise IntegrityError("plot_examples.json must be a PlotExamples object")
        except IntegrityError as exc:
            log.warning("describe run %s: plot examples dropped: %s", v.run.id, exc.detail)
            return None
        # each example goes through the same sanitizer as a fit's plots.json
        kept: dict[str, PlotSpec] = {}
        for ref, doc in list(plots.items())[:MAX_PLOT_EXAMPLES]:
            try:
                spec = sanitize_plot(doc).plot
                PlotExamples(plots={str(ref): spec})
                kept[str(ref)] = spec
            except (SanitizeError, ValidationError) as exc:
                detail = exc.detail if isinstance(exc, SanitizeError) else str(exc)[:300]
                log.warning("describe run %s: example %.80r dropped: %s", v.run.id, ref, detail)
        return PlotExamples(plots=kept)


MAX_PLOT_EXAMPLES_BYTES = 16 * 1024 * 1024
"""Cap on a describe run's ``plot_examples.json``."""

MAX_COLLECTION_INFO = 1024**2
"""Size cap of ``collection.json`` (v0.15)."""
MAX_MEMBERS_BYTES = 32 * 1024**2
"""Size cap of ``members.bin``: 32 bytes per distinct image (v0.15)."""
MAX_COLUMN_PROFILES = 100_000
"""Profiles one ``columns.json`` may hold (the ingest caps columns far below this)."""


def parse_data_summary(raw: Any) -> DataSummary:
    """``summary.json``: a :class:`DataSummary`; a tree ingest (M4) may add ``nodes`` (node
    path -> DataSummary), which are validated and served with the object but not stored on
    the version (its ``summary`` is the root's, for readers that predate trees)."""
    if isinstance(raw, dict) and "nodes" in raw:
        nodes = raw.get("nodes")
        if not isinstance(nodes, dict) or len(nodes) > MAX_TREE_NODES:
            raise IntegrityError(
                f"summary.json 'nodes' must map at most {MAX_TREE_NODES} nodes to summaries"
            )
        _NODE_SUMMARIES.validate_python(nodes)
        raw = {k: val for k, val in raw.items() if k != "nodes"}
    return DataSummary.model_validate(raw)


def _md5(copied: ObjectMeta, source: ObjectMeta) -> str:
    md5 = copied.md5_hash or source.md5_hash
    if md5 is None:  # verify_output_objects only passes objects with an MD5
        raise IntegrityError(f"{copied.name!r} has no server-computed MD5")
    return md5


def _stored(meta: ObjectMeta) -> dict[str, Any]:
    """The stored ref of a copied object (``DatasetVersion.objects`` values)."""
    return {
        "bucket": meta.bucket,
        "name": meta.name,
        "generation": meta.generation,
        "size": meta.size,
        "crc32c": meta.crc32c,
        "md5": meta.md5_hash,
        "content_type": meta.content_type,
    }


def run_bucket(v: _Verified) -> str:
    return v.manifest_meta.bucket
