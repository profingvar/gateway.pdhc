"""#1072 — the patient channel, end to end (plans/patientapp_patient_tasks.md).

Every test calls the real routes with the real service-key check, then —
where it matters — runs the real forwarding cycle. ONLY the outbound HTTP
boundary is patched: eps answers the clinics lookup, request.pdhc answers the
SR context and its patient-channel endpoints (being built in parallel; faked
here exactly as the plan specifies them), the CDR receives
`/api/v1/ingest`. Synthetic data only.
"""
import json
import uuid
from unittest.mock import MagicMock, patch

import pytest
import requests

from app.models import AuditLog, CdrDeliveryLog
from app.services import cdr_forwarder, patient_sync

KEY = 'k-' + 'x' * 40
PATIENT = str(uuid.uuid4())
OTHER_PATIENT = str(uuid.uuid4())
UNIT = str(uuid.uuid4())
SR_ORG = str(uuid.uuid4())          # the SR's patient_org_guid
SR = str(uuid.uuid4())
TX_BP = str(uuid.uuid4())
TX_MOOD = str(uuid.uuid4())
C_BP = str(uuid.uuid4())
C_MOOD = str(uuid.uuid4())
EPS_URL = 'http://mock-eps'
REQ = 'http://mock-request-service/api/v1'
HEADERS = {'X-Source-Service': 'patientapp.pdhc', 'X-Service-Key': KEY}
Q = f'?patient_guid={PATIENT}&care_unit_guid={UNIT}'


def sr_context(**over):
    ctx = {
        'service_request_guid': SR, 'patient_guid': PATIENT,
        'patient_org_guid': SR_ORG, 'contract_guid': None,
        'plan_definition_guid': str(uuid.uuid4()), 'status': 'active',
        'transactions': [
            {'transaction_guid': TX_BP, 'concept_guid': str(uuid.uuid4()),
             'goal_concept_guid': C_BP, 'goal_concept_name': 'Systoliskt blodtryck',
             'response_type': 'numeric', 'unit': 'mm[Hg]',
             'scale_min': 60, 'scale_max': 250, 'range_min': 90, 'range_max': 140},
            {'transaction_guid': TX_MOOD, 'concept_guid': C_MOOD,
             'concept_name': 'Stämning', 'response_type': 'numeric',
             'scale_min': 1, 'scale_max': 7},
        ],
    }
    ctx.update(over)
    return ctx


def download_dict():
    return {'service_request_guid': SR, 'patient_guid': PATIENT,
            'bundle': {'resourceType': 'Bundle', 'entry': []},
            'grant_token': None, 'contract_guid': None, 'provider_org_guid': None,
            'delivery_status': 'sent'}


class World:
    def __init__(self):
        self.calls, self.ingested, self.status_posts = [], [], []
        self.clinics = [{'guid': str(uuid.uuid4()), 'organisation_guid': UNIT,
                         'care_unit_guid': UNIT, 'is_active': True}]
        self.eps_down = False
        self.ctx = sr_context()
        self.task = download_dict()       # None -> request answers 404
        self.items = [{'service_request_guid': SR, 'title': 'Blodtryck',
                       'delivery_status': 'sent', 'patient_guid': PATIENT}]
        self.request_down = False
        self.status_code = 200

    @staticmethod
    def _resp(status, payload, headers=None):
        r = MagicMock(status_code=status, text=json.dumps(payload))
        r.json.return_value = payload
        r.headers = headers or {}
        return r

    def get(self, url, **kw):
        self.calls.append(('GET', url, kw))
        if url.startswith(EPS_URL) and url.endswith('/clinics'):
            if self.eps_down:
                raise requests.ConnectionError('eps is down')
            return self._resp(200, self.clinics,
                              {'X-PDHC-Patient-Guid': url.split('/')[-2]})
        if url.startswith(f'{REQ}/internal/service-request/'):
            if self.ctx is None:
                return self._resp(404, {'error': 'not_found'})
            return self._resp(200, self.ctx)
        raise AssertionError(f'unexpected GET {url}')

    def request(self, method, url, **kw):
        self.calls.append((method, url, kw))
        assert kw['headers']['X-Service-Key'] == 'test-request-key'
        if self.request_down:
            raise requests.ConnectionError('request is down')
        path = url[len(f'{REQ}/patient-channel/tasks'):]
        if method == 'GET' and path == '':
            assert kw['params'] == {'patient_guid': PATIENT}
            return self._resp(200, {'items': self.items})
        if method == 'GET':
            assert kw['params'] == {'patient_guid': PATIENT}
            if self.task is None:
                return self._resp(404, {'error': 'not_found'})
            return self._resp(200, self.task)
        if method == 'POST' and path.endswith('/status'):
            self.status_posts.append(kw['json'])
            return self._resp(self.status_code, {'delivery_status': kw['json']['status']})
        raise AssertionError(f'unexpected {method} {url}')

    def post(self, url, json=None, **kw):
        self.calls.append(('POST', url, kw))
        if url.endswith('/api/v1/ingest'):
            self.ingested.append(json)
            return self._resp(201, {'guid': str(uuid.uuid4())})
        raise AssertionError(f'unexpected POST {url}')

    @property
    def outbound(self):
        return [c for c in self.calls if not c[1].endswith('/api/v1/ingest')]


