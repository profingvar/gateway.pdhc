# ruff: noqa: S101, S105 - pytest asserts; the "secret" is synthetic text
"""T-0012 — Clinical Note: scheduled reports, both spontaneous endpoints, and
what cdr1 receives. The real routes and the real forwarder run; only outbound
HTTP is faked. Synthetic data only."""
import json
import uuid
from unittest.mock import MagicMock, patch

import pytest
import requests

from app.models import AuditLog, CdrDeliveryLog
from app.services import cdr_forwarder, clinical_note, patient_sync

NOTE = '00000000-0000-4000-8000-00000000c101'
OTHER_CONCEPT = str(uuid.uuid4())
GOAL = str(uuid.uuid4())
PATIENT, UNIT, ORG, CONTRACT, SR, TX, TX2, PLAN = (str(uuid.uuid4()) for _ in range(8))
SR_ORG, REQ_ORG = str(uuid.uuid4()), str(uuid.uuid4())
KEY = 'k-' + 'x' * 40
PROVIDER = {'X-Provider-Token': 'pat'}
APP = {'X-Source-Service': 'patientapp.pdhc', 'X-Service-Key': KEY}
SECRET_TEXT = 'Synthetic note body åäö'


def _resp(status, payload, headers=None):
    r = MagicMock(status_code=status, text=json.dumps(payload), headers=headers or {})
    r.json.return_value = payload
    return r


class World:
    def __init__(self):
        self.ingested = []
        self.scope_defined = True
        self.permitted = [NOTE]
        self.contract_status = 'executed'
        self.scope_down = False
        self.grant_ok = True
        self.at_unit = True
        self.task_ctx_down = False
        self.pat_scopes = 'read,write'
        self.items = [{'service_request_guid': SR}]
        self.ctx = {
            'service_request_guid': SR, 'patient_guid': PATIENT,
            'patient_org_guid': SR_ORG, 'requesting_org_guid': REQ_ORG,
            'care_plan_guid': PLAN, 'status': 'active',
            'care_plan_status': 'active',
            'transactions': [
                {'transaction_guid': TX, 'concept_guid': NOTE,
                 'concept_name': 'Clinical Note', 'response_type': 'text'},
                {'transaction_guid': TX2, 'concept_guid': OTHER_CONCEPT,
                 'concept_name': 'Puls', 'response_type': 'numeric'}]}

    def get(self, url, **kw):
        if url.endswith('/clinics'):
            unit = UNIT if self.at_unit else str(uuid.uuid4())
            return _resp(200, [{'care_unit_guid': unit, 'is_active': True}])
        if url.endswith('/context'):
            return _resp(503, {}) if self.task_ctx_down else _resp(200, self.ctx)
        if url.endswith('/scope'):
            if self.scope_down:
                raise requests.ConnectionError('down')
            return _resp(200, {
                'status': self.contract_status, 'period': None,
                'scope_defined': self.scope_defined,
                'return_scope': {'obligatory_return': [], 'optional_return': [
                    {'concept_guid': c} for c in self.permitted]}})
        raise AssertionError(url)

    def post(self, url, json=None, **kw):
        if url.endswith('/validate-token'):
            return _resp(200, {'provider_org_guid': ORG, 'contract_guid': CONTRACT,
                               'scopes': self.pat_scopes, 'delivery_mode': 'poll'})
        if url.endswith('/grant/validate'):
            return _resp(200, {'valid': self.grant_ok, 'contract_guid': CONTRACT})
        if url.endswith('/api/v1/ingest'):
            self.ingested.append(json)
            return _resp(201, {'guid': str(uuid.uuid4())})
        return _resp(200, {})

    def request(self, method, url, **kw):
        if url.endswith('/patient-channel/tasks'):
            return _resp(200, {'items': self.items})
        if url.endswith('/status'):
            return _resp(200, {'delivery_status': 'completed'})
        return _resp(200, {'patient_guid': PATIENT})


@pytest.fixture
def world(app, db):
    w = World()
    patient_sync.reset_cache()
    new = {'CDR_FORWARDING_ENABLED': True, 'PATIENTAPP_PDHC_SERVICE_KEY': KEY,
           'IPS_BASE_URL': 'http://mock-eps', 'IPS_API_KEY': 'k'}
    saved = {k: app.config.get(k) for k in new}
    app.config.update(new)
    with patch.object(requests, 'get', side_effect=w.get), \
         patch.object(requests, 'post', side_effect=w.post), \
         patch.object(requests, 'request', side_effect=w.request):
        yield w
    app.config.update(saved)
    patient_sync.reset_cache()


def _body(base, over):
    base.update(over)
    return {k: v for k, v in base.items() if v is not ...}


