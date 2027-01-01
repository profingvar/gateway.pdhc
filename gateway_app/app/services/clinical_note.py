"""PDHC Clinical Note v1.0 (T-0012): the concept, its limits, and the two
spontaneous submissions.

A Clinical Note is an Observation with one fixed concept, a free text of
1..1024 characters and a header of 1..120. Two origins:

``scheduled``
    An answer to a ServiceRequest transaction, through the existing report
    routes. ``stamp`` and ``check`` below are called from there.
``spontaneous``
    Written without a task, through ``submit_provider`` / ``submit_patient``.

Every note belongs to the patient's CarePlan. The care plan is never taken on
the caller's word: a provider's must be the one its granted ServiceRequest is
based on, a patient's the one of an active task sent to that patient.

The text is health data. It is stored on the delivery row and nowhere else:
no audit row, log line or error message here contains it.
"""
from __future__ import annotations

import hashlib
import re
from datetime import datetime, timezone

from flask import g, request as flask_request

from ..errors import APIError
from ..extensions import db
from ..models import AuditLog, CdrDeliveryLog
from . import data_origin as _origin
from .contract_scope import ContractScopeService
from .grant_validation import GrantValidationService
from .patient_sync import ensure_cdr_patient
from .sr_context import SRContextService
from .sso_service import current_session_id

CONCEPT_GUID = '00000000-0000-4000-8000-00000000c101'
CONCEPT_NAME = 'Clinical Note'
CONCEPT_SYSTEM = 'https://plan.pdhc.se/concepts'
LOINC_SYSTEM = 'http://loinc.org'
LOINC_CODE = '34109-9'
LOINC_DISPLAY = 'Note'
CATEGORY = ('clinical-note', 'Clinical Note')

TEXT_MAX = 1024
HEADER_MAX = 120
DEFAULT_HEADER = 'Clinical Note'

EXT_HEADER = 'urn:pdhc:fhir:extension:clinical-note-header'
EXT_ORIGIN = 'urn:pdhc:fhir:extension:note-origin'
SCHEDULED = 'scheduled'
SPONTANEOUS = 'spontaneous'

ERR_VALIDATION = 'VALIDATION_ERROR'
ERR_CARE_PLAN = 'CARE_PLAN_MISMATCH'

_UUID = re.compile(r'[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-'
                   r'[0-9a-fA-F]{4}-[0-9a-fA-F]{12}')


def is_note(concept_guid) -> bool:
    return isinstance(concept_guid, str) and concept_guid.lower() == CONCEPT_GUID


def _codings(concept):
    """The codings of a CodeableConcept, or of a list of them."""
    for c in concept if isinstance(concept, list) else [concept]:
        for coding in (c.get('coding') if isinstance(c, dict) else None) or []:
            if isinstance(coding, dict):
                yield coding


def is_note_resource(resource) -> bool:
    """True when a FHIR resource carries ANY Clinical Note marker: the concept,
    the LOINC code or the category (T-0022). One is enough, whatever its
    coding system says: this keeps free text out of analysis."""
    if not isinstance(resource, dict):
        return False
    return (any(is_note(c.get('code')) or c.get('code') == LOINC_CODE
                for c in _codings(resource.get('code')))
            or any(c.get('code') == CATEGORY[0]
                   for c in _codings(resource.get('category'))))


def permitted_by(scope) -> bool:
    """True only when the contract's return_scope names the concept. A missing
    or undefined scope permits other concepts, never a note (Martin's rule:
    report-back of notes must be explicitly allowed in the contract)."""
    return scope is not None and CONCEPT_GUID in {
        c.lower() for c in scope.all_permitted_guids}


# ── the limits ──────────────────────────────────────────────────────────

def clean_text(value):
    """``(trimmed text, error)``. Length is counted in Unicode characters."""
    if not isinstance(value, str) or not value.strip():
        return None, f'A Clinical Note needs a text of 1 to {TEXT_MAX} characters'
    text = value.strip()
    if len(text) > TEXT_MAX:
        return None, (f'A Clinical Note may have at most {TEXT_MAX} characters '
                      f'(got {len(text)})')
    return text, None


def clean_header(value):
    """``(trimmed header, error)``. Absent or blank gives the default."""
    if value is None:
        return DEFAULT_HEADER, None
    if not isinstance(value, str):
        return None, 'note_header must be a string'
    header = value.strip()
    if len(header) > HEADER_MAX:
        return None, (f'note_header may have at most {HEADER_MAX} characters '
                      f'(got {len(header)})')
    return header or DEFAULT_HEADER, None


