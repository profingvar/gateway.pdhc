"""#1054 (record.pdhc stage 2): observation status from the source, and the
provider's own result id as a stable Observation.id (cdr's version key) plus
Observation.identifier (provenance).

Through the real entry point (POST /api/v1/provider/report/<sr>) and then the
real builder over the row that was stored, so what is asserted is what the
forwarder would send to cdr1.
"""
import uuid
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

import pytest

from app.models import CdrDeliveryLog
from app.services import cdr_forwarder
from app.services.cdr_client import CdrClient
from app.services import observation_status as st
from app.services.fhir_observation_builder import build_fhir_observation
from tests.test_report_submission import _patch_all_upstreams, _sr_context_with
from tests.test_fhir_observation_builder import _row

ORG = 'org-aaa'                       # the provider org of _mock_pat_ok
SYSTEM = f'https://gateway.pdhc.se/fhir/NamingSystem/provider-result/{ORG}'
AT = '2026-11-24T08:00:00Z'


def _sid(rid):
    """What the stable id must be: uuid5 of the identifier's FHIR token."""
    return str(uuid.uuid5(uuid.NAMESPACE_URL, f'{SYSTEM}|{rid}'))


def _obs(value=72, tx='tx-S', recorded_at=AT, **extra):
    o = {'transaction_guid': tx, 'concept_guid': 'concept-001', 'value': value,
         'response_type': 'numeric', 'recorded_at': recorded_at}
    o.update(extra)
    return o


def _post(client, sr, obs_list):
    body = {'patient_guid': 'patient-222', 'grant_token': 'valid-grant-token',
            'status': 'in-progress', 'report_payload': {'observations': obs_list}}
    p = _patch_all_upstreams(sr_context_mock=_sr_context_with(
        'tx-S', 'tx-T', 'tx-S2', 'tx-new', 'tx-other', 'tx-ok'))
    with p[0], p[1], p[2], p[3]:
        return client.post(f'/api/v1/provider/report/{sr}', json=body,
                           headers={'X-Provider-Token': 'valid-token'})


def _built(sr):
    """The FHIR Observations the forwarder would send, oldest first."""
    rows = (CdrDeliveryLog.query.filter_by(service_request_guid=sr)
            .order_by(CdrDeliveryLog.received_at).all())
    return [build_fhir_observation(r) for r in rows]


# ── status ───────────────────────────────────────────────────────────────

def test_missing_status_still_yields_final(client, app, db):
    """CONTROL: every pre-#1054 integration sends no status."""
    r = _post(client, 'sr-1054-a', [_obs()])
    assert r.status_code == 202, r.get_json()
    (fhir,) = _built('sr-1054-a')
    assert fhir['status'] == 'final'
    assert 'identifier' not in fhir          # no result_id sent, none invented
    row = CdrDeliveryLog.query.filter_by(service_request_guid='sr-1054-a').one()
    assert fhir['id'] == row.guid            # id unchanged without a result_id
    assert row.source_observation_id is None


@pytest.mark.parametrize('status', st.ALLOWED)
def test_each_allowed_status_passes_through(client, app, db, status):
    sr = f'sr-1054-pass-{status}'
    r = _post(client, sr, [_obs(status=status, result_id='LAB-1')])
    assert r.status_code == 202, r.get_json()
    (fhir,) = _built(sr)
    assert fhir['status'] == status


@pytest.mark.parametrize('bad', ['pending', 'FINAL', 'cancelled', 'unknown', '', 1, ['final']])
def test_invalid_status_is_refused_by_name(client, app, db, bad):
    sr = 'sr-1054-bad'
    r = _post(client, sr, [_obs(), _obs(tx='tx-T', status=bad)])
    assert r.status_code == 422
    d = r.get_json()
    assert d['code'] == 'VALIDATION_ERROR'
    errs = [e for e in d['details'] if e['field'] == 'status']
    assert errs and errs[0]['observation_index'] == 1
    assert 'preliminary' in errs[0]['message']           # says what IS allowed
    assert CdrDeliveryLog.query.filter_by(service_request_guid=sr).count() == 0


# ── result_id / identifier ───────────────────────────────────────────────

def test_result_id_becomes_a_provider_scoped_identifier(client, app, db):
    r = _post(client, 'sr-1054-id', [_obs(result_id='LAB-42')])
    assert r.status_code == 202
    (fhir,) = _built('sr-1054-id')
    assert fhir['identifier'] == [{'use': 'official', 'system': SYSTEM, 'value': 'LAB-42'}]


@pytest.mark.parametrize('status', st.CORRECTIONS)
def test_a_correction_without_result_id_is_refused(client, app, db, status):
    r = _post(client, 'sr-1054-noid', [_obs(status=status)])
    assert r.status_code == 422
    errs = [e for e in r.get_json()['details'] if e['field'] == 'result_id']
    assert errs and status in errs[0]['message']


@pytest.mark.parametrize('bad', ['', '   ', 'x' * 129, 12345])
def test_malformed_result_id_is_refused(client, app, db, bad):
    r = _post(client, 'sr-1054-badid', [_obs(result_id=bad)])
    assert r.status_code == 422
    assert any(e['field'] == 'result_id' for e in r.get_json()['details'])


