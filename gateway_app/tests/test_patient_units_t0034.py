# ruff: noqa: S101 - pytest asserts
"""T-0034 — a unit the patient's form states on a measurement is never replaced
with the order's. The real route and the real forwarder run; only outbound HTTP
is faked. Synthetic data only."""
import pytest

from app.models import CdrDeliveryLog
from app.services import cdr_forwarder
from app.services.fhir_observation_builder import UNIT_SYSTEM
from tests.test_clinical_note_t0012 import (APP, NOTE, PATIENT, SR, TX, TX2,
                                            UNIT, world)  # noqa: F401 - fixture


@pytest.fixture(autouse=True)
def order(world):  # noqa: F811
    world.ctx['transactions'][0].update(unit='mmol/L', unit_display='mmol/L')
    world.ctx['transactions'][1].update(unit='/min', unit_display='slag/min')
    return world


def send(client, answer, link_id=TX2, **item):
    r = client.post(f'/api/v1/patient-tasks/{SR}/report', headers=APP, json={
        'patient_guid': PATIENT, 'care_unit_guid': UNIT, 'status': 'completed',
        'report_payload': {'questionnaire_response': {'item': [
            {'linkId': link_id, 'text': 'Synthetic', 'answer': [answer], **item}]}}})
    assert r.status_code == 201, r.get_json()


def row(link_id):
    return CdrDeliveryLog.query.filter_by(
        transaction_guid=link_id).one().fhir_observation_json


def forwarded(app, world):  # noqa: F811
    assert cdr_forwarder.run_forwarding_cycle(app) == 1
    return world.ingested[0]


def quantity(app, world):  # noqa: F811
    q = forwarded(app, world)['fhir_resource']['valueQuantity']
    return q['value'], q.get('unit'), q.get('code')


@pytest.mark.parametrize('stated,unit,code', [
    ({'unit': 'slag/s', 'code': '/s'}, 'slag/s', '/s'),
    ({'unit': '/s'}, '/s', '/s'),
    ({'code': '/s'}, '/s', '/s')], ids=['both', 'unit', 'code'])
def test_a_unit_the_patient_states_is_never_replaced(
        client, app, order, stated, unit, code):
    send(client, {'valueQuantity': {'value': 72, **stated}})
    assert quantity(app, order) == (72.0, unit, code)


# What a sender may state on the order's `/min` (label `slag/min`), and the
# (unit, code) that must reach the CDR. patientapp sends `unit` alone.
@pytest.mark.parametrize('stated,unit,code', [
    ({'unit': 'slag/min'}, 'slag/min', '/min'),
    ({'unit': '/min'}, 'slag/min', '/min'),
    ({'code': '/min'}, 'slag/min', '/min'),
    ({'unit': '/s'}, '/s', '/s')],
    ids=['order-label', 'order-code-as-unit', 'order-code', 'other-unit'])
def test_half_a_unit_is_completed_from_the_order_only_when_it_is_the_orders(
        client, app, order, stated, unit, code):
    send(client, {'valueQuantity': {'value': 72, **stated}})
    sent = forwarded(app, order)
    assert sent['fhir_resource']['valueQuantity'] == {
        'value': 72.0, 'unit': unit, 'code': code, 'system': UNIT_SYSTEM}
    assert sent['observation']['unit'] == code


def test_a_stated_unit_is_kept_on_an_item_that_is_no_transaction(client, app, order):
    send(client, {'valueQuantity': {'value': 72, 'unit': '/s'}}, 'q1')
    assert quantity(app, order) == (72.0, '/s', '/s')


@pytest.mark.parametrize('answer', [
    {'valueDecimal': 72.0}, {'valueInteger': 72}, {'valueQuantity': {'value': 72}},
    {'valueQuantity': {'value': 72, 'unit': '', 'code': None}}],
    ids=['decimal', 'integer', 'quantity', 'quantity-empty-unit'])
def test_a_measurement_without_a_unit_gets_the_orders(client, app, order, answer):
    send(client, answer)
    assert quantity(app, order) == (72.0, 'slag/min', '/min')


@pytest.mark.parametrize('answer', [
    {'valueString': 'Synthetic'}, {'valueBoolean': True},
    {'valueDate': '2027-01-01'}, {'valueCoding': {'code': '5', 'display': '5'}}],
    ids=lambda a: next(iter(a)))
def test_an_answer_that_is_not_a_number_gets_no_unit(client, answer):
    send(client, answer)
    assert not {'unit', 'unit_display'} & set(row(TX2))


@pytest.mark.parametrize('link_id,item', [
    (TX, {}), (TX, {'code': [{'code': NOTE}]}), (TX2, {'code': [{'code': NOTE}]})],
    ids=['by-transaction', 'by-both', 'by-code-on-a-measurement'])
def test_a_clinical_note_never_gets_a_unit(client, app, order, link_id, item):
    send(client, {'valueString': 'Synthetic note'}, link_id, **item)
    doc = row(link_id)
    assert not doc.get('unit') and not doc.get('unit_display')
    sent = forwarded(app, order)
    assert sent['observation']['unit'] is None
    assert 'valueQuantity' not in sent['fhir_resource']
    assert 'mmol/L' not in str(sent) and 'slag/min' not in str(sent)