def provider(client, headers=PROVIDER, **over):
    return client.post('/api/v1/provider/clinical-note', headers=headers, json=_body({
        'patient_guid': PATIENT, 'care_plan_guid': PLAN, 'service_request_guid': SR,
        'grant_token': 'grant', 'text': SECRET_TEXT}, over))


def patient(client, headers=APP, **over):
    return client.post('/api/v1/patient/clinical-note', headers=headers, json=_body({
        'patient_guid': PATIENT, 'care_unit_guid': UNIT, 'care_plan_guid': PLAN,
        'text': SECRET_TEXT}, over))


def scheduled(client, **over):
    obs = _body({'transaction_guid': TX, 'value': SECRET_TEXT}, over)
    return client.post(f'/api/v1/provider/report/{SR}', headers=PROVIDER, json={
        'patient_guid': PATIENT, 'grant_token': 'grant', 'status': 'completed',
        'report_payload': {'observations': [obs]}})


def scheduled_patient(client, **over):
    obs = _body({'transaction_guid': TX, 'value': SECRET_TEXT}, over)
    return client.post(f'/api/v1/patient-tasks/{SR}/report', headers=APP, json={
        'patient_guid': PATIENT, 'care_unit_guid': UNIT, 'status': 'completed',
        'report_payload': {'observations': [obs]}})


def qr_item(text=SECRET_TEXT):
    return {'item': [{'linkId': 'note', 'code': [{'code': NOTE}],
                      'answer': [{'valueString': text}]}]}


def scheduled_qr(client, text=SECRET_TEXT):
    return client.post(f'/api/v1/provider/report/{SR}', headers=PROVIDER, json={
        'grant_token': 'grant', 'status': 'completed',
        'report_payload': {'resourceType': 'QuestionnaireResponse', **qr_item(text)}})


def patient_qr(client, text=SECRET_TEXT):
    return client.post(f'/api/v1/patient-tasks/{SR}/report', headers=APP, json={
        'patient_guid': PATIENT, 'care_unit_guid': UNIT, 'status': 'completed',
        'report_payload': {'questionnaire_response': qr_item(text)}})


ALL = [provider, patient, scheduled, scheduled_patient]
SPONTANEOUS = [provider, patient]
QR = [scheduled_qr, patient_qr]


def delivered(app, world):
    assert cdr_forwarder.run_forwarding_cycle(app) == 1
    (payload,) = world.ingested
    return payload, payload['fhir_resource']


def ext(resource, url):
    return [e for e in resource['extension'] if e['url'] == url]


def assert_canonical(resource, origin, header='Clinical Note', text=SECRET_TEXT):
    assert resource['resourceType'] == 'Observation' and resource['status'] == 'final'
    assert resource['valueString'] == text
    assert resource['category'] == [{'coding': [{
        'system': 'http://terminology.hl7.org/CodeSystem/observation-category',
        'code': 'clinical-note', 'display': 'Clinical Note'}]}]
    codings = resource['code']['coding']
    assert codings[0]['system'] == 'urn:pdhc:concept' and codings[0]['code'] == NOTE
    assert {'system': 'http://loinc.org', 'code': '34109-9',
            'display': 'Note'} in codings
    assert {'system': 'https://plan.pdhc.se/concepts', 'code': NOTE,
            'display': 'Clinical Note'} in codings
    assert resource['code']['text'] == 'Clinical Note'
    assert ext(resource, 'urn:pdhc:fhir:extension:clinical-note-header') == [
        {'url': 'urn:pdhc:fhir:extension:clinical-note-header', 'valueString': header}]
    assert ext(resource, 'urn:pdhc:fhir:extension:note-origin') == [
        {'url': 'urn:pdhc:fhir:extension:note-origin', 'valueCode': origin}]
    assert {'reference': f'CarePlan/{PLAN}'} in resource['basedOn']


# ── what cdr1 receives ──────────────────────────────────────────────────

@pytest.mark.parametrize('send', [scheduled, scheduled_patient, *QR])
def test_scheduled_note_reaches_cdr(client, app, world, send):
    r = send(client)
    assert r.status_code in (201, 202), r.get_json()
    payload, res = delivered(app, world)
    assert_canonical(res, 'scheduled')
    assert [b.get('type') for b in res['basedOn']] == [None, 'ServiceRequest']
    assert res['basedOn'][1]['identifier'] == {'value': SR}
    assert payload['clinical_context']['care_plan_guid'] == PLAN


def test_spontaneous_provider_note_reaches_cdr(client, app, world):
    r = provider(client, note_header='  Uppföljning ')
    assert r.status_code == 202, r.get_json()
    assert r.get_json()['note_header'] == 'Uppföljning'
    payload, res = delivered(app, world)
    assert_canonical(res, 'spontaneous', header='Uppföljning')
    assert res['basedOn'] == [{'reference': f'CarePlan/{PLAN}'}]
    assert res['performer'][0]['identifier'] == {'value': ORG}
    cc = payload['clinical_context']
    assert (cc['care_plan_guid'], cc['contract_guid'], cc['provider_org_guid'],
            cc['patient_org_guid'], cc['requesting_org_guid']) == (
                PLAN, CONTRACT, ORG, SR_ORG, REQ_ORG)
    assert cc['service_request_guid'] is None and cc['data_origin'] is None


