# ruff: noqa: S101 - pytest asserts
"""T-0029 — a measurement in a provider's QuestionnaireResponse reaches the CDR
with its unit. The real route and the real forwarder run; only outbound HTTP is
faked. Synthetic data only."""
import pytest

from app.models import CdrDeliveryLog
from app.services import cdr_forwarder
from app.services.fhir_observation_builder import UNIT_SYSTEM
from tests.test_clinical_note_t0012 import (NOTE, OTHER_CONCEPT, PROVIDER, SR,
                                            TX, TX2, world)  # noqa: F401 - fixture

ORDER_UNIT = {'unit': '/min', 'unit_display': 'slag/min'}


@pytest.fixture(autouse=True)
def order(world):  # noqa: F811
    world.permitted = [OTHER_CONCEPT, NOTE]
    world.ctx['transactions'][1].update(ORDER_UNIT)
    world.ctx['transactions'][0].update(unit='mmol/L', unit_display='mmol/L')
    return world


def set_order_unit(world, txn):  # noqa: F811
    for key in ORDER_UNIT:
        del world.ctx['transactions'][1][key]
    world.ctx['transactions'][1].update(txn)


def item(answer, link_id=TX2, code=OTHER_CONCEPT):
    return {'linkId': link_id, 'text': 'Puls', 'answer': [answer],
            **({'code': [{'code': code}]} if code else {})}


def send(client, *items, **body):
    r = client.post(f'/api/v1/provider/report/{SR}', headers=PROVIDER, json={
        'grant_token': 'grant', 'status': 'completed', **body,
        'report_payload': {'resourceType': 'QuestionnaireResponse',
                           'item': list(items)}})
    assert r.status_code == 202, r.get_json()


def forwarded(app, world):  # noqa: F811
    cdr_forwarder.run_forwarding_cycle(app)
    return {p['clinical_context']['link_id'] or
            p['clinical_context']['transaction_guid']: p['fhir_resource']
            for p in world.ingested}


def row(link_id):
    return CdrDeliveryLog.query.filter_by(
        transaction_guid=link_id).one().fhir_observation_json


def unit_of(resource):
    q = resource['valueQuantity']
    return q['value'], q.get('unit'), q.get('code')


@pytest.mark.parametrize('answer', [
    {'valueDecimal': 72.0}, {'valueInteger': 72}, {'valueQuantity': {'value': 72}}],
    ids=lambda a: next(iter(a)))
@pytest.mark.parametrize('txn,unit,code', [
    (ORDER_UNIT, 'slag/min', '/min'),
    ({'unit': 'slag/min'}, 'slag/min', 'slag/min'),
    ({'unit_code': '/min', 'unit_display': 'slag/min'}, 'slag/min', '/min'),
    ({'unit_display': 'slag/min'}, 'slag/min', 'slag/min')],
    ids=['both', 'unit', 'unit_code', 'display'])
def test_a_measurement_gets_the_orders_unit(
        client, app, order, answer, txn, unit, code):
    set_order_unit(order, txn)
    send(client, item(answer))
    assert unit_of(forwarded(app, order)[TX2]) == (72.0, unit, code)


@pytest.mark.parametrize('stated,unit,code', [
    ({'unit': 'slag/s', 'code': '/s'}, 'slag/s', '/s'),
    ({'unit': 'slag/s'}, 'slag/s', 'slag/s'),
    ({'code': '/s'}, '/s', '/s')], ids=['both', 'unit', 'code'])
def test_a_unit_the_sender_states_is_never_replaced(
        client, app, order, stated, unit, code):
    send(client, item({'valueQuantity': {'value': 1.2, **stated}}))
    assert unit_of(forwarded(app, order)[TX2]) == (1.2, unit, code)


# What a sender may state on the order's `/min` (label `slag/min`), and the
# (unit, code) that must reach the CDR. patientapp sends `unit` alone.
@pytest.mark.parametrize('stated,unit,code', [
    ({'unit': 'slag/min'}, 'slag/min', '/min'),
    ({'unit': '/min'}, 'slag/min', '/min'),
    ({'code': '/min'}, 'slag/min', '/min'),
    ({'unit': '/s'}, '/s', '/s')],
    ids=['order-label', 'order-code-as-unit', 'order-code', 'other-unit'])
