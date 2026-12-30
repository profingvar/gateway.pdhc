"""#1072 — the patient channel: a care plan sent to the PATIENT, answered
through patientapp.pdhc (plans/patientapp_patient_tasks.md, "gateway.pdhc").

There is no contract, no PAT and no grant on this path. What stands in for
the provider chain:

* the caller is patientapp.pdhc, proven by its service key
  (``require_patientapp_key``, the ``/patient-card`` key), and it took
  ``patient_guid`` and ``care_unit_guid`` from the patient's own SSO session;
* eps says the patient is listed, ACTIVELY, at that care unit — asked on every
  call, fail closed (the ``/patient-card`` unit check);
* request.pdhc says the ServiceRequest was delivered to THIS patient and the
  delivery is not revoked (its patient-channel endpoints answer one 404 for
  every other case), and its SR context names this patient.

Answers are stored as the provider report stores them — the same enrichment
from the transaction map, the same OUT_OF_SCALE rule, the same QR extraction —
but every row is ``data_origin = patient_generated``, ``review_required``
(except a Clinical Note, T-0022), carries the ServiceRequest's ``patient_org_guid`` and names the patient as
performer. Contract and provider organisation stay NULL; the forwarder
recognises such a row as a "patient task row" (``is_patient_task_row``).
"""
from __future__ import annotations

import re
from datetime import datetime, timezone

import requests as http_requests
from flask import current_app, request as flask_request

from ..errors import APIError
from ..extensions import db
from ..models import AuditLog, CdrDeliveryLog
from . import clinical_note as _note
from . import data_origin as _origin
from . import observation_status as _obs_status
from . import review as _review
from .ips_client import EpsUnavailable, patient_listed_at_unit
from .observation_validator import ObservationValidator
from .report_ingestion import (_extract_qr_answer, _qr_child_json,
                               _walk_qr_items, enrich_from_transaction_map,
                               _qr_notes, split_out_of_scale)
from .sr_context import SRContextService
from .sso_service import current_session_id, outbound_session_headers

SOURCE_SERVICE = 'patientapp.pdhc'
#: The markers the forwarder and the builder recognise a task row by.
PERFORMER_PATIENT = 'patient'

STATUSES = ('in-progress', 'completed')
#: What a patient may send per observation. Everything else (concept, unit,
#: ranges, and any marker the forwarder reads) is the gateway's to set.
OBS_FIELDS = ('transaction_guid', 'value', 'recorded_at', 'note_header')

ERR_VALIDATION = 'validation'
ERR_NOT_AT_UNIT = 'patient_not_at_unit'
ERR_EPS_UNAVAILABLE = 'eps_unavailable'
ERR_NOT_FOUND = 'not_found'
ERR_REQUEST_UNAVAILABLE = 'request_unavailable'
ERR_NO_PATIENT_ORG = 'patient_org_unavailable'

_UUID = re.compile(r'^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-'
                   r'[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$')


def _is_uuid(v) -> bool:
    return isinstance(v, str) and bool(_UUID.match(v))


def _invalid(message, fields):
    return APIError(message, code=ERR_VALIDATION, status_code=422, details=fields)


def _not_found():
    return APIError('No such task for this patient', code=ERR_NOT_FOUND,
                    status_code=404)


def _audit(event, patient_guid, sr_guid=None, **snapshot):
    try:
        db.session.add(AuditLog(
            event_type=event,
            actor_guid=SOURCE_SERVICE,
            data_subject_guid=patient_guid if _is_uuid(patient_guid) else None,
            resource_guid=sr_guid if _is_uuid(sr_guid) else None,
            ip_address=flask_request.remote_addr,
            correlation_id=flask_request.headers.get('X-Correlation-Id'),
            payload_snapshot={k: v for k, v in snapshot.items() if v is not None},
        ))
        db.session.commit()
    except Exception:
        db.session.rollback()


# ── the two checks every call makes ─────────────────────────────────────

def _identity(source, sr_guid=None):
    """``(patient_guid, care_unit_guid)`` from a query string or body, or 422.
    A malformed ServiceRequest guid is the same 404 as an unknown one."""
    source = source if isinstance(source, dict) else {}
    fields = []
    for name in ('patient_guid', 'care_unit_guid'):
        v = source.get(name)
        if v in (None, ''):
            fields.append({'field': name, 'code': 'required'})
        elif not _is_uuid(v):
            fields.append({'field': name, 'code': 'wrong_type'})
    if fields:
        raise _invalid('patient_guid and care_unit_guid are required', fields)
    if sr_guid is not None and not _is_uuid(sr_guid):
        raise _not_found()
    return source['patient_guid'], source['care_unit_guid']