def test_spontaneous_patient_note_reaches_cdr(client, app, world):
    assert patient(client).status_code == 202
    payload, res = delivered(app, world)
    assert_canonical(res, 'spontaneous')
    assert res['basedOn'] == [{'reference': f'CarePlan/{PLAN}'}]
    assert res['performer'] == [{'reference': f'Patient/{PATIENT}',
                                 'type': 'Patient', 'display': 'Patient'}]
    cc = payload['clinical_context']
    assert cc['data_origin'] == 'patient_generated'
    assert cc['source_service'] == 'patientapp.pdhc'
    assert cc['care_plan_guid'] == PLAN and cc['patient_org_guid'] == SR_ORG


def test_a_patient_clients_pat_forces_the_origin_flag(client, world):
    world.pat_scopes = 'read,write,patient_generated'
    assert provider(client).status_code == 202
    assert CdrDeliveryLog.query.one().data_origin == 'patient_generated'


# ── limits, on every way in ─────────────────────────────────────────────

def _sends_text(send, client, text):
    field = 'text' if send in SPONTANEOUS else 'value'
    return send(client, text) if send in QR else send(client, **{field: text})


@pytest.mark.parametrize('send', ALL + QR)
@pytest.mark.parametrize('text', ['', ' \n\t ', 'å' * 1025])
def test_bad_text_is_422(client, world, send, text):
    r = _sends_text(send, client, text)
    assert r.status_code == 422, r.get_json()
    assert r.get_json()['code'] == 'VALIDATION_ERROR'
    assert CdrDeliveryLog.query.count() == 0


@pytest.mark.parametrize('send', ALL)
@pytest.mark.parametrize('text', [None, 5, ...])
def test_a_missing_or_non_string_text_is_422(client, world, send, text):
    assert _sends_text(send, client, text).status_code == 422
    assert CdrDeliveryLog.query.count() == 0


@pytest.mark.parametrize('send', ALL + QR)
def test_1024_characters_are_accepted_after_trimming(client, app, world, send):
    assert _sends_text(send, client, f"  {'😀' * 1024}\n").status_code in (201, 202)
    assert delivered(app, world)[1]['valueString'] == '😀' * 1024


@pytest.mark.parametrize('send', ALL)
@pytest.mark.parametrize('header,ok', [
    ('h' * 120, True), ('h' * 121, False), (7, False)])
def test_header_limit(client, app, world, send, header, ok):
    r = send(client, note_header=header)
    if ok:
        assert r.status_code in (201, 202)
        assert_canonical(delivered(app, world)[1],
                         'spontaneous' if send in SPONTANEOUS else 'scheduled',
                         header=header)
    else:
        assert r.status_code == 422 and CdrDeliveryLog.query.count() == 0


@pytest.mark.parametrize('send', ALL)
@pytest.mark.parametrize('header', [None, '', '   '])
def test_blank_header_is_the_default(client, world, send, header):
    assert send(client, note_header=header).status_code in (201, 202)
    assert CdrDeliveryLog.query.one().fhir_observation_json['note_header'] == 'Clinical Note'


# ── scheduled: what the plan decides ────────────────────────────────────

def test_the_plans_header_wins(client, app, world):
    world.ctx['transactions'][0]['note_header'] = 'Veckobrev'
    assert scheduled(client, note_header='Mine').status_code == 202
    assert_canonical(delivered(app, world)[1], 'scheduled', header='Veckobrev')


def test_the_client_cannot_choose_origin_or_care_plan(client, app, world):
    assert scheduled(client, note_origin='spontaneous',
                     care_plan_guid=str(uuid.uuid4())).status_code == 202
    assert_canonical(delivered(app, world)[1], 'scheduled')


def test_a_goal_does_not_turn_the_note_into_a_measurement(client, app, world):
    world.ctx['transactions'][0].update(
        goal_concept_guid=GOAL, goal_concept_name='B-glukos', response_type='numeric',
        unit='mmol/L', range_min=4, range_max=7, scale_min=0, scale_max=40)
    assert scheduled(client, value='500').status_code == 202
    res = delivered(app, world)[1]
    assert_canonical(res, 'scheduled', text='500')
    assert 'referenceRange' not in res