# ── scheduled notes ─────────────────────────────────────────────────────

def stamp(obs, *, planned_header=None, care_plan_guid=None):
    """Set what the gateway decides on a scheduled note, in place. The plan's
    header wins over the client's; the care plan is the ServiceRequest's."""
    obs['concept_guid'] = CONCEPT_GUID
    obs['concept_name'] = CONCEPT_NAME
    obs['response_type'] = 'text'
    obs['note_origin'] = SCHEDULED
    if isinstance(planned_header, str) and planned_header.strip():
        obs['note_header'] = planned_header
    obs['care_plan_guid'] = care_plan_guid or None
    # A text has none of these, whatever goal the plan ties it to.
    # The last two are the gateway's to say; the forwarder reads them.
    for key in ('unit', 'unit_display', 'range_min', 'range_max',
                'scale_min', 'scale_max', 'patient_org_guid',
                'review_required'):
        obs.pop(key, None)


def check(obs):
    """``[(field, message)]`` for a stamped note; trims a valid one in place."""
    errors = []
    text, problem = clean_text(obs.get('value'))
    if problem:
        errors.append(('value', problem))
    else:
        obs['value'] = text
    header, problem = clean_header(obs.get('note_header'))
    if problem:
        errors.append(('note_header', problem))
    else:
        obs['note_header'] = header
    if not obs.get('care_plan_guid'):
        errors.append(('care_plan_guid',
                       'The ServiceRequest names no CarePlan, and a Clinical '
                       'Note must belong to one'))
    return errors


# ── spontaneous notes ───────────────────────────────────────────────────

def is_spontaneous_row(row) -> bool:
    """A row ``_store`` wrote. It has no ServiceRequest, which every row from
    a report route has, so a report cannot become one through its JSON."""
    raw = getattr(row, 'fhir_observation_json', None)
    return (isinstance(raw, dict) and raw.get('note_origin') == SPONTANEOUS
            and is_note(getattr(row, 'concept_guid', None))
            and not getattr(row, 'service_request_guid', None))


def _audit(event, actor, body, **snapshot):
    """Metadata only. A failure to audit a stored note is not hidden: the
    accepted note is audited in its own transaction by ``_store``."""
    def guid(name):
        v = body.get(name)
        return v if isinstance(v, str) and _UUID.fullmatch(v) else None
    try:
        db.session.add(AuditLog(
            event_type=event, actor_guid=actor,
            data_subject_guid=guid('patient_guid'),
            resource_guid=guid('care_plan_guid'),
            ip_address=flask_request.remote_addr,
            correlation_id=flask_request.headers.get('X-Correlation-Id'),
            payload_snapshot={k: v for k, v in snapshot.items() if v is not None}))
        db.session.commit()
    except Exception:
        db.session.rollback()


def _refuse(actor, body, message, code, status, *, details=None, **snapshot):
    _audit('clinical_note.rejected', actor, body, rejection_code=code,
           detail=details, **snapshot)
    return APIError(message, code=code, status_code=status, details=details)


def _parse(body, actor, *, guids, strings=()):
    """The checked submission, or a 422 naming every problem at once."""
    if not isinstance(body, dict):
        raise _refuse(actor, {}, 'JSON object body required', ERR_VALIDATION, 422,
                      details=[{'field': None, 'message': 'JSON object required'}])
    errors, note = [], {}
    for name in guids:
        v = body.get(name)
        if v in (None, ''):
            errors.append({'field': name, 'message': 'Required field missing'})
        elif not isinstance(v, str) or not _UUID.fullmatch(v):
            errors.append({'field': name, 'message': 'Must be a GUID'})
        else:
            note[name] = v
    for name in strings:
        v = body.get(name)
        if not isinstance(v, str) or not v:
            errors.append({'field': name, 'message': 'Required field missing'})
        else:
            note[name] = v
    for name, clean in (('text', clean_text), ('note_header', clean_header)):
        note[name], problem = clean(body.get(name))
        if problem:
            errors.append({'field': name, 'message': problem})
    recorded = body.get('recorded_at')
    note['recorded_at'] = None
    if recorded not in (None, ''):
        try:
            parsed = datetime.fromisoformat(recorded.replace('Z', '+00:00'))
            if parsed.tzinfo is None:
                raise ValueError('no offset')
            note['recorded_at'] = recorded
        except (AttributeError, TypeError, ValueError):
            errors.append({'field': 'recorded_at',
                           'message': 'Must be an ISO 8601 date-time with an offset'})
    if errors:
        raise _refuse(actor, body, 'Clinical Note validation failed',
                      ERR_VALIDATION, 422, details=errors)
    return note


