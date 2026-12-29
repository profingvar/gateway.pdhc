"""QC wave 3: fail-closed contract checks, concept authority, /requests org
scoping, login redirect safety, startup secret key, headers to eps."""
from datetime import datetime, timedelta, timezone
from unittest.mock import MagicMock, patch
from urllib.parse import urlsplit

import pytest

from app import create_app
from app.models import CdrDeliveryLog, ServiceRequestStatus
from app.services import ips_client
from app.services.contract_scope import ContractScopeService
from app.services.report_ingestion import enrich_from_transaction_map
from config import TestConfig
from tests.test_report_submission import _make_minimal_body, _patch_all_upstreams


def _resp(status=200, payload=None, bad_json=False):
    r = MagicMock(status_code=status, headers={'content-type': 'text/html'})
    if bad_json:
        r.json.side_effect = ValueError('not JSON')
    else:
        r.json.return_value = payload
    return r


def _scope(**kw):
    return {'status': 'executed', 'scope_defined': False, **kw}


def _past():
    return (datetime.now(timezone.utc) - timedelta(days=2)).isoformat()


# ── contract state ───────────────────────────────────────────────────────

@pytest.mark.parametrize('status', [
    'revoked', 'terminated', 'cancelled', 'negotiable', 'disputed',
    'rejected', 'entered-in-error'])
def test_contract_not_in_force(app, db, status):
    with patch('requests.get', return_value=_resp(
            payload=_scope(status=status, period=None))):
        result = ContractScopeService.fetch_scope('c-' + status)
    assert not result.valid and result.error_code == 'CONTRACT_INACTIVE'


@pytest.mark.parametrize('end,valid', [
    (None, True),
    ('2999-01-01T00:00:00Z', True),
    (datetime.now(timezone.utc).date().isoformat(), True),
    ('2020-01-01', False),
    ('2020-01-01T00:00:00', False),
])
def test_period_end_read_from_the_contract_resource(app, db, end, valid):
    def get(url, **kw):
        if url.endswith('/scope'):
            return _resp(payload=_scope())
        return _resp(payload={'resourceType': 'Contract',
                              'period': {'end': end} if end else {}})
    with patch('requests.get', side_effect=get):
        result = ContractScopeService.fetch_scope(f'c-period-{end}')
    assert result.valid is valid


@pytest.mark.parametrize('resource', [
    _resp(404), _resp(429), _resp(bad_json=True), _resp(payload=[]),
    _resp(payload={'error': 'x'}),
    _resp(payload={'resourceType': 'Contract', 'period': {'end': 'soon'}}),
])
def test_unreadable_contract_resource_fails_closed(app, db, resource):
    def get(url, **kw):
        return _resp(payload=_scope()) if url.endswith('/scope') else resource
    with patch('requests.get', side_effect=get):
        result = ContractScopeService.fetch_scope('c-unreadable')
    assert not result.valid and result.error_code == 'SERVICE_UNAVAILABLE'


@pytest.mark.parametrize('payload', [{}, {'status': 'unknown'}, []])
def test_scope_without_a_status_fails_closed(app, db, payload):
    with patch('requests.get', return_value=_resp(payload=payload)):
        assert not ContractScopeService.fetch_scope('c-nostatus').valid


# ── through the report route ─────────────────────────────────────────────

def _qr_body():
    return {'grant_token': 'g', 'status': 'completed', 'report_payload': {
        'resourceType': 'QuestionnaireResponse',
        'item': [{'linkId': 'q1', 'answer': [{'valueInteger': 3}]}]}}


def _post(client, body, scope_mock):
    p = _patch_all_upstreams(scope_mock=scope_mock)
    with p[0], p[1], p[2], p[3]:
        return client.post('/api/v1/provider/report/sr-wave3', json=body,
                           headers={'X-Provider-Token': 'valid-token'})


@pytest.mark.parametrize('body', [_qr_body, _make_minimal_body])
@pytest.mark.parametrize('answer,http,code', [
    (_resp(payload=_scope(status='revoked', period=None)), 403,
     'CONTRACT_INACTIVE'),
    (_resp(payload=_scope(period={'end': _past()})), 403, 'CONTRACT_INACTIVE'),
    (_resp(404), 503, 'SERVICE_UNAVAILABLE'),
    (_resp(500), 503, 'SERVICE_UNAVAILABLE'),
    (_resp(bad_json=True), 503, 'SERVICE_UNAVAILABLE'),
])
def test_nothing_stored_without_an_active_contract(client, db, body, answer,
                                                   http, code):
    r = _post(client, body(), lambda *a, **k: answer)
    assert r.status_code == http
    assert code in r.get_data(as_text=True)
    assert CdrDeliveryLog.query.count() == 0


def test_questionnaire_response_accepted_on_an_active_contract(client, db):
    r = _post(client, _qr_body(),
              lambda *a, **k: _resp(payload=_scope(period=None)))
    assert r.status_code == 202


# ── concept authority ────────────────────────────────────────────────────

