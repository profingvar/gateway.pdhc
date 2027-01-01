# Gateway.pdhc — Technical Documentation

## Architecture

Flask application with PostgreSQL (pgvector image) running in Docker as part of the PDHC microservice platform. The whole service is containerised: `gateway_pdhc_app` (Flask/gunicorn) and `gateway_pdhc_db` (Postgres) are two containers in the same compose project.

The gateway is a validating relay, not a datastore. Inbound provider reports are validated, queued for delivery, and forwarded to the clinical data repository (cdr1), which is the single source of truth for observation data. The gateway keeps only delivery/dedup bookkeeping, per-service-request status, an upstream-lookup cache, and the audit trail. The former local observation tables (`inbound_observations`, `observation_vectors`) have been dropped.

**Ports**: 9050 (Flask/gunicorn, bound to 127.0.0.1), 9051 (PostgreSQL, bound to 127.0.0.1)

## Database models

| Table | Model | Purpose |
|-------|-------|---------|
| `guid_resolution_cache` | `GuidResolutionCache` | Cache for upstream GUID/context lookups, keyed by `(source_guid, source_type)` with a per-entry TTL |
| `service_request_status` | `ServiceRequestStatus` | Per-SR completion/expiry tracking (active / completed / expired / partial), delivery counters, grant expiry |
| `cdr_delivery_log` | `CdrDeliveryLog` | The forwarder queue. One row per accepted observation; holds the FHIR resource, denormalised dedup keys, retry/status bookkeeping, and the captured operator session id |
| `audit_log` | `AuditLog` | GDPR-compliant audit trail |

Dropped tables (do not reference — they no longer exist):

- `inbound_observations` — dropped in migration `d7e8f9a0b1c2`. The gateway no longer stores observations locally; `cdr_delivery_log` is the sole queue + dedup index + provenance source, and cdr1 is the permanent store.
- `validation_log` — dropped in migration `d7e8f9a0b1c2`.
- `observation_vectors` — dropped in migration `f3a4b5c6d7e8`.

### `cdr_delivery_log` (forwarder queue)

