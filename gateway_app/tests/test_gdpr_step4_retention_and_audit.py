"""GDPR Step 4 — DPIA B-10, ROPA R-07 / R-07a.

1. ``observations.admin_read`` fails closed: if the audit row cannot be
   written, the off-scope admin read returns 503 and no clinical data.
2. ``cdr_delivery_log.fhir_observation_json`` is stripped on delivered rows
   past CDR_DELIVERY_PAYLOAD_RETENTION_DAYS; the metadata row stays.
3. Expired ``guid_resolution_cache`` rows are deleted.
"""
from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

import pytest
from sqlalchemy.exc import OperationalError

from app.extensions import db as _db
from app.models import (AuditLog, CdrDeliveryLog, GuidResolutionCache,
                        ServiceRequestStatus)
from app.services.retention_purge import (
    PURGE_MARKER, purge_expired_delivery_payloads_and_cache)

NOW = datetime(2026, 12, 29, 12, 0, tzinfo=timezone.utc)

ORG_A = str(uuid.uuid4())
ORG_B = str(uuid.uuid4())
PROV_ORG = str(uuid.uuid4())
CONTRACT_A = str(uuid.uuid4())
SR_A = str(uuid.uuid4())
PATIENT_1 = str(uuid.uuid4())


# ---------------------------------------------------------------------------
# 1. Fail-closed admin-read audit
# ---------------------------------------------------------------------------

def _blob(orgs, admin=False):
    return {
        'user_guid': str(uuid.uuid4()),
        'email': 'tester@local',
        'user_type': 'professional',
        'is_su_admin': admin,
        'effective_phases': ['analysis'],
        'affiliations': [{'care_unit_guid': o} for o in orgs],
    }


def _bundle(service_request_guids, *, patient=None, request_id=''):
    return {
        'resourceType': 'Bundle', 'type': 'searchset', 'total': 1,
        'entry': [{'resource': {
            'resourceType': 'Observation', 'id': 'obs-1',
            'subject': {'reference': f'Patient/{PATIENT_1}'},
            'basedOn': [{'identifier': {'value': SR_A}}],
            'performer': [{'identifier': {'value': PROV_ORG}}],
            'valueQuantity': {'value': 142},
        }}],
    }


@pytest.fixture
def _observation_mocks():
    with patch('app.api.observations.fetch_blocks_for_patients',
               return_value={}), \
         patch('app.api.observations.ContractScopeService.fetch_parties',
               side_effect=lambda c: {'requesting_org_guid': ORG_A}
               if c == CONTRACT_A else None), \
         patch('app.api.observations.AnalyseClient.search_observations',
               side_effect=_bundle):
        yield


def _seed_sr(db):
    db.session.add(ServiceRequestStatus(
        service_request_guid=SR_A, patient_guid=PATIENT_1,
        provider_org_guid=PROV_ORG, contract_guid=CONTRACT_A))
    db.session.commit()


def _admin_get(client, blob):
    with patch('app.api.observations.validate_sso_token', return_value=blob):
        return client.get(
            f'/api/v1/observations?organization={ORG_A}',
            headers={'Authorization': 'Bearer t',
                     'X-Admin-Justification': 'incident 42'})


