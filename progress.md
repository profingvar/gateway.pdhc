# gateway.pdhc — Progress

Tracking progress per deployment plan (readme.md). Tests use pytest. Results stored in `./results/<timestamp>_results/`.

---

## Phase 1 — Foundation

### 2026-11-21 — #1014 enforced from the credential, deployed
- A PAT with scope `patient_generated` (a patient-facing client) gets data_origin on EVERY observation it submits, QR answers included; the body cannot omit or change it. Healthcare PATs keep the opt-in. No request.pdhc change (scopes are free-form, kept on rotation).
- Contract for the patient app: docs/patient_generated_data.md. 3 new tests (the enforcement test fails with it removed); suite 392.
- Deployed 2026-11-21 (overlay, image tag `gateway_app-app:pre_origin2`, pg_dump in ~/backups/predeploy/origin2_gw/). No migration. Health 200, hashes ok, live in-container check ok, smoke --all green before and after.

### 2026-11-21 — #1014 data_origin (patient-generated) accepted and forwarded
- Opt-in: `data_origin = "patient_generated"` per observation or per report (QR answers included); absent = produced/endorsed by healthcare. Any other value → 422 before anything is stored.
- cdr_delivery_log.data_origin (migration c3d5e7f9a1b4); forwarded in clinical_context; FHIR Observation gets meta.tag `urn:pdhc:fhir:CodeSystem:data-origin|patient-generated` + extension `urn:pdhc:fhir:extension:data-origin`. performer unchanged.
- 8 tests (7 fail with the fix reverted). Suite 389 passed.
- Deployed 2026-11-21 (overlay, image tag `gateway_app-app:pre_origin`, pg_dump in ~/backups/predeploy/origin_gw/). Migration applied, health 200, hashes ok, smoke --all green before and after. 0 of 196 existing rows flagged (all healthcare).
- Known gap: the flag is declared. When the patient app has its own credential, gateway should set it from the authenticated client.