def _check_unit(patient_guid, care_unit_guid, sr_guid=None):
    """The ``/patient-card`` unit check: 403 not listed, 503 eps down."""
    try:
        listed = patient_listed_at_unit(patient_guid, care_unit_guid)
    except EpsUnavailable as e:
        _audit('patient_task.rejected', patient_guid, sr_guid,
               reason=ERR_EPS_UNAVAILABLE, eps_reason=e.reason,
               care_unit_guid=care_unit_guid)
        raise APIError('eps.pdhc could not confirm where the patient is listed. '
                       'Nothing was read or stored; retry.',
                       code=ERR_EPS_UNAVAILABLE, status_code=503)
    if not listed:
        _audit('patient_task.rejected', patient_guid, sr_guid,
               reason=ERR_NOT_AT_UNIT, care_unit_guid=care_unit_guid)
        raise APIError('The patient is not listed at that care unit',
                       code=ERR_NOT_AT_UNIT, status_code=403)


# ── request.pdhc's patient-channel endpoints ────────────────────────────

def _request_call(method, path, **kw):
    """``(status, json)`` from request.pdhc, or 503 when it cannot answer."""
    base = (current_app.config.get('REQUEST_SERVICE_URL') or '').rstrip('/')
    key = current_app.config.get('REQUEST_INTERNAL_SERVICE_KEY') or ''
    if not base or not key:
        raise APIError('request.pdhc is not configured on gateway',
                       code=ERR_REQUEST_UNAVAILABLE, status_code=503)
    try:
        r = http_requests.request(
            method, f'{base}/patient-channel/tasks{path}',
            headers={'X-Service-Key': key, **outbound_session_headers()},
            timeout=10, **kw)
    except http_requests.RequestException as e:
        raise APIError(f'request.pdhc could not be reached ({type(e).__name__})',
                       code=ERR_REQUEST_UNAVAILABLE, status_code=503)
    try:
        data = r.json()
    except ValueError:
        data = None
    return r.status_code, data


def _unavailable(status):
    return APIError(f'request.pdhc answered {status}',
                    code=ERR_REQUEST_UNAVAILABLE, status_code=503)


def _fetch_task(sr_guid, patient_guid):
    """request's download dict for a task delivered to this patient, or 404."""
    status, data = _request_call('GET', f'/{sr_guid}',
                                 params={'patient_guid': patient_guid})
    if status == 404:
        raise _not_found()
    if status != 200 or not isinstance(data, dict):
        raise _unavailable(status)
    # Belt and braces: request answers 404 for another patient's task; a
    # dict that names someone else is treated the same way, never passed on.
    named = data.get('patient_guid')
    if named and named != patient_guid:
        raise _not_found()
    return data


def list_tasks(args):
    """GET /api/v1/patient-tasks."""
    patient_guid, unit = _identity(args)
    _check_unit(patient_guid, unit)
    return {'items': fetch_items(patient_guid)}


def fetch_items(patient_guid):
    """request.pdhc's list of this patient's active tasks, or 503."""
    status, data = _request_call('GET', '', params={'patient_guid': patient_guid})
    items = data.get('items') if isinstance(data, dict) else None
    if status != 200 or not isinstance(items, list):
        raise _unavailable(status)
    return items


def get_task(sr_guid, args):
    """GET /api/v1/patient-tasks/<sr>."""
    patient_guid, unit = _identity(args, sr_guid)
    _check_unit(patient_guid, unit, sr_guid)
    data = _fetch_task(sr_guid, patient_guid)
    _audit('patient_task.downloaded', patient_guid, sr_guid, care_unit_guid=unit)
    return data


def _post_status(sr_guid, patient_guid, status, stored, items):
    """Tell request.pdhc how far the patient got. The answers are already
    stored by then, so a failure here is audited and said back, never raised."""
    try:
        code, data = _request_call('POST', f'/{sr_guid}/status', json={
            'patient_guid': patient_guid, 'status': status,
            'observations_stored': stored, 'items_extracted': items})
    except APIError as e:
        code, data = e.code, None
    if code == 200 and isinstance(data, dict):
        return data.get('delivery_status')
    _audit('patient_task.status_unreported', patient_guid, sr_guid,
           request_answer=str(code), status=status)
    return None


# ── POST /api/v1/patient-tasks/<sr>/report ──────────────────────────────