def submit_provider(body):
    """POST /api/v1/provider/clinical-note. ``g`` carries the validated PAT."""
    org = g.provider_org_guid
    note = _parse(body, org, strings=('grant_token',),
                  guids=('patient_guid', 'care_plan_guid', 'service_request_guid'))
    sr_guid = note['service_request_guid']

    def refuse(message, code, status, **kw):
        return _refuse(org, body, message, code, status,
                       service_request_guid=sr_guid, **kw)

    ctx = SRContextService.fetch(sr_guid)
    if not ctx.found:
        raise refuse('ServiceRequest not found', 'SR_NOT_FOUND', 404)
    if ctx.patient_guid != note['patient_guid']:
        raise refuse('Patient GUID does not match ServiceRequest',
                     'PATIENT_MISMATCH', 403)

    grant = GrantValidationService.validate(
        sr_guid, note['patient_guid'], org, note['grant_token'])
    if not grant.valid:
        unavailable = grant.error_code in ('SERVICE_UNAVAILABLE', 'SERVER_ERROR')
        raise refuse(grant.error, grant.error_code, 503 if unavailable else 403)
    contract_guid = grant.contract_guid
    if body.get('contract_guid') and body['contract_guid'] != contract_guid:
        raise refuse('Contract GUID does not match grant', 'CONTRACT_MISMATCH', 403)
    # T-0022: a grant outlives the order it was issued for. Asked anew, because
    # the cached context may be from before the order ended.
    ctx = SRContextService.fetch(sr_guid, fresh=True)
    if not ctx.found:
        raise refuse('request.pdhc could not confirm that the ServiceRequest is '
                     'active. Nothing was stored; retry.',
                     'SERVICE_UNAVAILABLE', 503)
    if ctx.status != 'active':
        raise refuse('The ServiceRequest is not active', 'SR_NOT_ACTIVE', 403)
    # T-0030: a linked CarePlan whose status is not stated is not active either.
    # An order without a CarePlan is refused below, as a mismatch.
    if ctx.care_plan_guid and ctx.care_plan_status != 'active':
        raise refuse('The CarePlan is not active', 'CARE_PLAN_NOT_ACTIVE', 403)
    # After the grant, so that only its holder learns whether a guess was right.
    if not ctx.care_plan_guid or ctx.care_plan_guid != note['care_plan_guid']:
        raise refuse('The CarePlan is not the one the ServiceRequest is based on',
                     ERR_CARE_PLAN, 403)

    scope = ContractScopeService.fetch_scope(contract_guid)
    if not scope.valid:
        raise refuse(scope.error, scope.error_code,
                     503 if scope.error_code == 'SERVICE_UNAVAILABLE' else 403,
                     contract_guid=contract_guid)
    if not permitted_by(scope):
        raise refuse('Clinical Note is not in the contract return scope',
                     'SCOPE_VIOLATION', 403, contract_guid=contract_guid,
                     concept_guid=CONCEPT_GUID)

    ensure_cdr_patient(note['patient_guid'], ctx.patient_name,
                       ctx.patient_birth_date, ctx.patient_gender,
                       session_id=current_session_id())
    return _store(note, actor=org, provider_org_guid=org,
                  contract_guid=contract_guid,
                  data_origin=_origin.forced_by_credential(g.pat_result),
                  context={
                      'grant_service_request_guid': sr_guid,
                      'plan_definition_guid': ctx.plan_definition_guid or None,
                      'requesting_org_guid': ctx.requesting_org_guid or None,
                      'patient_org_guid': ctx.patient_org_guid or None})