class TestAdminReadAuditFailClosed:
    def test_503_when_audit_commit_fails(self, client, db, _observation_mocks):
        _seed_sr(db)
        with patch.object(_db.session, 'commit',
                          side_effect=OperationalError('x', {}, Exception())):
            r = _admin_get(client, _blob([ORG_B], admin=True))
        assert r.status_code == 503
        assert r.get_json() == {'error': 'audit_unavailable'}
        assert b'obs-1' not in r.data and b'142' not in r.data
        assert AuditLog.query.filter_by(
            event_type='observations.admin_read').count() == 0

    def test_503_on_empty_result_when_audit_fails(self, client, db,
                                                 _observation_mocks):
        # No SR seeded → empty bundle path; still fail closed.
        with patch.object(_db.session, 'commit',
                          side_effect=OperationalError('x', {}, Exception())):
            r = _admin_get(client, _blob([ORG_B], admin=True))
        assert r.status_code == 503
        assert r.get_json() == {'error': 'audit_unavailable'}

    def test_200_and_audited_when_audit_succeeds(self, client, db,
                                                 _observation_mocks):
        _seed_sr(db)
        r = _admin_get(client, _blob([ORG_B], admin=True))
        assert r.status_code == 200
        assert r.get_json()['total'] == 1
        assert AuditLog.query.filter_by(
            event_type='observations.admin_read').count() == 1

    def test_in_scope_read_unchanged_when_audit_fails(self, client, db,
                                                     _observation_mocks):
        # Scope of B-10 is the admin bypass; in-scope reads keep the
        # previous behaviour.
        _seed_sr(db)
        with patch.object(_db.session, 'commit',
                          side_effect=OperationalError('x', {}, Exception())):
            with patch('app.api.observations.validate_sso_token',
                       return_value=_blob([ORG_A])):
                r = client.get(f'/api/v1/observations?organization={ORG_A}',
                               headers={'Authorization': 'Bearer t'})
        assert r.status_code == 200


# ---------------------------------------------------------------------------
# 2. CdrDeliveryLog payload retention (R-07)
# ---------------------------------------------------------------------------

def _payload(status='final'):
    return {'resourceType': 'Observation', 'status': status,
            'value': 142, 'unit': 'mmHg', 'recorded_at': '2026-10-01T08:00:00Z',
            'concept_code': 'bp-sys', 'note': 'free text'}


def _log(status, delivered_days_ago=None, created_days_ago=60, payload=None):
    row = CdrDeliveryLog(
        patient_guid=PATIENT_1, service_request_guid=SR_A,
        provider_org_guid=PROV_ORG, contract_guid=CONTRACT_A,
        concept_guid=str(uuid.uuid4()), transaction_guid=str(uuid.uuid4()),
        payload_hash='h' * 64, dedup_key='d' * 64,
        source_observation_id=str(uuid.uuid4()),
        status=status, attempt_count=1,
        cdr_resource_id='Observation/abc',
        created_at=NOW - timedelta(days=created_days_ago),
        delivered_at=(NOW - timedelta(days=delivered_days_ago)
                      if delivered_days_ago is not None else None),
        fhir_observation_json=payload if payload is not None else _payload(),
    )
    _db.session.add(row)
    _db.session.commit()
    return row.guid


