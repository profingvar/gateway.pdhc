"""Observation status and the provider's own result identifier (#1054).

record.pdhc stage 2 (plans/record_pdhc_plan.md §5): an observation's status
comes from its SOURCE, and a correction of an observation the provider has
already reported must reach the CDR under the SAME identifier, so the CDR can
version it instead of filing a second, unrelated observation.

Two optional fields on each entry of ``report_payload.observations``:

``status``
    One of ``ALLOWED`` (FHIR R5 ObservationStatus, the subset a source can
    honestly assert). Absent means ``final`` — every integration that existed
    before #1054 sends no status and its results ARE final. Anything else is
    refused BY NAME at ingestion; it is never coerced to ``final``, which
    would publish a provider's "this is wrong" as a valid result.

``result_id``
    The provider's own id for the result, a string of 1-128 characters. It
    becomes ``Observation.identifier`` with a system scoped to the submitting
    provider organisation, so two providers can never collide on the same id.
    REQUIRED with ``amended``/``corrected``/``entered-in-error``: a correction
    the CDR cannot link to what it corrects would be a second observation that
    contradicts the first, with nothing saying which is right.

This is per OBSERVATION. The report-level ``status`` (``in-progress`` /
``completed``) is the ServiceRequest's lifecycle and is a different thing.
"""
import hashlib
import json
import uuid

DEFAULT = 'final'
ALLOWED = ('preliminary', 'final', 'amended', 'corrected', 'entered-in-error')
# A status that changes something already reported: it must name what it
# changes, via result_id.
CORRECTIONS = ('amended', 'corrected', 'entered-in-error')

RESULT_ID_MAX = 128
RESULT_ID_SYSTEM_PREFIX = 'https://gateway.pdhc.se/fhir/NamingSystem/provider-result/'


class InvalidObservationStatus(ValueError):
    """A queued row carries a status ingestion should have refused."""


def check(obs):
    """Validate one observation entry. Returns a list of ``(field, message)``.

    Empty list = valid. Pure; reads only the two fields this module owns.
    """
    errors = []
    has_status = 'status' in obs and obs.get('status') is not None
    status = obs.get('status') if has_status else DEFAULT
    if has_status and (not isinstance(status, str) or status not in ALLOWED):
        errors.append((
            'status',
            f'Invalid observation status {status!r}. Must be one of: '
            f'{", ".join(ALLOWED)} (absent means {DEFAULT}).'))
        status = None

    has_rid = 'result_id' in obs and obs.get('result_id') is not None
    rid = obs.get('result_id')
    if has_rid and (not isinstance(rid, str) or not rid.strip()
                    or len(rid) > RESULT_ID_MAX):
        errors.append((
            'result_id',
            f'result_id must be a non-empty string of at most '
            f'{RESULT_ID_MAX} characters (your own id for this result).'))
    elif not has_rid and status in CORRECTIONS:
        errors.append((
            'result_id',
            f'status {status!r} changes a result you already reported, so it '
            f'must carry result_id: the same id you sent with that result.'))
    return errors


def effective(raw):
    """The status to put on the FHIR resource built from a stored row.

    Absent -> ``final``. A present value outside ``ALLOWED`` raises: ingestion
    refuses it, so reaching here means a row bypassed validation, and that is
    a fault to surface (the forwarder logs and retries), never to publish as
    ``final``.
    """
    status = (raw or {}).get('status')
    if status is None:
        return DEFAULT
    if status not in ALLOWED:
        raise InvalidObservationStatus(
            f'queued observation carries status {status!r}, outside {ALLOWED}')
    return status


def result_system(provider_org_guid):
    return f'{RESULT_ID_SYSTEM_PREFIX}{provider_org_guid}'


def observation_id(provider_org_guid, raw):
    """The stable ``Observation.id`` for a provider's result, or None.

    cdr versions an observation on ``fhir_resource.id`` (same id + same
    patient + same source service = a new version of the live row; the cdr
    side of #1054). The per-delivery row guid differs on every delivery, so a
    correction under it would be a second observation. When the provider names
    its result, the id is ``uuid5(NAMESPACE_URL, "<system>|<result_id>")`` —
    the FHIR token of the identifier — so every delivery of that result
    carries the same id, and two providers' ids can never collide. Without a
    result_id (or a provider org) the caller keeps the pre-#1054 id.
    """
    rid = (raw or {}).get('result_id')
    if not rid or not provider_org_guid:
        return None
    return str(uuid.uuid5(uuid.NAMESPACE_URL,
                          f'{result_system(provider_org_guid)}|{rid}'))


#: The cdr's version rules (cdr side of #1054), checked at gateway ingestion
#: so the provider hears about a refused transition in its 202/409 response,
#: per item, instead of the row failing silently at the forwarder.
REFUSED_TRANSITION = 'STATUS_TRANSITION_REFUSED'
REFUSED_RESULT_ID_REUSED = 'RESULT_ID_REUSED'


def transition_refusal(prev_status, new_status):
    """A message when ``prev -> new`` is a version cdr refuses, else None.

    ``prev_status`` None = no earlier delivery of this result (nothing to
    conflict with). The caller turns a stored pre-#1054 row's missing status
    into ``final`` before asking. ``new_status`` None = absent = final.
    """
    if prev_status is None:
        return None
    prev = prev_status
    new = new_status or DEFAULT
    if prev == 'entered-in-error':
        return ('this result was reported entered-in-error; nothing may '
                'follow it. Report a new result under a new result_id.')
    if new == 'preliminary' and prev in ('final', 'amended', 'corrected'):
        return (f'this result is already {prev}; it cannot go back to '
                f'preliminary.')
    return None


def identifier(provider_org_guid, raw):
    """``Observation.identifier`` entries for a stored row, or ``[]``.

    Needs both the provider's result_id and the submitting provider org (the
    system's namespace). Without the org there is no namespace that keeps two
    providers' ids apart, so nothing is emitted rather than an unscoped id.
    """
    rid = (raw or {}).get('result_id')
    if not rid or not provider_org_guid:
        return []
    return [{
        'use': 'official',
        'system': result_system(provider_org_guid),
        'value': rid,
    }]


def dedup_key(legacy_key, obs):
    """The per-observation idempotency key, extended for non-final statuses.

    ``legacy_key`` is ``CdrDeliveryLog.compute_dedup_key`` (patient|tx|
    recorded_at). For a ``final`` observation — explicit or by default — it is
    returned UNCHANGED, so an identical resend is ignored exactly as before
    #1054, and rows stored before #1054 still dedupe against new ones.

    Any other status means "this is a new state of a result": a preliminary
    followed by its final, or a final followed by its correction, share
    patient, transaction and recorded_at, and the legacy key would drop the
    second as ``duplicate_prior_submission``. So the key also covers status,
    result_id and the value. Resending the SAME correction is still ignored.
    """
    if not legacy_key:
        return legacy_key
    status = obs.get('status') or DEFAULT
    if status == DEFAULT:
        return legacy_key
    extra = json.dumps([status, obs.get('result_id'), obs.get('value'),
                        obs.get('value_display')], sort_keys=True, default=str)
    return hashlib.sha256(f'{legacy_key}|{extra}'.encode()).hexdigest()
