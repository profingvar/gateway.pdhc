# Gateway.pdhc — API Documentation

Base URL: `https://gateway.pdhc.se/api/v1`

## Authentication

All provider endpoints require a Provider Access Token (PAT) in the `X-Provider-Token` header. PATs are issued by request.pdhc.

```
X-Provider-Token: <your-pat-here>
```

### Scopes

| Scope | Grants access to |
|-------|------------------|
| `read` | Feed, download endpoints |
| `write` | Report submission, receipt acknowledgement |

---

## Endpoints

### Health Check

```
GET /api/v1/health
```

No authentication required.

**Response 200:**
```json
{ "status": "ok" }
```

---

### Submit Observation Report

```
POST /api/v1/provider/report/{service_request_guid}
```

**Auth**: PAT with `write` scope

**Headers:**
```
X-Provider-Token: <pat>
Content-Type: application/json
X-Correlation-Id: <optional-trace-id>
```

**Request body:**
```json
{
  "patient_guid": "uuid",
  "contract_guid": "uuid",
  "organisation_guid": "uuid",
  "grant_token": "hmac-hex-digest",
  "status": "completed",
  "report_payload": {
    "observations": [
      {
        "transaction_guid": "uuid",
        "concept_guid": "uuid",
        "value": 72,
        "response_type": "numeric",
        "unit": "bpm",
        "notes": "Resting heart rate",
        "recorded_at": "2026-03-25T10:00:00Z",
        "status": "final",
        "result_id": "LAB-2026-000123"
      }
    ]
  }
}
```

