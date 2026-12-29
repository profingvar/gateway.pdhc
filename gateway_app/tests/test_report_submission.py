"""Tests — Report submission endpoint (reformed validation chain).

All upstream services (request.pdhc PAT, request.pdhc grant, request.pdhc SR context,
contract.pdhc scope) are mocked. Tests verify the full chain including:
- Minimal payload (no org_guid/contract_guid in body)
- Backward compat (org_guid/contract_guid cross-checked if provided)
- Grant delegation to request.pdhc
- SR context lookup + patient cross-check
- Contract scope enforcement
- Observation enrichment from SR context
- Obligatory concept enforcement on completed status
"""
import pytest
from unittest.mock import patch, MagicMock


# ── Mock helpers ────────────────────────────────────────────────────

def _mock_pat_ok(*args, **kwargs):
    class Resp:
        status_code = 200
        def json(self):
            return {
                'provider_org_guid': 'org-aaa',
                'contract_guid': 'contract-bbb',
                'scopes': 'read,write',
                'delivery_mode': 'poll',
            }
    return Resp()


def _mock_pat_read_only(*args, **kwargs):
    class Resp:
        status_code = 200
        def json(self):
            return {
                'provider_org_guid': 'org-aaa',
                'contract_guid': 'contract-bbb',
                'scopes': 'read',
                'delivery_mode': 'poll',
            }
    return Resp()


def _mock_grant_valid(*args, **kwargs):
    resp = MagicMock()
    resp.status_code = 200
    resp.json.return_value = {
        'valid': True,
        'contract_guid': 'contract-bbb',
        'grant_type': 'standard',
        'uses_remaining': None,
    }
    return resp


def _mock_grant_invalid(*args, **kwargs):
    resp = MagicMock()
    resp.status_code = 200
    resp.json.return_value = {
        'valid': False,
        'error': 'Invalid grant token',
    }
    return resp


def _mock_sr_context(*args, **kwargs):
    resp = MagicMock()
    resp.status_code = 200
    resp.json.return_value = {
        'service_request_guid': args[0].split('/')[-2] if args else 'sr-111',
        'status': 'active',
        'patient_guid': 'patient-222',
        'contract_guid': 'contract-bbb',
        'requesting_org_guid': 'org-requester',
        'transactions': [
            {
                'transaction_guid': 'tx-001',
                'concept_guid': 'concept-001',
                'concept_name': 'Spirometri',
                'unit': 'percent',
                'unit_display': '% predicted',
                'range_min': 70.0,
                'range_max': 120.0,
                'requirement_type': 'required',
            },
            {
                'transaction_guid': 'tx-002',
                'concept_guid': 'concept-002',
                'concept_name': 'Blodtryck',
                'unit': 'mmHg',
                'unit_display': 'mmHg',
                'range_min': None,
                'range_max': None,
                'requirement_type': 'optional',
            },
        ],
        'goals': [],
    }
    return resp


def _sr_context_with(*extra_tx):
    """The SR context plus transactions cloned from tx-001 (concept-001), for
    tests that need several distinct transaction guids."""
    def _mock(*args, **kwargs):
        resp = _mock_sr_context(*args, **kwargs)
        data = resp.json.return_value
        data['transactions'] += [
            {**data['transactions'][0], 'transaction_guid': t} for t in extra_tx]
        return resp
    return _mock


def _mock_scope_ok(*args, **kwargs):
    resp = MagicMock()
    resp.status_code = 200
    resp.json.return_value = {
        'contract_guid': 'contract-bbb',
        'status': 'active',
        'scope_defined': True,
        'period': None,
        'request_scope': [],
        'return_scope': {
            'obligatory_return': ['concept-001'],
            'optional_return': ['concept-002'],
        },
    }
    return resp


def _mock_scope_no_scope(*args, **kwargs):
    resp = MagicMock()
    resp.status_code = 200
    resp.json.return_value = {
        'contract_guid': 'contract-bbb',
        'status': 'active',
        'scope_defined': False,
        'period': None,
        'request_scope': [],
        'return_scope': {},
    }
    return resp


def _mock_scope_revoked(*args, **kwargs):
    resp = MagicMock()
    resp.status_code = 200
    resp.json.return_value = {
        'contract_guid': 'contract-bbb',
        'status': 'revoked',
        'scope_defined': True,
        'period': None,
        'request_scope': [],
        'return_scope': {},
    }
    return resp