_TX = {'transaction_guid': 't1', 'concept_guid': 'proc', 'goal_concept_guid': 'g'}


@pytest.mark.parametrize('txn_map', [
    {}, {'t1': _TX, 't2': {**_TX, 'transaction_guid': 't2'}}])
def test_unmatched_observation_loses_the_client_concept(txn_map):
    obs = [{'transaction_guid': 'nope', 'concept_guid': 'injected',
            'concept_name': 'x', 'procedure_concept_guid': 'y', 'value': 1}]
    enrich_from_transaction_map(obs, txn_map)
    assert obs == [{'transaction_guid': 'nope', 'value': 1}]


def test_unmatched_concept_is_refused_by_the_route(client, db):
    body = _make_minimal_body()
    body['report_payload']['observations'][0]['transaction_guid'] = 'nope'
    r = _post(client, body, lambda *a, **k: _resp(payload=_scope(period=None)))
    assert r.status_code == 422
    assert CdrDeliveryLog.query.count() == 0


# ── /requests scoping ────────────────────────────────────────────────────

@pytest.mark.parametrize('blob,seen', [
    ({'affiliations': [{'care_unit_guid': 'unit-a'}]}, {'sr-a'}),
    ({'affiliations': []}, set()),
    ({'organization_ids': ['unit-a']}, set()),
    ({'is_su_admin': True}, {'sr-a', 'sr-b'}),
])
def test_requests_list_is_scoped_to_the_analysts_units(app, client, db, blob, seen):
    for unit in ('a', 'b'):
        db.session.add(ServiceRequestStatus(
            service_request_guid=f'sr-{unit}', patient_guid='p',
            provider_org_guid=f'unit-{unit}', contract_guid='c'))
    db.session.commit()
    blob = {'user_type': 'professional', 'session_phases': ['analysis'], **blob}
    with patch.dict(app.config, AUTH_DISABLED=False), \
         patch('app.services.sso_service.validate_sso_token', return_value=blob):
        with client.session_transaction() as s:
            s['sso_token'] = 't'
        html = client.get('/requests').get_data(as_text=True)
    assert {sr for sr in ('sr-a', 'sr-b') if sr in html} == seen


# ── login redirect and state ─────────────────────────────────────────────

def _login_and_return(app, client, next_url):
    with patch.dict(app.config, AUTH_DISABLED=False), \
         patch('app.web.auth.validate_sso_token',
               return_value={'is_su_admin': True}):
        client.get('/auth/login', query_string={'next': next_url})
        with client.session_transaction() as s:
            state = s['sso_state']
        r = client.get('/auth/callback',
                       query_string={'token': 't', 'state': state})
    return r.headers['Location']


@pytest.mark.parametrize('bad', [
    'https://evil.example', '//evil.example', '/\\evil.example',
    '/\t/evil.example', 'javascript:alert(1)', 'requests', ''])
def test_open_redirect_is_refused(app, client, bad):
    target = urlsplit(_login_and_return(app, client, bad))
    assert target.netloc in ('', 'localhost') and target.path == '/'


def test_local_next_is_kept(app, client):
    assert _login_and_return(app, client, '/requests?page=2').endswith(
        '/requests?page=2')


@pytest.mark.parametrize('query', [{'token': 't'}, {'token': 't', 'state': ''}])
def test_empty_state_on_both_sides_is_refused(app, client, query):
    with patch.dict(app.config, AUTH_DISABLED=False), \
         patch('app.web.auth.validate_sso_token') as validate:
        r = client.get('/auth/callback', query_string=query)
    assert '/auth/login' in r.headers['Location']
    validate.assert_not_called()


# ── startup secret, proxy, eps headers ───────────────────────────────────

@pytest.mark.parametrize('key', ['', 'change-me', 'change-me-strong-random'])
def test_public_secret_key_is_refused(monkeypatch, key):
    monkeypatch.delenv('FLASK_ENV', raising=False)
    monkeypatch.delenv('FLASK_DEBUG', raising=False)

    class Production(TestConfig):
        TESTING = False
        SECRET_KEY = key

    with pytest.raises(RuntimeError, match='FLASK_SECRET_KEY'):
        create_app(config_class=Production)


def test_forwarded_client_address_and_scheme_are_used(app):
    from werkzeug.middleware.proxy_fix import ProxyFix
    assert isinstance(app.wsgi_app, ProxyFix)
    assert (app.wsgi_app.x_for, app.wsgi_app.x_proto) == (1, 1)


def test_gateway_key_is_not_sent_to_eps(app):
    with patch.dict(app.config, GATEWAY_PDHC_SERVICE_KEY='gw-test',
                    IPS_BASE_URL='http://eps', IPS_API_KEY='eps-test'), \
         patch('requests.get', return_value=_resp(payload={'items': []})) as get:
        with app.app_context():
            ips_client.get_active_blocks('p', use_cache=False)
    headers = get.call_args.kwargs['headers']
    assert headers['Authorization'] == 'ApiKey eps-test'
    assert 'X-Service-Key' not in headers