class TestDeliveryPayloadPurge:
    def test_purges_old_delivered_keeps_metadata(self, db):
        old = _log('delivered', delivered_days_ago=31,
                   payload=_payload('entered-in-error'))
        result = purge_expired_delivery_payloads_and_cache(now=NOW)
        assert result['payloads'] == 1

        db.session.expire_all()
        row = db.session.get(CdrDeliveryLog, old)
        stub = row.fhir_observation_json
        assert set(stub) == {'status', PURGE_MARKER}
        assert stub['status'] == 'entered-in-error'
        for gone in ('value', 'unit', 'recorded_at', 'concept_code', 'note'):
            assert gone not in stub
        assert row.payload_hash == 'h' * 64
        assert row.dedup_key == 'd' * 64
        assert row.status == 'delivered'
        assert row.patient_guid == PATIENT_1
        assert row.provider_org_guid == PROV_ORG
        assert row.cdr_resource_id == 'Observation/abc'
        assert row.delivered_at is not None and row.created_at is not None

        audit = AuditLog.query.filter_by(event_type='retention.purge').one()
        assert audit.payload_snapshot['cdr_delivery_payloads_purged'] == 1

    def test_does_not_touch_other_rows(self, db):
        recent = _log('delivered', delivered_days_ago=29)
        pending = _log('pending', created_days_ago=90)
        failed = _log('failed', created_days_ago=90)
        skipped = _log('skipped', created_days_ago=90)
        result = purge_expired_delivery_payloads_and_cache(now=NOW)
        assert result['payloads'] == 0
        db.session.expire_all()
        for guid in (recent, pending, failed, skipped):
            assert db.session.get(CdrDeliveryLog, guid) \
                .fhir_observation_json == _payload()
        assert AuditLog.query.filter_by(
            event_type='retention.purge').count() == 0

    def test_delivered_without_delivered_at_uses_created_at(self, db):
        old = _log('delivered', delivered_days_ago=None, created_days_ago=45)
        assert purge_expired_delivery_payloads_and_cache(now=NOW)['payloads'] == 1
        db.session.expire_all()
        assert PURGE_MARKER in db.session.get(
            CdrDeliveryLog, old).fhir_observation_json

    def test_keeps_parent_guid_for_child_rows(self, db):
        parent = str(uuid.uuid4())
        child = _log('delivered', delivered_days_ago=40,
                     payload={'parent_guid': parent, 'value': 3})
        purge_expired_delivery_payloads_and_cache(now=NOW)
        db.session.expire_all()
        stub = db.session.get(CdrDeliveryLog, child).fhir_observation_json
        assert stub['parent_guid'] == parent and 'value' not in stub

    def test_idempotent(self, db):
        _log('delivered', delivered_days_ago=31)
        assert purge_expired_delivery_payloads_and_cache(now=NOW)['payloads'] == 1
        later = NOW + timedelta(days=1)
        assert purge_expired_delivery_payloads_and_cache(now=later) == {
            'payloads': 0, 'cache': 0}
        assert AuditLog.query.filter_by(
            event_type='retention.purge').count() == 1

    def test_retention_days_configurable_and_zero_disables(self, app, db):
        guid = _log('delivered', delivered_days_ago=31)
        with patch.dict(app.config, {'CDR_DELIVERY_PAYLOAD_RETENTION_DAYS': 0}):
            assert purge_expired_delivery_payloads_and_cache(
                now=NOW)['payloads'] == 0
        with patch.dict(app.config, {'CDR_DELIVERY_PAYLOAD_RETENTION_DAYS': 60}):
            assert purge_expired_delivery_payloads_and_cache(
                now=NOW)['payloads'] == 0
        assert purge_expired_delivery_payloads_and_cache(now=NOW)['payloads'] == 1
        db.session.expire_all()
        assert PURGE_MARKER in db.session.get(
            CdrDeliveryLog, guid).fhir_observation_json

    def test_cli_command(self, app, db):
        _log('delivered', delivered_days_ago=400)
        result = app.test_cli_runner().invoke(args=['purge-retention'])
        assert result.exit_code == 0, result.output
        assert 'Purged 1 delivered payload(s)' in result.output


# ---------------------------------------------------------------------------
# 3. guid_resolution_cache cleanup (R-07a)
# ---------------------------------------------------------------------------

class TestGuidCacheCleanup:
    def test_deletes_expired_keeps_fresh(self, db):
        expired = GuidResolutionCache(
            source_guid=str(uuid.uuid4()), source_type='transaction',
            resolved_json={'x': 1}, ttl_seconds=3600,
            fetched_at=NOW - timedelta(hours=2))
        fresh = GuidResolutionCache(
            source_guid=str(uuid.uuid4()), source_type='careplan',
            resolved_json={'y': 2}, ttl_seconds=3600,
            fetched_at=NOW - timedelta(minutes=10))
        long_ttl = GuidResolutionCache(
            source_guid=str(uuid.uuid4()), source_type='plandefinition',
            ttl_seconds=86400, fetched_at=NOW - timedelta(hours=2))
        db.session.add_all([expired, fresh, long_ttl])
        db.session.commit()
        expired_src = expired.source_guid

        result = purge_expired_delivery_payloads_and_cache(now=NOW)
        assert result['cache'] == 1
        remaining = {r.source_guid for r in GuidResolutionCache.query.all()}
        assert expired_src not in remaining
        assert fresh.source_guid in remaining
        assert long_ttl.source_guid in remaining
        assert purge_expired_delivery_payloads_and_cache(now=NOW)['cache'] == 0