def _patch_all_upstreams(pat_mock=_mock_pat_ok, grant_mock=_mock_grant_valid,
                         sr_context_mock=_mock_sr_context,
                         scope_mock=_mock_scope_ok):
    """Patch all upstream HTTP calls."""
    def _route_post(url, **kwargs):
        if 'validate-token' in url:
            return pat_mock(url, **kwargs)
        elif 'grant/validate' in url:
            return grant_mock(url, **kwargs)
        raise ValueError(f'Unexpected POST to {url}')

    def _route_get(url, **kwargs):
        if '/context' in url:
            return sr_context_mock(url, **kwargs)
        elif '/scope' in url:
            return scope_mock(url, **kwargs)
        raise ValueError(f'Unexpected GET to {url}')

    return (
        patch('app.services.pat_validation.http_requests.post', side_effect=_route_post),
        patch('app.services.grant_validation.http_requests.post', side_effect=_route_post),
        patch('app.services.sr_context.http_requests.get', side_effect=_route_get),
        patch('app.services.contract_scope.http_requests.get', side_effect=_route_get),
    )


def _make_minimal_body():
    """Minimal payload — no org_guid, no contract_guid."""
    return {
        'patient_guid': 'patient-222',
        'grant_token': 'valid-grant-token',
        'status': 'completed',
        'report_payload': {
            'observations': [
                {
                    'transaction_guid': 'tx-001',
                    'concept_guid': 'concept-001',
                    'value': 72,
                    'response_type': 'numeric',
                },
                {
                    'transaction_guid': 'tx-002',
                    'concept_guid': 'concept-002',
                    'value': 'normal',
                    'response_type': 'categorical',
                },
            ],
        },
    }


def _make_backward_compat_body():
    """Full payload with the LEGACY `organisation_guid` wire alias
    (canonical key is `provider_org_guid`; old providers still send
    the old name and the gateway accepts both — #294 / #301)."""
    body = _make_minimal_body()
    body['organisation_guid'] = 'org-aaa'
    body['contract_guid'] = 'contract-bbb'
    return body


# ── Tests ───────────────────────────────────────────────────────────

class TestMinimalPayload:

    def test_valid_minimal_submission(self, client, app, db):
        body = _make_minimal_body()
        patches = _patch_all_upstreams()
        with patches[0], patches[1], patches[2], patches[3]:
            resp = client.post(
                '/api/v1/provider/report/sr-111',
                json=body,
                headers={'X-Provider-Token': 'valid-token'},
            )
        assert resp.status_code == 202
        data = resp.get_json()
        assert data['status'] == 'accepted'
        assert data['observations_stored'] == 2
        assert data['action'] == 'created'

    def test_backward_compat_body(self, client, app, db):
        body = _make_backward_compat_body()
        patches = _patch_all_upstreams()
        with patches[0], patches[1], patches[2], patches[3]:
            resp = client.post(
                '/api/v1/provider/report/sr-111',
                json=body,
                headers={'X-Provider-Token': 'valid-token'},
            )
        assert resp.status_code == 202

    def test_idempotent_submission(self, client, app, db):
        body = _make_minimal_body()
        body['report_payload']['observations'][0]['value'] = 999  # unique
        patches = _patch_all_upstreams()
        with patches[0], patches[1], patches[2], patches[3]:
            resp1 = client.post(
                '/api/v1/provider/report/sr-idem-new',
                json=body,
                headers={'X-Provider-Token': 'valid-token'},
            )
            resp2 = client.post(
                '/api/v1/provider/report/sr-idem-new',
                json=body,
                headers={'X-Provider-Token': 'valid-token'},
            )
        assert resp1.status_code == 202
        assert resp2.status_code == 202
        assert resp2.get_json()['action'] == 'duplicate_ignored'