@pytest.fixture
def world(app, db):
    w = World()
    patient_sync.reset_cache()
    keys = ('CDR_FORWARDING_ENABLED', 'PATIENTAPP_PDHC_SERVICE_KEY',
            'IPS_BASE_URL', 'IPS_API_KEY')
    saved = {k: app.config.get(k) for k in keys}
    app.config.update(CDR_FORWARDING_ENABLED=True, PATIENTAPP_PDHC_SERVICE_KEY=KEY,
                      IPS_BASE_URL=EPS_URL, IPS_API_KEY='gateway-own-eps-key')
    with patch.object(requests, 'post', side_effect=w.post), \
         patch.object(requests, 'get', side_effect=w.get), \
         patch.object(requests, 'request', side_effect=w.request):
        yield w
    app.config.update(saved)
    patient_sync.reset_cache()


def obs_body(observations=None, **over):
    b = {'patient_guid': PATIENT, 'care_unit_guid': UNIT, 'status': 'completed',
         'report_payload': {'observations': observations or [
             {'transaction_guid': TX_BP, 'value': 132,
              'recorded_at': '2026-12-01T08:00:00Z'},
             {'transaction_guid': TX_MOOD, 'value': 5,
              'recorded_at': '2026-12-01T08:00:00Z'}]}}
    b.update(over)
    return b


def qr_body(items=None, **over):
    b = {'patient_guid': PATIENT, 'care_unit_guid': UNIT, 'status': 'in-progress',
         'report_payload': {'questionnaire_response': {
             'resourceType': 'QuestionnaireResponse',
             'subject': {'reference': 'Patient/someone-else'},
             'item': items or [
                 {'linkId': TX_MOOD, 'text': 'Hur mår du?',
                  'answer': [{'valueInteger': 4}]},
                 {'linkId': 'sleep', 'text': 'Sov du bra?',
                  'answer': [{'valueBoolean': True}]}]}}}
    b.update(over)
    return b


def report(client, b, sr=SR, headers=HEADERS):
    return client.post(f'/api/v1/patient-tasks/{sr}/report', json=b, headers=headers)


def n_rows():
    return CdrDeliveryLog.query.count()


# ── 1. the door ──────────────────────────────────────────────────────────

ROUTES = [('GET', f'/api/v1/patient-tasks{Q}'),
          ('GET', f'/api/v1/patient-tasks/{SR}{Q}'),
          ('POST', f'/api/v1/patient-tasks/{SR}/report')]


@pytest.mark.parametrize('method,path', ROUTES)
@pytest.mark.parametrize('headers', [
    {},
    {'X-Source-Service': 'patientapp.pdhc'},
    {'X-Source-Service': 'patientapp.pdhc', 'X-Service-Key': KEY + 'y'},
    {'X-Source-Service': 'gateway.pdhc', 'X-Service-Key': KEY},
    {'X-Provider-Token': 'pat-patient-app'},                 # a PAT
    {'Authorization': 'Bearer sso-token'},
])
def test_only_the_patientapp_key_opens_the_task_routes(client, world, method, path, headers):
    r = client.open(path, method=method, headers=headers, json=obs_body())
    assert r.status_code == 401, r.get_json()
    assert r.get_json()['error'] == 'invalid_service_credentials'
    assert n_rows() == 0 and world.calls == []


