# ruff: noqa: S101 - pytest asserts
"""T-0017 — a provider's QuestionnaireResponse is held to the contract's
return_scope. The real route and the real forwarder run; only outbound HTTP is
faked. Synthetic data only."""
import uuid

import pytest

from app.models import AuditLog, CdrDeliveryLog
from app.services import cdr_forwarder
from tests.test_clinical_note_t0012 import (APP, NOTE, OTHER_CONCEPT, PATIENT,
                                            PROVIDER, SR, TX2, UNIT, qr_item,
                                            world)  # noqa: F401 - fixture

IN_SCOPE = OTHER_CONCEPT
OUT = str(uuid.uuid4())
TEXT = 'Synthetic question wording'
ANSWER = 'Synthetic answer wording'


def item(link_id, code=None, **answer):
    i = {'linkId': link_id, 'text': TEXT,
         'answer': [answer or {'valueString': ANSWER}]}
    if code is not None:
        i['code'] = [{'code': code}]
    return i


def send(client, *items, status='completed', **body):
    return client.post(f'/api/v1/provider/report/{SR}', headers=PROVIDER, json={
        'grant_token': 'grant', 'status': status, **body, 'report_payload': {
            'resourceType': 'QuestionnaireResponse', 'item': list(items)}})


def rejections():
    return AuditLog.query.filter_by(event_type='report.rejected').all()


def assert_refused(r, *concepts):
    body = r.get_json()
    assert (r.status_code, body['code']) == (403, 'SCOPE_VIOLATION'), body
    assert [d['concept_guid'] for d in body['details']] == list(concepts)
    assert CdrDeliveryLog.query.count() == 0
    (audit,) = rejections()
    assert audit.payload_snapshot['rejection_code'] == 'SCOPE_VIOLATION'
    assert audit.data_subject_guid == PATIENT
    for c in concepts:
        assert str(c) in audit.payload_snapshot['detail']
    for words in (TEXT, ANSWER):
        assert words not in str(body) + str(audit.payload_snapshot)


@pytest.fixture(autouse=True)
def scoped(world):  # noqa: F811
    world.permitted = [IN_SCOPE]
    return world


def forwarded(app, world):  # noqa: F811
    cdr_forwarder.run_forwarding_cycle(app)
    return [p['clinical_context']['link_id'] for p in world.ingested]


# ── coded answers ───────────────────────────────────────────────────────

def test_a_concept_in_scope_is_stored_and_forwarded(client, app, scoped):
    r = send(client, item('q1', IN_SCOPE, valueInteger=72))
    assert r.status_code == 202, r.get_json()
    assert r.get_json()['items_not_forwarded'] == 0
    assert forwarded(app, scoped) == ['q1'] and not rejections()


def test_a_concept_outside_the_scope_is_refused(client):
    r = send(client, item('q1', OUT))
    assert_refused(r, OUT)
    assert r.get_json()['details'] == [{
        'linkId': 'q1', 'code': 'SCOPE_VIOLATION', 'concept_guid': OUT,
        'message': 'Concept not in contract return scope'}]


def test_one_refused_item_refuses_the_report_and_every_one_is_named(client):
    other = str(uuid.uuid4())
    assert_refused(send(client, item('q1', IN_SCOPE), item('q2', OUT),
                        item('q3'), item('q4', other)), OUT, other)


@pytest.mark.parametrize('wrap', [
    lambda i: {'linkId': 'g', 'item': [i]},
    lambda i: {'linkId': 'p', 'answer': [{'valueBoolean': True, 'item': [i]}]}],
    ids=['group', 'under-an-answer'])
def test_nested_items_are_checked(client, wrap):
    assert_refused(send(client, wrap(item('q', OUT))), OUT)


@pytest.mark.parametrize('code', ['8480-6', 'PDHC-123', 7, ['x']])
def test_a_code_that_is_not_a_permitted_concept_guid_is_refused(client, code):
    assert_refused(send(client, item('q1', code)), code)


def test_an_answer_type_that_cannot_be_extracted_is_still_checked(client):
    """It would become no row, but the stored questionnaire would hold it."""
    assert_refused(send(client, item('q1', OUT, valueAttachment={'title': 'x'})), OUT)


def test_a_scope_that_names_nothing_to_return_permits_nothing(client, scoped):
    scoped.permitted = []
    assert_refused(send(client, item('q1', IN_SCOPE)), IN_SCOPE)