def _validate_report(sr_guid, body):
    patient_guid, unit = _identity(body, sr_guid)
    fields = []
    status = body.get('status')
    if status not in STATUSES:
        fields.append({'field': 'status', 'code': 'required' if status in (None, '')
                       else 'wrong_type'})
    payload = body.get('report_payload')
    obs = qr = None
    if not isinstance(payload, dict):
        fields.append({'field': 'report_payload', 'code': 'required'})
    else:
        obs, qr = payload.get('observations'), payload.get('questionnaire_response')
        if (obs is None) == (qr is None):
            fields.append({'field': 'report_payload', 'code': 'wrong_type',
                           'message': 'exactly one of observations or '
                                      'questionnaire_response'})
        elif obs is not None and (not isinstance(obs, list) or not obs):
            fields.append({'field': 'report_payload.observations', 'code': 'required'})
        elif qr is not None and (not isinstance(qr, dict)
                                 or not isinstance(qr.get('item'), list)
                                 or not qr.get('item')
                                 or qr.get('resourceType') not in (None, 'QuestionnaireResponse')):
            fields.append({'field': 'report_payload.questionnaire_response',
                           'code': 'required'})
    if fields:
        raise _invalid('The task report is incomplete or malformed', fields)
    return patient_guid, unit, status, obs, qr


def report(sr_guid, body):
    """``(response_dict, http_status)``."""
    if not isinstance(body, dict):
        raise _invalid('JSON object body required', [{'field': None, 'code': 'required'}])
    try:
        patient_guid, unit, status, obs_in, qr_in = _validate_report(sr_guid, body)
    except APIError as e:
        _audit('patient_task.rejected', body.get('patient_guid'), sr_guid,
               reason=e.code, fields=e.details)
        raise

    _check_unit(patient_guid, unit, sr_guid)
    # Delivered to this patient, and not revoked — before anything is stored.
    _fetch_task(sr_guid, patient_guid)

    ctx = SRContextService.fetch(sr_guid)
    if not ctx.found or ctx.patient_guid != patient_guid:
        _audit('patient_task.rejected', patient_guid, sr_guid,
               reason=ERR_NOT_FOUND, sr_context_found=ctx.found)
        raise _not_found()
    patient_org_guid = ctx.patient_org_guid
    if not patient_org_guid:
        # cdr scopes the review queue on it: an answer stored without it can be
        # decided by nobody. Retryable, nothing stored.
        _audit('patient_task.rejected', patient_guid, sr_guid,
               reason=ERR_NO_PATIENT_ORG)
        raise APIError("The ServiceRequest names no patient organisation, and an "
                       'answer awaiting review cannot be stored without it. '
                       'Nothing was stored; retry.',
                       code=ERR_NO_PATIENT_ORG, status_code=503)

    payload_hash = CdrDeliveryLog.hash_payload(body['report_payload'])
    prior = CdrDeliveryLog.query.filter_by(
        service_request_guid=sr_guid, payload_hash=payload_hash,
        patient_guid=patient_guid).first()
    if prior is not None:
        _audit('patient_task.duplicate', patient_guid, sr_guid, receipt_guid=prior.guid)
        return {'receipt_guid': prior.guid, 'observations_stored': 0,
                'items_extracted': 0, 'rejected': [],
                'action': 'duplicate_ignored'}, 200

    common = {
        'sr_guid': sr_guid, 'patient_guid': patient_guid,
        'patient_org_guid': patient_org_guid, 'payload_hash': payload_hash,
        'txn_map': ctx.transaction_map(), 'unit': unit,
        'care_plan_guid': ctx.care_plan_guid,
    }
    if obs_in is not None:
        receipt, stored, items, rejected = _store_observations(obs_in, **common)
    else:
        receipt, stored, items, rejected = _store_questionnaire_response(qr_in, **common)

    db.session.add(AuditLog(
        event_type='patient_task.received',
        actor_guid=SOURCE_SERVICE,
        data_subject_guid=patient_guid,
        resource_guid=sr_guid,
        ip_address=flask_request.remote_addr,
        correlation_id=flask_request.headers.get('X-Correlation-Id'),
        payload_snapshot={
            'service_request_guid': sr_guid, 'care_unit_guid': unit,
            'patient_org_guid': patient_org_guid, 'receipt_guid': receipt,
            'observations_stored': stored, 'items_extracted': items,
            'rejected': len(rejected), 'status': status,
            'payload_hash': payload_hash,
        },
    ))
    db.session.commit()

    delivery_status = _post_status(sr_guid, patient_guid, status, stored, items)
    return {'receipt_guid': receipt, 'observations_stored': stored,
            'items_extracted': items, 'rejected': rejected,
            'delivery_status': delivery_status}, 201