# The inventory of what the key opens lives beside #1049's "opens nothing
# else": tests/test_patient_card_1049.py::test_the_key_opens_exactly_the_patient_routes


# ── 2. the unit check ────────────────────────────────────────────────────

@pytest.mark.parametrize('method,path', ROUTES)
def test_not_at_the_unit_is_403(client, world, method, path):
    world.clinics = [{'guid': 'x', 'care_unit_guid': str(uuid.uuid4()),
                      'organisation_guid': str(uuid.uuid4()), 'is_active': True}]
    r = client.open(path, method=method, headers=HEADERS, json=obs_body())
    assert r.status_code == 403 and r.get_json()['code'] == 'patient_not_at_unit'
    assert n_rows() == 0
    assert not [c for c in world.calls if REQ in c[1]]       # request never asked


@pytest.mark.parametrize('method,path', ROUTES)
def test_eps_down_is_503(client, world, method, path):
    world.eps_down = True
    r = client.open(path, method=method, headers=HEADERS, json=obs_body())
    assert r.status_code == 503 and r.get_json()['code'] == 'eps_unavailable'
    assert n_rows() == 0
    assert not [c for c in world.calls if REQ in c[1]]


def test_missing_identity_is_422(client, world):
    r = client.get('/api/v1/patient-tasks', headers=HEADERS)
    assert r.status_code == 422 and r.get_json()['code'] == 'validation'
    assert world.calls == []


# ── 3. list and download pass through ───────────────────────────────────

def test_list_is_requests_list(client, world):
    r = client.get(f'/api/v1/patient-tasks{Q}', headers=HEADERS)
    assert r.status_code == 200 and r.get_json() == {'items': world.items}
    assert r.headers['Cache-Control'] == 'no-store'


def test_download_is_requests_dict_and_audited(client, world):
    r = client.get(f'/api/v1/patient-tasks/{SR}{Q}', headers=HEADERS)
    assert r.status_code == 200 and r.get_json() == download_dict()
    assert AuditLog.query.filter_by(event_type='patient_task.downloaded').count() == 1


def test_download_unknown_is_404(client, world):
    world.task = None
    r = client.get(f'/api/v1/patient-tasks/{SR}{Q}', headers=HEADERS)
    assert r.status_code == 404 and r.get_json()['code'] == 'not_found'


def test_download_naming_another_patient_is_404(client, world):
    world.task = dict(download_dict(), patient_guid=OTHER_PATIENT)
    r = client.get(f'/api/v1/patient-tasks/{SR}{Q}', headers=HEADERS)
    assert r.status_code == 404


def test_a_malformed_sr_is_404_without_asking_anyone(client, world):
    r = client.get(f'/api/v1/patient-tasks/not-a-guid{Q}', headers=HEADERS)
    assert r.status_code == 404 and world.calls == []


def test_request_down_is_503(client, world):
    world.request_down = True
    r = client.get(f'/api/v1/patient-tasks{Q}', headers=HEADERS)
    assert r.status_code == 503 and r.get_json()['code'] == 'request_unavailable'


# ── 4. report: observations ─────────────────────────────────────────────

def test_observations_are_stored_as_patient_task_rows(client, world):
    r = report(client, obs_body())
    assert r.status_code == 201, r.get_json()
    j = r.get_json()
    assert j['observations_stored'] == 2 and j['items_extracted'] == 0
    assert j['rejected'] == [] and j['receipt_guid']
    rows = CdrDeliveryLog.query.all()
    assert len(rows) == 2
    for row in rows:
        doc = row.fhir_observation_json
        assert row.status == 'pending'
        assert row.service_request_guid == SR and row.patient_guid == PATIENT
        assert row.contract_guid is None and row.provider_org_guid is None
        assert row.data_origin == 'patient_generated'
        assert doc['review_required'] is True and doc['patient_org_guid'] == SR_ORG
        assert doc['performer'] == 'patient' and doc['patient_task'] is True
        assert cdr_forwarder.is_patient_task_row(row)
    bp = next(r for r in rows if r.transaction_guid == TX_BP)
    # enrichment from the transaction map: the GOAL concept, the unit
    assert bp.concept_guid == C_BP
    assert bp.fhir_observation_json['unit'] == 'mm[Hg]'
    assert bp.fhir_observation_json['concept_name'] == 'Systoliskt blodtryck'
    # then request is told
    assert world.status_posts == [{'patient_guid': PATIENT, 'status': 'completed',
                                   'observations_stored': 2, 'items_extracted': 0}]
    assert j['delivery_status'] == 'completed'