**Observation status and your result id (#1054).** Two optional fields on each
observation. They are separate from the report-level `status` above, which is
the ServiceRequest's lifecycle (`in-progress` / `completed`).

| field | values | if absent |
|---|---|---|
| `status` | `preliminary`, `final`, `amended`, `corrected`, `entered-in-error` | `final` |
| `result_id` | your own id for this result, a string of 1–128 characters | no identifier is sent on |

- Any other `status` (including `cancelled`, `pending`, upper case, or a
  non-string) refuses the report with `422 VALIDATION_ERROR`; the `details`
  entry names the `observation_index` and `field: "status"`. It is never
  silently turned into `final`. JSON `null` counts as absent.
- `result_id` is how the platform recognises one result across deliveries:
  every delivery with the same `result_id` (from your organisation) gets the
  same FHIR `Observation.id`, and the clinical repository files a later one as
  a new version of the earlier. It is also shown as `Observation.identifier`
  with system
  `https://gateway.pdhc.se/fhir/NamingSystem/provider-result/<your provider org guid>`.
  Send the same `result_id` for the same result every time, and never reuse
  one for another result or another patient.
- **To change a result you already reported**, send it again with the SAME
  `result_id`, `transaction_guid` and `recorded_at`, the new value, and status
  `corrected` (a wrong value fixed), `amended` (added to or changed after
  release) or `entered-in-error` (should never have been reported). These three
  statuses REQUIRE `result_id` and are refused without it, because the clinical
  repository uses it to file the change as a new version of your earlier result.
- `preliminary` followed by `final` for the same result works the same way:
  same `result_id`, new status.
- **Refused changes**, reported per observation in `observations_rejected`
  (the rest of the report is accepted, `action: "partial"`), or as a whole
  `409` when no observation could be accepted:
  - `STATUS_TRANSITION_REFUSED` — a `final`, `amended` or `corrected` result
    cannot go back to `preliminary`, and nothing may follow
    `entered-in-error` (report a new result under a new `result_id`). The
    entry carries `previous_status`.
  - `RESULT_ID_REUSED` — the `result_id` was already used for another patient.
- Re-sending a `final` result with an unchanged `transaction_guid` and
  `recorded_at` is still ignored as a duplicate (`duplicate_prior_submission`),
  exactly as before, even if the value differs. Use `corrected` to change it.
  Re-sending the identical correction is also ignored.

**Response 202 Accepted:**
```json
{
  "status": "accepted",
  "receipt_guid": "uuid",
  "service_request_guid": "uuid",
  "observations_stored": 1,
  "action": "created"
}
```

**Error responses:**
| Status | Code | Cause |
|--------|------|-------|
| 400 | BAD_REQUEST | Missing JSON body or report_payload |
| 400 | COMPOSITE_KEY_INCOMPLETE | Missing required GUID fields |
| 401 | UNAUTHORIZED | Missing or invalid PAT |
| 403 | FORBIDDEN | Wrong scope |
| 403 | ORG_MISMATCH | PAT org != body org |
| 403 | GRANT_TOKEN_INVALID | HMAC verification failed |
| 403 | GRANT_EXPIRED | Grant token expired |
| 422 | VALIDATION_ERROR | Observation validation failed (details array) |
| 422 | VALIDATION_ERROR | …including an unknown observation `status`, a malformed `result_id`, or a correction without `result_id` (#1054) |
| 403 | SCOPE_VIOLATION | Concepts outside the contract's `return_scope` (see `details`): no observation was left to accept, an obligatory concept is missing on `completed`, or a `QuestionnaireResponse` answers such a concept |
| 409 | STATUS_TRANSITION_REFUSED | Every observation conflicts with a result already reported (#1054); see `details` |

#### `QuestionnaireResponse` reports and the contract scope (T-0017)

`report_payload` may be a FHIR `QuestionnaireResponse` instead of
`observations`. If the contract defines a scope, every answered item, nested
ones too, is checked against `return_scope` before anything is stored:

| Answered item | What happens |
|---|---|
| `item.code[0].code` is a concept GUID in `return_scope` | stored and forwarded |
| `item.code[0].code` is anything else, including a LOINC code or a plan reference number | **the whole report is refused**, 403 `SCOPE_VIOLATION` |
| no code, ordinary form | stored, never forwarded to the CDR; not checked, because it names no concept. Counted in `items_not_forwarded` in the 202 answer |
| no code, report for EPS review (#1043) | forwarded for review under its `linkId`. Form keys such as `allergy.status` are not concepts and pass; a `linkId` that is a GUID must be in `return_scope` |
| code, report for EPS review | checked like any other code |
| Clinical Note | must be named, even if the contract defines no scope (see below) |

The report is refused whole, not partly as with `observations`, because the
stored questionnaire holds every answer. Nothing is stored, the refusal is
audited as `report.rejected`, and `details` has one entry per refused item,
without its text or answer:
```json
{"linkId": "q2", "code": "SCOPE_VIOLATION", "concept_guid": "uuid",
 "message": "Concept not in contract return scope"}
```
A contract that defines no scope permits every concept except a Clinical Note,
as for `observations`. Obligatory concepts are **not** required of a
`completed` questionnaire: it does not close the ServiceRequest.
The patient routes have no provider contract and are not affected.

**Units (T-0029).** A numeric answer is stored and forwarded with the `unit`
(label) and `code` of its own `valueQuantity`. If it states neither, it gets
the unit of the ServiceRequest transaction whose `transaction_guid` is the
item's `linkId`. Without either, no unit is added. If it states only one of
the two and that names the transaction's own unit, the other is taken from the
transaction. Any other `unit` sent without a `code` is used for both. A Clinical Note and an
answer that is not a number never get a unit. The same holds for a
`questionnaire_response` sent to `/patient-tasks/<sr>/report` (T-0034).

---

### Provider Feed

```
GET /api/v1/provider/feed
```

**Auth**: PAT with `read` scope

**Query parameters:**
| Param | Type | Description |
|-------|------|-------------|
| `since` | ISO-8601 | Only requests updated after this time |
| `limit` | integer | Max results per page |
| `cursor` | string | Pagination cursor from previous response |

**Response 200:**
```json
{
  "requests": [
    {
      "request_guid": "uuid",
      "provider_guid": "uuid",
      "status": "active",
      "created_at": "2026-03-26T07:00:00Z"
    }
  ],
  "cursor": "2",
  "has_more": false
}
```

---

### Download Bundle

```
GET /api/v1/provider/download/{service_request_guid}
```

**Auth**: PAT with `read` scope

**Response 200:** Full FHIR Bundle with ServiceRequest, CarePlan, grant_token.

---

### Acknowledge Receipt

```
POST /api/v1/provider/receipt/{receipt_token}/ack
```

**Auth**: PAT with `write` scope

**Response 200:**
```json
{
  "status": "acknowledged",
  "receipt_token": "uuid"
}
```

---

### Vector Queries (Experimental)

```
GET /api/v1/vectors/by-patient/{patient_guid}
GET /api/v1/vectors/by-careplan/{careplan_guid}
POST /api/v1/vectors/similar          (body: { "context": {}, "limit": 10 })
POST /api/v1/vectors/resolve/{sr_guid}  (trigger vectorization)
```

No auth required (will be added).

---

### Submit a patient card section (#1049)

```
POST /api/v1/patient-card
X-Source-Service: patientapp.pdhc
X-Service-Key: <PATIENTAPP_PDHC_SERVICE_KEY>
```
Body `{"patient_guid", "care_unit_guid", "section", "card_version",
"questionnaire_response": {"item": [...]}}`. `202 {"receipt_token", "rows"}`.
Errors: 401 `invalid_service_credentials`, 403 `patient_not_at_unit`, 409
`card_version_reused`, 422 `validation`, 503 `eps_unavailable`. Details in
`gateway_technical_guide.md`, "Patient card". The key also opens
`/patient-tasks` and `/patient/clinical-note`, and nothing else.

### Clinical Note (T-0012)

Concept `00000000-0000-4000-8000-00000000c101`. Text 1–1024 characters and
`note_header` 1–120 (default `Clinical Note`), both counted after trimming.
Anything else is `422 VALIDATION_ERROR`. Every note belongs to a CarePlan.

**Scheduled**: use the normal report routes. `value` is the text; `note_header`
may be sent beside it, but a header set in the plan wins. The CarePlan is taken
from the ServiceRequest, and a ServiceRequest without one is a 422.

**The contract must name the concept** in `return_scope` on every provider
route. A contract with no scope permits other concepts, but not a note.
- Report with `observations`: the note is refused, the rest is stored. The
  answer is 202 with `action: "partial"` and the note in
  `observations_rejected` with code `SCOPE_VIOLATION`. If nothing is left, the
  answer is 403 `SCOPE_VIOLATION`. The same report sent again repeats the
  refusal, or stores the note if the contract now names the concept.
- Report with a `QuestionnaireResponse`: the whole report is refused with 403
  `SCOPE_VIOLATION` and nothing is stored.

The patient routes have no provider contract, so this does not apply there.
In FHIR the note is also coded LOINC `34109-9` ("Note").

**Spontaneous, provider** (PAT with `write` scope):
```
POST /api/v1/provider/clinical-note
```
```json
{"patient_guid": "uuid", "care_plan_guid": "uuid",
 "service_request_guid": "uuid", "grant_token": "hmac-hex-digest",
 "text": "...", "note_header": "optional", "recorded_at": "optional"}
```
`service_request_guid` + `grant_token` are a grant you already hold for this
patient; `care_plan_guid` must be the CarePlan that ServiceRequest is based on.
The ServiceRequest and its CarePlan must both be `active` when the note is sent;
request.pdhc is asked each time. Any other CarePlan status (`draft`, `on-hold`,
`completed`, `revoked`, `entered-in-error`, `unknown`), or none stated, is
`CARE_PLAN_NOT_ACTIVE`. A ServiceRequest without a CarePlan is
`CARE_PLAN_MISMATCH`.
Errors: 404 `SR_NOT_FOUND`; 403 `SR_NOT_ACTIVE`, `CARE_PLAN_NOT_ACTIVE`,
`SCOPE_VIOLATION`, `CARE_PLAN_MISMATCH`,
`PATIENT_MISMATCH`, `CONTRACT_MISMATCH`, `CONTRACT_INACTIVE`, `GRANT_*`; 503
`SERVICE_UNAVAILABLE`.

**Spontaneous, patient** (patientapp.pdhc's service key, as for `/patient-card`):
```
POST /api/v1/patient/clinical-note
```
```json
{"patient_guid": "uuid", "care_unit_guid": "uuid", "care_plan_guid": "uuid",
 "text": "...", "note_header": "optional", "recorded_at": "optional"}
```
`care_plan_guid` must be the CarePlan of one of the patient's active tasks.
Errors: 403 `patient_not_at_unit`, `CARE_PLAN_MISMATCH`; 503 `eps_unavailable`,
`request_unavailable`.

Both answer `202 {"status", "receipt_guid", "action", "care_plan_guid",
"note_header", "note_origin"}`. `recorded_at` needs a UTC offset. An identical
note resent with the same `recorded_at` is `duplicate_ignored`; without
`recorded_at` every submission is a new note.

## Error Response Format

All API errors follow a consistent format:

```json
{
  "code": "ERROR_CODE",
  "message": "Human-readable description",
  "details": []
}
```

The `details` array is only present for validation errors (422).

---

## Receipt Protocol

The gateway sends receipts to provider.pdhc after processing each submission:

**Accepted data:**
```json
{
  "receipt_guid": "uuid",
  "service_request_guid": "uuid",
  "patient_guid": "uuid",
  "provider_org_guid": "uuid",
  "contract_guid": "uuid",
  "accepted": true,
  "observations_stored": 3,
  "accepted_at": "2026-03-26T07:00:00Z",
  "payload_hash": "sha256-hex"
}
```

**Rejected data:**
```json
{
  "receipt_guid": "uuid",
  "service_request_guid": "uuid",
  "accepted": false,
  "rejection_code": "VALIDATION_ERROR",
  "rejection_detail": "..."
}
```
