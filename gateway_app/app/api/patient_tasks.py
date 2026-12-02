"""#1072 — the patient channel (plans/patientapp_patient_tasks.md, "gateway.pdhc").

A care plan sent to the PATIENT is fetched and answered by patientapp.pdhc
here, with the /patient-card service key. No contract, no PAT, no grant.
Every call carries ``patient_guid`` and ``care_unit_guid`` and is refused
(403 patient_not_at_unit / 503 eps_unavailable) unless eps lists the patient
at that unit.
"""
from flask import jsonify, request

from . import api_bp
from .auth import require_patientapp_key
from ..services import patient_tasks


def _no_store(resp, status=200):
    resp.headers['Cache-Control'] = 'no-store'
    return resp, status


@api_bp.route('/patient-tasks', methods=['GET'])
@require_patientapp_key
def list_patient_tasks():
    """200 {"items": [...]} — request.pdhc's list, passed through."""
    return _no_store(jsonify(patient_tasks.list_tasks(request.args)))


@api_bp.route('/patient-tasks/<service_request_guid>', methods=['GET'])
@require_patientapp_key
def get_patient_task(service_request_guid):
    """200 request.pdhc's download dict; 404 {"code": "not_found"}."""
    return _no_store(jsonify(patient_tasks.get_task(service_request_guid, request.args)))


@api_bp.route('/patient-tasks/<service_request_guid>/report', methods=['POST'])
@require_patientapp_key
def report_patient_task(service_request_guid):
    """201 {"receipt_guid", "observations_stored", "items_extracted",
    "rejected", "delivery_status"}; 404 not_found; 422 validation /
    VALIDATION_ERROR / OUT_OF_SCALE; 503 patient_org_unavailable,
    eps_unavailable, request_unavailable (nothing stored)."""
    result, status = patient_tasks.report(service_request_guid,
                                          request.get_json(silent=True))
    return _no_store(jsonify(result), status)