def test_no_identifier_without_a_provider_org():
    """No namespace, no identifier: an unscoped id could collide across providers."""
    fhir = build_fhir_observation(_row({'value': 1, 'response_type': 'numeric',
                                        'result_id': 'LAB-1'}, provider_org_guid=None))
    assert 'identifier' not in fhir


def test_builder_refuses_a_status_that_bypassed_validation():
    with pytest.raises(st.InvalidObservationStatus):
        build_fhir_observation(_row({'value': 1, 'response_type': 'numeric',
                                     'status': 'cancelled'}))


# ── versioning: a correction is not swallowed as a duplicate ─────────────

def test_correction_reaches_cdr_with_the_same_identifier(client, app, db):
    sr = 'sr-1054-corr'
    r1 = _post(client, sr, [_obs(72, result_id='LAB-7')])
    r2 = _post(client, sr, [_obs(75, status='corrected', result_id='LAB-7')])
    assert r1.status_code == 202 and r2.status_code == 202
    assert r2.get_json()['action'] == 'created', r2.get_json()
    first, second = _built(sr)
    assert first['status'] == 'final' and second['status'] == 'corrected'
    # cdr versions on `id`: the SAME id on both deliveries is the contract
    assert first['id'] == second['id'] == _sid('LAB-7')
    assert first['identifier'] == second['identifier']
    assert second['valueQuantity']['value'] == 75.0


def test_same_result_id_from_another_provider_is_another_observation():
    a = build_fhir_observation(_row({'value': 1, 'response_type': 'numeric',
                                     'result_id': 'R1'}, provider_org_guid='org-a'))
    b = build_fhir_observation(_row({'value': 1, 'response_type': 'numeric',
                                     'result_id': 'R1'}, provider_org_guid='org-b'))
    assert a['id'] != b['id']


def test_preliminary_then_final_both_reach_cdr(client, app, db):
    sr = 'sr-1054-prelim'
    _post(client, sr, [_obs(70, status='preliminary', result_id='LAB-8')])
    r = _post(client, sr, [_obs(71, status='final', result_id='LAB-8')])
    assert r.get_json()['action'] == 'created'
    assert [f['status'] for f in _built(sr)] == ['preliminary', 'final']


def test_entered_in_error_with_the_same_value_reaches_cdr(client, app, db):
    sr = 'sr-1054-eie'
    _post(client, sr, [_obs(72, result_id='LAB-9')])
    r = _post(client, sr, [_obs(72, status='entered-in-error', result_id='LAB-9')])
    assert r.get_json()['action'] == 'created'


# ── idempotency for identical resends is UNCHANGED ───────────────────────

def test_explicit_final_dedupes_against_a_pre_1054_row(client, app, db):
    """Same key as before #1054: a row stored without status is the same
    result as an identical one sent with status final."""
    sr = 'sr-1054-legacy'
    _post(client, sr, [_obs(72)])
    # make the stored row exactly what pre-#1054 code wrote: the legacy key
    old = CdrDeliveryLog.query.filter_by(service_request_guid=sr).one()
    old.dedup_key = CdrDeliveryLog.compute_dedup_key('patient-222', 'tx-S', AT)
    db.session.commit()
    r = _post(client, sr, [_obs(72, status='final'), _obs(9, tx='tx-new')])
    d = r.get_json()
    assert d['observations_stored'] == 1
    assert d['observations_ignored'][0]['reason'] == 'duplicate_prior_submission'


def test_final_dedup_key_is_the_legacy_key():
    legacy = CdrDeliveryLog.compute_dedup_key('p', 'tx', AT)
    assert st.dedup_key(legacy, {'value': 1}) == legacy
    assert st.dedup_key(legacy, {'value': 2, 'status': 'final'}) == legacy
    assert st.dedup_key(legacy, {'value': 1, 'status': 'corrected',
                                 'result_id': 'R'}) != legacy
    assert st.dedup_key(None, {'status': 'corrected'}) is None


def test_resending_the_same_correction_is_ignored(client, app, db):
    sr = 'sr-1054-corr-twice'
    corr = _obs(75, status='corrected', result_id='LAB-10')
    _post(client, sr, [_obs(72, result_id='LAB-10')])
    _post(client, sr, [corr])
    # a different batch (so the batch-hash fast path does not answer) that
    # repeats the correction: the per-observation key catches it
    r = _post(client, sr, [corr, _obs(5, tx='tx-other')])
    d = r.get_json()
    assert d['observations_stored'] == 1
    assert d['observations_ignored'][0]['observation_index'] == 0


# ── transitions cdr refuses are refused here, per item ───────────────────

def test_final_back_to_preliminary_is_refused_per_item(client, app, db):
    sr = 'sr-1054-back'
    _post(client, sr, [_obs(72, result_id='LAB-20')])
    r = _post(client, sr, [_obs(70, status='preliminary', result_id='LAB-20'),
                           _obs(5, tx='tx-ok')])
    assert r.status_code == 202
    d = r.get_json()
    assert d['action'] == 'partial' and d['observations_stored'] == 1
    (rej,) = d['observations_rejected']
    assert rej['code'] == 'STATUS_TRANSITION_REFUSED'
    assert rej['observation_index'] == 0 and rej['previous_status'] == 'final'
    assert rej['result_id'] == 'LAB-20'