class TestPerObservationIdempotency:
    """Ticket #148 — per-observation dedup at (patient, tx, recorded_at).
    A batch that re-submits some obs and adds new ones should store only
    the new ones and report the rest as duplicate_ignored.
    """

    def _body(self, obs_list):
        return {
            'patient_guid': 'patient-222',
            'grant_token': 'valid-grant-token',
            'status': 'in-progress',
            'report_payload': {'observations': obs_list},
        }

    def _obs(self, tx, value, recorded_at, concept='concept-001'):
        return {
            'transaction_guid': tx,
            'concept_guid': concept,
            'value': value,
            'response_type': 'numeric',
            'recorded_at': recorded_at,
        }

    def test_repost_same_obs_then_add_new_one_stores_only_the_new(self, client, app, db):
        patches = _patch_all_upstreams(sr_context_mock=_sr_context_with(
            'tx-A', 'tx-X', 'tx-Y', 'tx-Z', 'tx-ssot-1'))
        sr = 'sr-idem-per-obs-1'
        first = self._body([self._obs('tx-A', 80, '2026-05-28T10:00:00Z')])
        # second batch: same first obs (same patient/tx/recorded_at) PLUS a new one
        second = self._body([
            self._obs('tx-A', 80, '2026-05-28T10:00:00Z'),
            self._obs('tx-A', 95, '2026-05-28T11:00:00Z'),  # new recorded_at
        ])
        with patches[0], patches[1], patches[2], patches[3]:
            r1 = client.post(f'/api/v1/provider/report/{sr}', json=first,
                             headers={'X-Provider-Token': 'valid-token'})
            r2 = client.post(f'/api/v1/provider/report/{sr}', json=second,
                             headers={'X-Provider-Token': 'valid-token'})
        assert r1.status_code == 202
        assert r1.get_json()['action'] == 'created'
        assert r2.status_code == 202
        d = r2.get_json()
        # The first obs was duplicate; the second was new → partial.
        assert d['action'] == 'partial'
        assert d['observations_stored'] == 1
        assert len(d['observations_ignored']) == 1
        assert d['observations_ignored'][0]['reason'] == 'duplicate_prior_submission'

    def test_full_dupe_at_obs_level_returns_duplicate_ignored(self, client, app, db):
        # batch fast-path catches this too, but the per-obs path is the
        # backstop if payload_hash differs by some non-meaningful field.
        patches = _patch_all_upstreams(sr_context_mock=_sr_context_with(
            'tx-A', 'tx-X', 'tx-Y', 'tx-Z', 'tx-ssot-1'))
        sr = 'sr-idem-per-obs-2'
        body = self._body([self._obs('tx-X', 7, '2026-05-28T12:00:00Z')])
        with patches[0], patches[1], patches[2], patches[3]:
            r1 = client.post(f'/api/v1/provider/report/{sr}', json=body,
                             headers={'X-Provider-Token': 'valid-token'})
            r2 = client.post(f'/api/v1/provider/report/{sr}', json=body,
                             headers={'X-Provider-Token': 'valid-token'})
        assert r2.get_json()['action'] == 'duplicate_ignored'

    def test_intra_batch_duplicates_collapsed(self, client, app, db):
        patches = _patch_all_upstreams(sr_context_mock=_sr_context_with(
            'tx-A', 'tx-X', 'tx-Y', 'tx-Z', 'tx-ssot-1'))
        sr = 'sr-idem-per-obs-3'
        body = self._body([
            self._obs('tx-Y', 1, '2026-05-28T13:00:00Z'),
            self._obs('tx-Y', 1, '2026-05-28T13:00:00Z'),  # same key
            self._obs('tx-Y', 2, '2026-05-28T14:00:00Z'),
        ])
        with patches[0], patches[1], patches[2], patches[3]:
            r = client.post(f'/api/v1/provider/report/{sr}', json=body,
                            headers={'X-Provider-Token': 'valid-token'})
        d = r.get_json()
        assert d['action'] == 'partial'
        assert d['observations_stored'] == 2  # one dupe collapsed
        assert any(i['reason'] == 'duplicate_in_batch'
                   for i in d['observations_ignored'])

    def test_recorded_at_missing_no_per_obs_dedup(self, client, app, db):
        # Without recorded_at the dedup_key is NULL — fall back to
        # legacy behaviour: both copies stored, batch fast-path can still
        # catch a literal-identical re-POST.
        patches = _patch_all_upstreams(sr_context_mock=_sr_context_with(
            'tx-A', 'tx-X', 'tx-Y', 'tx-Z', 'tx-ssot-1'))
        sr = 'sr-idem-per-obs-4'
        body = self._body([
            {'transaction_guid': 'tx-Z', 'concept_guid': 'concept-001',
             'value': 50, 'response_type': 'numeric'},
        ])
        with patches[0], patches[1], patches[2], patches[3]:
            r = client.post(f'/api/v1/provider/report/{sr}', json=body,
                            headers={'X-Provider-Token': 'valid-token'})
        assert r.get_json()['action'] == 'created'
        # Re-post with a slightly different non-dedup field — fast-path
        # wouldn't catch this, and we shouldn't dedup at obs level either
        # (recorded_at missing → no dedup_key).
        body['report_payload']['observations'][0]['notes'] = 'differ'
        with patches[0], patches[1], patches[2], patches[3]:
            r2 = client.post(f'/api/v1/provider/report/{sr}', json=body,
                             headers={'X-Provider-Token': 'valid-token'})
        d = r2.get_json()
        assert d['action'] == 'created'
        assert d['observations_stored'] == 1