@pytest.mark.parametrize('send', [scheduled, scheduled_patient, *QR])
def test_a_scheduled_note_without_a_care_plan_is_422(client, world, send):
    world.ctx['care_plan_guid'] = None
    r = send(client)
    assert r.status_code == 422
    assert 'care_plan_guid' in {d['field'] for d in r.get_json()['details']}
    assert CdrDeliveryLog.query.count() == 0


UNNAMED = [(True, [OTHER_CONCEPT]), (True, []), (False, [])]


@pytest.mark.parametrize('send', [scheduled, scheduled_qr])
@pytest.mark.parametrize('scope_defined,permitted', UNNAMED)
def test_a_scheduled_note_the_contract_does_not_name_is_403(
        client, world, send, scope_defined, permitted):
    world.scope_defined, world.permitted = scope_defined, permitted
    r = send(client)
    assert r.status_code == 403 and r.get_json()['code'] == 'SCOPE_VIOLATION'
    assert r.get_json()['details'][0]['concept_guid'] == NOTE
    assert CdrDeliveryLog.query.count() == 0
    assert AuditLog.query.filter_by(event_type='report.rejected').count() == 1


def test_a_missing_scope_result_permits_no_note():
    assert clinical_note.permitted_by(None) is False


def mixed(client, **over):
    return client.post(f'/api/v1/provider/report/{SR}', headers=PROVIDER, json={
        'patient_guid': PATIENT, 'grant_token': 'grant', 'status': 'in-progress',
        'report_payload': {'observations': [
            {'transaction_guid': TX2, 'value': 72},
            {'transaction_guid': TX, 'value': SECRET_TEXT, **over}]}})


@pytest.mark.parametrize('scope_defined,permitted', [
    (True, [OTHER_CONCEPT]), (False, [])])
def test_a_mixed_report_keeps_the_rest_and_names_the_refused_note(
        client, world, scope_defined, permitted):
    world.scope_defined, world.permitted = scope_defined, permitted
    first, again = mixed(client), mixed(client)
    assert first.status_code == again.status_code == 202
    assert first.get_json()['action'] == 'partial'
    assert first.get_json()['observations_stored'] == 1
    assert again.get_json()['action'] == 'duplicate_ignored'
    for r in (first, again):
        (refused,) = r.get_json()['observations_rejected']
        assert (refused['code'], refused['observation_index'],
                refused['concept_guid']) == ('SCOPE_VIOLATION', 1, NOTE)
    assert CdrDeliveryLog.query.one().concept_guid == OTHER_CONCEPT


def test_a_resend_after_the_contract_allows_notes_stores_only_the_note(
        client, world, db):
    from app.models import GuidResolutionCache
    world.scope_defined, world.permitted = False, []
    mixed(client)
    world.permitted = [NOTE]
    GuidResolutionCache.query.filter_by(source_type='contract_scope').delete()
    db.session.commit()
    r = mixed(client).get_json()
    assert (r['action'], r['observations_stored']) == ('partial', 1)
    assert r['observations_ignored'][0]['observation_index'] == 0
    assert mixed(client).get_json()['action'] == 'duplicate_ignored'
    assert sorted(x.concept_guid for x in CdrDeliveryLog.query) == sorted(
        [NOTE, OTHER_CONCEPT])


def test_a_mixed_questionnaire_is_refused_whole(client, world):
    world.scope_defined, world.permitted = False, []
    qr = {'resourceType': 'QuestionnaireResponse', 'item': [
        {'linkId': 'puls', 'code': [{'code': OTHER_CONCEPT}],
         'answer': [{'valueInteger': 72}]}, *qr_item()['item']]}
    r = client.post(f'/api/v1/provider/report/{SR}', headers=PROVIDER, json={
        'grant_token': 'grant', 'status': 'completed', 'report_payload': qr})
    assert r.status_code == 403 and r.get_json()['code'] == 'SCOPE_VIOLATION'
    assert CdrDeliveryLog.query.count() == 0


def test_an_unscoped_contract_still_permits_other_concepts(client, world):
    world.scope_defined, world.permitted = False, []
    r = scheduled(client, transaction_guid=TX2, value=72)
    assert r.status_code == 202 and 'observations_rejected' not in r.get_json()
    assert r.get_json()['action'] == 'created'


@pytest.mark.parametrize('send', [patient, scheduled_patient, patient_qr])
def test_the_patient_channel_has_no_contract_gate(client, world, send):
    world.scope_defined, world.permitted = False, []
    assert send(client).status_code in (201, 202)


def test_a_linkid_that_is_the_concept_has_the_same_limits(client, world):
    r = client.post(f'/api/v1/patient-tasks/{SR}/report', headers=APP, json={
        'patient_guid': PATIENT, 'care_unit_guid': UNIT, 'status': 'completed',
        'report_payload': {'questionnaire_response': {'item': [
            {'linkId': NOTE, 'answer': [{'valueString': 'x' * 1025}]}]}}})
    assert r.status_code == 422 and CdrDeliveryLog.query.count() == 0