### 2026-11-20 — patient_org_guid forwarded to cdr
- cdr1 held 40 gateway observations (MMD's client, 19-20 Nov) with patient_org_guid NULL: every org-scoped read (Rule 24, the external read door) skipped them. request.pdhc's SR context already carries `patient_org_guid` and cdr's ingest already stores it; the forwarder dropped it, as it did care_plan_guid.
- `SRContextResult.patient_org_guid`; forwarder sends `clinical_context.patient_org_guid` (None when request names none, never a guess).
- 2 tests in tests/test_care_plan_forwarded.py (mutation-checked). Suite 381 passed. Not yet deployed; the 40 existing rows are not backfilled.

### 2026-11-20 — patient sync writes gender to cdr1
- `build_patient_resource`/`ensure_cdr_patient` take `gender`; report_ingestion and the backfill CLI pass `SRContextResult.patient_gender` (from ips via request.pdhc). The write replaces cdr1's Patient, so omitting gender erased it.
- Needs request.pdhc with the same change. Clear the sr_context cache on deploy.
- 4 tests in tests/test_patient_demographics.py (mutation-checked). Suite 379 passed, 5 skipped. Deployed 2026-11-20 (overlay, rollback tag :pre_gender); sr_context cache cleared.

### 2026-11-20 — care_plan_guid forwarded to the CDR
- `_build_payload` puts the SR context's `care_plan_guid` in `clinical_context` (None when request.pdhc names none or the context is unavailable; delivery never blocks on it). `SRContextResult.care_plan_guid` added. cdr already stores it on clinical_context and observation.
- Needs request.pdhc with the same change. sr_context cache (GUID_CACHE_TTL_SECONDS) may serve a context without the field until it expires.
- tests/test_care_plan_forwarded.py (3; mutation-checked). Suite 375 passed, 5 skipped. Deployed 2026-11-20 (overlay, rollback tag :pre_careplan); smokes request/gateway/cdr1/ips green.

### 1.a Project scaffold
- Status: **Complete**
- Created `gateway_app/` with Flask app structure (app/, api/, models/, services/, web/, templates/, static/, tests/)
- Created venv inside `gateway_app/venv/`
- Created `requirements.txt` (Flask, SQLAlchemy, Migrate, psycopg2, bcrypt, pgvector, numpy, pytest)
- Created `CLAUDE.md` at repo root referencing `../css_instrux/repo_css.md`
- Copied `pdhc.css` into `gateway_app/static/css/`

### 1.b Docker and database setup
- Status: **Complete**
- `Dockerfile` — Python 3.12-slim, port 9050
- `docker-compose.yml` — pgvector/pgvector:pg16 (port 9051), Flask app (port 9050)
- `.env` — all config variables per readme.md
- Container names: `gateway_pdhc_db`, `gateway_pdhc_app` (no collision with other repos)

### 1.c Database schema (incl. pgvector)
- Status: **Complete**
- Models created:
  - `InboundObservation` — composite key fields, FHIR observation JSON, resolution/validation status
  - `ObservationVector` — resolved GUID chain context + embedding (JSON for now, pgvector column ready)
  - `GuidResolutionCache` — upstream lookup cache with TTL
  - `ValidationLog` — per-observation validation records
  - `AuditLog` — GDPR-compliant audit trail with data_subject_guid and correlation_id
- All references via GUIDs (Rule 18)

### 1.d start.sh
- Status: **Complete**
- Kills 9050–9053 only (no interference with other repos)
- Activates venv, installs deps, starts Docker DB, runs migrations, starts gunicorn
- Ctrl+C graceful shutdown

### Phase 1 test results
- Results: `./results/2026-03-26T06-53-17Z_results/phase1_tests.txt`
- **8/8 tests passed:**
  - test_health_endpoint — PASSED
  - test_dashboard_loads — PASSED
  - test_stub_report_endpoint — PASSED
  - test_stub_feed_endpoint — PASSED
  - test_stub_download_endpoint — PASSED
  - test_stub_receipt_ack_endpoint — PASSED
  - test_404_api — PASSED
  - test_404_web — PASSED

---

## Phase 2 — PAT validation and composite key verification

### 2.a PAT validation middleware (PATs issued by request.pdhc)
- Status: **Complete**
- `PATValidationService` validates tokens by calling request.pdhc upstream
- Results cached in `guid_resolution_cache` with configurable TTL
- `@require_provider_token(scope=...)` decorator for endpoint protection
- Sets `g.provider_org_guid` and `g.contract_guid` from validated token
- Audit logging: `pat.validated` and `pat.rejected` events

### 2.b Composite key validation service
- Status: **Complete**
- `GrantValidationService` validates HMAC-SHA256 grant tokens
- HMAC formula: `HMAC(key=HMAC_SECRET, msg="{sr}:{patient}:{org}:{contract}:{expires}")`
- Checks: all 4 GUIDs present, HMAC validates, grant not expired
- `compute_grant_token()` for generating tokens (same algorithm as request.pdhc)
- Timing-safe comparison via `hmac.compare_digest()`

### Phase 2 test results
- Results: `./results/2026-03-26T06-58-58Z_results/phase2_tests.txt`
- **29/29 tests passed (21 new + 8 Phase 1):**
  - PAT: valid, missing, empty, expired, revoked, upstream unreachable, cache hit, scope check
  - Grant: valid key, with expiry, wrong patient/org/contract (403), forged token, expired grant, missing fields, HMAC deterministic, HMAC different inputs

---

## Phase 3 — Inbound observation reception

### 3.a Report submission endpoint
- Status: **Complete**
- `POST /api/v1/provider/report/{sr_guid}` — fully wired with auth
- `ReportIngestionService` implements full validation chain:
  1. PAT validated by `@require_provider_token(scope='write')`
  2. PAT org must match body.organisation_guid (403 ORG_MISMATCH)
  3. Composite key validated (4 GUIDs + HMAC grant_token)
  4. Observations validated against FHIR R5 schema
  5. Stored in `inbound_observations` with payload hash
  6. Audit logged (`report.received` and `report.rejected`)
- Idempotent: duplicate payload returns same receipt
- Supports guided mode (observations array) and manual/freeform mode

### 3.b FHIR R5 Observation validation
- Status: **Complete**
- `ObservationValidator` validates each observation:
  - Required fields: `transaction_guid`, `concept_guid`, `value`, `response_type`
  - Valid response types: numeric, categorical, text, boolean, dateTime
  - Type-specific value validation (numeric must be int/float, etc.)
- Validation results stored in `validation_log`
- Returns structured error details per observation index

### 3.c Receipt and acknowledgement
- Status: **Complete**
- `POST /api/v1/provider/receipt/{token}/ack` — protected by `@require_provider_token`
- `ReceiptService` logs acknowledgement in audit trail
- All protected endpoints now return 401 without token

### Phase 3 test results
- Results: `./results/2026-03-26T07-04-30Z_results/phase3_tests.txt`
- **49/49 tests passed (20 new + 29 previous):**
  - Report: valid submission, idempotent, missing/invalid token, scope mismatch, org mismatch, forged grant, missing composite key fields, missing payload, no JSON body, freeform payload
  - Validation: invalid response_type, numeric type mismatch, missing required fields, empty array
  - Receipt: ack, missing token
  - Feed stubs: auth enforced (401), returns 501 with auth

### 3.d Receipt protocol and integration probes
- Status: **Complete**
- Updated readme.md with receipt delivery protocol (tilläggsuppdrag from top_rules.md)
  - Gateway pushes receipt to `POST {PROVIDER_SERVICE_URL}/api/v1/receipts/ingest` after accepting data
  - Receipt includes: receipt_guid, sr_guid, patient_guid, org_guid, contract_guid, observations_stored, accepted_at, payload_hash
  - Fire-and-forget: doesn't block the 202 response
  - Provider.pdhc needs a new endpoint (documented in readme)
- Created `test_upstream_services.py` — 5 integration probe tests for live sibling services:
  - request.pdhc (9060): health, feed auth, report auth
  - plan.pdhc (9030): health
  - provider.pdhc (9070): health
- Tests skip gracefully when services are offline
- Created `pytest.ini` with `integration` marker

### Phase 3.d test results
- Results: `./results/2026-03-26T07-37-47Z_results/phase3d_integration_tests.txt`
- **49 passed, 5 skipped** (sibling services offline — tests skip with reason)

---

## Phase 4 — GUID chain resolution and vector storage

### 4.a GUID resolution service (transaction → careplan → plandefinition)
- Status: **Complete**
- `GuidResolutionService.resolve(sr_guid, transaction_guid)` resolves the full chain
- Fetches `GET /api/v1/ServiceRequest/<guid>` from request.pdhc (service-to-service auth via X-Api-Key)
- Parses `plan_definition_snapshot` to find matching transaction by action ID
- Also matches via deterministic GUID formula (same as request.pdhc's parse_service)
- Extracts: concept_guid, concept_name, response_type, activity_description, careplan context
- Results cached in `guid_resolution_cache` with configurable TTL
- Graceful degradation: stores `resolution_status=failed` when upstream unreachable

### 4.b Vector construction (experimental)
- Status: **Complete**
- `VectorService.build_and_store(observation)` — resolves chain + stores vector
- `VectorService.build_batch(sr_guid)` — vectorize all pending observations for a SR
- Vector stores: resolved_context_json (full clinical context), embedding_json (384-dim hash placeholder)
- Observation status: pending → resolved → vectorized (or failed)
- Embedding model: `text-hash-v0` (placeholder — will be replaced with sentence-transformers)
- Idempotent: building same observation twice returns existing vector

### 4.c Vector query endpoints (experimental)
- Status: **Complete**
- `GET /api/v1/vectors/by-patient/<guid>` — all vectors for a patient
- `GET /api/v1/vectors/by-careplan/<guid>` — all vectors under a careplan
- `POST /api/v1/vectors/similar` — similarity search (concept_guid match for now)
- `POST /api/v1/vectors/resolve/<sr_guid>` — trigger batch vectorization

### Phase 4 test results
- Results: `./results/2026-03-26T07-58-48Z_results/phase4_tests.txt`
- **69 passed, 5 skipped (20 new Phase 4 + 49 previous + 5 integration skipped):**
  - Resolution: full chain, second action, without transaction, unknown transaction, upstream 404, upstream unreachable, cache hit, cache stored, context dict
  - Vector: build+store, idempotent, batch, upstream failure, query by patient, query by careplan, query empty
  - Endpoints: by-patient, by-careplan, similar, resolve+vectorize

---

## Tilläggsuppdrag 2 — Observations viewer (provisional)

### Observations list and detail pages
- Status: **Complete**
- `GET /observations` — paginated list with patient GUID filter
  - Columns: received time, patient GUID, concept, value, provider, receipt status, resolution status
  - Receipt badge: "Sent" if `report.received` audit exists, else "Pending"
- `GET /observations/<guid>` — full detail view
  - Observation data, all GUIDs, resolved vector context (if exists), audit trail, raw FHIR JSON
- Nav link added to base.html, dashboard updated with phase status
- Templates use pdhc.css design system (12px base, PDHC colour tokens)

### Observations page test results
- Results: `./results/2026-03-26T08-13-02Z_results/phase4_with_pages_tests.txt`
- **79 passed, 5 skipped (10 new page tests + 69 previous + 5 integration skipped):**
  - List: page loads, shows observations, filter by patient, empty filter, receipt badge
  - Detail: page loads, 404, vector context shown, audit trail shown, FHIR JSON shown

---

## Phase 5 — Provider feed (poll mode support)

### 5.a Metadata feed endpoint
- Status: **Complete**
- `GET /api/v1/provider/feed` — proxies from request.pdhc with provider's PAT
- Forwards query params: `since`, `limit`, `cursor`
- Returns metadata only (GDPR data minimization)
- Audit logged: `feed.accessed`
- Returns 502 if request.pdhc unreachable

### 5.b Bundle download endpoint
- Status: **Complete**
- `GET /api/v1/provider/download/<sr_guid>` — proxies from request.pdhc
- Returns full FHIR Bundle + grant_token
- Audit logged: `bundle.downloaded`
- Returns 502 if request.pdhc unreachable, forwards upstream 404

### Phase 5 test results
- Results: `./results/2026-03-26T08-15-51Z_results/phase5_tests.txt`
- **89 passed, 5 skipped (10 new Phase 5 + 79 previous + 5 integration skipped):**
  - Feed: returns data, forwards query params, requires read scope, upstream unreachable (502), audited
  - Download: returns bundle, not found (404), upstream unreachable (502), audited, requires auth

---

## Phase 6 — Push delivery

### 6.a Push service
- Status: **Complete**
- `PushService.push_to_provider(url, bundle, push_secret)` — push FHIR Bundle to provider endpoint
  - Mutual auth via `X-Push-Secret` header
  - `X-Correlation-Id` generated and propagated
  - Configurable retry (PUSH_RETRY_COUNT, default 3)
  - Configurable timeout (PUSH_TIMEOUT_SECONDS, default 30)
  - Audit: `bundle.pushed` on success, `bundle.push_failed` on all retries exhausted
- `PushService.send_receipt_to_provider(url, receipt_data)` — fire-and-forget receipt delivery (tilläggsuppdrag 1)
  - Calls `POST {PROVIDER_SERVICE_URL}/receipts/ingest`
  - Uses X-Api-Key for service auth

### Phase 6 test results
- Results: `./results/2026-03-26T08-18-17Z_results/phase6_tests.txt`
- **101 passed, 5 skipped (12 new Phase 6 + 89 previous + 5 integration skipped):**
  - Push: success, mutual auth headers, retry on failure, retry then succeed, connection refused, timeout, audited on success, audited on failure, result serialization
  - Receipt: delivery success, delivery failure, connection error

---

## Phase 7 — Error handling, audit, hardening

### 7.a Standardized error responses
- Status: **Complete**
- All API errors: `{ "code": "...", "message": "...", "details": [...] }`
- HTTP status mapping: 400/401/403/404/405/409/422/500
- API routes get JSON, web routes get HTML
- APIError supports details array for validation errors

### 7.b Audit trail (GDPR compliant)
- Status: **Complete**
- Events logged: pat.validated, pat.rejected, report.received, report.rejected, feed.accessed, bundle.downloaded, bundle.pushed, bundle.push_failed, receipt.acknowledged
- All records include: actor_guid, data_subject_guid (patient), ip_address, X-Correlation-Id
- Endpoint path captured in payload_snapshot

### 7.c Security hardening
- Status: **Complete**
- HMAC_SECRET separate from Flask SECRET_KEY
- Grant token validation uses `hmac.compare_digest()` (timing-safe)
- Provider identity derived from PAT only, never from request params
- All provider endpoints require auth (verified)
- Health endpoint accessible without auth

### Phase 7 test results
- Results: `./results/2026-03-26T08-19-45Z_results/phase7_tests.txt`
- **118 passed, 5 skipped (17 new Phase 7 + 101 previous + 5 integration skipped):**
  - Errors: 404 API JSON, 404 web HTML, 401 format, 405 format, APIError with/without details
  - Audit: pat.validated event, pat.rejected event, includes IP, includes correlation ID, includes endpoint
  - Security: HMAC separate from Flask secret, timing-safe comparison, identity from PAT, health no auth, all endpoints require auth

---

## Phase 8 — Testing and integration

### 8.a pytest suite for all endpoints
- Status: **Complete**
- Full endpoint test script per Rules 9, 20
- Tests all API endpoints per capability statement:
  - Health, dashboard, observations page (unauthenticated)
  - Report: auth, write scope, JSON body, valid submission
  - Feed: auth, read scope, upstream proxy
  - Download: auth, upstream proxy
  - Receipt: auth, ack
  - Vectors: by-patient, by-careplan, similar, resolve
  - Method not allowed: GET on report, POST on feed, DELETE on health

### 8.b End-to-end integration test
- Status: **Complete** (via test_upstream_services.py — skipped when services offline)

### 8.c Full endpoint test script
- Status: **Complete**
- `test_all_endpoints.py` covers all 21 endpoint scenarios

### Phase 8 test results
- Results: `./results/2026-03-26T08-20-57Z_results/phase8_tests.txt`
- **139 passed, 5 skipped (21 new Phase 8 + 118 previous + 5 integration skipped)**

---

## Phase 9 — Frontend (gateway admin dashboard)

### 9.a Inbound observations viewer (tilläggsuppdrag 2)
- Status: **Complete** (see Tilläggsuppdrag 2 section above)

### 9.b Additional dashboard pages
- Status: **Complete**
- `GET /pats` — PAT activity grouped by provider org: validated/rejected counts, rejection rate, last seen, last IP
- `GET /audit` — Full GDPR audit log viewer: filter by event type (dropdown) + actor GUID, paginated 50/page
- `GET /grants` — Grant status: summary cards (active / expiring ≤24h / expired), view filter tabs, grant validity badge per row
- Nav links added to `base.html` (PATs, Audit, Grants); three dash-cards added to `dashboard.html`

### Phase 9.b test results
- Results: `./tests/test_admin_pages.py`
- **170 passed (19 new + 151 previous):**
  - PAT activity: page loads, shows provider, aggregates counts, filter by actor, empty state, non-PAT events excluded
  - Audit log: page loads, shows events, filter by event type, filter by actor, empty state, dropdown present
  - Grant status: page loads, active grant shown, expiring-soon filter, expired filter, summary counts, empty state, view tabs

---

## Phase 10 — Deployment preparation

### 10.a Documentation
- Status: **Complete**
- `docs/provider_receipt_protocol.md` — receipt protocol spec + provider.pdhc recoding instructions
  - Model definition, endpoint code, dashboard changes, config
- `readme.md` — full deployment plan with all 10 phases
- `progress.md` — detailed progress with test results per phase

### 10.b Server preparation
- Status: **Complete**
- `safe_restart.sh` — graceful restart script for web instance
  - Kills gateway ports (9050-9053), activates venv, starts Docker DB, runs migrations, starts gunicorn
  - Daemon mode with PID file and log rotation
- `.env` fully prepared with all config variables (Rule 23)
- Bootstrap SU key in .env for first deployment

### 10.c Web deployment
- Status: **Ready** (operator follows Rule 12 procedure)

---

## Tilläggsuppdrag 1 — Receipts for accepted AND rejected data

### Receipt on acceptance and rejection
- Status: **Complete**
- `_send_receipt()` in `report_ingestion.py` sends receipt for both accepted and rejected submissions
- Acceptance receipt: `accepted=True`, includes `observations_stored`, `payload_hash`
- Rejection receipt: `accepted=False`, includes `rejection_code`, `rejection_detail`
- All rejection paths (`_audit_rejection`) now trigger receipt delivery
- Receipt delivered via `PushService.send_receipt_to_provider()` (fire-and-forget)
- `PROVIDER_SERVICE_URL` config added to `config.py`

---

## Tilläggsuppdrag 3 — FHIR format alignment

### FHIR data format documentation
- Status: **Complete**
- `docs/fhir_data_format.md` — accepted resource types, field alignment, provider instructions
- Covers: guided mode (Observation), freeform mode, QuestionnaireResponse (future), patient characteristics
- Alignment table: provider sends ↔ gateway expects (all aligned)
- response_type → FHIR value[x] mapping documented

---

## Tilläggsuppdrag 4 — Downloadable documentation

### Documentation pages
- Status: **Complete**
- `docs/gateway_user_guide.md` — non-technical guide for operators
- `docs/gateway_technical_guide.md` — architecture, models, services, config, running, testing
- `docs/api_documentation.md` — full API reference with request/response examples
- `docs/authentication_guide.md` — two-layer auth explained (PAT + composite key)
- `app/web/docs.py` — download routes listing all .md files
- `templates/docs_index.html` — table with download buttons
- Docs nav link added to `base.html`

---

## Tilläggsuppdrag 5 — Provider.pdhc integration analysis

### Provider automation analysis
- Status: **Complete**
- `docs/provider_integration_analysis.md` — full analysis of `../provider.pdhc`
- Documented: current architecture (provider → request.pdhc → gateway)
- Identified 5 changes needed in provider.pdhc:
  1. Receipt ingestion endpoint (`POST /api/v1/receipts/ingest`)
  2. GATEWAY_SERVICE_KEY config
  3. Silent error handling fix in report_submission.py
  4. Payload storage in SubmissionReceipt model
  5. Dashboard for viewing gateway receipts
- Configuration gaps: PROVIDER_TOKEN, PUSH_SECRET, SYNC_ENABLED
- Full checklist for enabling automation

---

## Tilläggsuppdrag 6 — FHIR R5 compliance verification

### Compliance audit
- Status: **Complete**
- `docs/fhir_r5_compliance_verification.md` — full data traffic audit
- Verified 6 data exchange points:
  1. Report submission (Observation) — compact GUID-reference variant, resolves to full R5 via GUID chain
  2. Feed proxy (ServiceRequest) — compliant (upstream responsibility)
  3. Bundle download (Bundle) — compliant (upstream responsibility)
  4. Receipt delivery — not applicable (internal protocol)
  5. GUID resolution (SR, PlanDef, CarePlan) — compliant (reads R5 correctly)
  6. Vector context — not applicable (derived analytical format)
- FHIR R5 value type mapping verified: response_type maps 1:1 to value[x]
- Code systems (SNOMED CT, LOINC) resolved via PlanDefinition snapshot
- GUID references equivalent to FHIR R5 logical references (Reference.identifier)
- 3 minor gaps identified with mitigations: per-observation status, category, resourceType

---

## Tilläggsuppdrag 7 — Request completion and expiry tracking

### New model: ServiceRequestStatus
- Status: **Complete**
- `service_request_status` table tracks delivery state per service_request_guid
- Fields: status (active/completed/partial/expired), expected_transactions, delivered_transactions, total_observations, grant_expires_at, timestamps
- Properties: `is_expired`, `delivery_progress` (e.g. "3/5")

### New service: RequestCompletionService
- Status: **Complete**
- `track_delivery()` — called after each report ingestion, creates/updates status record
- `set_expected_transactions()` — updates when GUID resolution reveals PlanDefinition activity count
- `check_expirations()` — batch processor marks overdue active requests as expired/partial
- `_evaluate_status()` — logic: all delivered → completed, expired+observations → partial, expired+none → expired

### Integration with report_ingestion.py
- Status: **Complete**
- `_track_delivery()` helper calls `RequestCompletionService.track_delivery()` after successful storage
- Counts distinct transaction GUIDs delivered per service_request_guid
- Passes grant expiry from composite key

### Web page: /requests
- Status: **Complete**
- Lists all tracked service requests with status badges (Active/Completed/Partial/Expired)
- Shows delivery progress (e.g. "3/5"), total observations, grant expiry, timestamps
- Filter by status dropdown
- Pagination
- Status legend card
- Nav link added to base.html, dashboard card added

### Tilläggsuppdrag 7 test results
- **151 passed, 5 skipped (12 new tillägg 7 + 139 previous + 5 integration skipped):**
  - Tracking: creates new record, updates existing, completion detected, expired (no deliveries), partial (expired with deliveries), batch expiration check, set expected transactions, delivery progress property
  - Web: page loads, shows records, filter by status
  - Integration: report submission creates status record

---

## 2026-04-11 — SCOPE_VIOLATION + 503 receipt delivery hotfix

End-to-end fix for CGM → gateway.pdhc → cgm.pdhc data flow. Spans three repos (plan.pdhc, request.pdhc, gateway.pdhc, cgm.pdhc) but this entry covers the gateway.pdhc side.

### What was broken

1. CGM POSTs to `/provider/report/<sr>` were rejected with `SCOPE_VIOLATION`. Gateway was tagging observations with the *transaction's* `concept_guid` (procedure "CGM", `22d0f6c6-...`), but contract `return_scope` authorizes the *measurement* concept ("B-glucos", `1c34a590-...`). The two do not match → validation fails.
2. Receipts to CGM were 503 `not_configured`. Gateway was hard-coding `PROVIDER_SERVICE_URL` + `BOOTSTRAP_SU_API_KEY` with `X-Api-Key` header. CGM reads `GATEWAY_SERVICE_KEY` via `X-Service-Key`, and `GATEWAY_SERVICE_KEY` was empty in prod.
3. Client body was bloated — CGM was expected to pass `patient_guid`, `contract_guid`, `concept_guid` per observation, duplicating state gateway already has.

### What changed in gateway.pdhc

- `gateway_app/app/services/pat_validation.py` — `PATValidationResult` now carries `push_endpoint_url` + `push_secret` fields sourced from request.pdhc `/provider/validate-token` (which in turn reads them from the PAT record). Cache round-trip persists/restores them so both cache-hit and cache-miss paths populate `g.pat_result.push_endpoint_url/push_secret`.
- `gateway_app/app/services/report_ingestion.py`:
  - Enrichment loop now **overwrites** `obs.concept_guid` with `txn.goal_concept_guid` (measurement concept), stashing the original procedure concept on `obs.procedure_concept_guid` for audit. This is the SCOPE_VIOLATION root-cause fix.
  - SR context is fetched **before** grant validation. `patient_guid` is derived from `sr_context.patient_guid`, so the client no longer has to send it. A client-supplied `patient_guid` is still accepted as a cross-check and rejected with `PATIENT_MISMATCH` if it disagrees.
  - `_send_receipt` reads `push_endpoint_url`/`push_secret` from `g.pat_result` instead of global config → per-PAT routing.
- `gateway_app/app/services/push_service.py` — `send_receipt_to_provider(push_endpoint_url, push_secret, receipt_data)`. Derives the receipts URL from `push_endpoint_url` by swapping `/inbound/push → /receipts/ingest` (first wrong-derivation attempt produced `/api/v1/inbound/receipts/ingest`; fixed by stripping the full `/inbound/push` suffix). Sends `X-Service-Key`.

### Minimal client body (now supported)

```json
{
  "status": "in-progress",
  "grant_token": "...",
  "report_payload": {
    "observations": [
      {"transaction_guid": "...", "value": 6.2, "recorded_at": "2026-04-11T10:50:00Z"}
    ]
  }
}
```

Gateway derives `patient_guid`, `contract_guid`, `concept_guid`, `unit`, `response_type`, `range_*`, etc. from sr_context + transaction enrichment.

### Deploy

- scp'd `pat_validation.py`, `report_ingestion.py`, `push_service.py` to `/usr/local/www/gateway.pdhc/gateway_app/app/services/` on miserver.
- `./safe_restart.sh` — current gunicorn master pid **80953**.
- request.pdhc side (context_service.py goal_*fallback + provider.py /validate-token push field) deployed via `docker-compose up -d --build app` on that service.
- cgm.pdhc side (receipts.py fallback accepting `PUSH_SECRET`) deployed via scp + manual gunicorn TERM/relaunch (old master stuck in HUP respawn loop). Fresh master pid **80568**.

### Verification — full flow for SR `523d1227-132b-4d2a-8129-fdbb1519b039`

- POST to `https://gateway.pdhc.se/api/v1/provider/report/523d1227-...` with minimal body → **HTTP 202**.
- gateway_pdhc_db.inbound_observations row:
  - `concept_guid = 1c34a590-fc2d-430c-92e6-d123b95fe392` (B-glucos — **measurement, not procedure**)
  - `resolution_status = resolved`
- cgm_prod_db.gateway_receipts row:
  - `receipt_guid = 31c6ccb5-0c8e-4e1e-a3d6-bb65377a0875`
  - `observations_stored = 1`
- audit_log cutover: CGM POSTs flipped from `403 GRANT_TOKEN_INVALID` (10:50 UTC) → `202 OK` (10:51 UTC) after the grant_service.py hotfix from earlier in the session.

### 2026-04-11 afternoon — second round: persistent 422 on SR 78528324

User showed a CGM dashboard screenshot with three batches in Observation Log all marked "Failed". Investigation:

- Gateway access log confirmed CGM's streaming worker was POSTing every ~60s to `/api/v1/provider/report/78528324-...` and getting **422 VALIDATION_ERROR** on every attempt.
- Replaying the POST manually with the real `transaction_guid` (`27e61cc8-95b5-41b5-ab8f-21ec47285c52`) from the SR snapshot returned **202**. So gateway was fine — the CGM body was the problem.
- Root cause: `cgm_portal/app/services/acknowledgement.py :: _resolve_transaction_guid()` walks `careplan_json['activity'][]['detail']['extension'][]['_pdhc_transactions']` looking for a transaction_guid, and falls back to the literal string `'tx-glucose'` if that path isn't populated. Dumped the cached CarePlan for this task — it's a standard FHIR R5 CarePlan with `activity[].detail.code.coding[]` carrying the concept code but **no `_pdhc_transactions` extension anywhere**. So `_resolve_transaction_guid` always returns `'tx-glucose'`, the streamer sends that as the transaction_guid, gateway's enrichment loop finds no match in `txn_map`, leaves `concept_guid` and `response_type` unset, and the validator fires on both missing fields → 422.

### Fix — single-transaction fallback

Immediate unblock: added a single-transaction fallback in the enrichment loop that mirrors the single-goal fallback already in `request.pdhc/context_service._extract_transactions`. If `txn_map` has exactly one entry and the client's `transaction_guid` doesn't resolve, pick the single transaction and overwrite `obs.transaction_guid` with the real guid. Safe because:

- Most CGM-style SRs today have exactly one transaction.
- Gateway is already the authority for concept/unit/range fields — inferring the one and only transaction does not weaken any access control.
- For multi-transaction SRs the fallback is skipped (still 422), so providers aren't silently masked.

Deployed via `safe_restart.sh` — new gunicorn master **pid 83861**.

### Verification — full flow for SR `78528324-2ffd-4b7f-8499-942ddec9aa03`

| check | result |
|---|---|
| Manual replay with bogus `tx-glucose` id | HTTP **202** — `receipt_guid 7400fd4e-...` |
| gateway_pdhc_db.inbound_observations row (replay) | `transaction_guid=27e61cc8-... concept_guid=1c34a590-... (B-glucos) resolution_status=resolved` |
| Live CGM streaming batch at 12:18:01 UTC | stored with same enrichment — `concept_guid=1c34a590-...`, receipt `20ade390-...` delivered back to CGM |
| cgm_prod_db.gateway_receipts at 12:18:01 | accepted, `observations_stored=1` |

### Follow-up (not done today)

Long-term, gateway should surface transaction_guids in the CarePlan bundle that providers receive — likely a `_pdhc_transactions` FHIR extension on each `activity.detail` — and teach CGM's `_resolve_transaction_guid` to read it. That's the right answer for multi-transaction plans (diet + glucose + weight, etc.) where single-transaction inference can't save us. Tracked as an open design question, not a blocker for today's demo.

---

## 2026-04-19 — Ticket #90: late-arrival flag on inbound reports

Paired change with `request.pdhc`. See `request.pdhc/progress.md` for
the feed/download half.

### Changes on gateway.pdhc

- `app/services/sr_context.py` — `SRContextResult.period_end` returns a
  parsed, timezone-aware `datetime` (or None). Request.pdhc was already
  returning `period_end` in its `/internal/service-request/<guid>/context`
  response; the gateway side just didn't surface it.
- `app/models/inbound_observation.py` — new `is_late` boolean column
  (default False, indexed). Exposed in `to_dict()`.
- `migrations/versions/d1e2f3a4b5c6_add_inbound_observation_is_late.py`
  — adds the column via `batch_alter_table` (SQLite-safe).
- `app/services/report_ingestion.py` — `ingest()` computes
  `is_late = now > sr.period_end` once (None period = never late) and
  stamps every stored `InboundObservation` (including QuestionnaireResponse
  parent + child rows). Audit `payload_snapshot` and the provider receipt
  both carry the flag. Archived SRs are NOT gated — reports flow through
  the normal chain, just flagged.
- Tests: `tests/test_late_flag.py` (4/4) covers late / on-time /
  open-ended / archived-is-still-accepted paths; `tests/test_sr_context.py`
  gains two cases for period_end parsing.

### Test suite
- New: 12/12 pass (4 late-flag, 2 period_end, 6 prior SR context).
- Full suite: 240 pass, 8 fail — all 8 failures are pre-existing and
  unrelated to ticket #90:
  - 3 `test_push_service.TestReceiptPush.*` — stale test signatures
    (tests call `send_receipt_to_provider(url, dict)` but the actual
    method signature is `(url, secret, receipt_data)`).
  - 1 `test_report_submission.TestContractScope.test_concept_not_in_scope`
    — test overrides `concept_guid` in the body but gateway overwrites
    `concept_guid` from the SR context (intentional anti-forgery), so
    the test no longer exercises what it claims.
  - 1 `test_observations_page.TestObservationDetail.test_detail_shows_fhir_json`
    — template text no longer contains literal "FHIR Observation JSON".
  - 3 `test_upstream_services.*` — smoke tests against live upstreams
    that aren't running in this env.
- Confirmed pre-existing by re-running these tests with ticket #90's
  edits not yet applied; same failures.

### Pre-deploy plan (as of 2026-04-19T15:37Z)
**Not deployed.** Requires migration `d1e2f3a4b5c6` before the app image
is rebuilt — order is:
1. `scp` the source across (see changed_files.md for list).
2. `docker-compose up -d --no-deps --build app` on miserver:/usr/local/www/gateway.pdhc/current.
3. `docker exec <app container> flask db upgrade` to run the migration.
4. Probe `/healthz` and submit a test report against an SR with
   `period_end` in the past; expect `is_late: true` in the accepted
   response.

Waiting for operator greenlight. Per §14 of root CLAUDE.md, deploys
(especially migrations) stay explicit.

> **Note**: Phase A pre-flight (2026-04-19T18:34Z) invalidated step 2
> above — gateway.pdhc runs bare-metal gunicorn, not Docker. See the
> Deploy status block below for the actual path taken.

### Deploy status
**Deployed to macmini 2026-04-19T18:42Z.** Note: gateway.pdhc runs
**bare-metal gunicorn**, not Docker — only `gateway_pdhc_db` is
containerised. App lives at `/usr/local/www/gateway.pdhc.se/gateway_app/`
(`.se` suffix), pidfile at `/usr/local/www/gateway.pdhc.se/gunicorn.pid`,
bind `127.0.0.1:9050`. Original deploy plan (docker-compose rebuild)
was wrong — revised to scp + venv `flask db upgrade` + `safe_restart.sh`.

Shipped (sha-verified): `sr_context.py`, `inbound_observation.py`,
`report_ingestion.py`, `migrations/versions/d1e2f3a4b5c6_…py`.
Alembic head advanced `c85ba6a368c2 → d1e2f3a4b5c6`. `\d
inbound_observations` confirms `is_late boolean NOT NULL DEFAULT false`
column + `ix_inbound_observations_is_late` index. All 6278 existing
rows defaulted to `is_late=false` (safe backfill, no false positives).

`safe_restart.sh` completed cleanly; new PID 55063. `/api/v1/health`
returns 200 `{"status":"ok","database":"connected"}` on both
internal and external. Pre-backup at
`~/backups/20260419T183459Z_ticket90_preflight/gateway_pdhc_db.pgdump`
(1.3M).

End-to-end late-flag test against prod data: no existing SRs have
`period_end` set, so the `is_late=true` branch will only be exercised
on new SRs created after ticket #90's request.pdhc-side UI surfaces
the field. Schema + code paths verified; runtime-behaviour verification
deferred to first real late submission.

---

## Ticket #93 — 10-min idle auto-logout did not work on gateway.pdhc

### Root cause (2026-04-20T19:08Z)

`app/services/sso_service.py::get_access_blob()` returned
`session.get('access_blob')` directly — the access blob was cached in
the Flask session cookie and never re-checked with SSO. Other pdhc
services (request.pdhc, plan.pdhc, dashboard.pdhc) call
`validate_sso_token(session['sso_token'])` on every call via the
ticket #50 pattern; that's what makes SSO-side idle expiry (10 min)
visible downstream. gateway.pdhc missed that patch.

Secondary: no `PERMANENT_SESSION_LIFETIME` set → Flask's 31-day default.

### Fix

- `gateway_app/app/services/sso_service.py` — rewrote `get_access_blob`
  to re-validate against SSO every call. Added `_clear_sso_session`
  helper that pops `sso_token`, `access_blob`, `role` on rejection.
- `gateway_app/config.py` — added
  `PERMANENT_SESSION_LIFETIME = timedelta(hours=8)` so the local cookie
  can't outlive its SSO counterpart.

### Deploy (2026-04-20T19:08–19:10Z)

Server backups created:
- `…/app/services/sso_service.py.bak.20260420T190832Z`
- `…/config.py.bak.20260420T190832Z`

scp'd both files; sha256 verified local == server. Ran
`safe_restart.sh`: graceful stop → pip install -q → flask db upgrade
(no-op, no migration) → gunicorn daemon on 127.0.0.1:9050. Health OK
on first attempt, new PID 40485.

Smoke: `GET /` anonymous → 302 auth/login (unchanged). `GET
/observations` anonymous → 302 auth/login (unchanged). `GET
/api/v1/health` → 200 `{"status":"ok","database":"connected"}`.

Real idle-timeout verification requires an authenticated browser
session idle for 10+ min — deferred to operator check.

### Side effect

Each authenticated gateway.pdhc request now makes one HTTP call to
`sso.pdhc/api/auth/me/service`. Same overhead request.pdhc already
accepted with ticket #50. Latency impact: ~20–50ms per request on the
LAN, negligible.

---

## Access-model reform X2 (#408) — 2026-07-04 (commit 29b0e13)

gateway is the reference implementation for universal
`X-Operator-Session-Id` propagation (Lag 2022:913 chain-of-custody).
- New helper `sso_service.outbound_session_headers()` — forwards the
  operator session id, or `{}` when none (machine-to-machine stays
  header-less). Accepts an explicit `session_id` for non-request-context
  callers.
- Attached on every synchronous onward call: `sr_context`→request,
  `contract_scope`→contract, `feed_service`→request, `analyse_client`.
- Async gateway→cdr1 forwarder: new nullable column
  `cdr_delivery_log.operator_session_id` captured at all 4 ingest sites,
  replayed as `X-Operator-Session-Id` at delivery so the chain survives
  the queue gap. Migration `e9f0a1b2c3d4` (single head).
- `session_id` = JWT `sid` (#191), already live → NO deploy dependency.

Tests: `tests/test_x2_session_propagation.py` (7, all pass). #408 left
open (cross-cutting); remaining per-repo adoption in continuation #423.
Operator: run `flask db upgrade` to add the column at next gateway deploy.

Note: 10 pre-existing test failures in this repo (test_sso_auth.py
auth-fixture drift + one stale contract-scope test + a test-isolation
state-leak) are unrelated to X2 — filed as cleanup #424.

---

## 2026-09-23 — #666: the submitter may declare who AUTHORED the data

312 tests pass (304 + 8). Not deployed. The population half of cdr #665, which
is live on cdr1.

The gateway knows who **submitted** a report — the PAT is authenticated and
the submitter cannot lie about it. It cannot know who **authored** it; only
the submitter knows that. Everything here follows from that asymmetry:
`author_org_guid` is **declared**, optional, and NULL when unstated.

**No backfill and no default.** `author = provider` would be a guess, and once
written a guess is indistinguishable from a value the submitter actually
declared. Same decision as cdr #665, for the same reason.

**`performer` was NOT repurposed, and this is the judgement call in the
ticket.** FHIR's `performer` means "who is responsible for the observation" —
semantically the author — so this platform carrying the *submitter* there is
arguably wrong, and the ticket asked me to reconsider it.

I checked the consumers first, as the ticket said to. cdr's backfill CLI reads
`performer` back into `provider_org_guid`, and external partners may read it
too. Changing what an existing field *means* is a silent breaking change:
nothing errors, the values simply start meaning something else. A new
extension costs nothing, so the author gets
`urn:pdhc:fhir:extension:author-organization` alongside the other pdhc
extensions, and a comment in the builder records plainly that **on this
platform `performer` carries the submitter**.

**A bug the tests caught.** The forwarder read `log_row.author_org_guid`
directly where the builder used `getattr`. That broke on stub rows — and it
would have broken in production too, because the forwarder drains a **queue**
and can legitimately meet a row enqueued before the column existed, during a
rolling deploy or from a backlog. Both are defensive now, for that reason
rather than to make a test pass.

**Ordering for deployment:** cdr #665 is already live on cdr1, so the CDR will
accept the field the moment the gateway starts sending it. Nothing breaks if
the gateway is deployed later — the field is simply absent, which is the same
as today.

---

## 2026-09-23 — #666 DEPLOYED. The author_org chain is live end to end.

gateway health 200, alembic head `b2c3d4e5f6a7`,
`cdr_delivery_log.author_org_guid` and its index present. cdr1 still 200.

**Verified in the running containers, not inferred:** a row carrying
`author_org_guid` produces `performer = org-SUBMITTER` (unchanged) *and* an
`author-organization` extension carrying `org-AUTHOR`; the forwarder sends the
field in `clinical_context`; cdr1's ingest pipeline accepts it. The pair
#665/#666 now works end to end.

**The divergence check found two files again**, and again they were not mine:
`api/observations.py` and `services/analyse_client.py`, both carrying **#540**
(analyse-pull repointed from dashboard.pdhc to analyse.pdhc). Local git has
the change; production does not.

Inspected before deciding: the differences are **prose only** — both versions
use `ANALYSE_BASE_URL`, and production has it set to
`http://host.docker.internal:9110`, which *is* analyse.pdhc. **So #540 is
already live via configuration; only the comments are stale.** Left untouched,
because a minimal deploy is easier to reason about and to roll back, and prose
drift is harmless.

That is two deploys today where checksumming the tree found unexpected
divergence. On cdr1 it mattered — a wholesale copy would have shipped an
authorisation change. Here it did not. The check is worth running either way,
because you cannot tell which case you are in until you look.

## #708 — sibling smoke for gateway.pdhc (2026-09-30)

`deploy/smoke_siblings.py`, run inside the container:

```
docker exec gateway_pdhc_app python deploy/smoke_siblings.py
docker exec gateway_pdhc_app python deploy/smoke_siblings.py --json
```

Read-only, exit 0 only if everything passed. **All 9 checks pass** — gateway,
the busiest boundary on the platform, is correctly wired to all six siblings.

### Why a read-only smoke can test write endpoints

Most of what gateway does to a sibling is a write: forward an observation to
cdr1, validate a grant, notify a completion. A smoke must not perform those.
So for each it distinguishes the two answers that actually matter:

- **401 / 403** — the credential is wrong. A real finding.
- **a structured refusal** — the boundary works and the sibling said no.

"Cannot reach request.pdhc" and "request.pdhc rejected my service key" look
identical in a log and have completely different fixes. Measured results:
grant/validate → 400, completion → 404, validate-token → 401 (correct: that
route is unauthenticated by design, so rejecting a bogus token *is* it
working), cdr1 → 200, analyse → 400 carrying analyse's own error body.

### Two guards against the smoke itself being wrong

**Paths are verified against the clients.** `PATHS` maps each probed path to
the client module that must contain it, and the first check asserts it. That
exists because the first analyse smoke tested `fhir/Observation` — a path I
invented — and would have reported a green boundary no code uses.

**Config comes from `create_app()`**, never from a literal, so the smoke
cannot pass while production is misconfigured.

### Three mistakes of mine, all caught by running it

1. I checked `app.config["IPS_BASE_URL"]` and reported it missing. It is
   deliberately env-resolved: `ips_client` does
   `config.get(...) or os.environ.get(...)` at both the call site and the
   constructor. The code is intentionally robust; my check was too narrow. I
   was one step from filing a defect that does not exist.
2. I sent `Authorization: Bearer <GATEWAY_PDHC_SERVICE_KEY>` to ips and got a
   401 that looked like a finding. The client presents
   `ApiKey <IPS_API_KEY>` — a service key is not an ips credential. Fixed by
   driving `_default_client()` instead of hand-rolling headers, so the smoke
   cannot disagree with production about which credential is correct.
3. The analyse check passed on a bare non-401, which a proxy error would also
   satisfy. Tightened to require analyse's own JSON body.

### Worth noting

`IPS_BASE_URL` and `IPS_API_KEY` are the only sibling settings gateway does
not register in `app.config` — they are resolved from the environment. It
works and is deliberate, but it is inconsistent with the other five and is
the kind of difference that misleads a reader. Not filed; noted here.

## 2026-10-06 — #776 stop dropping the provenance we already fetch

The CDR recorded `plan_definition_guid` and `requesting_org_guid` on **0 of
7,416** rows. The cause was not a missing integration: #490 already has the
forwarder call `SRContextService.fetch()` against request.pdhc and receive both
values. They went into the FHIR projection and into `contract_scopes`, and were
then left out of the `clinical_context` dict — the one block cdr reads to build
its ClinicalContext row.

cdr's ingest has mapped `plan_definition_guid`, `requesting_org_guid` and
`requester_user_guid` since #302, aliases included. It was waiting for a sender.

So this is gateway-only: no cdr change, no migration, no dependency on #769.

Three fields added to the block, plus two properties on `SRContextResult`.
`or None` on each, because cdr stores NULL rather than defaulting (#665) and an
empty string would make "not declared" indistinguishable from "declared blank".

### Why the existing tests did not catch it
`test_forwarder_restores_provenance` asserts on the FHIR projection — `basedOn`
carries the PlanDefinition reference, so it passed throughout. Nothing asserted
on the `clinical_context` block at all. The five new tests do, and four of them
fail against the pre-#776 code; verified by reverting the three lines.

### The constraint: a request.pdhc outage must not block clinical data
The `except Exception` around the fetch is unchanged and now covered by a test:
on an outage the observation still delivers, the three new fields are `None`,
and `service_request_guid`/`transaction_guid` — which come from the log row, not
the fetch — still arrive. Degrading provenance is right; blocking delivery is not.

Also unchanged: `getattr` for queue rows enqueued before a column existed, and
additive keys only, so gateway and cdr deploy in either order.

### Live verification
Built a payload from a real delivered row on the running gateway:

    plan_definition_guid   febf8ec1-…   (Asthma home monitoring)
    requesting_org_guid    7d55624c-…   (UAS — a CLINIC)
    requester_user_guid    2cb56f37-…

Worth noting `provider_org_guid` on the same row is `7a69ab02` (MeditunerAB, a
provider). The two are different organisations playing different roles, and the
CDR now records both — which is the distinction #768 turns on.

`CdrDeliveryLog` unchanged at delivered 354 · skipped 6 · failed 0 · pending 0.
Gateway health 200, sibling smoke 9/9, platform 39 containers 0 unhealthy.
316 tests pass (was 311). Predeploy backup
`~/backups/predeploy/gateway.pdhc/20261006T144311Z` with the rollback image id.

**Note `cdr_delivery_log` has no `plan_definition_guid` column**, so the value
exists only during the live fetch: a delivery retried after its ServiceRequest
is archived will carry NULL, honestly. Storing it on the log row would make
retries self-contained — a candidate follow-up, not done here.

## #871 — one response_type vocabulary (2026-11-04, code done, not deployed)

The ticket said "ROWS in plan and a TUPLE in gateway". That framing is wrong,
and the measurement is the useful part: the disagreement was **inside gateway**,
between its own producer and its own two consumers, with no network between
them.

| where | values |
|---|---|
| producer `_extract_qr_answer` | numeric text boolean **date datetime choice** |
| consumer `_SURVEY_TYPES` | categorical boolean text dateTime graph |
| consumer `VALID_RESPONSE_TYPES` | numeric categorical text boolean dateTime graph |

`text` and `boolean` matched, which is why nothing ever showed. Three did not:
`choice` against `categorical`, `datetime` against `dateTime` (a **case**
difference), and `date`, which appeared in no consumer at all.

**What it cost.** `test_categorical_is_codeableconcept_not_quantity` calls
quantity-coercion of a coded value "the core corruption bug" and fixes it under
#489 — for the spelling `categorical`. The questionnaire producer spelled it
`choice`, so every coded questionnaire answer reached the builder's `else`
branch, which blind-`float()`s. A Likert "5" or a coded "100" was written to the
clinical store as a `valueQuantity`: a number where a code belonged. The fix
existed, was tested, and the producer routed around it.

**Why no test caught it.** All 31 pre-#871 `response_type` references in the
suite use canonical spellings; not one uses `choice`, `datetime` or `date`. The
suite exercised the vocabulary the consumers understand and never the one the
producer emits — the tests and the producer disagreed, and the tests won. The
keeper test now reads the producer's returns from the **parse tree** and
requires each to be in `CANONICAL`.

**Scope, measured rather than assumed.** Live on the QuestionnaireResponse path
ONLY — `_store_questionnaire_response` never calls the validator, so its
children go straight to the forwarder and the builder. The provider-report path
(`ingest`) validated against the canonical six all along and refused anything
else at submit, so `choice` could never arrive that way. cdr1 has **zero**
non-test readers of the field; rosetta's only references are test fixtures
already using canonical spellings, so normalising `build_canonical_observation`
sends rosetta what its own test assumes.

**Two corrections to my own earlier reading, both from measuring:**

- I said the validator "validates an unknown type with nothing". True of
  `_validate_value_type`, which has no `else` — but **unreachable**, because
  `_validate_single` already refuses anything outside the tuple. An
  overstatement; the `else` was added anyway, as a guard against a seventh
  type, and says in its comment that it is unreachable today.
- My first handler-order test compared `except` clauses across the whole
  function. `run_forwarding_cycle` has a second `try` around the row claim, so
  the comparison spanned two unrelated blocks and **would have failed on
  correct code**. Scoped to the owning `Try` node. Same shape as CLAUDE.md §7:
  a pattern applied at a granularity the thing does not live at.

`SURVEY_TYPES` is now **derived** (`CANONICAL` minus `numeric`) rather than
written, which is the ticket's real ask, and a control asserts the derivation
reproduces the old hand-written tuple exactly. `VALID_RESPONSE_TYPES` was a
sixth copy and is now an import. The aliases are deliberately **not** applied in
the validator: they bridge rows gateway itself already queued, while the
provider submission contract stays canonical.

364 tests pass / 4 skip (was 317). Five mutations — producer reverted, builder
un-normalised, `SURVEY_TYPES` hand-written, `normalise` swallowing an unknown,
handler order flipped — fail 2, 7, 1, 6 and 1 tests respectively.

**Not done, deliberately:** rows already in cdr1 from the QR path carry the
wrong `value[x]`. That is a data question needing a count against cdr1 before
anyone decides to restamp; it belongs in its own ticket.

### Deployed 2026-11-04, and the baseline gate paid for itself

`docker-compose up -d --build --no-deps app` at
`/usr/local/www/gateway.pdhc.se/gateway_app` (note the `.se` suffix — the deploy
dir is NOT `/usr/local/www/gateway.pdhc`). Predeploy backup
`~/backups/predeploy/gateway.pdhc/20261104T161745Z`, rollback image
`sha256:44b80710a167`.

The three-way gate — HEAD vs server disk vs container — was **clean** on all
five modified files, so there was no server-side edit to preserve. Pinning was
checked first: all 14 direct dependencies carry `==`, SQLAlchemy explicitly, so
the `--build` was not also a dependency upgrade (#785).

**Verified by behaviour inside the deployed container, not by status:**

| input | result | |
|---|---|---|
| `choice` | `valueCodeableConcept`, survey | was valueQuantity / laboratory |
| `datetime` | `valueDateTime`, survey | was valueString / laboratory |
| `date` | `valueDateTime`, survey | |
| no response_type | `valueQuantity`, laboratory | **CONTROL** — the coercion branch still exists, so the rows above mean the type is understood, not that the branch was deleted |
| declared unknown | refused by name | **CONTROL** |
| `numeric` | `valueQuantity` | unchanged |

File hashes inside the container match the local files exactly, so the change is
in the IMAGE rather than a `docker cp` artifact. `/api/v1/health` 200 (200
before), `cdr_delivery_log` unchanged at delivered=361 skipped=6 failed=0
pending=0, sibling smoke 9/9. `tests/` is absent from the image by design
(`.dockerignore:17`), so the 47 tests were run locally against byte-identical
files and the deployed image was verified by behaviour instead — stated rather
than implied.

**The gate found a latent outage (#930).** gateway's REPO compose carried a bare
`postgresql://` while the DEPLOYED one already said `postgresql+psycopg2://`.
Measured in the running container: SQLAlchemy 2.1.3 pinned, psycopg v3
**absent**, psycopg2 present — and SQLAlchemy 2.1 resolves a bare scheme to
psycopg v3. So a rebuild from the repo file would have crash-looped gateway,
and this deploy only escaped it by using the deployed compose. The repo copy is
now fixed; a sweep found 7 other repo composes still bare.

Two instrument errors of mine during the deploy, both caught and both the same
shape as the ones #871 is about:

- A nested heredoc (`<<'PY'` inside `ssh 'bash -s' <<'EOF'`) was eaten by the
  outer one, so the behaviour check printed **nothing**. An empty output is not
  a pass; it was redone through a staged file.
- My "did the compose fix land?" check was `grep -oE 'postgresql.*://' | head -1`
  — which matched **my own new comment** explaining the fix, and reported the
  bare form. Minutes after filing #930, whose body warns about exactly this. The
  honest check strips comment lines first, and then finds exactly one live DSN,
  `+psycopg2`.


## 2026-11-19 — OUT_OF_SCALE (operator: "skalkontroll")
- MMD sent stress 8 and 9 on a 1-7 scale and both were stored: gateway checked no ranges at all, and stress had no range in the frozen plan. Now each value is checked against its CONCEPT scale (scale_min/max from request.pdhc = plan concept range_low/high). Outside -> dropped with code OUT_OF_SCALE in observations_rejected, rest of the report stored (action partial); all outside -> 422 OUT_OF_SCALE. The clinical target range is never a reason to refuse. +3 tests (2 fail against the old code), suite 372 passed.
- DEPLOYED 2026-11-19 (overlay; rollback tag `:pre_scale`, files `*.pre_scale.<ts>`). Baseline ok, health 200, hashes ok. Verified in production: a4dbcff2 transactions carry their concept scales.

## 2026-11-22 — #1025 eps rename code DEPLOYED

- Overlay image on the running one, baseline-hashed first; rollback tag `:pre_eps`, replaced release files kept as `*.pre_eps.<ts>`.
- Health 200 and file hashes verified in the container; sibling smoke green before (pre-rename smoke) and after.
- No behaviour change until `EPS_*` is set in .env: operator script `/tmp/epsdep/eps_env.sh <group>` (refuses until https://eps.pdhc.se answers as eps.pdhc).



## 2026-11-22 — #1047 spärr filter fails closed (NOT deployed)

- **Defect.** `ips_client.fetch_active_blocks` returned `[]` for an unset eps address, a network error and every HTTP >= 400, and read the list from `blocks`/`entry` while eps sends `items`. So a refusal AND every successful answer read as "no blocks", were cached 30 s, and `GET /api/v1/observations` passed every row. Measured in production the same day: eps answered 403 to gateway's key (fixed on the eps side since: the key now holds `blocks:read`).
- **Fix.** Only 200-with-empty-list and 404 mean "no blocks". Everything else raises `BlockStateUnknown(reason)` and is never cached. The list is read from `items`, then `blocks`, then `entry`. An active block that arrives redacted / without its source is unknown, not "no block". The observation read withholds the rows of a patient whose state is unknown, says so in the Bundle (`meta.tag` + `warnings[]`, counts only), logs `sparr.block_state_unknown` and audits `observations.sparr_unknown`.
- **Flag.** `SPARR_FAIL_CLOSED`, default ON; `false/0/no/off` = shadow (rows pass, logged). No .env change is needed to enforce.
- **Tests.** `tests/test_sparr_fail_closed_1047.py`, 41 tests through the real route, only `requests.get` patched. Against the pre-change code 35 fail (the 6 that pass are the unchanged behaviours: auth, 200-empty, 404, `blocks`/`entry` parse, good answer cached). 13 mutations of the new code each fail the tests written for them. Suite: 407 passed / 5 skipped before, 448 passed / 5 skipped after.
- **Seven older tests were passing BECAUSE of the defect** (`test_observations_endpoint`, `test_audit_granularity`): eps is unset under test and "unset" came back as an empty block list. They now state "no blocks" on purpose (autouse fixture in those two modules).
- **Consequence when deployed.** With eps answering gateway's key (verified by the coordinator), behaviour changes only where it should: real blocks now apply, and an eps outage withholds rows for its duration instead of showing them unfiltered. `deploy/smoke_siblings.py`'s eps check now FAILS (raises) on a 401/403 instead of passing on an empty list.


## 2026-11-22 — #1043 patient app: EPS review marker, nested forms, feed filter (NOT deployed)

Measured first (epic #1039): feed and download are pure proxies of request.pdhc, so their content was added there (request.pdhc ec2ae0f). In gateway:
- **QuestionnaireResponse extraction read top-level items only** and marked a child without an item `code` as `skipped`. The patient EPS form nests every field one level down in a repeating `<section>.entry` group and codes nothing, so NOTHING from it would have reached the CDR.
- **Now:** nested items are walked; each group instance gets a `group` id (`<receipt guid>/<n>`); a review report's children are forwarded keyed by linkId, with `review_required: true`, `link_id`, `group`, `data_origin` and `patient_org_guid` in `clinical_context`. Coded answers of a review report are stored as their code.
- **Review claim** = EPS canonical, or the `eps-review` tag, or body `review_required: true`. From a PAT without `patient_generated`: 403 `REVIEW_REQUIRES_PATIENT_GENERATED`, nothing stored.
- **Never forwarded without the patient's organisation:** refused 503 at ingest when request.pdhc names none; captured on the row; the forwarder holds and retries if it still has none.
- Feed proxy forwards `?patient_guid=` and the audit row names the patient.
- Tests: `tests/test_eps_review_1043.py`, 30, through the real report route with auth ON and the REAL form (`tests/fixtures/eps_patient_v1.json`, byte copy, drift-guarded); only `requests.get/post` patched. 22 of 29 fail against the old ingestion/forwarder code; 27 mutations each fail their tests. Suite 448 -> 478 passed, 5 skipped.
- Seam check (scratch, not committed): the 11 payloads gateway produces for the form were posted to cdr.pdhc's real ingest (local test app, 438d6e3): 11 x 202, all `review_status = pending`, `patient_generated`, patient org and `group` stored.
- Known: a retried review delivery that exhausts the 5-attempt budget ends `failed` like any other row and needs a manual requeue. The label sent is the item `text` from the response; if the client sends none, the linkId is the label.


## 2026-11-22 — #1043 feed patient guid only for the patient app (NOT deployed)

- Operator decision: `patient_guid` on feed items and the `?patient_guid=` filter only for a PAT with scope `patient_generated`. request.pdhc enforces it at the source; gateway refuses the filter by name (403 `PATIENT_FILTER_REQUIRES_PATIENT_GENERATED`, audited, request.pdhc not asked) and strips the key for an unscoped PAT, also when request.pdhc sends it anyway.
- Tests through the real feed route with real PAT validation: scoped sees and filters; unscoped gets the pre-#1043 item byte for byte (fixture) and the named refusal. 7 mutations each fail. Suite 478 -> 482 passed, 5 skipped.


## 2026-11-22 — #1049 patient card: POST /api/v1/patient-card (NOT deployed)

- **Built** to contract s7.3: service-key door (`X-Source-Service: patientapp.pdhc` + `X-Service-Key` vs `PATIENTAPP_PDHC_SERVICE_KEY`, constant time, empty admits nobody, this route only, AUTH_DISABLED ignored); body validation with the section rule at every depth; eps asked on every submission (`/patients/<guid>/clinics`, gateway's own eps key; ACTIVE unit match on `care_unit_guid`/`organisation_guid`; 404, inactive clinic, other-patient `X-PDHC-Patient-Guid` = 403 `patient_not_at_unit`; any failure = 503 `eps_unavailable`, nothing stored); rows built by the s3.2 extraction plus `card_section`, `card_version`, `source_service = patientapp.pdhc`, performer = the patient; 202 `{receipt_token, rows}`; audited (`patient_card.received` / `.rejected` / `.duplicate` / `.auth_rejected`). Idempotent per `card_version`; reuse with other content 409.
- **No-ServiceRequest flow.** Checked every place that assumed one: the forwarder's required-field guard (now per row kind, card rows recognised by their marker), `_build_payload` (no SR fetch when none), the builder (`basedOn` already conditional; performer = Patient with no identifier, so the CDR's `org_guid` stays NULL instead of holding a patient guid), receipt push / completion tracking / contract scope (not called on this path), dedup and receipt lookups (all filter on an SR guid, so NULL-SR rows never match them).
- **Tests.** `tests/test_patient_card_1049.py`, 49, through the real route with the real key check; eps and the CDR faked at `requests.get/post`. 24 mutations of the new code each fail the tests (all on assertions). Suite 484 passed / 5 skipped before, 533 passed / 5 skipped after.
- **Not verified:** against the real eps clinics route or the real cdr ingest (cdr's s7.4 `card_section`/`card_version` columns are being built in parallel); the CDR's handling of `performer` without identifier was read in code, not run.


## 2026-11-24 — #1054 observation status from the source (record.pdhc stage 2) (NOT deployed)

- **Status.** `Observation.status` now comes from each observation entry's own `status`: `preliminary`, `final`, `amended`, `corrected`, `entered-in-error`; absent/null → `final` (every existing integration — provider1 and cgm send no status today). Anything else is a per-observation `422 VALIDATION_ERROR` naming `observation_index` + `field: status`, nothing stored; never coerced to `final`. The builder hard-coded `final` until now.
- **Identifier.** `result_id` (string, 1–128) → `Observation.identifier` `{use: official, system: https://gateway.pdhc.se/fhir/NamingSystem/provider-result/<PAT provider org>, value}`. Neither provider1 nor cgm sends a result id today, so nothing changes for them until they do. `amended`/`corrected`/`entered-in-error` require `result_id`.
- **Dedup.** The per-observation key is unchanged for `final` (identical resends ignored as before; pre-#1054 rows still dedupe). For other statuses the key also covers status, result_id, value, value_display — without that, a correction (same tx + recorded_at) was dropped as `duplicate_prior_submission`. The SR-level `payload_hash` fast path is untouched.
- **One module**: `app/services/observation_status.py`; called by the validator, `report_ingestion` (dedup) and the builder.
- **Tests.** `tests/test_observation_status_1054.py`, 29, through the real report route and the real builder over the stored row. Suite 533 passed / 5 skipped before, 562 / 5 after. 8 revert-the-fix controls each fail their tests (incl. "missing status still yields final" and "invalid status refused"); one control first passed for the wrong reason (the "pre-#1054 row" test stored its row with new code) and the test was fixed to write the legacy key.
- **Docs.** `gateway_app/docs/api_documentation.md` (provider-facing: fields, correction procedure, errors), `gateway_app/docs/gateway_technical_guide.md` (contract with cdr, dedup).
- **Deploy notes.** No migration, no `.env`. Deploy BEFORE or WITH the cdr versioning side; cdr already reads `fhir_resource.status` (ingest_pipeline.py), so a `corrected` arriving at a cdr without versioning would be stored as a second observation with that status. Provider portals (provider1, cgm) need their own change to send `status`/`result_id`; nothing breaks if they don't.

### 2026-11-24 — #1054 adapted to the cdr contract (same day)

The cdr agent's contract: cdr versions on `fhir_resource.id` (same id + same patient + same source service), NOT on `identifier`; status is required on a new version; 409 on final/amended/corrected → preliminary and on anything after entered-in-error. Changes:
- **Stable id.** With `result_id`, `Observation.id = uuid5(NAMESPACE_URL, "<system>|<result_id>")`, system per PAT provider org. Without it, unchanged (`raw['id']` or row guid). `identifier` kept as provenance only.
- **New column** `cdr_delivery_log.source_observation_id` (migration `d4e6f8a0b2c5`, nullable, indexed, no backfill). Verified on scratch SQLite: upgrade, downgrade, upgrade, single head (the full chain is Postgres-only, so the prior head was stamped).
- **Transitions refused at ingestion, per item** (`observations_rejected`, codes `STATUS_TRANSITION_REFUSED` / `RESULT_ID_REUSED`; all refused → 409), because a cdr 409 at the async forwarder would never reach the provider. Previous state = latest non-`failed` row with the same id.
- **Forwarder ordering hold**: a row waits (no attempt spent) while an older `pending` row of the same result exists, so a correction cannot overtake its original in backoff.
- Tests 582 passed / 5 skipped (533 before #1054); `test_observation_status_1054.py` 49. 18 revert-the-fix controls all fail their tests. Two controls first passed: an in-batch state dict that was redundant (flushed rows are already visible to the query — removed), and the forwarder hold had no different-result case (test added).
- **Deploy notes.** Migration required (`flask db upgrade` in the app container). Deploy together with or after the cdr side; before it, cdr treats a repeated id as its existing idempotence key. Providers must add `status`/`result_id` on their side to use this.


## 2026-12-02 — #1072 patient tasks through the patient app (gateway part) (NOT deployed, NOT committed)

Contract: `plans/patientapp_patient_tasks.md`, section "gateway.pdhc".
- **Routes**, all behind `require_patientapp_key` (the `/patient-card` key; no new secret): `GET /api/v1/patient-tasks`, `GET /api/v1/patient-tasks/<sr>`, `POST /api/v1/patient-tasks/<sr>/report`. Each takes `patient_guid` + `care_unit_guid` (query or body; missing/malformed 422) and first runs the card's eps unit check (403 `patient_not_at_unit`, 503 `eps_unavailable`, request.pdhc never asked). `no-store` on every answer.
- **request.pdhc calls** (being built in parallel; coded against the plan): `GET|POST {REQUEST_SERVICE_URL}/patient-channel/tasks[/<sr>[/status]]` with `X-Service-Key = REQUEST_INTERNAL_SERVICE_KEY`. List and download passed through; request 404 → 404 `not_found`; unreachable/other → 503 `request_unavailable`. A download dict naming another patient is also 404.
- **Report.** Order: body (422) → unit check → request's GET task (delivered to this patient, not revoked; 404 otherwise — added so nothing is stored for an SR never sent to the patient) → SR context must name this patient (404) and carry `patient_org_guid` (503 `patient_org_unavailable`, nothing stored). Observations: only `transaction_guid/value/recorded_at` are taken from the patient, then the provider report's enrichment (`enrich_from_transaction_map`, lifted out of `ingest`) and validator (unknown transaction → 422 `VALIDATION_ERROR`) and OUT_OF_SCALE (`split_out_of_scale`, lifted; all rejected → 422). QuestionnaireResponse: the provider path's extraction (`_walk_qr_items`, `_extract_qr_answer(prefer_code)`, `_qr_child_json(review_required)`), linkId ≤ 36, an unstorable answer refused not dropped; a linkId that is a transaction takes its concept and scale. Rows: `data_origin=patient_generated`, `review_required`, `patient_org_guid` = SR's, `performer=patient`, `patient_task`, SR guid, contract/provider NULL. Then `POST` request's status; its failure is audited (`patient_task.status_unreported`) and returned as `delivery_status: null`, answers kept. 201 `{receipt_guid, observations_stored, items_extracted, rejected, delivery_status}`; byte-identical resend 200 `duplicate_ignored`.
- **Forwarder.** New row kind `is_patient_task_row` (marker `performer: patient` + `patient_task: true`, SR present, NO contract and NO provider org — a provider row always has both, so its JSON cannot make it one). Required: SR, concept, patient_org_guid. clinical_context gets `service_request_guid`, `review_required`, `data_origin`, `patient_org_guid` (live SR context, else the row's), `source_service = patientapp.pdhc`; FHIR performer = Patient (existing builder branch).
- **Tests.** `tests/test_patient_tasks_1072.py` 50 + 1 inventory test in `test_patient_card_1049.py`. Suite 582 passed / 5 skipped before, 633 / 5 after. 14 revert-the-guard controls each fail their tests (door, unit check, SR patient check, delivery pre-check, patient_org check, obs + QR OUT_OF_SCALE, field whitelist, review marker, status POST, forwarder recognition / patient_org requirement / contract guard / source_service).
- **Not verified:** against the real request.pdhc endpoints (not built yet) or cdr ingest of a patient-task row. Deploy needs no migration and no `.env` change; deploy after request.pdhc's patient-channel endpoints exist (until then every call answers 503 `request_unavailable`).
