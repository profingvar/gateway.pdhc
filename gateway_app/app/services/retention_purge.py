"""Storage-limitation purge for gateway.pdhc (GDPR Art. 5(1)(e)).

DPIA B-10 / ROPA R-07 and R-07a.

R-07 — ``cdr_delivery_log.fhir_observation_json``
    The full clinical payload is needed only until cdr1 has the observation.
    Once a row is ``delivered`` and older than
    ``CDR_DELIVERY_PAYLOAD_RETENTION_DAYS`` (default 30; 0 disables), the
    payload is replaced by a small stub. The row itself stays: guid,
    patient_guid, payload_hash, dedup_key, the provenance columns, status and
    timestamps are what dedup and the ROPA audit trail read.

    The stub keeps two non-clinical keys that live code still reads from
    delivered rows, so purging does not change behaviour:

      - ``status`` — #1054's version-transition check
        (report_ingestion) reads the prior delivery's status. Losing it would
        turn e.g. ``entered-in-error`` into the default ``final`` and let a
        refused version through.
      - ``parent_guid`` — patient_card's duplicate response counts child
        rows by it.

    and ``retention_purged_at``, which marks the row as done (idempotency).
    Values, codes, units, free text and timestamps of the observation go.

    Pending, failed and skipped rows are never touched: pending/failed still
    need the payload to (re)send; skipped rows were never sent to cdr1.

R-07a — ``guid_resolution_cache``
    Rows whose TTL (``fetched_at + ttl_seconds``) has passed are deleted.
    The table has no ``expires_at`` column; expiry is
    ``GuidResolutionCache.is_expired()``.

Both steps are idempotent and safe to run from every gunicorn worker at once.
"""
import logging
from datetime import datetime, timedelta, timezone

from flask import current_app
from sqlalchemy import Text, cast, func

from ..extensions import db
from ..models import AuditLog, CdrDeliveryLog, GuidResolutionCache

logger = logging.getLogger(__name__)

PURGE_MARKER = 'retention_purged_at'
#: Keys of fhir_observation_json kept in the stub (see module docstring).
KEPT_KEYS = ('status', 'parent_guid')
DEFAULT_RETENTION_DAYS = 30
BATCH_SIZE = 500


def _retention_days():
    raw = current_app.config.get('CDR_DELIVERY_PAYLOAD_RETENTION_DAYS',
                                 DEFAULT_RETENTION_DAYS)
    try:
        days = int(raw)
    except (TypeError, ValueError):
        logger.warning('CDR_DELIVERY_PAYLOAD_RETENTION_DAYS=%r is not an '
                       'integer; using %d', raw, DEFAULT_RETENTION_DAYS)
        days = DEFAULT_RETENTION_DAYS
    return max(days, 0)


def _stub(payload, now):
    stub = {}
    if isinstance(payload, dict):
        for key in KEPT_KEYS:
            if payload.get(key) is not None:
                stub[key] = payload[key]
    stub[PURGE_MARKER] = now.isoformat()
    return stub


def purge_delivered_payloads(now=None):
    """Strip payloads of delivered rows past retention. Returns the count."""
    days = _retention_days()
    if days == 0:
        return 0
    now = now or datetime.now(timezone.utc)
    cutoff = now - timedelta(days=days)
    delivered_or_created = func.coalesce(CdrDeliveryLog.delivered_at,
                                         CdrDeliveryLog.created_at)
    not_yet_purged = cast(CdrDeliveryLog.fhir_observation_json, Text) \
        .notlike(f'%"{PURGE_MARKER}"%')

    purged = 0
    while True:
        rows = (CdrDeliveryLog.query
                .filter(CdrDeliveryLog.status == 'delivered',
                        delivered_or_created < cutoff,
                        CdrDeliveryLog.fhir_observation_json.isnot(None),
                        not_yet_purged)
                .order_by(CdrDeliveryLog.created_at)
                .limit(BATCH_SIZE)
                .all())
        if not rows:
            break
        for row in rows:
            row.fhir_observation_json = _stub(row.fhir_observation_json, now)
        db.session.commit()
        purged += len(rows)
        if len(rows) < BATCH_SIZE:
            break
    return purged


def purge_expired_guid_cache(now=None):
    """Delete guid_resolution_cache rows past their TTL. Returns the count."""
    now = now or datetime.now(timezone.utc)
    expired_ids = []
    for row_id, fetched_at, ttl in db.session.query(
            GuidResolutionCache.id, GuidResolutionCache.fetched_at,
            GuidResolutionCache.ttl_seconds):
        if fetched_at is None:
            expired_ids.append(row_id)
            continue
        if fetched_at.tzinfo is None:
            fetched_at = fetched_at.replace(tzinfo=timezone.utc)
        if fetched_at + timedelta(seconds=ttl or 0) < now:
            expired_ids.append(row_id)
    for i in range(0, len(expired_ids), BATCH_SIZE):
        chunk = expired_ids[i:i + BATCH_SIZE]
        GuidResolutionCache.query.filter(GuidResolutionCache.id.in_(chunk)) \
            .delete(synchronize_session=False)
    db.session.commit()
    return len(expired_ids)


def purge_expired_delivery_payloads_and_cache(now=None):
    """Run both retention steps. Returns ``{'payloads': n, 'cache': m}``.

    Needs an app context. Writes one ``retention.purge`` audit row when
    anything was purged (counts only, no patient data).
    """
    now = now or datetime.now(timezone.utc)
    try:
        payloads = purge_delivered_payloads(now)
    except Exception:
        db.session.rollback()
        raise
    try:
        cache = purge_expired_guid_cache(now)
    except Exception:
        db.session.rollback()
        raise
    if payloads or cache:
        db.session.add(AuditLog(
            event_type='retention.purge',
            payload_snapshot={
                'cdr_delivery_payloads_purged': payloads,
                'guid_cache_rows_deleted': cache,
                'retention_days': _retention_days(),
            },
        ))
        db.session.commit()
        logger.info('retention.purge payloads=%d guid_cache=%d',
                    payloads, cache)
    return {'payloads': payloads, 'cache': cache}


def run_retention_cycle(app):
    """APScheduler entry point. Never raises."""
    with app.app_context():
        try:
            return purge_expired_delivery_payloads_and_cache()
        except Exception as e:
            logger.error('retention purge failed: %s', e)
            return None