def test_other_concepts_are_untouched(client, app, world):
    world.permitted = [OTHER_CONCEPT]
    assert scheduled(client, transaction_guid=TX2, value=72,
                     note_header='h' * 500).status_code == 202
    res = delivered(app, world)[1]
    assert res['category'][0]['coding'][0]['code'] == 'laboratory'
    assert len(res['code']['coding']) == 2
    assert not ext(res, clinical_note.EXT_ORIGIN) and not ext(res, clinical_note.EXT_HEADER)
    assert 'CarePlan/' not in json.dumps(res['basedOn'])


# ── spontaneous: care plan and access ───────────────────────────────────

@pytest.mark.parametrize('send', SPONTANEOUS)
@pytest.mark.parametrize('field', ['care_plan_guid', 'patient_guid'])
@pytest.mark.parametrize('value', [..., None, '', 'not-a-guid'])
def test_missing_guid_is_422(client, world, send, field, value):
    r = send(client, **{field: value})
    assert r.status_code == 422, r.get_json()
    assert field in {d['field'] for d in r.get_json()['details']}
    assert CdrDeliveryLog.query.count() == 0


@pytest.mark.parametrize('field', ['service_request_guid', 'grant_token'])
def test_the_provider_must_show_its_grant(client, world, field):
    assert provider(client, **{field: ...}).status_code == 422


@pytest.mark.parametrize('send', SPONTANEOUS)
def test_another_care_plan_is_403(client, world, send):
    r = send(client, care_plan_guid=str(uuid.uuid4()))
    assert r.status_code == 403 and r.get_json()['code'] == 'CARE_PLAN_MISMATCH'
    assert CdrDeliveryLog.query.count() == 0


@pytest.mark.parametrize('scope_defined,permitted', UNNAMED)
def test_provider_blocked_unless_the_contract_names_the_concept(
        client, world, scope_defined, permitted):
    """An unscoped contract permits other data, but not this."""
    world.scope_defined, world.permitted = scope_defined, permitted
    r = provider(client)
    assert r.status_code == 403
    assert r.get_json()['error'] == r.get_json()['code'] == 'SCOPE_VIOLATION'
    assert CdrDeliveryLog.query.count() == 0
    row = AuditLog.query.filter_by(event_type='clinical_note.rejected').one()
    assert row.actor_guid == ORG and row.data_subject_guid == PATIENT
    assert row.payload_snapshot['rejection_code'] == 'SCOPE_VIOLATION'
    assert row.payload_snapshot['contract_guid'] == CONTRACT


@pytest.mark.parametrize('setup,over,status,code', [
    ({'grant_ok': False}, {}, 403, 'GRANT_TOKEN_INVALID'),
    ({'contract_status': 'revoked'}, {}, 403, 'CONTRACT_INACTIVE'),
    ({'scope_down': True}, {}, 503, 'SERVICE_UNAVAILABLE'),
    ({}, {'patient_guid': str(uuid.uuid4())}, 403, 'PATIENT_MISMATCH'),
    ({}, {'contract_guid': str(uuid.uuid4())}, 403, 'CONTRACT_MISMATCH'),
    ({'pat_scopes': 'read'}, {}, 403, 'FORBIDDEN'),
])
def test_provider_refusals_store_nothing(client, world, setup, over, status, code):
    for k, v in setup.items():
        setattr(world, k, v)
    r = provider(client, **over)
    assert (r.status_code, r.get_json()['code']) == (status, code)
    assert CdrDeliveryLog.query.count() == 0


@pytest.mark.parametrize('send,headers', [
    (provider, {}), (provider, APP), (patient, {}), (patient, PROVIDER)])
def test_each_door_takes_only_its_own_credential(client, world, send, headers):
    assert send(client, headers=headers).status_code == 401
    assert CdrDeliveryLog.query.count() == 0


@pytest.mark.parametrize('setup,status,code', [
    ({'at_unit': False}, 403, 'patient_not_at_unit'),
    ({'items': []}, 403, 'CARE_PLAN_MISMATCH'),
    ({'task_ctx_down': True}, 503, 'request_unavailable'),
])
def test_patient_refusals_store_nothing(client, world, setup, status, code):
    for k, v in setup.items():
        setattr(world, k, v)
    r = patient(client)
    assert (r.status_code, r.get_json()['code']) == (status, code)
    assert CdrDeliveryLog.query.count() == 0


# ── resends and audit ───────────────────────────────────────────────────

@pytest.mark.parametrize('send', SPONTANEOUS)
def test_a_resend_with_recorded_at_is_one_note(client, app, world, send):
    at = '2026-12-30T10:00:00+01:00'
    first, again = (send(client, recorded_at=at).get_json() for _ in range(2))
    assert (first['action'], again['action']) == ('created', 'duplicate_ignored')
    assert first['receipt_guid'] == again['receipt_guid']
    assert delivered(app, world)[1]['effectiveDateTime'] == at


