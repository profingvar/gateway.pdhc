"""T-0012: spontaneous Clinical Notes. Rules in services/clinical_note.py."""
from flask import jsonify, request

from . import api_bp
from .auth import require_patientapp_key, require_provider_token
from ..services import clinical_note


def _answer(result):
    body, status = result
    resp = jsonify(body)
    resp.headers['Cache-Control'] = 'no-store'
    return resp, status


@api_bp.route('/provider/clinical-note', methods=['POST'])
@require_provider_token(scope='write')
def submit_provider_clinical_note():
    """202 accepted; 422 VALIDATION_ERROR; 404 SR_NOT_FOUND; 403
    PATIENT_MISMATCH, CARE_PLAN_MISMATCH, CONTRACT_MISMATCH, GRANT_*,
    CONTRACT_INACTIVE, SCOPE_VIOLATION; 503 SERVICE_UNAVAILABLE."""
    return _answer(clinical_note.submit_provider(request.get_json(silent=True)))


@api_bp.route('/patient/clinical-note', methods=['POST'])
@require_patientapp_key
def submit_patient_clinical_note():
    """202 accepted; 422 VALIDATION_ERROR; 403 patient_not_at_unit,
    CARE_PLAN_MISMATCH; 503 eps_unavailable, request_unavailable."""
    return _answer(clinical_note.submit_patient(request.get_json(silent=True)))