class TestOrgCrossCheck:

    def test_wrong_org_in_body(self, client, app, db):
        # Uses LEGACY wire alias `organisation_guid` to exercise the
        # back-compat read path; production callers should send
        # `provider_org_guid` (#294 / #301).
        body = _make_minimal_body()
        body['organisation_guid'] = 'wrong-org'
        patches = _patch_all_upstreams()
        with patches[0], patches[1], patches[2], patches[3]:
            resp = client.post(
                '/api/v1/provider/report/sr-111',
                json=body,
                headers={'X-Provider-Token': 'valid-token'},
            )
        assert resp.status_code == 403
        assert resp.get_json()['code'] == 'ORG_MISMATCH'

    def test_wrong_org_in_body_canonical_key(self, client, app, db):
        # #294 / #301: same cross-check via the canonical wire key
        # `provider_org_guid`.
        body = _make_minimal_body()
        body['provider_org_guid'] = 'wrong-org'
        patches = _patch_all_upstreams()
        with patches[0], patches[1], patches[2], patches[3]:
            resp = client.post(
                '/api/v1/provider/report/sr-111',
                json=body,
                headers={'X-Provider-Token': 'valid-token'},
            )
        assert resp.status_code == 403
        assert resp.get_json()['code'] == 'ORG_MISMATCH'


class TestContractCrossCheck:

    def test_wrong_contract_in_body(self, client, app, db):
        body = _make_minimal_body()
        body['contract_guid'] = 'wrong-contract'
        patches = _patch_all_upstreams()
        with patches[0], patches[1], patches[2], patches[3]:
            resp = client.post(
                '/api/v1/provider/report/sr-111',
                json=body,
                headers={'X-Provider-Token': 'valid-token'},
            )
        assert resp.status_code == 403
        assert resp.get_json()['code'] == 'CONTRACT_MISMATCH'


class TestGrantValidation:

    def test_forged_grant_token(self, client, db):
        body = _make_minimal_body()
        patches = _patch_all_upstreams(grant_mock=_mock_grant_invalid)
        with patches[0], patches[1], patches[2], patches[3]:
            resp = client.post(
                '/api/v1/provider/report/sr-111',
                json=body,
                headers={'X-Provider-Token': 'valid-token'},
            )
        assert resp.status_code == 403
        assert resp.get_json()['code'] == 'GRANT_TOKEN_INVALID'

    def test_missing_grant_token(self, client, db):
        body = _make_minimal_body()
        del body['grant_token']
        patches = _patch_all_upstreams()
        with patches[0], patches[1], patches[2], patches[3]:
            resp = client.post(
                '/api/v1/provider/report/sr-111',
                json=body,
                headers={'X-Provider-Token': 'valid-token'},
            )
        assert resp.status_code == 400
        assert resp.get_json()['code'] == 'COMPOSITE_KEY_INCOMPLETE'


class TestPatientCrossCheck:

    def test_wrong_patient(self, client, app, db):
        body = _make_minimal_body()
        body['patient_guid'] = 'wrong-patient'
        patches = _patch_all_upstreams()
        with patches[0], patches[1], patches[2], patches[3]:
            resp = client.post(
                '/api/v1/provider/report/sr-111',
                json=body,
                headers={'X-Provider-Token': 'valid-token'},
            )
        assert resp.status_code == 403
        assert resp.get_json()['code'] == 'PATIENT_MISMATCH'