def task_report(kind, at):
    """What patientapp.pdhc sends for one task (T-0020/T-0021): a form with the
    pulse and the note beside it, or the two as observations."""
    if kind == 'form':
        return {'questionnaire_response': {
            'resourceType': 'QuestionnaireResponse', 'status': 'completed',
            'questionnaire': 'https://forms.pdhc.se/Questionnaire/paid-5|1.0.0',
            'subject': {'reference': f'Patient/{PATIENT}'}, 'authored': at,
            'item': [
                {'linkId': 'q1', 'text': 'Fråga', 'answer': [
                    {'valueCoding': {'code': '1', 'display': 'Ja'}}]},
                {'linkId': TX2, 'text': 'Puls', 'answer': [
                    {'valueQuantity': {'value': 72, 'unit': '/min'}}]},
                {'linkId': TX, 'text': 'Veckan',
                 'code': [{'system': 'https://plan.pdhc.se/concepts', 'code': NOTE,
                           'display': 'Clinical Note'}],
                 'answer': [{'valueString': SECRET_TEXT}]}]}}
    return {'observations': [
        {'transaction_guid': TX2, 'value': 72, 'recorded_at': at},
        {'transaction_guid': TX, 'value': SECRET_TEXT, 'recorded_at': at,
         'note_header': 'Veckan', 'care_plan_guid': PLAN}]}


@pytest.mark.parametrize('kind,delivered_rows', [('form', 3), ('observations', 2)])
def test_a_resent_patient_task_is_stored_once(client, app, world, kind, delivered_rows):
    """T-0021: patientapp repeats the first attempt's time, so the resend is
    the same payload. With a new time it would be a second report."""
    def post(at):
        return client.post(f'/api/v1/patient-tasks/{SR}/report', headers=APP, json={
            'patient_guid': PATIENT, 'care_unit_guid': UNIT, 'status': 'completed',
            'report_payload': task_report(kind, at)})

    first = post('2026-12-30T10:00:00+00:00')
    assert first.status_code == 201, first.get_json()
    rows = CdrDeliveryLog.query.count()
    again = post('2026-12-30T10:00:00+00:00')
    assert again.status_code == 200
    assert again.get_json()['action'] == 'duplicate_ignored'
    assert again.get_json()['receipt_guid'] == first.get_json()['receipt_guid']
    assert CdrDeliveryLog.query.count() == rows
    assert cdr_forwarder.run_forwarding_cycle(app) == delivered_rows
    notes = [p for p in world.ingested
             if p['fhir_resource'].get('valueString') == SECRET_TEXT]
    assert len(world.ingested) == delivered_rows and len(notes) == 1

    # and sent once more after the first copy has reached the cdr
    assert post('2026-12-30T10:00:00+00:00').get_json()['action'] == 'duplicate_ignored'
    assert cdr_forwarder.run_forwarding_cycle(app) == 0
    assert post('2026-12-30T10:05:00+00:00').status_code == 201
    assert CdrDeliveryLog.query.count() == 2 * rows


@pytest.mark.parametrize('send', SPONTANEOUS)
def test_without_recorded_at_two_notes_are_two(client, world, send):
    assert [send(client).status_code for _ in range(2)] == [202, 202]
    assert CdrDeliveryLog.query.count() == 2


@pytest.mark.parametrize('at', ['yesterday', '2026-12-30T10:00:00', 5])
def test_bad_recorded_at_is_422(client, world, at):
    assert provider(client, recorded_at=at).status_code == 422


@pytest.mark.parametrize('send', ALL)
def test_the_text_never_reaches_the_audit_log(client, app, world, send):
    assert send(client).status_code in (201, 202)
    cdr_forwarder.run_forwarding_cycle(app)
    send(client, note_header='h' * 121)
    rows = AuditLog.query.all()
    assert rows and SECRET_TEXT not in json.dumps(
        [a.payload_snapshot for a in rows], ensure_ascii=False)


@pytest.mark.parametrize('column', ['contract_guid', 'provider_org_guid'])
def test_a_provider_row_without_its_contract_or_org_is_not_sent(
        client, app, world, db, column):
    provider(client)
    setattr(CdrDeliveryLog.query.one(), column, None)
    db.session.commit()
    assert cdr_forwarder.run_forwarding_cycle(app) == 0
    assert CdrDeliveryLog.query.one().status == 'failed' and not world.ingested


def test_a_row_with_a_service_request_is_never_spontaneous():
    row = CdrDeliveryLog(concept_guid=NOTE, service_request_guid=SR,
                         fhir_observation_json={'note_origin': 'spontaneous'})
    assert not clinical_note.is_spontaneous_row(row)
    row.service_request_guid = None
    assert clinical_note.is_spontaneous_row(row)