def test_the_patient_cannot_set_the_gateways_keys(client, world):
    obs = [{'transaction_guid': TX_BP, 'value': 120, 'recorded_at': '2026-12-01T09:00:00Z',
            'concept_guid': 'evil', 'card_version': str(uuid.uuid4()),
            'patient_org_guid': str(uuid.uuid4()), 'review_required': False}]
    assert report(client, obs_body(obs)).status_code == 201
    doc = CdrDeliveryLog.query.one().fhir_observation_json
    assert doc['concept_guid'] == C_BP and 'card_version' not in doc
    assert doc['patient_org_guid'] == SR_ORG and doc['review_required'] is True


def test_out_of_scale_is_rejected_and_the_rest_kept(client, world):
    obs = [{'transaction_guid': TX_BP, 'value': 132, 'recorded_at': '2026-12-01T08:00:00Z'},
           {'transaction_guid': TX_MOOD, 'value': 9, 'recorded_at': '2026-12-01T08:00:00Z'}]
    r = report(client, obs_body(obs))
    assert r.status_code == 201
    rej = r.get_json()['rejected']
    assert len(rej) == 1 and rej[0]['code'] == 'OUT_OF_SCALE'
    assert rej[0]['observation_index'] == 1 and rej[0]['transaction_guid'] == TX_MOOD
    assert n_rows() == 1


def test_all_out_of_scale_is_422_nothing_stored(client, world):
    obs = [{'transaction_guid': TX_BP, 'value': 900, 'recorded_at': '2026-12-01T08:00:00Z'}]
    r = report(client, obs_body(obs))
    assert r.status_code == 422 and r.get_json()['code'] == 'OUT_OF_SCALE'
    assert n_rows() == 0 and world.status_posts == []


def test_an_unknown_transaction_is_422(client, world):
    obs = [{'transaction_guid': str(uuid.uuid4()), 'value': 1,
            'recorded_at': '2026-12-01T08:00:00Z'}]
    r = report(client, obs_body(obs))
    assert r.status_code == 422 and r.get_json()['code'] == 'VALIDATION_ERROR'
    assert n_rows() == 0


def test_a_resend_is_a_duplicate(client, world):
    first = report(client, obs_body()).get_json()
    again = report(client, obs_body())
    assert again.status_code == 200
    assert again.get_json()['receipt_guid'] == first['receipt_guid']
    assert again.get_json()['action'] == 'duplicate_ignored'
    assert n_rows() == 2


# ── 5. report: QuestionnaireResponse ────────────────────────────────────

def test_a_questionnaire_response_is_stored_as_task_rows(client, world, db):
    r = report(client, qr_body())
    assert r.status_code == 201, r.get_json()
    j = r.get_json()
    assert j['items_extracted'] == 2 and j['observations_stored'] == 2
    parent = db.session.get(CdrDeliveryLog, j['receipt_guid'])
    assert parent.status == 'skipped'
    qr = parent.fhir_observation_json['questionnaire_response']
    assert qr['subject'] == {'reference': f'Patient/{PATIENT}'}
    assert qr['basedOn'] == [{'reference': f'ServiceRequest/{SR}'}]
    children = CdrDeliveryLog.query.filter_by(status='pending').all()
    assert len(children) == 2
    for c in children:
        assert c.service_request_guid == SR and c.contract_guid is None
        assert c.data_origin == 'patient_generated'
        assert c.fhir_observation_json['review_required'] is True
        assert c.fhir_observation_json['patient_org_guid'] == SR_ORG
        assert cdr_forwarder.is_patient_task_row(c)
    mood = next(c for c in children if c.transaction_guid == TX_MOOD)
    assert mood.concept_guid == C_MOOD          # linkId is a transaction
    sleep = next(c for c in children if c.transaction_guid == 'sleep')
    assert sleep.concept_guid == 'sleep'        # keyed by its linkId
    assert world.status_posts[0]['items_extracted'] == 2
    assert world.status_posts[0]['status'] == 'in-progress'