class TestContractScope:

    def test_out_of_scope_concept_partially_dropped(self, client, app, db):
        """Partial acceptance: an observation whose AUTHORITATIVE concept
        (derived from SR context) is not in the contract return scope is
        DROPPED and reported, while the in-scope observations still store —
        instead of the whole batch being rejected with 403.

        Here tx-002 resolves to concept-999 (out of scope) and is dropped;
        tx-001 -> concept-001 (obligatory, in scope) is kept and stored, so
        the completed-status obligatory check is also satisfied.
        """
        def _sr_ctx_oos(*args, **kwargs):
            resp = _mock_sr_context(*args, **kwargs)
            data = resp.json.return_value
            data['transactions'][1]['concept_guid'] = 'concept-999'
            return resp

        body = _make_minimal_body()
        patches = _patch_all_upstreams(sr_context_mock=_sr_ctx_oos)
        with patches[0], patches[1], patches[2], patches[3]:
            resp = client.post(
                '/api/v1/provider/report/sr-scope-test',
                json=body,
                headers={'X-Provider-Token': 'valid-token'},
            )
        assert resp.status_code == 202
        data = resp.get_json()
        assert data['action'] == 'partial'
        assert data['observations_stored'] >= 1
        rejected = data.get('observations_rejected') or []
        assert any(r.get('concept_guid') == 'concept-999' for r in rejected)

    def test_all_concepts_out_of_scope_still_rejected(self, client, app, db):
        """Degenerate case: if EVERY observation is out of scope there is
        nothing to accept, so the request still fails with SCOPE_VIOLATION."""
        def _sr_ctx_all_oos(*args, **kwargs):
            resp = _mock_sr_context(*args, **kwargs)
            data = resp.json.return_value
            for tx in data['transactions']:
                tx['concept_guid'] = 'concept-999'
            return resp

        body = _make_minimal_body()
        body['status'] = 'in-progress'  # avoid the obligatory-on-completed path
        patches = _patch_all_upstreams(sr_context_mock=_sr_ctx_all_oos)
        with patches[0], patches[1], patches[2], patches[3]:
            resp = client.post(
                '/api/v1/provider/report/sr-scope-test',
                json=body,
                headers={'X-Provider-Token': 'valid-token'},
            )
        assert resp.status_code == 403
        assert resp.get_json()['code'] == 'SCOPE_VIOLATION'

    def test_provider_supplied_concept_is_ignored(self, client, app, db):
        """Security property (#29): a provider CANNOT influence the concept —
        gateway overwrites concept_guid from the authoritative SR context. A
        provider sending an out-of-scope concept_guid therefore does NOT cause a
        SCOPE_VIOLATION; the transaction's real (in-scope) concept is stored."""
        body = _make_minimal_body()
        body['report_payload']['observations'][1]['concept_guid'] = 'concept-999'
        patches = _patch_all_upstreams()  # SR context maps tx-002 -> concept-002
        with patches[0], patches[1], patches[2], patches[3]:
            resp = client.post(
                '/api/v1/provider/report/sr-scope-test',
                json=body,
                headers={'X-Provider-Token': 'valid-token'},
            )
        assert resp.status_code == 202  # accepted; provider concept discarded

    def test_missing_obligatory_on_completed(self, client, app, db):
        body = _make_minimal_body()
        # Only submit concept-002 (optional), missing concept-001 (obligatory)
        body['report_payload']['observations'] = [
            {
                'transaction_guid': 'tx-002',
                'concept_guid': 'concept-002',
                'value': 'normal',
                'response_type': 'categorical',
            },
        ]
        patches = _patch_all_upstreams()
        with patches[0], patches[1], patches[2], patches[3]:
            resp = client.post(
                '/api/v1/provider/report/sr-oblig-test',
                json=body,
                headers={'X-Provider-Token': 'valid-token'},
            )
        assert resp.status_code == 403
        assert resp.get_json()['code'] == 'SCOPE_VIOLATION'

    def test_missing_obligatory_ok_on_in_progress(self, client, app, db):
        body = _make_minimal_body()
        body['status'] = 'in-progress'
        body['report_payload']['observations'] = [
            {
                'transaction_guid': 'tx-002',
                'concept_guid': 'concept-002',
                'value': 'normal',
                'response_type': 'categorical',
            },
        ]
        patches = _patch_all_upstreams()
        with patches[0], patches[1], patches[2], patches[3]:
            resp = client.post(
                '/api/v1/provider/report/sr-progress-test',
                json=body,
                headers={'X-Provider-Token': 'valid-token'},
            )
        assert resp.status_code == 202

    def test_revoked_contract_rejected(self, client, app, db):
        body = _make_minimal_body()
        patches = _patch_all_upstreams(scope_mock=_mock_scope_revoked)
        with patches[0], patches[1], patches[2], patches[3]:
            resp = client.post(
                '/api/v1/provider/report/sr-revoked-test',
                json=body,
                headers={'X-Provider-Token': 'valid-token'},
            )
        assert resp.status_code == 403
        assert resp.get_json()['code'] == 'CONTRACT_INACTIVE'

    def test_no_scope_allows_all(self, client, app, db):
        body = _make_minimal_body()
        body['report_payload']['observations'][1]['concept_guid'] = 'anything'
        patches = _patch_all_upstreams(scope_mock=_mock_scope_no_scope)
        with patches[0], patches[1], patches[2], patches[3]:
            resp = client.post(
                '/api/v1/provider/report/sr-noscope-test',
                json=body,
                headers={'X-Provider-Token': 'valid-token'},
            )
        assert resp.status_code == 202