# ── T-0022: review marker, ended orders, units ──────────────────────────

def _qr_children():
    return {r.transaction_guid: r for r in CdrDeliveryLog.query
            if r.status != 'skipped'}


def test_a_patient_form_marks_its_answers_for_review_but_not_the_note(
        client, app, world):
    r = client.post(f'/api/v1/patient-tasks/{SR}/report', headers=APP, json={
        'patient_guid': PATIENT, 'care_unit_guid': UNIT, 'status': 'completed',
        'report_payload': task_report('form', '2026-12-30T10:00:00+00:00')})
    assert r.status_code == 201, r.get_json()
    rows = _qr_children()
    assert 'review_required' not in rows[TX].fhir_observation_json
    assert rows[TX].fhir_observation_json['patient_org_guid'] == SR_ORG
    for other in ('q1', TX2):
        assert rows[other].fhir_observation_json['review_required'] is True
    assert cdr_forwarder.run_forwarding_cycle(app) == 3
    marked = {p['clinical_context']['transaction_guid']:
              p['clinical_context'].get('review_required') for p in world.ingested}
    assert marked == {TX: None, 'q1': True, TX2: True}


@pytest.mark.parametrize('send', [scheduled, scheduled_patient])
def test_a_note_sent_as_an_observation_is_not_marked_either(
        client, app, world, send):
    world.pat_scopes = 'read,write,patient_generated'
    assert send(client, review_required=True).status_code in (201, 202)
    assert 'review_required' not in CdrDeliveryLog.query.one().fhir_observation_json
    assert 'review_required' not in delivered(app, world)[0]['clinical_context']


def provider_review_qr(client):
    items = [{'linkId': 'q1', 'text': 'Fråga', 'answer': [{'valueString': 'Ja'}]},
             *qr_item()['item']]
    return client.post(f'/api/v1/provider/report/{SR}', headers=PROVIDER, json={
        'grant_token': 'grant', 'status': 'completed', 'review_required': True,
        'report_payload': {'resourceType': 'QuestionnaireResponse', 'item': items}})


def test_a_provider_review_form_does_not_mark_the_note(client, app, world):
    world.pat_scopes = 'read,write,patient_generated'
    r = provider_review_qr(client)
    assert r.status_code == 202, r.get_json()
    rows = _qr_children()
    assert 'review_required' not in rows['note'].fhir_observation_json
    assert rows['q1'].fhir_observation_json['review_required'] is True
    assert cdr_forwarder.run_forwarding_cycle(app) == 2
    marked = {p['clinical_context']['transaction_guid']:
              p['clinical_context'].get('review_required') for p in world.ingested}
    assert marked == {'note': None, 'q1': True}


def _forget_context(db):
    from app.models import GuidResolutionCache
    GuidResolutionCache.query.filter_by(source_type='sr_context').delete()
    db.session.commit()


@pytest.mark.parametrize('send', [patient_qr, provider_review_qr])
def test_an_unmarked_note_keeps_the_patients_org_when_request_is_down(
        client, app, world, db, send):
    world.pat_scopes = 'read,write,patient_generated'
    assert send(client).status_code in (201, 202)
    _forget_context(db)
    world.task_ctx_down = True
    cdr_forwarder.run_forwarding_cycle(app)
    (note,) = [p for p in world.ingested
               if p['fhir_resource'].get('valueString') == SECRET_TEXT]
    assert note['clinical_context']['patient_org_guid'] == SR_ORG


def test_a_provider_cannot_state_the_patients_org(client, app, world, db):
    assert scheduled(client, patient_org_guid=str(uuid.uuid4())).status_code == 202
    _forget_context(db)
    world.task_ctx_down = True
    assert delivered(app, world)[0]['clinical_context']['patient_org_guid'] is None


@pytest.mark.parametrize('status', [
    'completed', 'revoked', 'archived', 'draft', '', None])
def test_a_provider_note_on_an_ended_order_is_403(client, world, status):
    world.ctx['status'] = status
    r = provider(client)
    assert (r.status_code, r.get_json()['code']) == (403, 'SR_NOT_ACTIVE')
    assert CdrDeliveryLog.query.count() == 0
    row = AuditLog.query.filter_by(event_type='clinical_note.rejected').one()
    assert row.payload_snapshot['rejection_code'] == 'SR_NOT_ACTIVE'


def test_an_order_that_ends_after_it_was_cached_is_403(client, world):
    assert provider(client).status_code == 202
    world.ctx = {**world.ctx, 'status': 'completed'}
    r = provider(client)
    assert (r.status_code, r.get_json()['code']) == (403, 'SR_NOT_ACTIVE')
    assert CdrDeliveryLog.query.count() == 1