def _row_markers(patient_org_guid, sr_guid, *, review_required):
    """What every stored task answer carries in its own JSON. The forwarder
    builds the CDR context from the row alone. ``review_required`` is left out,
    not false, for a Clinical Note (T-0022): it is signed in the dashboard,
    never endorsed in the CDR's EPS review queue."""
    return {
        **({'review_required': True} if review_required else {}),
        'patient_org_guid': patient_org_guid,
        'performer': PERFORMER_PATIENT,
        'patient_task': True,
        'source_service': SOURCE_SERVICE,
        'service_request_guid': sr_guid,
    }


def _reject_all(patient_guid, sr_guid, rejected):
    _audit('patient_task.rejected', patient_guid, sr_guid,
           reason='OUT_OF_SCALE', rejected=rejected)
    return APIError('All observations are outside their concept scale',
                    code='OUT_OF_SCALE', status_code=422, details=rejected)


def _store_observations(obs_in, *, sr_guid, patient_guid, patient_org_guid,
                        payload_hash, txn_map, unit, care_plan_guid):
    # Only what a patient may say; every other key is the gateway's.
    obs_list = [{k: o[k] for k in OBS_FIELDS if k in o} if isinstance(o, dict) else o
                for o in obs_in]
    if all(isinstance(o, dict) for o in obs_list):
        enrich_from_transaction_map(obs_list, txn_map,
                                    care_plan_guid=care_plan_guid)
    validation = ObservationValidator.validate_observations(obs_list)
    if not validation.valid:
        _audit('patient_task.rejected', patient_guid, sr_guid,
               reason='VALIDATION_ERROR', errors=validation.errors)
        raise APIError('Observation validation failed', code='VALIDATION_ERROR',
                       status_code=422, details=validation.errors)

    kept, rejected = split_out_of_scale(obs_list)
    if not kept:
        raise _reject_all(patient_guid, sr_guid, rejected)

    now = datetime.now(timezone.utc)
    sid = current_session_id()
    stored, seen = [], set()
    for obs in kept:
        dedup_key = _obs_status.dedup_key(CdrDeliveryLog.compute_dedup_key(
            patient_guid, obs.get('transaction_guid'), obs.get('recorded_at')), obs)
        if dedup_key:
            if dedup_key in seen or CdrDeliveryLog.query.filter_by(
                    service_request_guid=sr_guid, dedup_key=dedup_key).first():
                continue
            seen.add(dedup_key)
        doc = dict(obs, **_row_markers(
            patient_org_guid, sr_guid,
            review_required=not _note.is_note(obs.get('concept_guid'))))
        row = CdrDeliveryLog(
            patient_guid=patient_guid,
            service_request_guid=sr_guid,
            transaction_guid=obs.get('transaction_guid'),
            concept_guid=obs.get('concept_guid'),
            contract_guid=None,              # no contract, no grant
            provider_org_guid=None,          # no PAT, so no provider org
            data_origin=_origin.PATIENT_GENERATED,
            payload_hash=payload_hash,
            dedup_key=dedup_key,
            received_at=now,
            fhir_observation_json=doc,
            operator_session_id=sid,
            status='pending',
        )
        db.session.add(row)
        db.session.flush()
        stored.append(row)
    receipt = stored[0].guid if stored else None
    return receipt, len(stored), 0, rejected


def _measurement(txn):
    """(concept_guid, concept_name) a transaction is measured in — the same
    choice ``enrich_from_transaction_map`` makes."""
    if txn.get('goal_concept_guid'):
        return txn['goal_concept_guid'], txn.get('goal_concept_name') or ''
    return txn.get('concept_guid') or '', txn.get('concept_name') or ''


def _add_unit(doc, txn):
    """The transaction's unit on an answer that has none (T-0020), under the
    keys ``enrich_from_transaction_map`` writes and the builder reads: ``unit``
    is the code, ``unit_display`` the label."""
    if doc.get('unit') or doc.get('unit_display'):
        return
    unit = txn.get('unit') or txn.get('unit_code')
    if unit:
        doc['unit'] = unit
    if txn.get('unit_display'):
        doc['unit_display'] = txn['unit_display']