class TestObservationEnrichment:

    def test_concept_guid_enriched_from_sr_context(self, client, app, db):
        """Observation without concept_guid gets it from transaction map."""
        body = _make_minimal_body()
        # Remove concept_guid — should be enriched from SR context
        del body['report_payload']['observations'][0]['concept_guid']
        del body['report_payload']['observations'][1]['concept_guid']

        # Use scope_no_scope so the enriched concepts aren't rejected
        patches = _patch_all_upstreams(scope_mock=_mock_scope_no_scope)
        with patches[0], patches[1], patches[2], patches[3]:
            resp = client.post(
                '/api/v1/provider/report/sr-enrich-test',
                json=body,
                headers={'X-Provider-Token': 'valid-token'},
            )
        assert resp.status_code == 202


class TestAuthAndEdgeCases:

    def test_missing_token(self, client, db):
        resp = client.post(
            '/api/v1/provider/report/sr-111',
            json={'anything': True},
        )
        assert resp.status_code == 401

    def test_invalid_token(self, client, db):
        def mock_401(*a, **k):
            class R:
                status_code = 401
                def json(self): return {'message': 'bad token'}
            return R()
        with patch('app.services.pat_validation.http_requests.post', mock_401):
            resp = client.post(
                '/api/v1/provider/report/sr-111',
                json={'anything': True},
                headers={'X-Provider-Token': 'bad-token'},
            )
        assert resp.status_code == 401

    def test_scope_mismatch_read_only(self, client, db):
        with patch('app.services.pat_validation.http_requests.post', _mock_pat_read_only):
            resp = client.post(
                '/api/v1/provider/report/sr-111',
                json={'anything': True},
                headers={'X-Provider-Token': 'read-only-token'},
            )
        assert resp.status_code == 403

    def test_no_json_body(self, client, db):
        patches = _patch_all_upstreams()
        with patches[0], patches[1], patches[2], patches[3]:
            resp = client.post(
                '/api/v1/provider/report/sr-111',
                headers={'X-Provider-Token': 'valid-token'},
                content_type='application/json',
            )
        assert resp.status_code == 400

    def test_missing_report_payload(self, client, app, db):
        body = {
            'patient_guid': 'patient-222',
            'grant_token': 'valid-grant-token',
        }
        patches = _patch_all_upstreams()
        with patches[0], patches[1], patches[2], patches[3]:
            resp = client.post(
                '/api/v1/provider/report/sr-nopayload',
                json=body,
                headers={'X-Provider-Token': 'valid-token'},
            )
        assert resp.status_code == 400

    def test_freeform_payload(self, client, app, db):
        body = {
            'patient_guid': 'patient-222',
            'grant_token': 'valid-grant-token',
            'report_payload': {'custom_data': 'freeform', 'score': 42},
        }
        patches = _patch_all_upstreams(scope_mock=_mock_scope_no_scope)
        with patches[0], patches[1], patches[2], patches[3]:
            resp = client.post(
                '/api/v1/provider/report/sr-free-new',
                json=body,
                headers={'X-Provider-Token': 'valid-token'},
            )
        assert resp.status_code == 202
        assert resp.get_json()['observations_stored'] == 1


class TestObservationValidation:

    def test_invalid_response_type(self, client, app, db):
        body = _make_minimal_body()
        body['report_payload']['observations'] = [{
            'transaction_guid': 'tx',
            'concept_guid': 'concept-001',
            'value': 'x',
            'response_type': 'invalid_type',
        }]
        patches = _patch_all_upstreams()
        with patches[0], patches[1], patches[2], patches[3]:
            resp = client.post(
                '/api/v1/provider/report/sr-vt-new',
                json=body,
                headers={'X-Provider-Token': 'valid-token'},
            )
        assert resp.status_code == 422

    def test_empty_observations_array(self, client, app, db):
        body = _make_minimal_body()
        body['report_payload']['observations'] = []
        patches = _patch_all_upstreams()
        with patches[0], patches[1], patches[2], patches[3]:
            resp = client.post(
                '/api/v1/provider/report/sr-empty-new',
                json=body,
                headers={'X-Provider-Token': 'valid-token'},
            )
        assert resp.status_code == 422