def test_a_qr_answer_out_of_scale_is_rejected(client, world):
    items = [{'linkId': TX_MOOD, 'answer': [{'valueInteger': 12}]}]
    r = report(client, qr_body(items))
    assert r.status_code == 422 and r.get_json()['code'] == 'OUT_OF_SCALE'
    assert n_rows() == 0


def test_a_qr_answer_gateway_cannot_store_is_refused(client, world):
    items = [{'linkId': 'x', 'answer': [{'valueAttachment': {}}]}]
    r = report(client, qr_body(items))
    assert r.status_code == 422 and n_rows() == 0


# ── 6. report: the ServiceRequest ───────────────────────────────────────

def test_sr_context_naming_another_patient_is_404(client, world):
    world.ctx = sr_context(patient_guid=OTHER_PATIENT)
    r = report(client, obs_body())
    assert r.status_code == 404 and r.get_json()['code'] == 'not_found'
    assert n_rows() == 0 and world.status_posts == []


def test_a_task_not_delivered_to_the_patient_is_404(client, world):
    world.task = None
    r = report(client, obs_body())
    assert r.status_code == 404 and n_rows() == 0


def test_no_patient_org_is_503_nothing_stored(client, world):
    world.ctx = sr_context(patient_org_guid=None)
    r = report(client, obs_body())
    assert r.status_code == 503 and r.get_json()['code'] == 'patient_org_unavailable'
    assert n_rows() == 0 and world.status_posts == []


@pytest.mark.parametrize('over,field', [
    ({'status': 'done'}, 'status'),
    ({'report_payload': {}}, 'report_payload'),
    ({'report_payload': {'observations': [], 'questionnaire_response': {}}}, 'report_payload'),
])
def test_a_malformed_report_is_422(client, world, over, field):
    r = report(client, obs_body(**over))
    assert r.status_code == 422
    assert field in [d['field'] for d in r.get_json()['details']]


def test_a_failed_status_post_keeps_the_answers(client, world):
    world.status_code = 500
    r = report(client, obs_body())
    assert r.status_code == 201 and r.get_json()['delivery_status'] is None
    assert n_rows() == 2
    assert AuditLog.query.filter_by(event_type='patient_task.status_unreported').count() == 1


# ── 7. the forwarder ─────────────────────────────────────────────────────

def test_the_forwarder_delivers_task_rows(client, app, world):
    report(client, obs_body())
    report(client, qr_body())
    assert cdr_forwarder.run_forwarding_cycle(app) == 4
    assert len(world.ingested) == 4
    for p in world.ingested:
        cc = p['clinical_context']
        assert p['patient_guid'] == PATIENT
        assert cc['service_request_guid'] == SR
        assert cc['review_required'] is True
        assert cc['data_origin'] == 'patient_generated'
        assert cc['patient_org_guid'] == SR_ORG
        assert cc['source_service'] == 'patientapp.pdhc'
        assert cc['contract_guid'] is None and cc['provider_org_guid'] is None
        assert 'card_version' not in cc
        assert p['fhir_resource']['performer'] == [
            {'reference': f'Patient/{PATIENT}', 'type': 'Patient', 'display': 'Patient'}]


def test_the_forwarder_refuses_an_incomplete_task_row(client, app, world, db):
    report(client, obs_body())
    rows = CdrDeliveryLog.query.all()
    doc = dict(rows[0].fhir_observation_json)
    doc.pop('patient_org_guid')
    rows[0].fhir_observation_json = doc
    rows[1].concept_guid = None
    db.session.commit()
    cdr_forwarder.run_forwarding_cycle(app)
    assert world.ingested == []
    assert sorted(r.last_error for r in CdrDeliveryLog.query.filter_by(status='failed')) == [
        'Production-path canonical fields NULL: concept_guid',
        'Production-path canonical fields NULL: patient_org_guid']


def test_a_provider_row_cannot_pass_as_a_task_row(db):
    """The JSON markers alone are not enough: a row with a contract or a
    provider organisation is a provider row, whatever its JSON says."""
    raw = {'performer': 'patient', 'patient_task': True, 'value': 1}
    for over in ({'contract_guid': str(uuid.uuid4())},
                 {'provider_org_guid': str(uuid.uuid4())},
                 {'service_request_guid': None}):
        row = CdrDeliveryLog(**{'patient_guid': PATIENT, 'service_request_guid': SR,
                                'fhir_observation_json': raw, **over})
        assert not cdr_forwarder.is_patient_task_row(row), over