def _store_questionnaire_response(qr_in, *, sr_guid, patient_guid,
                                  patient_org_guid, payload_hash, txn_map, unit,
                                  care_plan_guid):
    qr = dict(qr_in)
    qr['resourceType'] = 'QuestionnaireResponse'
    # Who it is about and what it answers are the server's to say.
    qr['subject'] = {'reference': f'Patient/{patient_guid}'}
    qr['basedOn'] = [{'reference': f'ServiceRequest/{sr_guid}'}]
    qr.setdefault('status', 'completed')

    now = datetime.now(timezone.utc)
    sid = current_session_id()
    parent = CdrDeliveryLog(
        patient_guid=patient_guid,
        service_request_guid=sr_guid,
        contract_guid=None,
        provider_org_guid=None,
        data_origin=_origin.PATIENT_GENERATED,
        payload_hash=payload_hash,
        received_at=now,
        fhir_observation_json={'patient_task': True, 'source_service': SOURCE_SERVICE,
                               'care_unit_guid': unit,
                               'patient_org_guid': patient_org_guid,
                               'questionnaire_response': qr},
        operator_session_id=sid,
        status='skipped',                    # the whole QR is never forwarded
    )
    db.session.add(parent)
    db.session.flush()

    leaves = list(_walk_qr_items(qr.get('item'), parent.guid))
    answers, bad = [], []
    for item, group in leaves:
        link = item.get('linkId')
        if not isinstance(link, str) or not link or len(link) > _review.MAX_LINK_ID:
            bad.append({'linkId': link, 'code': _review.REFUSED_LINK_ID})
            continue
        for answer in item.get('answer') or []:
            if not isinstance(answer, dict):
                continue
            value, rtype = _extract_qr_answer(answer, prefer_code=True)
            if value is None:
                # Refused, never dropped: the patient would believe it sent.
                bad.append({'linkId': link, 'code': 'wrong_type'})
                continue
            answers.append((item, group, answer, value, rtype))
    if bad or not answers:
        db.session.rollback()
        details = bad or [{'linkId': None, 'code': 'required'}]
        _audit('patient_task.rejected', patient_guid, sr_guid,
               reason=ERR_VALIDATION, fields=details)
        raise _invalid('Every answered item needs a linkId of at most '
                       f'{_review.MAX_LINK_ID} characters and a storable answer',
                       details)

    # T-0012: refused, never dropped, like every other answer here.
    note_docs, note_errors = _qr_notes(leaves, txn_map, care_plan_guid)
    if note_errors:
        db.session.rollback()
        _audit('patient_task.rejected', patient_guid, sr_guid,
               reason='VALIDATION_ERROR', errors=note_errors)
        raise APIError('The Clinical Note was refused', code='VALIDATION_ERROR',
                       status_code=422, details=note_errors)

    # Same scale rule as the observations, for an item whose linkId is one
    # of the ServiceRequest's transactions.
    probes = []
    for item, group, answer, value, rtype in answers:
        txn = {} if id(answer) in note_docs else txn_map.get(item['linkId']) or {}
        probes.append({'value': value, 'transaction_guid': item['linkId'],
                       'concept_guid': _measurement(txn)[0] if txn else None,
                       'scale_min': txn.get('scale_min'),
                       'scale_max': txn.get('scale_max'),
                       '_answer': (item, group, answer, value, rtype, txn)})
    kept, rejected = split_out_of_scale(probes)
    if not kept:
        db.session.rollback()
        raise _reject_all(patient_guid, sr_guid, rejected)

    children = []
    for probe in kept:
        item, group, answer, value, rtype, txn = probe['_answer']
        link_id = item['linkId']
        text = item.get('text', '') or ''
        codes = item.get('code') or []
        first = codes[0] if codes and isinstance(codes[0], dict) else {}
        concept_code = first.get('code', '') or ''
        concept_display = first.get('display', '') or text
        concept_guid = concept_code
        if not concept_guid and txn:
            concept_guid, name = _measurement(txn)
            concept_display = name or concept_display
        note_doc = note_docs.get(id(answer))
        doc = _qr_child_json(
            link_id, text, concept_code, concept_display, answer,
            qr.get('questionnaire', ''), parent.guid, value, rtype, group=group,
            review_required=not note_doc, patient_org_guid=patient_org_guid)
        doc.update(_row_markers(patient_org_guid, sr_guid,
                                review_required=not note_doc))
        if note_doc:
            doc.update(note_doc)
            concept_guid = note_doc['concept_guid']
        else:
            _add_unit(doc, txn)
        child = CdrDeliveryLog(
            patient_guid=patient_guid,
            service_request_guid=sr_guid,
            transaction_guid=link_id,
            concept_guid=concept_guid or link_id,
            contract_guid=None,
            provider_org_guid=None,
            data_origin=_origin.PATIENT_GENERATED,
            received_at=now,
            fhir_observation_json=doc,
            operator_session_id=sid,
            status='pending',
        )
        db.session.add(child)
        children.append(child)
    db.session.flush()
    return parent.guid, len(children), len(children), rejected