class TestReceiptAck:

    def test_ack_receipt(self, client, db):
        with patch('app.services.pat_validation.http_requests.post', _mock_pat_ok):
            resp = client.post(
                '/api/v1/provider/receipt/sr-ack-test-new/ack',
                headers={'X-Provider-Token': 'valid-token'},
            )
        assert resp.status_code == 200
        assert resp.get_json()['status'] == 'acknowledged'

    def test_ack_missing_token(self, client, db):
        resp = client.post('/api/v1/provider/receipt/sr-ack/ack')
        assert resp.status_code == 401


class TestFeedAuth:

    def test_feed_requires_auth(self, client, db):
        resp = client.get('/api/v1/provider/feed')
        assert resp.status_code == 401

    def test_download_requires_auth(self, client, db):
        resp = client.get('/api/v1/provider/download/sr-111')
        assert resp.status_code == 401


class TestDedupAfterInboundDeleted:
    """Phase 1 SSOT cutover (ticket #280): the dedup queries query
    CdrDeliveryLog, not CdrDeliveryLog. Verify dedup survives
    deletion of the source InboundObservation row — that's the future
    state phase 5 will introduce. Until phase 5 the row stays, so this
    test simulates the future state manually.
    """

    def _body(self):
        return {
            'patient_guid': 'patient-222',
            'grant_token': 'valid-grant-token',
            'status': 'in-progress',
            'report_payload': {
                'observations': [{
                    'transaction_guid': 'tx-ssot-1',
                    'concept_guid': 'concept-001',
                    'value': 42,
                    'response_type': 'numeric',
                    'recorded_at': '2026-06-27T10:00:00Z',
                }],
            },
        }

    def test_batch_dedup_works_from_log_only(self, client, app, db):
        # #296: report_ingestion writes CdrDeliveryLog directly; there
        # is no InboundObservation row. Dedup queries CdrDeliveryLog
        # by (service_request_guid, payload_hash). Verify a second
        # identical POST is short-circuited.
        from app.models import CdrDeliveryLog
        sr = 'sr-ssot-batch-1'
        body = self._body()
        patches = _patch_all_upstreams(sr_context_mock=_sr_context_with(
            'tx-A', 'tx-X', 'tx-Y', 'tx-Z', 'tx-ssot-1'))

        with patches[0], patches[1], patches[2], patches[3]:
            r1 = client.post(f'/api/v1/provider/report/{sr}', json=body,
                             headers={'X-Provider-Token': 'valid-token'})
        assert r1.status_code == 202
        assert r1.get_json()['action'] == 'created'

        with app.app_context():
            log = CdrDeliveryLog.query.filter_by(
                service_request_guid=sr).first()
            assert log is not None
            assert log.payload_hash is not None
            assert log.fhir_observation_json is not None

        with patches[0], patches[1], patches[2], patches[3]:
            r2 = client.post(f'/api/v1/provider/report/{sr}', json=body,
                             headers={'X-Provider-Token': 'valid-token'})
        assert r2.status_code == 202
        d = r2.get_json()
        assert d['action'] == 'duplicate_ignored', d
        assert d['receipt_guid'] is not None

    def test_per_obs_dedup_works_from_log_only(self, client, app, db):
        # #296: per-obs (patient, tx, recorded_at) dedup_key is on the
        # CdrDeliveryLog. A re-POST with the same dedup_key inside a
        # different batch payload still gets caught.
        sr = 'sr-ssot-perobs-1'
        body = self._body()
        patches = _patch_all_upstreams(sr_context_mock=_sr_context_with(
            'tx-A', 'tx-X', 'tx-Y', 'tx-Z', 'tx-ssot-1'))

        with patches[0], patches[1], patches[2], patches[3]:
            r1 = client.post(f'/api/v1/provider/report/{sr}', json=body,
                             headers={'X-Provider-Token': 'valid-token'})
        assert r1.status_code == 202

        body['report_payload']['observations'][0]['notes'] = 'differ'
        with patches[0], patches[1], patches[2], patches[3]:
            r2 = client.post(f'/api/v1/provider/report/{sr}', json=body,
                             headers={'X-Provider-Token': 'valid-token'})
        d = r2.get_json()
        assert d['observations_stored'] == 0, d
        assert any(i['reason'] == 'duplicate_prior_submission'
                   for i in d.get('observations_ignored', [])), d