def test_a_status_that_cannot_be_confirmed_is_503(client, world):
    assert provider(client).status_code == 202
    world.task_ctx_down = True
    r = provider(client)
    assert (r.status_code, r.get_json()['code']) == (503, 'SERVICE_UNAVAILABLE')
    assert CdrDeliveryLog.query.count() == 1


NOT_ACTIVE = ['draft', 'on-hold', 'completed', 'revoked', 'entered-in-error',
              'unknown', 'Active', '', None, ...]


@pytest.mark.parametrize('status', NOT_ACTIVE)
def test_a_provider_note_on_a_care_plan_that_is_not_active_is_403(
        client, world, status):
    """T-0030. ``...`` is a request.pdhc that does not send the field."""
    world.ctx['care_plan_status'] = status
    if status is ...:
        del world.ctx['care_plan_status']
    r = provider(client)
    assert (r.status_code, r.get_json()['code']) == (403, 'CARE_PLAN_NOT_ACTIVE')
    assert CdrDeliveryLog.query.count() == 0
    row = AuditLog.query.filter_by(event_type='clinical_note.rejected').one()
    assert row.payload_snapshot['rejection_code'] == 'CARE_PLAN_NOT_ACTIVE'


def test_a_care_plan_that_ends_after_it_was_cached_is_403(client, world):
    assert provider(client).status_code == 202
    world.ctx = {**world.ctx, 'care_plan_status': 'completed'}
    r = provider(client)
    assert (r.status_code, r.get_json()['code']) == (403, 'CARE_PLAN_NOT_ACTIVE')
    assert CdrDeliveryLog.query.count() == 1


def test_a_care_plan_taken_off_hold_accepts_notes_again(client, world):
    world.ctx['care_plan_status'] = 'on-hold'
    assert provider(client).status_code == 403
    world.ctx = {**world.ctx, 'care_plan_status': 'active'}
    assert provider(client).status_code == 202


def test_an_order_without_a_care_plan_is_a_mismatch_not_an_inactive_plan(
        client, world):
    world.ctx.update(care_plan_guid=None, care_plan_status=None)
    r = provider(client)
    assert (r.status_code, r.get_json()['code']) == (403, 'CARE_PLAN_MISMATCH')


def _form_with_pulse(client, **answer):
    return client.post(f'/api/v1/patient-tasks/{SR}/report', headers=APP, json={
        'patient_guid': PATIENT, 'care_unit_guid': UNIT, 'status': 'completed',
        'report_payload': {'questionnaire_response': {'item': [
            {'linkId': 'q1', 'answer': [{'valueInteger': 3}]},
            {'linkId': TX2, 'text': 'Puls', 'answer': [answer]},
            {'linkId': TX, 'answer': [{'valueString': SECRET_TEXT}]}]}}})


@pytest.mark.parametrize('answer', [
    {'valueDecimal': 72.0}, {'valueQuantity': {'value': 72.0}}])
@pytest.mark.parametrize('txn,unit,code', [
    ({'unit': 'slag/min'}, 'slag/min', 'slag/min'),
    ({'unit': '/min', 'unit_display': 'slag/min'}, 'slag/min', '/min'),
    ({'unit_code': '/min', 'unit_display': 'slag/min'}, 'slag/min', '/min'),
    ({'unit_display': 'slag/min'}, 'slag/min', 'slag/min')])
def test_a_measurement_beside_a_form_keeps_its_unit(
        client, app, world, answer, txn, unit, code):
    world.ctx['transactions'][1].update(txn)
    world.ctx['transactions'][0]['unit'] = 'mmol/L'      # never on the note
    assert _form_with_pulse(client, **answer).status_code == 201
    assert cdr_forwarder.run_forwarding_cycle(app) == 3
    sent = {p['clinical_context']['transaction_guid']: p for p in world.ingested}
    q = sent[TX2]['fhir_resource']['valueQuantity']
    assert (q['value'], q['unit'], q['code']) == (72.0, unit, code)
    assert 'unit' not in sent['q1']['fhir_resource']['valueQuantity']
    assert sent[TX]['observation']['unit'] is None
    assert_canonical(sent[TX]['fhir_resource'], 'scheduled')


def test_a_transaction_without_a_unit_adds_none(client, world):
    assert _form_with_pulse(client, valueDecimal=72.0).status_code == 201
    doc = _qr_children()[TX2].fhir_observation_json
    assert 'unit' not in doc and 'unit_display' not in doc


def test_a_unit_already_on_the_row_is_kept():
    from app.services.patient_tasks import _add_unit
    doc = {'unit': 'bpm'}
    _add_unit(doc, {'unit': '/min', 'unit_display': 'slag/min'})
    assert doc == {'unit': 'bpm'}