def submit_patient(body):
    """POST /api/v1/patient/clinical-note. The caller is patientapp.pdhc,
    proven by its key; the checks are those of the patient-task routes."""
    from . import patient_tasks as _tasks
    actor = _tasks.SOURCE_SERVICE
    note = _parse(body, actor,
                  guids=('patient_guid', 'care_unit_guid', 'care_plan_guid'))
    patient, unit = note['patient_guid'], note['care_unit_guid']
    _tasks._check_unit(patient, unit)

    ctx = _patients_care_plan(patient, note['care_plan_guid'])
    if ctx is None:
        raise _refuse(actor, body,
                      'The CarePlan is not one of the patient\'s active plans',
                      ERR_CARE_PLAN, 403, care_unit_guid=unit)
    return _store(note, actor=actor, provider_org_guid=None, contract_guid=None,
                  data_origin=_origin.PATIENT_GENERATED,
                  context={
                      'performer': _tasks.PERFORMER_PATIENT,
                      'source_service': _tasks.SOURCE_SERVICE,
                      'plan_definition_guid': ctx.plan_definition_guid or None,
                      'requesting_org_guid': ctx.requesting_org_guid or None,
                      'patient_org_guid': ctx.patient_org_guid or unit})


def _patients_care_plan(patient_guid, care_plan_guid):
    """The context of an active task sent to this patient under that care
    plan, or None. request.pdhc lists active, unrevoked tasks only. A task
    that cannot be read is a 503 unless another one settles the question."""
    from . import patient_tasks as _tasks
    unread = False
    for item in _tasks.fetch_items(patient_guid):
        sr_guid = item.get('service_request_guid') if isinstance(item, dict) else None
        ctx = SRContextService.fetch(sr_guid)
        if not ctx.found:
            unread = True
        elif (ctx.patient_guid == patient_guid
                and ctx.care_plan_guid == care_plan_guid):
            return ctx
    if unread:
        raise APIError('request.pdhc could not confirm the CarePlan. '
                       'Nothing was stored; retry.',
                       code=_tasks.ERR_REQUEST_UNAVAILABLE, status_code=503)
    return None


def _store(note, *, actor, provider_org_guid, contract_guid, data_origin, context):
    """Queue the note for cdr1. Returns ``(response, 202)``."""
    patient, care_plan = note['patient_guid'], note['care_plan_guid']
    dedup_key = None
    prior = None
    if note['recorded_at']:
        # A resend names the same moment; without one, two equal notes are two.
        dedup_key = hashlib.sha256('\x1f'.join((
            'clinical-note', actor, patient, care_plan, note['recorded_at'],
            note['note_header'], note['text'])).encode()).hexdigest()
        prior = CdrDeliveryLog.query.filter_by(
            dedup_key=dedup_key, patient_guid=patient,
            service_request_guid=None).first()

    row = prior
    if row is None:
        now = datetime.now(timezone.utc)
        row = CdrDeliveryLog(
            patient_guid=patient,
            service_request_guid=None,
            concept_guid=CONCEPT_GUID,
            contract_guid=contract_guid,
            provider_org_guid=provider_org_guid,
            data_origin=data_origin,
            dedup_key=dedup_key,
            received_at=now,
            fhir_observation_json={
                **{k: v for k, v in context.items() if v is not None},
                'concept_guid': CONCEPT_GUID,
                'concept_name': CONCEPT_NAME,
                'response_type': 'text',
                'value': note['text'],
                'note_header': note['note_header'],
                'note_origin': SPONTANEOUS,
                'care_plan_guid': care_plan,
                'recorded_at': note['recorded_at'] or now.isoformat(),
            },
            operator_session_id=current_session_id(),
            status='pending')
        db.session.add(row)
        db.session.flush()
    action = 'created' if prior is None else 'duplicate_ignored'
    # Same transaction as the row: a stored note is always audited.
    db.session.add(AuditLog(
        event_type='clinical_note.received', actor_guid=actor,
        data_subject_guid=patient, resource_guid=row.guid,
        ip_address=flask_request.remote_addr,
        correlation_id=flask_request.headers.get('X-Correlation-Id'),
        payload_snapshot={
            'care_plan_guid': care_plan, 'contract_guid': contract_guid,
            'note_origin': SPONTANEOUS, 'text_length': len(note['text']),
            'service_request_guid': context.get('grant_service_request_guid'),
            'action': action}))
    db.session.commit()
    return {'status': 'accepted', 'receipt_guid': row.guid, 'action': action,
            'care_plan_guid': care_plan, 'note_header': note['note_header'],
            'note_origin': SPONTANEOUS}, 202