Written directly by `ReportIngestionService` (there is no intermediate `InboundObservation` row). Each row carries `patient_guid`, `service_request_guid`, `concept_guid`, `transaction_guid`, `contract_guid`, `provider_org_guid`, `fhir_observation_json`, dedup columns (`payload_hash`, `dedup_key`), `source_observation_id` (#1054, the stable Observation.id of a provider result), `operator_session_id` (X2 #408), and delivery state (`status`, `attempt_count`, `last_attempt_at`, `last_error`, `delivered_at`, `cdr_resource_id`).

Row status:
- `pending` — a complete production observation, ready to forward. Requires `service_request_guid`, `concept_guid`, `contract_guid`, `provider_org_guid` (enforced at both the ingest boundary and in the forwarder; a `pending` row with any of these NULL is marked terminally failed rather than shipped dirty).
- `skipped` — QR parent rows and freeform/unresolved-concept rows that are not forwardable. Never sent to cdr1.
- `delivered` / `failed` — terminal states set by the forwarder.

## Services

| Service | Purpose |
|---------|---------|
| `PATValidationService` | Validates provider tokens via request.pdhc upstream |
| `GrantValidationService` | Validates the composite key by **delegating** to request.pdhc `/internal/grant/validate` — the HMAC secret never leaves request.pdhc (see below) |
| `ObservationValidator` | FHIR R5 observation schema validation |
| `ReportIngestionService` | Full validation chain + write to `cdr_delivery_log` + receipt push |
| `GuidResolutionService` | Resolves transaction → careplan → plandefinition chain (cached) |
| `SRContextService` / `ContractScopeService` | Fetch SR context and contract return-scope from upstream (cached) |
| `RequestCompletionService` | Maintains `service_request_status` (delivery progress, expiry) |
| `FeedService` | Proxies provider feed/download from request.pdhc |
| `PushService` / `ReceiptService` | Per-PAT receipt push to providers + acknowledgement |
| `fhir_observation_builder` | Builds the fully referenced FHIR R5 Observation + the canonical typed observation core (#500) |
| `CdrClient` + `cdr_forwarder` worker | Forwards `cdr_delivery_log` rows to cdr1 (`/api/v1/ingest`) |
| `AnalyseClient` | Analyse-pull proxy client → analyse.pdhc `/api/v1/observations` |

`GrantValidationService` no longer computes HMAC locally. It POSTs `{sr_guid, patient_guid, org_guid, grant_token}` with `X-Service-Key: REQUEST_INTERNAL_SERVICE_KEY` to `REQUEST_SERVICE_URL/internal/grant/validate` and returns request.pdhc's verdict (with `contract_guid`, `grant_type`, `uses_remaining` on success). The old local `VectorService` has been removed.

## The gateway → cdr1 forwarder

Accepted observations are inserted into `cdr_delivery_log` with `status='pending'` (insert-then-send). A background APScheduler job, `run_forwarding_cycle`, drains the queue:

- Started in `create_app` (`_start_cdr_forwarder_scheduler`), gated on `CDR_FORWARDING_ENABLED` so a first deploy can be dark. Interval is `CDR_FORWARDING_INTERVAL_SECONDS` (default 60s).
- Both gunicorn workers start a scheduler; the worker claims rows with `SELECT ... FOR UPDATE SKIP LOCKED` (Postgres) so the two schedulers never double-process. The SQLite test path falls back to a plain `SELECT` (single-process).
- Per-row exponential backoff (`BASE_BACKOFF=10s`, `MAX_ATTEMPTS=5`, `BATCH_LIMIT=50`). A 5xx / network error is retryable; a terminal 4xx from cdr1 marks the row `failed` without burning the retry budget.
- Delivery goes through `CdrClient.deliver_one` → `POST {CDR_BASE_URL}/api/v1/ingest` with headers `X-Source-Service: gateway.pdhc`, `X-Service-Key: GATEWAY_PDHC_SERVICE_KEY`, `X-Request-Id`, and `X-Operator-Session-Id` (replayed from the row so the chain-of-custody survives the async gap).
- The payload includes the FHIR R5 resource, provenance re-hydrated from the SR context (best-effort — a context-fetch failure does not block delivery), and the **canonical typed observation** (`build_canonical_observation`, #500). The canonical core is also carried inside the FHIR resource as extension `urn:pdhc:fhir:extension:canonical-observation`, so the openEHR projection (rosetta, #501) reads real typed values rather than the lossy FHIR `value[x]`.

### Observation status and the provider result identifier (#1054)

record.pdhc stage 2 (`../plans/record_pdhc_plan.md` §5). One module,
`app/services/observation_status.py`, owns the contract; the validator, the
ingestion dedup and the builder call it.

- **Status.** `Observation.status` comes from the observation entry's own
  `status` (`preliminary`, `final`, `amended`, `corrected`,
  `entered-in-error`). Absent (or JSON null) → `final`, which is what every
  pre-#1054 row and integration gets. Anything else is a per-observation
  `VALIDATION_ERROR` (422, `observation_index` + `field: status`) and nothing in
  the report is stored — the same treatment as an unknown `response_type`. The
  builder raises `InvalidObservationStatus` for a queued row whose status is
  outside the set (unreachable after validation); the forwarder logs and
  retries it rather than publishing it as `final`. Until #1054 the builder
  hard-coded `final`. The report-level `status` is the SR lifecycle and is NOT
  this field.
- **Stable `Observation.id` — the version key.** cdr (#1054, cdr side) makes
  a delivery a NEW VERSION of a live observation when `fhir_resource.id`
  equals that observation's guid, with the same patient and source service
  (else 409). cdr does NOT read `identifier`. So when the entry carries
  `result_id` (1–128 chars, string), the id is
  `uuid5(NAMESPACE_URL, "<system>|<result_id>")` with system
  `https://gateway.pdhc.se/fhir/NamingSystem/provider-result/<provider_org_guid>`
  — every delivery of that result gets the same id, and two providers never
  collide. Without `result_id` the id is unchanged: `raw['id']` or the row
  guid (new per delivery). provider1 and cgm send neither today. The provider
  org is the PAT's, never the body's. No provider org (patient-card path) → no
  derived id and no identifier.
- **Identifier (provenance).** The same pair is also emitted as
  `Observation.identifier = [{use: official, system, value: result_id}]`, so a
  reader can see the provider's own id. Not a match key.
- **Corrections require `result_id`.** `amended`/`corrected`/`entered-in-error`
  without it are a 422: under a row-guid id they would be a second,
  contradicting observation.
- **Transitions cdr refuses are refused at ingestion, per item.** The
  forwarder is asynchronous and providers have no delivery-status read, so a
  cdr 409 at forward time would only mark the row `failed`. Ingestion reads the
  latest non-`failed` row with the same `source_observation_id` (this batch's
  own rows included — each is flushed as stored) and refuses:
  `final`/`amended`/`corrected` → `preliminary`, anything after
  `entered-in-error` (code `STATUS_TRANSITION_REFUSED`, with
  `previous_status`), and a `result_id` already used for another patient
  (`RESULT_ID_REUSED`). Refused items go into `observations_rejected` and the
  rest is accepted (`action: partial`); if every item is refused, 409 with the
  list in `details`. Audited as a rejection.
- **Status is always explicit on the wire.** cdr answers 422 to a new version
  without status; the builder always writes one (`final` when absent).
- **Delivery order per result.** `cdr_delivery_log.source_observation_id`
  (migration `d4e6f8a0b2c5`, nullable, indexed, no backfill) holds the derived
  id. The forwarder HOLDS a row (no attempt spent) while an older row with the
  same id is still `pending`, so a correction cannot overtake an original that
  is waiting out a backoff — cdr would otherwise file the old value as the
  newest version. A terminally `failed` older row does not hold it.
- **Idempotency.** `dedup_key` for a `final` observation (explicit or absent) is
  unchanged: `sha256(patient|transaction|recorded_at)`, so identical resends are
  ignored as before and rows stored before #1054 still dedupe new ones. For any
  other status the key also covers status, `result_id`, value and
  `value_display` — otherwise a correction (same tx and recorded_at) is dropped
  as `duplicate_prior_submission`. A resend of the same correction is still
  ignored, and dedup runs BEFORE the transition check, so an identical resend
  of an old preliminary is "ignored", not "refused". Consequence, documented to
  providers: a changed value sent with `final` and unchanged tx/recorded_at is
  still a duplicate; use `corrected`. The batch fast path (`payload_hash` per
  SR) is untouched.
- Tests: `tests/test_observation_status_1054.py` (49); 18 revert-the-fix
  controls each fail their tests.

### QuestionnaireResponse reports and the EPS review marker (#1043)

A report whose `report_payload` is a FHIR `QuestionnaireResponse` is stored as
one parent row (the whole resource, `skipped`) plus one child row per answered
item. Since #1043:

- **Nested items are walked.** A group's fields are extracted with their own
  `linkId`; items nested under an answer too. Each group *instance* gets a
  `group` id (`<receipt guid>/<n>`): the same for all fields of one entry,
  different between entries, unique to the report. Before #1043 only top-level
  items were read and a group's fields were dropped.
- **A child without an item `code` is stored `skipped` and not forwarded**
  (unchanged), **except for a review report**, whose children are forwarded
  keyed by their `linkId`.
- **The contract's `return_scope` is enforced (T-0017)** on the concept each
  answer would be forwarded under; one refused item refuses the report. Rules:
  `api_documentation.md`, "QuestionnaireResponse reports and the contract scope".

**Review.** A patient's answers to the EPS form must be approved by care
before they reach the patient summary (`plans/patient_app_contract.md` s3.2).
`app/services/review.py` decides whether a report asks for it: the
QuestionnaireResponse answers `https://plan.pdhc.se/fhir/Questionnaire/eps-patient`
(with or without `|version`), or carries the tag
`https://pdhc.se/fhir/tag | eps-review`, or the report body has
`"review_required": true`.

| Situation | Answer |
|---|---|
| asks for review, PAT has scope `patient_generated` | 202, `"review_required": true` in the response |
| asks for review, PAT **without** `patient_generated` | **403 `REVIEW_REQUIRES_PATIENT_GENERATED`**, nothing stored. Never accepted with the marker dropped |
| `review_required` that is not a JSON boolean | 422 `INVALID_REVIEW_REQUIRED` |
| `review_required: true` on something that is not a QuestionnaireResponse | 422 `REVIEW_REQUIRES_QUESTIONNAIRE_RESPONSE` |
| an answered item without a `linkId`, or one longer than 36 characters | 422 `REVIEW_LINK_ID_UNUSABLE` (the linkId is the key, in String(36) columns here and in the CDR) |
| request.pdhc names no `patient_org_guid` for the ServiceRequest | **503 `REVIEW_PATIENT_ORG_UNAVAILABLE`**, nothing stored, retry |

How the marker travels, hop by hop:

1. `report_ingestion.ingest` — `review.claim(body)`; refused unless the PAT forces `data_origin = patient_generated` (#1014).
2. `_store_questionnaire_response` — each child row's `fhir_observation_json` gets `review_required: true`, `linkId`, `group`, `concept_name` (the item text, the reviewer's label) and `patient_org_guid` (captured now); `data_origin` is on the row; `status = 'pending'`. A coded answer is stored as its **code** (`has`, `none`, `severe`), not its display.
3. `cdr_delivery_log` — the queue. Nothing else crosses it.
4. `cdr_forwarder._build_payload` — copies into `clinical_context`: `review_required: true` (present only when true), `transaction_guid` = the linkId (where the CDR reads it), `link_id` (the same, named), `group`, `data_origin`, `patient_org_guid`.
5. `CdrClient.deliver_one` — posts the dict unchanged to `POST /api/v1/ingest`.

A review row is **never forwarded without `patient_org_guid`**: the CDR scopes
the review queue on it, and a pending answer without it can be decided by
nobody. The forwarder uses request.pdhc's live answer, else the value captured
at ingest; with neither the delivery is held (`review_patient_org_unavailable`
in `last_error`) and retried within the normal retry budget. A row marked for
review that is not patient-generated is failed terminally, never sent.

Ordinary rows are untouched: their `clinical_context` has exactly the keys it
had (plus `link_id`/`group` for QuestionnaireResponse children).

### Feed and download for the patient app (#1043)

Both are proxies; request.pdhc owns the content
(`request.pdhc/gateway/docs/architecture.md` 5.2.1). The patient guid in the
feed is for the patient app only — a PAT with scope `patient_generated`
(operator decision 2026-11-22):

| PAT | feed items | `?patient_guid=<guid>` |
|---|---|---|
| with `patient_generated` | carry `patient_guid` | forwarded to request.pdhc; the per-call audit row `provider.feed.polled` names the patient (`data_subject_guid`) |
| any other (provider1, cgm) | exactly the pre-#1043 item, no `patient_guid` | **403 `PATIENT_FILTER_REQUIRES_PATIENT_GENERATED`**, audited `provider.feed.patient_filter_refused`; request.pdhc is not asked |

request.pdhc enforces this where the items are built, so it never emits the
guid for another PAT. Gateway is the second lock: it refuses the filter itself
and strips `patient_guid` from the items for an unscoped PAT, so an older or
wrong request.pdhc still cannot leak it.

### Patient card: `POST /api/v1/patient-card` (#1049)

Contract `plans/patient_app_contract.md` s7.3. The patient app sends ONE
section of the patient's card ("Mitt patientkort") with no care order: no
ServiceRequest, no grant, no contract, no PAT. Code:
`app/api/patient_card.py` (route), `app/services/patient_card.py` (checks and
storage), `require_patientapp_key` in `app/api/auth.py`,
`patient_listed_at_unit` in `app/services/ips_client.py`.

**Door.** `X-Source-Service: patientapp.pdhc` + `X-Service-Key` equal
(`hmac.compare_digest`) to gateway's own `PATIENTAPP_PDHC_SERVICE_KEY`. Empty
or unset admits nobody. This is the only service-key door into gateway and it
opens this route, `/patient-tasks` and `/patient/clinical-note` only; every other route still needs its own credential (PAT
or SSO bearer), and a PAT or bearer does not open this one. `AUTH_DISABLED`
does not relax it. Every refusal is the same 401 `invalid_service_credentials`;
the real reason (`not_configured`, `wrong_source`, `missing_key`, `wrong_key`)
is in the audit row `patient_card.auth_rejected`.

**Body.** `{"patient_guid", "care_unit_guid", "section":
"allergy|medication|history|vaccination|contact", "card_version": "<uuid>",
"questionnaire_response": {"item": [...]}}`. Gateway sets `resourceType`,
`questionnaire` (EPS canonical `|1`), `subject` (from `patient_guid`) and the
`eps-review` tag; what the device sent for those is discarded.

| Situation | Answer |
|---|---|
| stored | **202 `{"receipt_token", "rows": N}`**, audited `patient_card.received` |
| same `card_version`, same content again | 202, the SAME receipt and N, nothing new stored (`patient_card.duplicate`) |
| same `card_version`, different content | 409 `card_version_reused` |
| a field missing or not a uuid, unknown section, not a response to the EPS form | 422 `validation`, `details[]` names each field |
| an item (at any depth) whose linkId does not start with `<section>.` | 422 `validation`, `{"linkId", "code": "outside_section"}` |
| an answer type gateway cannot store, or no answer at all | 422 `validation` (refused, not dropped: a version replaces the previous one, so a lost answer would read as removed) |
| eps does not list the patient ACTIVELY at `care_unit_guid` | 403 `patient_not_at_unit` |
| eps unset, unreachable, refusing gateway's key, or answering garbage | **503 `eps_unavailable`, nothing stored** (fail closed) |

**The eps check.** `GET {EPS_BASE_URL}/api/v1/patients/<guid>/clinics` with
gateway's own eps key (`EPS_API_KEY`, `Authorization: ApiKey`; the route needs
no scope), asked on every submission, never cached. Matched on the clinic's
`care_unit_guid` / `organisation_guid` (the SSO unit), never on the eps clinic
`guid`; a clinic with `is_active: false` does not count; 404 (patient unknown)
and an `X-PDHC-Patient-Guid` naming a different patient (the route also
resolves a FHIR resource_id) are both "not at the unit".

**Rows.** One parent (`skipped`, the whole response) and one `pending` child
per answer, built with the same functions as the s3.2 EPS path:
`review_required: true`, `data_origin = patient_generated`, linkId as
`transaction_guid`/`concept_guid`, `group` (`<receipt guid>/<n>`), coded
answers as their code with the display beside it, `patient_org_guid =
care_unit_guid`. Added for s7.3: `card_section`, `card_version`,
`source_service = patientapp.pdhc` and `performer: patient`.
`service_request_guid`, `contract_guid` and `provider_org_guid` are NULL.

**Forwarding.** The existing forwarder. A card row is recognised by its
marker (`performer: patient` + `card_version`, and no ServiceRequest), never by
its NULLs, so a broken order-path row is still failed as before. Its required
fields are `concept_guid`, `card_section`, `card_version`, `patient_org_guid`
instead of SR/contract/provider. No request.pdhc or contract.pdhc call is made
for it. `clinical_context` carries `card_section`, `card_version` and
`source_service: patientapp.pdhc` beside the s3.2 review keys; the FHIR
Observation has no `basedOn` and `performer = [{"reference": "Patient/<guid>",
"type": "Patient"}]` with NO identifier, because the CDR reads
`performer[0].identifier.value` into its organisation column (`org_guid`). The
HTTP call to the CDR is still gateway.pdhc with its own key. No receipt push
and no completion tracking: there is no PAT and no order.

`CDR_FORWARDING_DELETE_AFTER_DELIVERY` is now dead config (there is no local observation row left to delete) and is ignored. It is superseded by `CDR_DELIVERY_PAYLOAD_RETENTION_DAYS` (below).

### Retention purge (GDPR storage limitation — DPIA B-10, ROPA R-07 / R-07a)

`app/services/retention_purge.py` → `purge_expired_delivery_payloads_and_cache()`:

- **R-07:** on `cdr_delivery_log` rows with `status='delivered'` whose `delivered_at` (or `created_at` when `delivered_at` is NULL) is older than `CDR_DELIVERY_PAYLOAD_RETENTION_DAYS` (default 30; `0` disables), `fhir_observation_json` is replaced by a stub `{status, parent_guid, retention_purged_at}`. `status` is kept because the #1054 transition check reads the prior delivery's status; `parent_guid` because the patient-card duplicate count reads it. All other payload keys (values, units, codes, free text, recorded_at) go. The row and its metadata (guid, patient_guid, payload_hash, dedup_key, provenance columns, status, timestamps, cdr_resource_id) stay for dedup and audit. Pending, failed and skipped rows are never touched. No schema change.
- **R-07a:** `guid_resolution_cache` rows past `fetched_at + ttl_seconds` are deleted (the table has no `expires_at` column).
- Runs every `RETENTION_PURGE_INTERVAL_SECONDS` (default 3600, min 60) in its own APScheduler job, independent of `CDR_FORWARDING_ENABLED`; not started under `TESTING` or when retention is 0. Idempotent, so every gunicorn worker may run it. One `retention.purge` audit row (counts only) per run that changed something.
- Manual run: `flask purge-retention`.

### Admin cross-org read fails closed on audit (DPIA B-10)

For `observations.admin_read` (SU admin outside their scope, with `X-Admin-Justification`), if writing the audit rows fails the transaction is rolled back and the route returns **503** `{"error": "audit_unavailable"}` with no observations. In-scope `observations.read` keeps its previous behaviour.

## The analyse-pull proxy (`GET /api/v1/observations`)

`GET /api/v1/observations?organization=<org_guid>` is an SSO-gated JSON proxy for analysis-phase consumers — it is **not** a local observation-browsing page (the gateway stores no observations). Gateway responsibilities on this route:

- validate the SSO bearer token and require analysis-phase access (403 otherwise),
- org-membership check; admin cross-org read requires an `X-Admin-Justification` header (#220),
- resolve `SR → contract → requesting_org` locally (gateway owns this mapping; contract.pdhc is its upstream) and compute the matching SR list,
- proxy the pre-computed SR filter to the analyse layer, which federates over CDR1–6 and returns one merged FHIR R5 searchset Bundle,
- apply the spärr filter to drop blocked provider rows (#206 / PDL Ch 4 §4). It **fails closed** (#1047): when eps.pdhc cannot say whether a patient has blocks, that patient's rows are withheld — see "Spärr: unknown block state" below,
- audit the read (`observations.read` / `observations.admin_read`).

The proxy target is `ANALYSE_BASE_URL`, which now points at **analyse.pdhc** (`http://host.docker.internal:9110`). This replaced the earlier dashboard.pdhc target — the code default was repointed to analyse (#540) and the server `.env` follows. `AnalyseClient` authenticates with `X-Source-Service: gateway.pdhc` + `X-Service-Key: GATEWAY_PDHC_SERVICE_KEY` (the same key value gateway uses for cdr1) plus the outbound operator-session headers.

## Upstream / downstream dependencies

| Service | Purpose | Config |
|---------|---------|--------|
| request.pdhc | PAT validation, grant validation, GUID chain, SR context, feed/download proxy | `REQUEST_SERVICE_URL`, `REQUEST_INTERNAL_SERVICE_KEY` |
| contract.pdhc | Contract scope / parties validation | `CONTRACT_SERVICE_URL`, `CONTRACT_INTERNAL_SERVICE_KEY` |
| sso.pdhc | Bearer-token validation for analysis endpoints + operator login | `SSO_BASE_URL`, `SSO_CLIENT_ID`, `SSO_CLIENT_SECRET`, `SSO_CALLBACK_URL` |
| cdr.pdhc (cdr1) | Forwarding target — permanent observation store | `CDR_BASE_URL`, `GATEWAY_PDHC_SERVICE_KEY` |
| analyse.pdhc | Analyse-pull federation target | `ANALYSE_BASE_URL`, `GATEWAY_PDHC_SERVICE_KEY` |
| eps.pdhc (formerly ips.pdhc) | Spärr / PatientBlock list for the observation filter (#206) | `EPS_BASE_URL`, `EPS_API_KEY` — read first (#1025); `IPS_BASE_URL`, `IPS_API_KEY` are the deprecated fallback. Both empty = not configured (no default). **Not configured, refused or unreachable is an UNKNOWN block state, not "no blocks"** (#1047): the patient's rows are withheld while `SPARR_FAIL_CLOSED` is on (the default) |
| provider (per-PAT) | Receipt delivery — routed per-PAT via `push_endpoint_url` / `push_secret` from request.pdhc, not a fixed URL |

## Configuration (.env)

```bash
# Database (Postgres container gateway_pdhc_db)
DATABASE_URL=postgresql://gateway_pdhc:password@db:5432/gateway_pdhc_db
FLASK_SECRET_KEY=<random-64-char>

# request.pdhc — PAT + grant validation, GUID chain, SR context
REQUEST_SERVICE_URL=https://request.pdhc.se/api/v1
REQUEST_INTERNAL_SERVICE_KEY=<shared key with request.pdhc /internal/*>
GUID_CACHE_TTL_SECONDS=3600
GRANT_CACHE_TTL_SECONDS=60

# contract.pdhc — contract scope validation
CONTRACT_SERVICE_URL=https://contract.pdhc.se
CONTRACT_INTERNAL_SERVICE_KEY=<shared key with contract.pdhc /internal/*>

# SSO (analysis endpoints + operator login)
SSO_BASE_URL=https://sso.pdhc.se
SSO_CLIENT_ID=<gateway sso client id>
SSO_CLIENT_SECRET=<gateway sso client secret>
SSO_CALLBACK_URL=https://gateway.pdhc.se/auth/callback
# AUTH_DISABLED=true   # local dev only — never set on the server

# cdr1 forwarding
CDR_BASE_URL=http://cdr_pdhc_app:9046
CDR_FORWARDING_ENABLED=true
CDR_FORWARDING_INTERVAL_SECONDS=60
CDR_TIMEOUT_SECONDS=30

# Shared service key: cdr1 ingest AND analyse-pull both authenticate with it.
# Must match GATEWAY_PDHC_SERVICE_KEY in cdr.pdhc and analyse.pdhc .envs.
GATEWAY_PDHC_SERVICE_KEY=<shared service key>

# Spärr fail-closed (#1047). Default true; only false/0/no/off turns it off (shadow).
SPARR_FAIL_CLOSED=true
# EPS (formerly ips.pdhc) — spärr reads. EPS_* first; IPS_* deprecated fallback (#1025)
EPS_BASE_URL=https://eps.pdhc.se
EPS_API_KEY=<this service's own ips ApiKey>

# Analyse-pull federation target (analyse.pdhc, #540)
ANALYSE_BASE_URL=http://host.docker.internal:9110

# Bootstrap + receipt push
BOOTSTRAP_SU_API_KEY=<initial-superuser-key>
PUSH_TIMEOUT_SECONDS=30
PUSH_RETRY_COUNT=3
```

Notes:
- There is **no** `HMAC_SECRET` — grant validation is delegated to request.pdhc, so gateway holds no HMAC secret.
- The DB user/name are `gateway_pdhc` / `gateway_pdhc_db` (compose defaults).
- Receipt delivery has no fixed `PROVIDER_SERVICE_URL`; each PAT carries its own `push_endpoint_url` / `push_secret`.

## Admin pages (SSO, admin-only)

| Route | Purpose |
|-------|---------|
| `/admin/cache` | Cache stats by source type (total/fresh/stale), per-type and global flush buttons, recent entries |
| `/admin/cache/flush` | POST — flush `mode=stale` or `mode=all`, optional `source_type` filter |
| `/admin/health-report` | Live probes of the gateway DB, request.pdhc, contract.pdhc, sso.pdhc + error events from last 24h |
| `/pats` | PAT validation/rejection activity per provider org |
| `/audit` | Paginated GDPR audit trail |
| `/grants` | Grant/`service_request_status` validity tracking (active / expiring / expired) |

### Cache flush details

The `guid_resolution_cache` table stores upstream responses keyed by `(source_guid, source_type)` with a per-entry TTL. Flush options:

- **Flush stale**: iterates entries and deletes those where `is_expired()` is true (age > `ttl_seconds`). No disruption — these would be re-fetched on next access anyway.
- **Flush all**: deletes all entries (optionally filtered by `source_type`). Causes a burst of upstream calls as the cache repopulates.

Neither flush requires a service restart. The cache is in Postgres, not in-process memory.

## Health endpoint

`GET /api/v1/health` (and `/metadata` for the FHIR CapabilityStatement) is public/anonymous — it pings the DB and returns the canonical shape:

```json
{"status": "ok", "service": "gateway.pdhc", "database": "connected"}
```

HTTP 200 when the DB is reachable, 503 when `degraded`. It sets `Access-Control-Allow-Origin: https://www.pdhc.se` so services.html can read the real status/DB fields cross-origin (CLAUDE.md §10).

## Running

The service is containerised — there is no `start.sh` / `safe_restart.sh`. Deploy and restart via docker compose from the service directory on the macmini:

```bash
# Build + (re)start both containers, picking up code and .env changes
docker compose up -d --build

# Apply migrations against the running app container
docker exec gateway_pdhc_app flask db upgrade

# Tail logs
docker compose logs -f app
```

`docker compose up -d --build` is required after code changes: the image bakes source via `COPY . .`, so scp'ing files + a bare `restart` runs stale code. `docker restart` also keeps create-time env — use `docker compose up -d` to pick up host `.env` changes. Never `docker compose down -v` (deletes the data volume) and never touch Colima or sibling services.

## Testing

```bash
cd gateway_app
source venv/bin/activate

# Unit tests (excludes integration)
pytest tests/ -m "not integration"

# All tests including live service probes
pytest tests/ -m integration

# Full suite
pytest tests/ -v
```

## Read-side audit granularity (ticket #221, PDL Ch 4 § 3)

A read returning rows about N patients can audit either *per-query*
(one row per call, cheap) or *per-patient* (one row per patient
touched, richer for kontroller — "did anyone read patient P's data").
PDL Ch 4 § 3 obliges every vårdgivare to be able to answer that
kontroller question. The right granularity per route is a deliberate
trade between answerability and audit-table volume.

### Decision matrix

| Route | Method | Patient identifiers in response? | Granularity | `event_type` | Rationale |
|---|---|---|---|---|---|
| `/observations` (normal scope) | GET | Yes — FHIR Bundle with patient refs | **per-query** with `patient_guids[]` in payload | `observations.read` | High-volume analyse-phase polling. The per-query row carries the full sorted patient_guids list, so kontroller can answer "was P in any read by X?" with `WHERE payload_snapshot->'patient_guids' ? '<guid>'`. Storing the list once per query is ~36 bytes × n_patients vs. one full row per patient. |
| `/observations` (admin off-org bypass) | GET | Yes | **per-patient** | `observations.admin_read` | Rare and high-stakes (PDL Ch 4 § 1 — admins are not exempt from need-to-know without an audit trail). One row per patient touched, each carrying the same justification text + correlation_id, so kontroller filters cheaply by patient. Volume cost is acceptable because this path is rare; the X-Admin-Justification gate (#220) caps frequency. |
| `/provider/feed` | GET | Metadata only (SR refs, no PHI) | **per-query** | `provider.feed.polled` | Polled on a 30s cadence. PDL § 3 cares about reads of patient *data*; metadata polling that yields no PHI is the wrong granularity for per-patient rows. Snapshot carries `since` cursor + `n_items` + `limit`, enough to reconstruct what window the provider polled. |
| `/provider/download/<sr_guid>` | GET | Yes — full Bundle for a single SR | per-query (which IS per-patient: one SR == one patient) | `bundle.downloaded` | The route is single-SR. Per-query and per-patient collapse to the same row. No change needed. |
| `/provider/report/<sr_guid>` | POST | Inbound (not a read) | per-row inside ReportIngestionService | `report.received` / `report.rejected` | Write path. Not in this ticket's scope but noted for completeness. |

### When to use which

- **Per-query** is the right shape when (a) the result set is
  predictable from query args alone, and (b) the audit consumer can
  answer "did P appear?" from a list in the snapshot. Cheaper writes.
- **Per-patient** is the right shape when (a) the act of reading is
  high-stakes per patient (admin bypass, indispensable-care lifts,
  cross-caregiver reads), or (b) the result set is sparse and adding
  the patient list to the snapshot would be more data than one row
  per patient.
- **Neither** is right for routes that don't touch patient-identified
  data (capability statements, metadata, healthchecks) — those skip
  audit rows entirely.

### Per-patient kontroller query (PG)

For the `observations.read` normal path (per-query with patient_guids
list), an operator can answer "show every read of patient P by any
user" with:

```sql
SELECT *
FROM audit_log
WHERE event_type = 'observations.read'
  AND payload_snapshot->'patient_guids' ? '<patient-guid>'
ORDER BY created_at DESC;
```

For the admin-read path (per-patient rows), the equivalent is the
direct filter:

```sql
SELECT *
FROM audit_log
WHERE event_type = 'observations.admin_read'
  AND payload_snapshot->>'patient_guid' = '<patient-guid>'
ORDER BY created_at DESC;
```

Both surface the same answer; the granularity choice changes only
which side pays the storage cost (writer-side row explosion vs.
reader-side JSONB index lookup).

## Port Allocation

All ports bind to `127.0.0.1` (loopback only); external traffic arrives
via the reverse proxy.

| Port | Service |
|------|---------|
| 9050 | Flask application (Gunicorn) |
| 9051 | PostgreSQL database |


## Spärr: unknown block state (#1047)

`GET /api/v1/observations` asks eps.pdhc for each patient's active blocks
(`GET /api/v1/patients/<guid>/blocks?active=true`) and drops the rows of a
blocked source. The client (`app/services/ips_client.py`) now separates two
answers it used to merge:

| eps answer | meaning | effect |
|---|---|---|
| 200 with an empty list; 404 (patient unknown to eps) | **no blocks** | rows pass; cached 30 s |
| 200 with blocks | blocks | the blocked source's rows are dropped (lifts honoured); cached 30 s |
| address unset, network error or timeout, 401/403/5xx or any other status, a body that is not JSON or carries no list, an active block that arrives `redacted` / without `source_scope_id` | **unknown** (`BlockStateUnknown`) | **never cached**; see below |

The list is read from `items` (what eps sends: `{"items": [...], "total": N}`),
then `blocks`, then `entry`. Before #1047 only `blocks`/`entry` were read, so
every successful answer parsed as "no blocks"; and every failure returned `[]`
and was cached for 30 s. Either way the filter passed everything.

When the state is unknown for a patient:

- `SPARR_FAIL_CLOSED=true` (default; anything except `false`/`0`/`no`/`off`):
  that patient's entries are **withheld**. Other patients in the same bundle
  are unaffected. The Bundle says so: `meta.tag` carries
  `urn:pdhc:gateway:sparr | sparr_block_state_unknown`, and a top-level
  `warnings[]` entry gives `patients_withheld`, `entries_withheld` and the
  `reasons` (`not_configured`, `network`, `http_<status>`,
  `unreadable_payload`, `redacted_block`). The response names no patient.
- `SPARR_FAIL_CLOSED=false`: **shadow**. Rows pass as before; nothing is added
  to the response.

Both modes log one WARNING per patient,
`sparr.block_state_unknown ENFORCED|SHADOW patient=<12 chars> reason=<code> entries=<n>`,
and write one audit row `observations.sparr_unknown` naming the patients, the
reasons and whether rows were withheld. A healthy system logs none of these;
any occurrence means eps is not answering gateway's key.