def test_a_contract_without_a_scope_still_permits_other_concepts(client, app, scoped):
    scoped.scope_defined, scoped.permitted = False, []
    assert send(client, item('q1', OUT)).status_code == 202
    assert forwarded(app, scoped) == ['q1']


def test_a_refused_report_can_be_sent_again_once_the_contract_allows_it(
        client, db, scoped):
    from app.models import GuidResolutionCache
    assert send(client, item('q1', OUT)).status_code == 403
    scoped.permitted = [OUT]
    GuidResolutionCache.query.filter_by(source_type='contract_scope').delete()
    db.session.commit()
    assert send(client, item('q1', OUT)).get_json()['action'] == 'created'


def test_a_note_and_another_concept_are_both_named(client):
    assert_refused(send(client, *qr_item()['item'], item('q2', OUT)), NOTE, OUT)


def test_a_permitted_note_does_not_open_for_other_concepts(client, scoped):
    scoped.permitted = [NOTE]
    assert_refused(send(client, *qr_item()['item'], item('q2', OUT)), OUT)


# ── answers without a concept code ──────────────────────────────────────

@pytest.mark.parametrize('link_id', ['q1', TX2, OUT],
                         ids=['plain', 'transaction', 'guid'])
@pytest.mark.parametrize('code', [None, ''])
def test_an_uncoded_answer_is_stored_but_never_forwarded(
        client, app, scoped, link_id, code):
    r = send(client, item(link_id, code), item('q2', IN_SCOPE, valueInteger=1))
    assert r.status_code == 202, r.get_json()
    assert (r.get_json()['items_extracted'],
            r.get_json()['items_not_forwarded']) == (2, 1)
    assert forwarded(app, scoped) == ['q2']
    audit = AuditLog.query.filter_by(event_type='report.received').one()
    assert audit.payload_snapshot['items_not_forwarded'] == 1


@pytest.mark.parametrize('code', [['x'], [None], None],
                         ids=['string', 'null-entry', 'null'])
def test_a_malformed_code_is_an_uncoded_answer(client, code):
    r = send(client, {**item('q1'), 'code': code})
    assert r.status_code == 202, r.get_json()
    assert r.get_json()['items_not_forwarded'] == 1


# ── EPS review answers (#1043) ──────────────────────────────────────────

@pytest.fixture
def review(scoped):
    scoped.pat_scopes = 'read,write,patient_generated'
    return scoped


def test_uncoded_review_answers_pass_a_scoped_contract(client, app, review):
    r = send(client, item('allergy.status'), review_required=True)
    assert r.status_code == 202, r.get_json()
    assert r.get_json()['items_not_forwarded'] == 0
    assert forwarded(app, review) == ['allergy.status']


@pytest.mark.parametrize('bad', [
    item('allergy.status', OUT), item(OUT), item(OUT.replace('-', '').upper()),
    item(f" {OUT.replace('-', '')}  ")],
    ids=['code', 'guid-linkid', 'guid-linkid-respelled', 'guid-linkid-padded'])
def test_the_review_flag_is_no_way_round_the_contract(client, review, bad):
    concept = bad['code'][0]['code'] if 'code' in bad else bad['linkId']
    assert_refused(send(client, bad, review_required=True), concept)


def test_a_review_answer_keyed_by_a_permitted_concept_passes(client, app, review):
    assert send(client, item(IN_SCOPE), review_required=True).status_code == 202
    assert forwarded(app, review) == [IN_SCOPE]


# ── what is deliberately not enforced ───────────────────────────────────

def test_a_completed_form_need_not_hold_the_obligatory_concepts(
        client, scoped, monkeypatch):
    from app.services.contract_scope import ContractScopeResult
    monkeypatch.setattr(ContractScopeResult, 'obligatory_guids', {IN_SCOPE})
    assert send(client, item('q1')).status_code == 202


def test_the_patient_channel_is_unchanged(client):
    r = client.post(f'/api/v1/patient-tasks/{SR}/report', headers=APP, json={
        'patient_guid': PATIENT, 'care_unit_guid': UNIT, 'status': 'completed',
        'report_payload': {'questionnaire_response': {'item': [item('q1', OUT)]}}})
    assert r.status_code in (201, 202), r.get_json()