class TestReceiptLookupSources:
    """SSOT phase 2 (#281): receipt_service's local-record lookup goes
    through CdrDeliveryLog first, then falls back to cdr1 via HTTP.
    Verifies all three branches by inspecting the audit payload.
    """

    def _last_receipt_audit(self, app):
        from app.models import AuditLog
        with app.app_context():
            return (AuditLog.query
                    .filter_by(event_type='receipt.acknowledged')
                    .order_by(AuditLog.created_at.desc())
                    .first())

    def test_ack_local_hit_via_service_request_guid(self, client, app, db):
        """A CdrDeliveryLog row exists for this SR → lookup_source='local'."""
        from app.models import CdrDeliveryLog
        sr = 'sr-receipt-local-1'
        with app.app_context():
            db.session.add(CdrDeliveryLog(
                patient_guid='pat-r1',
                service_request_guid=sr,
                payload_hash='hash-1',
                status='delivered',
            ))
            db.session.commit()
        with patch('app.services.pat_validation.http_requests.post', _mock_pat_ok):
            resp = client.post(
                f'/api/v1/provider/receipt/{sr}/ack',
                headers={'X-Provider-Token': 'valid-token'},
            )
        assert resp.status_code == 200
        audit = self._last_receipt_audit(app)
        assert audit is not None
        assert audit.payload_snapshot['has_local_record'] is True
        assert audit.payload_snapshot['lookup_source'] == 'local'

    def test_ack_cdr1_fallback_hit(self, client, app, db):
        app.config["GATEWAY_PDHC_SERVICE_KEY"] = "test-key"
        app.config["CDR_BASE_URL"] = "http://cdr-test/"
        """No local row → fall back to cdr1; cdr1 returns 200 → lookup_source='cdr1'."""
        class Resp:
            status_code = 200
            def json(self):
                return {'guid': 'cdr-raw-1', 'status': 'stored'}
        with patch('app.services.pat_validation.http_requests.post', _mock_pat_ok), \
             patch('app.services.receipt_service.requests.get',
                   return_value=Resp()):
            resp = client.post(
                '/api/v1/provider/receipt/never-stored-locally/ack',
                headers={'X-Provider-Token': 'valid-token'},
            )
        assert resp.status_code == 200
        audit = self._last_receipt_audit(app)
        assert audit.payload_snapshot['has_local_record'] is True
        assert audit.payload_snapshot['lookup_source'] == 'cdr1'

    def test_ack_cdr1_404_is_miss(self, client, app, db):
        app.config["GATEWAY_PDHC_SERVICE_KEY"] = "test-key"
        app.config["CDR_BASE_URL"] = "http://cdr-test/"
        class Resp:
            status_code = 404
            def json(self):
                return {'error': 'not found'}
        with patch('app.services.pat_validation.http_requests.post', _mock_pat_ok), \
             patch('app.services.receipt_service.requests.get',
                   return_value=Resp()):
            resp = client.post(
                '/api/v1/provider/receipt/totally-unknown/ack',
                headers={'X-Provider-Token': 'valid-token'},
            )
        assert resp.status_code == 200  # ack always succeeds
        audit = self._last_receipt_audit(app)
        assert audit.payload_snapshot['has_local_record'] is False
        assert audit.payload_snapshot['lookup_source'] == 'none'

    def test_ack_cdr1_unreachable_is_graceful_miss(self, client, app, db):
        app.config["GATEWAY_PDHC_SERVICE_KEY"] = "test-key"
        app.config["CDR_BASE_URL"] = "http://cdr-test/"
        from requests import ConnectionError as ReqConnErr
        with patch('app.services.pat_validation.http_requests.post', _mock_pat_ok), \
             patch('app.services.receipt_service.requests.get',
                   side_effect=ReqConnErr('cdr1 down')):
            resp = client.post(
                '/api/v1/provider/receipt/whatever-token/ack',
                headers={'X-Provider-Token': 'valid-token'},
            )
        # Ack must still succeed even though cdr1 is down — graceful
        # failure mode.
        assert resp.status_code == 200
        audit = self._last_receipt_audit(app)
        assert audit.payload_snapshot['has_local_record'] is False
        assert audit.payload_snapshot['lookup_source'] == 'none'
