"""Periodic clean-up of rows that would otherwise only ever be cleaned lazily (or never).

The orchestrator runs :meth:`Housekeeper.run_forever` every ``housekeeping_interval_s``:

* **upload intents** whose signed PUT expired while still ``pending``: an intent whose file
  arrived becomes ``uploaded`` (a resumable collection upload uses it hours later; it keeps
  counting against the storage quota), the others become ``expired``, so an abandoned upload
  (browser closed, CLI killed) never holds storage quota for long. Quota usage counts every
  ``pending`` intent until this sweep retires it (:func:`~mapi_server.services.quotas.
  quota_usage`): a file that arrived must not stop counting when its PUT expires. An
  ``uploaded`` file that no version used for :data:`UPLOAD_KEEP` becomes ``expired`` too,
  and the objects of expired intents are deleted from quarantine.

* **browser sessions** past their absolute or idle expiry, and sign-ins abandoned between
  ``/auth/login`` and ``/auth/callback``, are deleted (a request with an expired cookie
  deletes its own row; this catches the cookies that never come back);
* **rate counters** of past windows (each subject's own old windows are only deleted when
  it is counted again, and failure counters of unknown token prefixes never are). Per-minute
  counters go once their minute is over; the accumulators of a UTC day (v0.20 chat token
  budgets, :data:`DAILY_COUNTER_PREFIXES`) and of a UTC month (download egress,
  :data:`MONTHLY_COUNTER_PREFIXES`) only once their day or month is over;
* **kept chat conversations** (v0.20, plan D8) past their ``expires_at`` (30 days after the
  turn), at most once per :data:`TRANSCRIPT_PURGE_EVERY`
  (:func:`~mapi_server.services.chat.transcripts.purge_expired`);
* **run tracking points** (``MAPI_TRACKING_RETENTION_DAYS``, off by default): metric points
  and ``user`` log lines of runs that finished longer ago than the retention are deleted, at
  most :data:`TRACKING_PRUNE_BATCH` rows per table and pass. Metric summaries, params, tags,
  names and notes stay, so finished runs can still be searched and compared.
* **uploaded plugins** (v0.19, :class:`~mapi_server.services.plugins.sweeps.PluginSweeps`):
  expired upload tickets, checks whose run ended without a result, rekit describes for a new
  base image digest and the purge of refused, failed, rejected and withdrawn versions past
  their retention (objects deleted, rows kept).

It runs on the platform role and touches nothing a request could still be using: an
expired PUT can no longer be started, ``create_dataset_version`` refuses an upload whose
intent expired, and an expired session is refused anyway.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
from datetime import datetime, timedelta
from typing import Final

from mapi_spec.storage import NotFound
from mapi_spec.tracking import SCALAR_STEP
from sqlalchemy import ColumnElement, and_, delete, not_, or_, select, text

from mapi_server.auth.identity import sweep_expired_logins
from mapi_server.context import ServerContext
from mapi_server.db import models as m
from mapi_server.services.quotas import window_starts
from mapi_server.services.runs import now as utcnow

__all__ = [
    "DAILY_COUNTER_PREFIXES",
    "MONTHLY_COUNTER_PREFIXES",
    "TRACKING_PRUNE_BATCH",
    "TRANSCRIPT_PURGE_EVERY",
    "UPLOAD_EXPIRE_BATCH",
    "UPLOAD_KEEP",
    "Housekeeper",
    "stale_rate_counters",
]

log = logging.getLogger(__name__)

UPLOAD_KEEP = timedelta(days=7)
"""How long an arrived upload that no dataset version used is kept after its PUT expired."""

UPLOAD_EXPIRE_BATCH = 500
"""Upload intents one pass checks (each needs a metadata read of its object)."""

TRACKING_PRUNE_BATCH = 10_000
"""Rows of one table the tracking retention deletes per pass (a backlog takes more passes)."""

TRANSCRIPT_PURGE_EVERY: Final = timedelta(hours=1)
"""How often expired chat transcript turns are deleted (the first pass always purges)."""

DAILY_COUNTER_PREFIXES: Final = ("chattok:", "chattokshare:", "asstok:")
"""Rate-counter subjects that accumulate over a UTC day (v0.20 chat token budgets and the
v0.24 assistant's ``asstok:<tenant>:<user>``,
:func:`~mapi_server.services.quotas.charge_daily`). The assistant's per-minute subjects
(``asst:<tenant>:<user>`` turns, ``asstkey:<user>`` key entries) are ordinary one-minute
windows."""

MONTHLY_COUNTER_PREFIXES: Final = ("egress:",)
"""Rate-counter subjects that accumulate over a UTC month (download egress,
:func:`~mapi_server.services.quotas.charge_egress`)."""

_MINUTE_SLACK: Final = timedelta(minutes=2)


def _prefixed(prefixes: tuple[str, ...]) -> ColumnElement[bool]:
    return or_(*(m.RateCounter.subject.startswith(p, autoescape=True) for p in prefixes))


def stale_rate_counters(at: datetime) -> ColumnElement[bool]:
    """The rate-counter rows whose window is over at ``at``: fixed one-minute windows older
    than the previous one, daily accumulators of an earlier UTC day and monthly ones of an
    earlier UTC month. A budget that is still counting is never reset by the sweep."""
    day, month = window_starts(at)
    daily, monthly = _prefixed(DAILY_COUNTER_PREFIXES), _prefixed(MONTHLY_COUNTER_PREFIXES)
    return or_(
        and_(daily, m.RateCounter.window_start < day),
        and_(monthly, m.RateCounter.window_start < month),
        and_(
            not_(or_(daily, monthly)),
            m.RateCounter.window_start < at - _MINUTE_SLACK,
        ),
    )


_PRUNE_SQL = {
    # the point of a metric without a step is its only value: it stays
    "run_metrics": f"AND step <> {SCALAR_STEP}",
    "run_logs": "AND stream = 'user'",
}


class Housekeeper:
    """Sweeps expired upload intents, sessions and sign-ins on a slow cadence."""

    def __init__(self, ctx: ServerContext) -> None:
        self.ctx = ctx
        self._transcripts_purged_at: datetime | None = None

    async def run_forever(self, stop: asyncio.Event) -> None:
        interval = self.ctx.settings.housekeeping_interval_s
        log.info("housekeeper started (every %ss)", interval)
        while not stop.is_set():
            try:
                await self.sweep_once()
            except asyncio.CancelledError:
                raise
            except Exception:
                log.exception("housekeeping pass failed")
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(stop.wait(), interval)

    async def sweep_once(self, *, now: datetime | None = None) -> int:
        """One pass; returns how many rows it retired."""
        at = now or utcnow()
        uploads = await self.expire_uploads(now=at)
        tracking = await self.prune_tracking(now=at)
        plugins = await self.plugin_sweeps(now=at)
        transcripts = await self.purge_transcripts(now=at)
        reports = await self.expire_reports(now=at)
        keys = await self.drop_departed_keys()
        async with self.ctx.db.session() as s:
            logins = await sweep_expired_logins(s, at=at)
            # windows that are over are dead weight (failure counters of random token
            # prefixes are never touched again); running day/month budgets stay
            stale = await s.execute(delete(m.RateCounter).where(stale_rate_counters(at)))
        return (
            uploads
            + logins
            + tracking
            + plugins
            + transcripts
            + reports
            + keys
            + int(getattr(stale, "rowcount", 0) or 0)
        )

    async def drop_departed_keys(self) -> int:
        """v0.24: delete the stored model API keys of people who no longer have a role of
        viewer or above in the key's tenant. The membership routes delete such a key at
        once; this is the backstop for a membership that ended another way. Logs a count
        only."""
        from mapi_server.services.assistant.keys import drop_departed

        async with self.ctx.db.session() as s:
            removed = len(await drop_departed(s, None))
        if removed:
            log.info("deleted %d model API key(s) of people who left their workspace", removed)
        return removed

    async def purge_transcripts(self, *, now: datetime, force: bool = False) -> int:
        """Delete kept chat turns past their ``expires_at`` (all tenants), at most once per
        :data:`TRANSCRIPT_PURGE_EVERY` unless ``force``. Logs counts only, never text."""
        last = self._transcripts_purged_at
        if not force and last is not None and now - last < TRANSCRIPT_PURGE_EVERY:
            return 0
        from mapi_server.services.chat.transcripts import purge_expired

        removed = await purge_expired(self.ctx, now)
        self._transcripts_purged_at = now
        if removed:
            log.info("deleted %d expired chat transcript turn(s)", removed)
        return removed

    async def expire_reports(self, *, now: datetime) -> int:
        """v0.23: delete the files of exported reports past their 30 days, the rows of
        exports that expired or failed long ago, and report template uploads that were
        never completed (it logs and skips its own failure)."""
        from mapi_server.services.reports import expire_reports

        try:
            return await expire_reports(self.ctx, now)
        except Exception:
            log.exception("the report housekeeping pass failed")
            return 0

    async def plugin_sweeps(self, *, now: datetime) -> int:
        """The uploaded-plugin sweeps (each one logs and skips its own failure)."""
        from mapi_server.services.plugins.sweeps import PluginSweeps

        return await PluginSweeps(self.ctx).sweep(now)

    async def prune_tracking(self, *, now: datetime) -> int:
        """Delete metric points (not the one point of a metric without a step) and user log
        lines of runs finished before the retention. The summaries stay."""
        days = self.ctx.settings.tracking_retention_days
        if days is None:
            return 0
        cutoff = now - timedelta(days=days)
        deleted = 0
        async with self.ctx.db.session() as s:
            for table, extra in _PRUNE_SQL.items():
                # one bounded batch per table and pass (ctid: no primary-key tuple needed)
                res = await s.execute(
                    text(
                        f"DELETE FROM {table} WHERE ctid IN (SELECT ctid FROM {table} "
                        "WHERE run_id IN (SELECT id FROM runs WHERE finished_at < :cutoff) "
                        f"{extra} LIMIT :n)"
                    ),
                    {"cutoff": cutoff, "n": TRACKING_PRUNE_BATCH},
                )
                deleted += int(getattr(res, "rowcount", 0) or 0)
        if deleted:
            log.info("pruned %d run tracking row(s) past the retention", deleted)
        return deleted

    async def expire_uploads(self, *, now: datetime) -> int:
        """Retire pending intents whose PUT expired (``uploaded`` when their file arrived,
        else ``expired``) and arrived files unused for :data:`UPLOAD_KEEP` (``expired``);
        deletes the objects of the expired ones."""
        gone: list[tuple[str, str]] = []
        due = select(m.Upload).where(
            ((m.Upload.status == "pending") & (m.Upload.expires_at < now))
            | ((m.Upload.status == "uploaded") & (m.Upload.expires_at < now - UPLOAD_KEEP))
        )
        async with self.ctx.db.session() as s:
            rows = list(
                (
                    await s.execute(
                        due.order_by(m.Upload.expires_at)
                        .limit(UPLOAD_EXPIRE_BATCH)
                        .with_for_update(skip_locked=True)
                    )
                ).scalars()
            )
            for row in rows:
                if row.status == "pending" and await self._arrived(row):
                    row.status = "uploaded"
                    continue
                row.status = "expired"
                gone.append((row.bucket, row.object_name))
        for bucket, name in gone:
            with contextlib.suppress(NotFound):
                await self.ctx.store.delete(bucket, name)
        if gone:
            log.info("expired %d abandoned upload intent(s)", len(gone))
        return len(rows)

    async def _arrived(self, row: m.Upload) -> bool:
        """Whether the file of ``row`` is in quarantine (a signed PUT that expired cannot
        start again, so an object there arrived in time)."""
        try:
            meta = await self.ctx.store.stat(row.bucket, row.object_name)
        except NotFound:
            return False
        return meta.size <= row.size_bytes