def test_every_item_refused_is_a_409(client, app, db):
    sr = 'sr-1054-409'
    _post(client, sr, [_obs(72, status='entered-in-error', result_id='LAB-21')])
    r = _post(client, sr, [_obs(73, status='corrected', result_id='LAB-21')])
    assert r.status_code == 409
    d = r.get_json()
    assert d['code'] == 'STATUS_TRANSITION_REFUSED'
    assert d['details'][0]['previous_status'] == 'entered-in-error'
    assert CdrDeliveryLog.query.filter_by(service_request_guid=sr).count() == 1


def test_transition_inside_one_batch_is_checked(client, app, db):
    r = _post(client, 'sr-1054-inbatch',
              [_obs(72, result_id='LAB-22'),
               _obs(70, tx='tx-S2', status='preliminary', result_id='LAB-22')])
    d = r.get_json()
    assert d['observations_stored'] == 1
    assert d['observations_rejected'][0]['observation_index'] == 1


def test_a_failed_delivery_is_not_the_previous_state(client, app, db):
    """cdr never stored a row that failed terminally, so it cannot block."""
    sr = 'sr-1054-failed'
    _post(client, sr, [_obs(72, result_id='LAB-23')])
    CdrDeliveryLog.query.filter_by(service_request_guid=sr).one().status = 'failed'
    db.session.commit()
    r = _post(client, sr, [_obs(70, status='preliminary', result_id='LAB-23')])
    assert r.status_code == 202 and r.get_json()['action'] == 'created'


def test_result_id_reused_for_another_patient_is_refused(client, app, db):
    db.session.add(CdrDeliveryLog(
        patient_guid='someone-else', service_request_guid='sr-other',
        provider_org_guid=ORG, source_observation_id=_sid('LAB-24'),
        fhir_observation_json={'status': 'final'}, status='delivered'))
    db.session.commit()
    r = _post(client, 'sr-1054-reuse', [_obs(72, result_id='LAB-24')])
    assert r.status_code == 409
    assert r.get_json()['details'][0]['code'] == 'RESULT_ID_REUSED'


@pytest.mark.parametrize('prev,new,refused', [
    ('final', 'preliminary', True), ('corrected', 'preliminary', True),
    ('amended', 'preliminary', True), ('entered-in-error', 'final', True),
    ('entered-in-error', 'entered-in-error', True),
    ('preliminary', 'preliminary', False), ('preliminary', 'final', False),
    ('final', 'corrected', False), ('corrected', 'amended', False),
    ('final', 'entered-in-error', False), (None, 'preliminary', False),
])
def test_transition_table(prev, new, refused):
    assert bool(st.transition_refusal(prev, new)) is refused


# ── the forwarder keeps one result's deliveries in order ─────────────────

def _pending(sid, created_at, status='pending'):
    return CdrDeliveryLog(
        patient_guid='pat-1', service_request_guid='sr-1', concept_guid='c-1',
        contract_guid='k-1', provider_org_guid=ORG, source_observation_id=sid,
        fhir_observation_json={'resourceType': 'Observation'},
        status=status, created_at=created_at)


def test_a_correction_waits_for_its_original(app, db):
    t0 = datetime(2026, 11, 24, 8, tzinfo=timezone.utc)
    original = _pending('sid-1', t0)
    correction = _pending('sid-1', t0 + timedelta(seconds=1))
    db.session.add_all([original, correction])
    db.session.flush()
    with patch.object(cdr_forwarder, '_build_payload', return_value={}), \
         patch.object(CdrClient, 'deliver_one', return_value={}) as send:
        assert cdr_forwarder._deliver_one(correction) is False
        assert send.call_count == 0 and correction.attempt_count == 0  # held, no attempt spent
        assert cdr_forwarder._deliver_one(original) is True
        assert cdr_forwarder._deliver_one(correction) is True
    assert send.call_count == 2


def test_rows_without_a_result_id_are_never_held(app, db):
    t0 = datetime(2026, 11, 24, 8, tzinfo=timezone.utc)
    a, b = _pending(None, t0), _pending(None, t0 + timedelta(seconds=1))
    db.session.add_all([a, b])
    db.session.flush()
    with patch.object(cdr_forwarder, '_build_payload', return_value={}), \
         patch.object(CdrClient, 'deliver_one', return_value={}):
        assert cdr_forwarder._deliver_one(b) is True


def test_another_results_pending_row_does_not_hold(app, db):
    t0 = datetime(2026, 11, 24, 8, tzinfo=timezone.utc)
    other = _pending('sid-A', t0)
    mine = _pending('sid-B', t0 + timedelta(seconds=1))
    db.session.add_all([other, mine])
    db.session.flush()
    with patch.object(cdr_forwarder, '_build_payload', return_value={}), \
         patch.object(CdrClient, 'deliver_one', return_value={}):
        assert cdr_forwarder._deliver_one(mine) is True