@pytest.mark.parametrize('code_key', ['unit', 'unit_code'])
def test_half_a_unit_is_completed_from_the_order_only_when_it_is_the_orders(
        client, app, order, code_key, stated, unit, code):
    set_order_unit(order, {code_key: '/min', 'unit_display': 'slag/min'})
    send(client, item({'valueQuantity': {'value': 72, **stated}}))
    assert forwarded(app, order)[TX2]['valueQuantity'] == {
        'value': 72.0, 'unit': unit, 'code': code, 'system': UNIT_SYSTEM}
    (sent,) = order.ingested
    assert sent['observation']['unit'] == code


@pytest.mark.parametrize('txn', [{'unit': 'slag/min'}, {'unit_display': 'slag/min'}],
                         ids=['code-only', 'label-only'])
def test_an_order_with_half_a_unit_still_gives_both(client, app, order, txn):
    set_order_unit(order, txn)
    send(client, item({'valueQuantity': {'value': 72, 'unit': 'slag/min'}}))
    assert unit_of(forwarded(app, order)[TX2]) == (72.0, 'slag/min', 'slag/min')
    assert order.ingested[0]['observation']['unit'] == 'slag/min'


def test_a_stated_unit_is_kept_on_an_item_that_is_no_transaction(client, app, order):
    send(client, item({'valueQuantity': {'value': 1.2, 'unit': 'slag/s'}}, 'q1'))
    assert unit_of(forwarded(app, order)['q1']) == (1.2, 'slag/s', 'slag/s')


def test_a_nested_measurement_gets_the_orders_unit(client, app, order):
    send(client, {'linkId': 'g', 'item': [item({'valueInteger': 72})]})
    assert unit_of(forwarded(app, order)[TX2]) == (72.0, 'slag/min', '/min')


def test_an_uncoded_review_measurement_gets_the_orders_unit(client, app, order):
    order.pat_scopes = 'read,write,patient_generated'
    order.permitted = [OTHER_CONCEPT, NOTE, TX2]
    send(client, item({'valueInteger': 72}, code=None), review_required=True)
    assert unit_of(forwarded(app, order)[TX2]) == (72.0, 'slag/min', '/min')


@pytest.mark.parametrize('link_id,txn', [('q1', ORDER_UNIT), (TX2, {})],
                         ids=['no-transaction', 'transaction-without-unit'])
def test_no_unit_is_invented(client, app, order, link_id, txn):
    set_order_unit(order, txn)
    send(client, item({'valueInteger': 72}, link_id))
    assert unit_of(forwarded(app, order)[link_id]) == (72.0, None, None)
    assert not {'unit', 'unit_display'} & set(row(link_id))


@pytest.mark.parametrize('answer', [
    {'valueString': 'Synthetic'}, {'valueBoolean': True},
    {'valueDate': '2027-01-01'}, {'valueCoding': {'code': '5', 'display': '5'}}],
    ids=lambda a: next(iter(a)))
def test_an_answer_that_is_not_a_number_gets_no_unit(client, answer):
    send(client, item(answer))
    assert not {'unit', 'unit_display'} & set(row(TX2))


@pytest.mark.parametrize('link_id,code', [
    (TX, None), (TX, NOTE), (TX2, NOTE)],
    ids=['by-transaction', 'by-both', 'by-code-on-a-measurement'])
def test_a_clinical_note_never_gets_a_unit(client, app, order, link_id, code):
    send(client, item({'valueString': 'Synthetic note'}, link_id, code),
         item({'valueInteger': 72}, 'q2'))
    doc = row(link_id)
    assert not doc.get('unit') and not doc.get('unit_display')
    notes = [r for r in forwarded(app, order).values() if 'valueQuantity' not in r]
    assert len(notes) == 1
    assert 'mmol/L' not in str(notes) and 'slag/min' not in str(notes)
