# gateway.pdhc — Changed Files

All edited files with full path, per Rule 17.

---

| File | Change | Date |
|------|--------|------|
| `./gateway_app/app/api/vectors.py` (deleted) | Ticket #219 — full removal of the unauthenticated `/api/v1/vectors/*` blueprint (PDL Ch 4 §§ 1-2 exposure). Four routes that returned patient-identified data with no auth + no audit; zero production callers. | 2026-06-04 |
| `./gateway_app/app/services/vector_service.py` (deleted) | Ticket #219 — VectorService engine; only called from the removed routes. | 2026-06-04 |
| `./gateway_app/app/models/observation_vector.py` (deleted) | Ticket #219 — `ObservationVector` model; backing table dropped via the new migration below. | 2026-06-04 |
| `./gateway_app/tests/test_guid_resolution.py` (deleted) | Ticket #219 — entire file exercised `VectorService`; ~17 tests for code that no longer exists. | 2026-06-04 |
| `./gateway_app/migrations/versions/f3a4b5c6d7e8_drop_observation_vectors.py` (new) | Ticket #219 — Alembic migration dropping `observation_vectors` table + its 4 indices. Downgrade preserved for rollback. | 2026-06-04 |
| `./gateway_app/app/api/__init__.py` | Ticket #219 — drop `from . import vectors`. | 2026-06-04 |
| `./gateway_app/app/services/__init__.py` | Ticket #219 — drop `VectorService` import + export. | 2026-06-04 |
| `./gateway_app/app/models/__init__.py` | Ticket #219 — drop `ObservationVector` import + export. | 2026-06-04 |
| `./gateway_app/app/__init__.py` | Ticket #219 — drop the 4 `vectors-*` entries from the public API doc payload. | 2026-06-04 |
| `./gateway_app/app/web/views.py` | Ticket #219 — drop `ObservationVector` lookup from `observation_detail`; template no longer needs the `vector` context var. | 2026-06-04 |
| `./gateway_app/app/models/inbound_observation.py` | Ticket #219 — comment update: resolution_status states are now `pending → resolved \| failed` (no longer `vectorized`, which was only set by removed code). | 2026-06-04 |
| `./gateway_app/templates/observation_detail.html` | Ticket #219 — remove the `{% if vector %}` "Resolved Context" card + the `Vectorized` status badge branch. | 2026-06-04 |
| `./gateway_app/templates/observations_list.html` | Ticket #219 — remove the `Vectorized` status badge branch (status was never reachable). | 2026-06-04 |
| `./gateway_app/tests/test_all_endpoints.py` | Ticket #219 — remove `TestVectorEndpoints` class (4 tests against removed routes). | 2026-06-04 |
| `./gateway_app/tests/test_observations_page.py` | Ticket #219 — remove `ObservationVector` import + `test_detail_shows_vector_context` (couldn't run after model removal). | 2026-06-04 |
| `./gateway_app/app/api/observations.py` | Route clinical Quantity unit refs through plan.pdhc per platform principle (only plan.pdhc emits external code-system refs). `valueQuantity` and `referenceRange.low/high` now use `system="https://plan.pdhc.se/api/v1/lookup/units"` (with the UCUM-compatible `unit_name` as `code`) instead of `http://unitsofmeasure.org`. Standard FHIR-meta refs unchanged (Observation category, security profiles). | 2026-05-18 |
| `./gateway_app/app/services/sso_service.py` | Ticket #93: re-validate SSO token on every `get_access_blob()` call so 10-min idle timeout takes effect (ticket #50 pattern) | 2026-04-20 |
| `./gateway_app/config.py` | Ticket #93: add `PERMANENT_SESSION_LIFETIME = 8h` (was relying on Flask 31-day default) | 2026-04-20 |
| `./gateway_app/app/services/sr_context.py` | Ticket #90: expose `period_end` as parsed aware datetime for late-arrival detection | 2026-04-19 |
| `./gateway_app/app/models/inbound_observation.py` | Ticket #90: add `is_late` boolean column (indexed) | 2026-04-19 |
| `./gateway_app/migrations/versions/d1e2f3a4b5c6_add_inbound_observation_is_late.py` | Ticket #90: migration for `is_late` column | 2026-04-19 |
| `./gateway_app/app/services/report_ingestion.py` | Ticket #90: compute and stamp `is_late` on observations; audit + receipt carry flag | 2026-04-19 |
| `./gateway_app/tests/test_late_flag.py` | Ticket #90: new coverage for late / on-time / open-ended / archived ingestion paths | 2026-04-19 |
| `./gateway_app/tests/test_sr_context.py` | Ticket #90: added `period_end` parsing tests | 2026-04-19 |
| `./readme.md` | Created — deployment plan | 2026-03-26 |
| `./progress.md` | Created — progress tracking | 2026-03-26 |
| `./changed_files.md` | Created — file change log | 2026-03-26 |
| `./CLAUDE.md` | Created — design system reference | 2026-03-26 |
| `./start.sh` | Created — startup script (ports 9050–9053) | 2026-03-26 |
| `./gateway_app/requirements.txt` | Created — Python dependencies | 2026-03-26 |
| `./gateway_app/config.py` | Created — Flask config with HMAC, vector, upstream settings | 2026-03-26 |
| `./gateway_app/Dockerfile` | Created — Python 3.12-slim, port 9050 | 2026-03-26 |
| `./gateway_app/docker-compose.yml` | Created — pgvector:pg16 + Flask | 2026-03-26 |
| `./gateway_app/.env` | Created — environment variables | 2026-03-26 |
| `./gateway_app/.gitignore` | Created — ignore venv, pycache, .env | 2026-03-26 |
| `./gateway_app/app/__init__.py` | Created — Flask app factory | 2026-03-26 |
| `./gateway_app/app/extensions.py` | Created — SQLAlchemy + Migrate | 2026-03-26 |
| `./gateway_app/app/errors.py` | Created — error handlers | 2026-03-26 |
| `./gateway_app/app/api/__init__.py` | Created — API blueprint | 2026-03-26 |
| `./gateway_app/app/api/provider.py` | Created — stub provider endpoints | 2026-03-26 |
| `./gateway_app/app/web/__init__.py` | Created — web blueprint | 2026-03-26 |
| `./gateway_app/app/web/views.py` | Created — dashboard view | 2026-03-26 |
| `./gateway_app/app/models/__init__.py` | Created — model imports | 2026-03-26 |
| `./gateway_app/app/models/inbound_observation.py` | Created — observation model | 2026-03-26 |
| `./gateway_app/app/models/observation_vector.py` | Created — vector model (experimental) | 2026-03-26 |
| `./gateway_app/app/models/guid_resolution_cache.py` | Created — GUID resolution cache | 2026-03-26 |
| `./gateway_app/app/models/validation_log.py` | Created — validation log model | 2026-03-26 |
| `./gateway_app/app/models/audit_log.py` | Created — audit log model | 2026-03-26 |
| `./gateway_app/app/services/__init__.py` | Created — services placeholder | 2026-03-26 |
| `./gateway_app/templates/base.html` | Created — base template (extends pdhc.css) | 2026-03-26 |
| `./gateway_app/templates/dashboard.html` | Created — dashboard template | 2026-03-26 |
| `./gateway_app/templates/404.html` | Created — 404 template | 2026-03-26 |
| `./gateway_app/static/css/pdhc.css` | Copied from ../css_instrux/pdhc.css | 2026-03-26 |
| `./gateway_app/tests/__init__.py` | Created — test package | 2026-03-26 |
| `./gateway_app/tests/conftest.py` | Created — pytest fixtures | 2026-03-26 |
| `./gateway_app/tests/test_health.py` | Created — Phase 1 tests (8 tests) | 2026-03-26 |
| `./gateway_app/app/services/pat_validation.py` | Created — PAT validation via upstream + cache | 2026-03-26 |
| `./gateway_app/app/services/grant_validation.py` | Created — HMAC composite key validation | 2026-03-26 |
| `./gateway_app/app/api/auth.py` | Created — @require_provider_token decorator | 2026-03-26 |
| `./gateway_app/app/services/__init__.py` | Updated — export PAT + Grant services | 2026-03-26 |
| `./gateway_app/app/models/guid_resolution_cache.py` | Fixed — timezone-aware is_expired() | 2026-03-26 |
| `./gateway_app/tests/test_pat_validation.py` | Created — PAT validation tests (10 tests) | 2026-03-26 |
| `./gateway_app/tests/test_grant_validation.py` | Created — grant validation tests (11 tests) | 2026-03-26 |
| `./gateway_app/app/services/observation_validator.py` | Created — FHIR R5 observation validation | 2026-03-26 |
| `./gateway_app/app/services/report_ingestion.py` | Created — full validation chain + storage | 2026-03-26 |
| `./gateway_app/app/services/receipt_service.py` | Created — receipt acknowledgement | 2026-03-26 |
| `./gateway_app/app/api/provider.py` | Updated — wired real endpoints with auth | 2026-03-26 |
| `./gateway_app/app/services/__init__.py` | Updated — export all Phase 3 services | 2026-03-26 |
| `./gateway_app/tests/test_report_submission.py` | Created — Phase 3 tests (20 tests) | 2026-03-26 |
| `./gateway_app/tests/test_health.py` | Updated — endpoints now return 401 (auth enforced) | 2026-03-26 |
| `./gateway_app/tests/test_pat_validation.py` | Updated — adjusted for auth enforcement | 2026-03-26 |
| `./gateway_app/tests/test_upstream_services.py` | Created — integration probe tests (5 tests) | 2026-03-26 |
| `./gateway_app/pytest.ini` | Created — integration marker registration | 2026-03-26 |
| `./readme.md` | Updated — receipt protocol (3.d), data flow diagram | 2026-03-26 |
| `./gateway_app/app/services/guid_resolution.py` | Created — GUID chain resolution service | 2026-03-26 |
| `./gateway_app/app/services/vector_service.py` | Created — vector construction + query service | 2026-03-26 |
| `./gateway_app/app/api/vectors.py` | Created — vector query endpoints | 2026-03-26 |
| `./gateway_app/app/api/__init__.py` | Updated — register vectors blueprint | 2026-03-26 |
| `./gateway_app/app/services/__init__.py` | Updated — export Phase 4 services | 2026-03-26 |
| `./gateway_app/tests/test_guid_resolution.py` | Created — Phase 4 tests (20 tests) | 2026-03-26 |
| `./gateway_app/app/web/views.py` | Updated — observations list + detail views | 2026-03-26 |
| `./gateway_app/templates/observations_list.html` | Created — observations list page | 2026-03-26 |
| `./gateway_app/templates/observation_detail.html` | Created — observation detail page | 2026-03-26 |
| `./gateway_app/templates/base.html` | Updated — Observations nav link | 2026-03-26 |
| `./gateway_app/templates/dashboard.html` | Updated — phase status + dash-grid links | 2026-03-26 |
| `./gateway_app/tests/test_observations_page.py` | Created — page tests (10 tests) | 2026-03-26 |
| `./gateway_app/app/services/feed_service.py` | Created — feed/download proxy service | 2026-03-26 |
| `./gateway_app/app/api/provider.py` | Updated — wired feed + download endpoints | 2026-03-26 |
| `./gateway_app/app/api/auth.py` | Updated — store raw_token on g | 2026-03-26 |
| `./gateway_app/app/services/__init__.py` | Updated — export FeedService | 2026-03-26 |
| `./gateway_app/tests/test_feed_service.py` | Created — Phase 5 tests (10 tests) | 2026-03-26 |
| `./gateway_app/tests/test_report_submission.py` | Updated — feed stub → proxy test | 2026-03-26 |
| `./gateway_app/app/services/push_service.py` | Created — push delivery + receipt push | 2026-03-26 |
| `./gateway_app/app/services/__init__.py` | Updated — export PushService | 2026-03-26 |
| `./gateway_app/tests/test_push_service.py` | Created — Phase 6 tests (12 tests) | 2026-03-26 |
| `./gateway_app/tests/test_hardening.py` | Created — Phase 7 tests (17 tests) | 2026-03-26 |
| `./gateway_app/tests/test_all_endpoints.py` | Created — Phase 8 endpoint tests (21 tests) | 2026-03-26 |
| `./gateway_app/docs/provider_receipt_protocol.md` | Created — receipt protocol + provider recoding instructions | 2026-03-26 |
| `./safe_restart.sh` | Created — graceful restart for web deployment | 2026-03-26 |
| `./gateway_app/app/services/report_ingestion.py` | Updated — rejection receipts (tillägg 1) | 2026-03-26 |
| `./gateway_app/config.py` | Updated — PROVIDER_SERVICE_URL config | 2026-03-26 |
| `./gateway_app/docs/fhir_data_format.md` | Created — FHIR format alignment (tillägg 3) | 2026-03-26 |
| `./gateway_app/docs/gateway_user_guide.md` | Created — non-technical guide (tillägg 4) | 2026-03-26 |
| `./gateway_app/docs/gateway_technical_guide.md` | Created — technical documentation (tillägg 4) | 2026-03-26 |
| `./gateway_app/docs/api_documentation.md` | Created — API reference (tillägg 4) | 2026-03-26 |
| `./gateway_app/docs/authentication_guide.md` | Created — auth procedure guide (tillägg 4) | 2026-03-26 |
| `./gateway_app/app/web/docs.py` | Created — docs download routes (tillägg 4) | 2026-03-26 |
| `./gateway_app/templates/docs_index.html` | Created — docs listing page (tillägg 4) | 2026-03-26 |
| `./gateway_app/app/web/__init__.py` | Updated — import docs module | 2026-03-26 |
| `./gateway_app/templates/base.html` | Updated — Docs nav link | 2026-03-26 |
| `./gateway_app/docs/provider_integration_analysis.md` | Created — provider automation analysis (tillägg 5) | 2026-03-26 |
| `./gateway_app/docs/fhir_r5_compliance_verification.md` | Created — FHIR R5 compliance audit (tillägg 6) | 2026-03-26 |
| `./gateway_app/app/models/service_request_status.py` | Created — SR completion tracking model (tillägg 7) | 2026-03-26 |
| `./gateway_app/app/models/__init__.py` | Updated — export ServiceRequestStatus | 2026-03-26 |
| `./gateway_app/app/services/request_completion.py` | Created — completion/expiry tracking service (tillägg 7) | 2026-03-26 |
| `./gateway_app/app/services/__init__.py` | Updated — export RequestCompletionService | 2026-03-26 |
| `./gateway_app/app/services/report_ingestion.py` | Updated — call _track_delivery after storage (tillägg 7) | 2026-03-26 |
| `./gateway_app/app/web/views.py` | Updated — requests_list view (tillägg 7) | 2026-03-26 |
| `./gateway_app/templates/requests_list.html` | Created — SR status listing page (tillägg 7) | 2026-03-26 |
| `./gateway_app/templates/base.html` | Updated — Requests nav link | 2026-03-26 |
| `./gateway_app/templates/dashboard.html` | Updated — Requests dashboard card | 2026-03-26 |
| `./gateway_app/tests/test_request_completion.py` | Created — tillägg 7 tests (12 tests) | 2026-03-26 |
| `./gateway_app/docs/gateway_theoretical_paper.md` | Created — academic paper on gateway semantics | 2026-03-26 |
| `./gateway_app/app/services/pat_validation.py` | Updated — PATValidationResult carries push_endpoint_url + push_secret from request.pdhc /validate-token; cached and rehydrated | 2026-04-11 |
| `./gateway_app/app/services/report_ingestion.py` | Updated — (1) enrichment stamps obs.concept_guid from txn.goal_concept_guid (B-glucos) instead of transaction's procedure concept (CGM); (2) SR context fetched BEFORE grant validation so client body no longer needs patient_guid/contract_guid; (3) _send_receipt reads g.pat_result.push_endpoint_url/push_secret for per-PAT routing | 2026-04-11 |
| `./gateway_app/app/services/push_service.py` | Updated — send_receipt_to_provider takes explicit url+secret, derives receipts URL from push_endpoint_url (/inbound/push → /receipts/ingest), sends X-Service-Key | 2026-04-11 |
| `./gateway_app/app/services/report_ingestion.py` | Updated — single-transaction fallback in enrichment. If client-supplied `transaction_guid` is missing or not in `txn_map` AND the SR has exactly one transaction, infer it and rewrite `obs.transaction_guid` to the real one before enrichment/validation. Root cause: CGM's `_resolve_transaction_guid` falls back to the string `'tx-glucose'` because the FHIR CarePlan bundle it receives doesn't expose transaction_guids — those live in the SR snapshot, not the bundle. Deployed via safe_restart.sh (master pid 83861). TODO: long-term fix is to surface transaction_guids in the careplan bundle via a `_pdhc_transactions` extension, then teach `_resolve_transaction_guid` to read it. For multi-transaction SRs the single-txn fallback won't help and the provider must send the real guid. | 2026-04-11 |
| `./gateway_app/app/web/views.py` | Updated — added `/admin/cache` (cache stats + flush stale/all), `/admin/cache/flush` (POST), `/admin/health-report` (upstream service probes + recent error events). All admin-only, SSO-protected. | 2026-04-12 |
| `./gateway_app/templates/cache_management.html` | Created — cache management page: entries by type, fresh/stale counts, per-type and global flush buttons, recent entries table. | 2026-04-12 |
| `./gateway_app/templates/health_report.html` | Created — health report page: upstream service probes (gateway DB, request.pdhc, contract.pdhc, sso.pdhc), latency, DB status, recent error events (pat.rejected, report.rejected, bundle.push_failed) from last 24h. | 2026-04-12 |
| `./gateway_app/templates/base.html` | Updated — added Cache and Health nav links in admin section. | 2026-04-12 |
| `./gateway_app/templates/dashboard.html` | Updated — added Cache and Health Report dashboard cards. | 2026-04-12 |
- 2026-04-16: gateway_app/app/__init__.py — ticket #70 adds CORS on /api/v1/health (Access-Control-Allow-Origin https://www.pdhc.se + Methods GET + Vary: Origin + Cache-Control: no-store). Note: local was stale (server had _register_metadata + _register_stockholm_filter); synced server→local before edit.
- 2026-05-28: gateway_app/app/services/contract_scope.py + gateway_app/app/services/report_ingestion.py + gateway_app/tests/test_contract_scope.py — ticket #147 (Phase G #9). validate_observations() now accepts service_request_guid; on status='completed' it unions concept_guids from the current batch with InboundObservation rows for the same SR (concept_guid IS NOT NULL, DISTINCT), so an obligatory satisfied in an earlier in-progress submission no longer needs to be re-supplied in the closing batch. report_ingestion passes the SR guid into the call. 4 new tests in TestObligatoryAcrossPriorSubmissions; all 16 contract_scope tests pass. Deployed via docker compose up -d --build app (tests/ excluded from image via .dockerignore; runtime code verified in container).
- 2026-05-28: gateway_app/app/models/inbound_observation.py + gateway_app/app/services/report_ingestion.py + gateway_app/migrations/versions/e2f3a4b5c6d7_add_dedup_key_to_inbound_observations.py + gateway_app/tests/test_report_submission.py — ticket #148 (per-obs idempotency). New dedup_key column = sha256(patient|tx|recorded_at); partial unique index on (service_request_guid, dedup_key) WHERE dedup_key IS NOT NULL; per-obs dedup loop in Step 9 of ingest (intra-batch first-wins + cross-batch prior-submission check), response carries observations_stored / observations_ignored / action in {created, partial, duplicate_ignored}. dedup_key is NULL when recorded_at is missing (legacy behaviour preserved). Backfill: 7050/7064 rows got a dedup_key; 14 without recorded_at left NULL. Migration head e2f3a4b5c6d7. 4 new tests in TestPerObservationIdempotency, all 45 unrelated tests still pass (1 pre-existing unrelated fail in test_concept_not_in_scope).

## 2026-07-04 — X2 (#408) session propagation on onward calls
- gateway_app/app/services/sso_service.py — NEW helper outbound_session_headers()
  (returns {'X-Operator-Session-Id': sid} or {}; accepts explicit session_id for
  non-request-context callers like the forwarder).
- gateway_app/app/services/feed_service.py, sr_context.py, contract_scope.py,
  analyse_client.py — attach outbound_session_headers() on the synchronous
  onward calls (→request, →contract, →analyse).
- gateway_app/app/models/cdr_delivery_log.py — new nullable column
  operator_session_id (captures the operator session at ingest).
- gateway_app/app/services/report_ingestion.py — capture current_session_id()
  onto all 4 CdrDeliveryLog creation sites at ingest.
- gateway_app/app/services/cdr_client.py — _headers()/deliver_one() accept
  session_id and set X-Operator-Session-Id (replay on async delivery).
- gateway_app/app/services/cdr_forwarder.py — pass log.operator_session_id to
  deliver_one so the async gateway→cdr1 hop keeps the chain-of-custody.
- gateway_app/migrations/versions/e9f0a1b2c3d4_*.py — Alembic migration for the
  new nullable column (single head).
- gateway_app/tests/test_x2_session_propagation.py — NEW, 7 tests (helper,
  client header, forwarder replay of captured sid + None passthrough). All pass.
  (Pre-existing unrelated failure: test_report_submission TestContractScope::
  test_concept_not_in_scope — fails on baseline too, not touched by X2.)

## 2026-07-06 — M0 #418: Zone-1 scope on receive-phase reads
- gateway_app/app/services/sso_service.py — scope_org_guids() (affiliations[].
  care_unit_guid, dual-read fallback); has_analysis_access reads session_phases
  w/ effective_phases fallback.
- gateway_app/app/api/observations.py — the receive-phase org scope check uses
  scope_org_guids(blob) instead of blob['organization_ids'].
- gateway_app/tests/test_reform_scope.py — NEW, 7 tests.

## 2026-07-07 — #424: fix 10 pre-existing gateway test failures (suite now green)
- gateway_app/tests/test_sso_auth.py — autouse _echo_revalidation fixture:
  #93 made get_access_blob re-validate the token every request, so a
  directly-set session['access_blob'] is no longer trusted; patch
  validate_sso_token to echo the logged-in blob. Fixes 9 (302!=200).
- gateway_app/tests/test_report_submission.py — reworked test_concept_not_in_scope
  to trigger SCOPE_VIOLATION via an SR-context-derived out-of-scope concept
  (provider-supplied concept_guid is now overwritten authoritatively, §29);
  added test_provider_supplied_concept_is_ignored documenting that security
  property (202). Fixes 1.
- gateway_app/tests/test_push_service.py — add the push_secret arg to 3
  send_receipt_to_provider calls (stale 2-arg signature). Fixes 3.
- Suite: 277 passed, 5 skipped, 0 failed (deterministic). The "test isolation"
  concern in the ticket was a misdiagnosis — the extra full-run failures were
  these independent stale push tests, not a state leak.

## 2026-08-01 — #489 FHIR value-typing + #490 forwarder provenance/crash
- gateway_app/app/services/fhir_observation_builder.py — EDIT (#489/#490). value[x] now dispatched on the declared response_type (numeric→valueQuantity, categorical→valueCodeableConcept, boolean→valueBoolean, dateTime→valueDateTime, text/graph→valueString); Quantity unit=display, code=machine unit (was display); category survey vs laboratory; meta.profile added; removed the row.value crash line (CdrDeliveryLog has no such column).
- gateway_app/app/services/sr_context.py — EDIT (#490). SRContextResult.as_builder_context() exposes the raw SR payload for the builder.
- gateway_app/app/services/cdr_forwarder.py — EDIT (#490). _build_payload fetches the SR context and passes sr_contexts/contract_scopes (plan/org/requester provenance) instead of None; context-fetch failure never blocks delivery.
- gateway_app/tests/test_fhir_observation_builder.py — NEW. 9 tests (value typing, unit code, category, meta, missing-value crash, forwarder provenance + fail-safe).

## 2026-08-01 — #500 canonical observation block
- gateway_app/app/services/fhir_observation_builder.py — EDIT (#500). build_canonical_observation() (typed core: concept_guid/value/response_type/unit/range/effective_at, never float-coerced); emitted as the canonical-observation FHIR extension so it survives cdr1 storage + analyse federation.
- gateway_app/app/services/cdr_forwarder.py — EDIT (#500). envelope carries the additive `observation` block alongside fhir_resource (non-breaking).
- gateway_app/tests/test_fhir_observation_builder.py — +3 tests (canonical typed value, FHIR extension, envelope block).
- gateway.pdhc/gateway_app/docs/gateway_technical_guide.md (Port Allocation section)
- gateway_app/app/services/contract_scope.py (_fetch_upstream: use public /fhir/Contract/<guid>/scope not /internal/ (proxy sent /internal to web UI → HTML 200 → resp.json() 500); guard resp.json() fail-safe)
- gateway_app/tests/test_contract_scope.py (+ non-JSON-200 → SERVICE_UNAVAILABLE regression)

## 2026-09-02T11:45:22Z — auto-close: honour explicit 'completed' report status + notify request.pdhc
- gateway_app/app/services/report_ingestion.py — pass provider report status to _track_delivery
- gateway_app/app/services/request_completion.py — track_delivery(report_status=); explicit-completed → _notify_request_completed
- gateway_app/tests/test_request_completion.py — TestExplicitCompletion

## 2026-09-03 — sync patient demographics ips→CDR1 at validated ingest
- gateway_app/app/services/sr_context.py — expose patient_name/patient_birth_date
- gateway_app/app/services/patient_sync.py (new) — idempotent, fail-soft ensure_cdr_patient
- gateway_app/app/services/report_ingestion.py — call ensure_cdr_patient after full validation (requestGUID gate)
- gateway_app/app/services/cdr_client.py — write_patient (POST /api/v1/fhir/Patient)
- gateway_app/app/cli.py — flask backfill-cdr-patients (dry-run default)
- gateway_app/tests/test_patient_demographics.py (new)
Deployed to prod. Backfill wrote Erik Andersson (612a2995) + Per Bergström (8bb57ce2).

## 2026-09-03 — gateway ips auth fix (observations-read spärr)
- gateway_app/app/services/ips_client.py — Authorization: ApiKey support (ips ignores X-Service-Key)
- SERVER .env (not in git): IPS_BASE_URL=https://ips.pdhc.se + IPS_API_KEY (reused request.pdhc's registered ips key NP_cT6G4…)
Was failing open (401). Read-path defense-in-depth only. NOTE: fetch_active_blocks uses the /blocks LIST (relationship-gated for service accounts) — when active blocks start being used, verify it returns them or switch to /blocks/check (like request.pdhc/analyse). No active blocks exist in ips yet to test.

## 2026-09-23 — #666 author_org_guid (the population half of cdr #665)
- gateway_app/app/models/cdr_delivery_log.py — author_org_guid column
- gateway_app/app/services/report_ingestion.py — accept it, per-obs then per-report
- gateway_app/app/services/cdr_forwarder.py — forward it in clinical_context
- gateway_app/app/services/fhir_observation_builder.py — author-organization extension
- gateway_app/migrations/versions/b2c3d4e5f6a7_add_author_org.py (new)
- gateway_app/tests/test_author_org_666.py (new, 8)

## 2026-09-23 — #666 deployed (4 files + migration; observations.py / analyse_client.py left, prose-only #540 drift)
- gateway_app/app/services/cdr_forwarder.py — EDIT (#776). _build_payload puts plan_definition_guid, requesting_org_guid and requester_user_guid into the clinical_context block; they were already fetched from request.pdhc and dropped.
- gateway_app/app/services/sr_context.py — EDIT (#776). SRContextResult gains plan_definition_guid and requester_user_guid properties.
- gateway_app/tests/test_fhir_observation_builder.py — EDIT (#776). 5 tests on the clinical_context block, including the context-outage guarantee.
/Users/martiningvar/T7_sidewinder/gateway.pdhc/deploy/smoke_siblings.py
- 2026-10-13 gateway_app/config.py — #816: SESSION_COOKIE_SECURE/HTTPONLY/SAMESITE
- 2026-11-04 gateway_app/app/services/response_types.py — NEW (#871). The single owner of the response_type vocabulary. CANONICAL + MEASUREMENT; SURVEY_TYPES is DERIVED (canonical minus numeric), which is the ticket's actual ask — the second hand-maintained tuple is what drifted. ALIASES bridges the spellings gateway's own producers used. normalise() returns '' for ABSENCE and raises UnknownResponseType for a DECLARED unknown.
- 2026-11-04 gateway_app/app/services/fhir_observation_builder.py — EDIT (#871). Deleted the hand-written `_SURVEY_TYPES`; normalises once at entry; category decided via is_survey(); build_canonical_observation (rosetta's openEHR source, #501) normalises outward. Also corrected a stale "Used by" docstring naming app/api/observations.py, which imports neither entry point since #540.
- 2026-11-04 gateway_app/app/services/report_ingestion.py — EDIT (#871). `_extract_qr_answer` now emits CANONICAL: `choice`→`categorical`, `datetime`/`date`→`dateTime`. This is the root cause — a coded questionnaire answer reached the builder's blind-float() branch and a Likert "5" became a valueQuantity. Also corrected a docstring claiming the parent row carries response_type='QuestionnaireResponse' (it carries none and is status='skipped').
- 2026-11-04 gateway_app/app/services/observation_validator.py — EDIT (#871). `VALID_RESPONSE_TYPES` was a SIXTH hand-written copy; now `from .response_types import CANONICAL as VALID_RESPONSE_TYPES`. Aliases deliberately NOT applied here: the provider submission contract stays canonical. `_validate_value_type` gains an else so a seventh type cannot be silently validated by nothing.
- 2026-11-04 gateway_app/app/services/cdr_forwarder.py — EDIT (#871). `except UnknownResponseType` BEFORE the generic handler: terminal, audited, never retried (#833 — a permanent condition reported as transient).
- 2026-11-04 gateway_app/app/services/guid_resolution.py — COMMENT ONLY (#871). `_extract_action_context` puts an HL7 action-type code (`collect-information`) in a key named `response_type`. Measured harmless today — it reaches only the opaque guid_resolution_cache.resolved_json, which no route, template or test reads. Left rather than blanked; the hazard is the NAME and is documented at the site.
- 2026-11-04 gateway_app/tests/test_response_type_vocabulary_871.py — NEW (#871). 47 tests. The keeper reads the producer's returns from the PARSE TREE and requires each to be in CANONICAL — the test that would have caught this. Five mutations verified each group fails without the fix.
- 2026-11-04 newtask.txt — NEW. Rule 2 required it and the repo had none.
- 2026-11-04 gateway_app/docker-compose.yml — EDIT (#711, #930). `postgresql://` → `postgresql+psycopg2://`. Found by the #871 deploy's baseline gate: the DEPLOYED compose already said +psycopg2, so the repo copy had drifted from production. Measured in the running container — SQLAlchemy 2.1.3 (pinned), psycopg v3 ABSENT, psycopg2 present — so a `docker-compose up -d --build` from the repo file would have crash-looped gateway. #930 carries the sweep; 7 other repo composes are still bare. Validated with real `docker-compose config` (exit 0, resolves +psycopg2).

#930 — bare `postgresql://` DSN converted to `+psycopg2` (2026-11-05)
---------------------------------------------------------------------
/Users/martiningvar/T7_sidewinder/gateway.pdhc/gateway_app/.env.example:10

The COMPOSE was fixed under #930 on 2026-11-04; the `.env.example` was not,
and no hand sweep had looked at one. It is what Rule 23 copies to make the
real `.env` on a fresh deploy, so a bare DSN here reaches production by hand
even when the compose is right. SQLAlchemy 2.1.3 is pinned here.

WHY. SQLAlchemy 2.1 resolves a bare `postgresql://` to psycopg **v3** (#711).
This service installs `psycopg2-binary` and not psycopg v3, so a bare scheme
lets the INSTALLED SQLAlchemy pick a driver that is absent and the app
crash-loops on the next `--build`. Verified it passes nothing to a raw
`psycopg2.connect()` (which cannot parse a `+driver` scheme) — the DSN goes to
SQLAlchemy only.

NOT DEPLOYED and nothing regresses without it: a config-only compose change
needs `docker-compose up -d` WITHOUT `--build`. The deployed compose still has
to be compared (#940) — gateway's deployed copy already said `+psycopg2` while its
repo copy did not, which is how this drift was found at all.

Guarded by `tools/audit_dsn_drivers.py` (exit 1 on any bare DSN, 20 paired
tests). The claim "all 21 services now use +psycopg2 explicitly (#711)" was
false for 11 files; a hand survey cannot be the gate here.

## 2026-11-14 — organization_ids fallback removed (care unit = affiliation only)
- /Users/martiningvar/T7_sidewinder/gateway.pdhc/gateway_app/app/services/sso_service.py — scope_org_guids reads affiliations only
- /Users/martiningvar/T7_sidewinder/gateway.pdhc/gateway_app/tests/test_reform_scope.py — the fallback-pinning test inverted
- /Users/martiningvar/T7_sidewinder/gateway.pdhc/gateway_app/tests/test_blocks_filter.py, test_observations_endpoint.py, test_audit_granularity.py — blobs carry affiliations; + route test: organization_ids alone get no rows

## 2026-11-19 — OUT_OF_SCALE
- /Users/martiningvar/T7_sidewinder/gateway.pdhc/gateway_app/app/services/report_ingestion.py — step 6b drops values outside the concept scale
- /Users/martiningvar/T7_sidewinder/gateway.pdhc/gateway_app/tests/test_out_of_scale.py (NEW)

## 2026-11-21 — #1014 data_origin
- /Users/martiningvar/T7_sidewinder/gateway.pdhc/gateway_app/app/services/data_origin.py (NEW)
- /Users/martiningvar/T7_sidewinder/gateway.pdhc/gateway_app/app/models/cdr_delivery_log.py — data_origin column
- /Users/martiningvar/T7_sidewinder/gateway.pdhc/gateway_app/app/services/report_ingestion.py — accept/validate per obs + report, QR path
- /Users/martiningvar/T7_sidewinder/gateway.pdhc/gateway_app/app/services/cdr_forwarder.py — forwards data_origin
- /Users/martiningvar/T7_sidewinder/gateway.pdhc/gateway_app/app/services/fhir_observation_builder.py — meta.tag + extension
- /Users/martiningvar/T7_sidewinder/gateway.pdhc/gateway_app/migrations/versions/c3d5e7f9a1b4_1014_data_origin.py (NEW)
- /Users/martiningvar/T7_sidewinder/gateway.pdhc/gateway_app/tests/test_data_origin_1014.py (NEW)

## 2026-11-21 — #1014 PAT-scope enforcement
- /Users/martiningvar/T7_sidewinder/gateway.pdhc/gateway_app/app/services/data_origin.py — PAT_SCOPE, forced_by_credential
- /Users/martiningvar/T7_sidewinder/gateway.pdhc/gateway_app/app/services/report_ingestion.py — the credential forces the flag
- /Users/martiningvar/T7_sidewinder/gateway.pdhc/gateway_app/tests/test_data_origin_1014.py (+3)
- /Users/martiningvar/T7_sidewinder/gateway.pdhc/docs/patient_generated_data.md (NEW)

## 2026-11-21 — #1025 EPS rename phase 3: EPS_* first, IPS_* fallback (NOT deployed)
- gateway_app/app/services/ips_client.py — eps_env/eps_setting helper (EPS_<x> else IPS_<x> else "", no default); constructor + _default_client use it
- gateway_app/.env.example — EPS_BASE_URL/EPS_API_KEY section; IPS_* marked deprecated fallback
- gateway_app/docs/gateway_technical_guide.md — dependency row + config block
- deploy/smoke_siblings.py — resolves the EPS address with the client's own helper
- gateway_app/tests/test_eps_settings_1025.py (NEW)

## 2026-11-22 — #1047 spärr filter fails closed (NOT deployed)
- /Users/martiningvar/T7_sidewinder/gateway.pdhc/gateway_app/app/services/ips_client.py — BlockStateUnknown; items/blocks/entry; no failure cached; redacted block = unknown
- /Users/martiningvar/T7_sidewinder/gateway.pdhc/gateway_app/app/api/observations.py — withhold rows of unknown-state patients; Bundle meta.tag + warnings; audit observations.sparr_unknown
- /Users/martiningvar/T7_sidewinder/gateway.pdhc/gateway_app/config.py — SPARR_FAIL_CLOSED (default on)
- /Users/martiningvar/T7_sidewinder/gateway.pdhc/gateway_app/.env.example — SPARR_FAIL_CLOSED
- /Users/martiningvar/T7_sidewinder/gateway.pdhc/gateway_app/tests/test_sparr_fail_closed_1047.py (NEW)
- /Users/martiningvar/T7_sidewinder/gateway.pdhc/gateway_app/tests/test_eps_settings_1025.py — unset is unknown, not []
- /Users/martiningvar/T7_sidewinder/gateway.pdhc/gateway_app/tests/test_observations_endpoint.py, test_audit_granularity.py — "no blocks" stated on purpose
- /Users/martiningvar/T7_sidewinder/gateway.pdhc/gateway_app/docs/gateway_technical_guide.md, gateway_user_guide.md

## 2026-11-22 — #1043 EPS review marker, nested forms, feed filter (NOT deployed)
- /Users/martiningvar/T7_sidewinder/gateway.pdhc/gateway_app/app/services/review.py (NEW)
- /Users/martiningvar/T7_sidewinder/gateway.pdhc/gateway_app/app/services/report_ingestion.py — review claim + refusals; nested walk; group; code-less review children forwardable
- /Users/martiningvar/T7_sidewinder/gateway.pdhc/gateway_app/app/services/cdr_forwarder.py — review_required / link_id / group in clinical_context; never without patient_org_guid
- /Users/martiningvar/T7_sidewinder/gateway.pdhc/gateway_app/app/services/feed_service.py — forwards ?patient_guid=
- /Users/martiningvar/T7_sidewinder/gateway.pdhc/gateway_app/app/api/provider.py — feed audit names the filtered patient
- /Users/martiningvar/T7_sidewinder/gateway.pdhc/gateway_app/tests/test_eps_review_1043.py (NEW)
- /Users/martiningvar/T7_sidewinder/gateway.pdhc/gateway_app/tests/fixtures/eps_patient_v1.json (NEW, copy of plans/PROMs/eps_patient_v1.json)
- /Users/martiningvar/T7_sidewinder/gateway.pdhc/gateway_app/docs/gateway_technical_guide.md, gateway_user_guide.md (#1046)
- 2026-11-22 #1043 feed scoping: /Users/martiningvar/T7_sidewinder/gateway.pdhc/gateway_app/app/api/provider.py, tests/test_eps_review_1043.py, docs/gateway_technical_guide.md, docs/gateway_user_guide.md

## 2026-11-22 — #1049 patient card (NOT deployed)
- /Users/martiningvar/T7_sidewinder/gateway.pdhc/gateway_app/app/api/patient_card.py (NEW) — POST /api/v1/patient-card
- /Users/martiningvar/T7_sidewinder/gateway.pdhc/gateway_app/app/services/patient_card.py (NEW) — validation, eps check, rows, audit
- /Users/martiningvar/T7_sidewinder/gateway.pdhc/gateway_app/app/api/__init__.py — registers the route
- /Users/martiningvar/T7_sidewinder/gateway.pdhc/gateway_app/app/api/auth.py — require_patientapp_key
- /Users/martiningvar/T7_sidewinder/gateway.pdhc/gateway_app/app/services/ips_client.py — EpsUnavailable, patient_listed_at_unit
- /Users/martiningvar/T7_sidewinder/gateway.pdhc/gateway_app/app/services/cdr_forwarder.py — card rows: required fields, card_section/card_version/source_service in clinical_context
- /Users/martiningvar/T7_sidewinder/gateway.pdhc/gateway_app/app/services/fhir_observation_builder.py — performer = the patient for card rows
- /Users/martiningvar/T7_sidewinder/gateway.pdhc/gateway_app/config.py — PATIENTAPP_PDHC_SERVICE_KEY
- /Users/martiningvar/T7_sidewinder/gateway.pdhc/gateway_app/.env.example — PATIENTAPP_PDHC_SERVICE_KEY
- /Users/martiningvar/T7_sidewinder/gateway.pdhc/gateway_app/tests/test_patient_card_1049.py (NEW)
- /Users/martiningvar/T7_sidewinder/gateway.pdhc/gateway_app/docs/gateway_technical_guide.md, docs/gateway_user_guide.md, docs/api_documentation.md
- /Users/martiningvar/T7_sidewinder/gateway.pdhc/progress.md, changed_files.md
- /Users/martiningvar/T7_sidewinder/plans/patient_app_contract.md — Deviations [v2 gateway]
- /Users/martiningvar/T7_sidewinder/gateway.pdhc/gateway_app/app/services/observation_status.py (NEW, #1054)
- /Users/martiningvar/T7_sidewinder/gateway.pdhc/gateway_app/app/services/observation_validator.py — #1054 status/result_id validation
- /Users/martiningvar/T7_sidewinder/gateway.pdhc/gateway_app/app/services/report_ingestion.py — #1054 dedup key for non-final statuses
- /Users/martiningvar/T7_sidewinder/gateway.pdhc/gateway_app/app/services/fhir_observation_builder.py — #1054 status pass-through, identifier
- /Users/martiningvar/T7_sidewinder/gateway.pdhc/gateway_app/tests/test_observation_status_1054.py (NEW)
- /Users/martiningvar/T7_sidewinder/gateway.pdhc/gateway_app/docs/api_documentation.md, docs/gateway_technical_guide.md — #1054
- /Users/martiningvar/T7_sidewinder/gateway.pdhc/progress.md, changed_files.md — #1054
- /Users/martiningvar/T7_sidewinder/gateway.pdhc/gateway_app/app/models/cdr_delivery_log.py — #1054 source_observation_id
- /Users/martiningvar/T7_sidewinder/gateway.pdhc/gateway_app/migrations/versions/d4e6f8a0b2c5_1054_source_obs_id.py (NEW)
- /Users/martiningvar/T7_sidewinder/gateway.pdhc/gateway_app/app/services/cdr_forwarder.py — #1054 per-result ordering hold
- /Users/martiningvar/T7_sidewinder/gateway.pdhc/gateway_app/app/services/observation_status.py, report_ingestion.py, fhir_observation_builder.py — #1054 stable id + transition check
- /Users/martiningvar/T7_sidewinder/gateway.pdhc/gateway_app/app/services/patient_tasks.py (NEW) — #1072 patient channel: list/download/report, unit check, request.pdhc patient-channel client
- /Users/martiningvar/T7_sidewinder/gateway.pdhc/gateway_app/app/api/patient_tasks.py (NEW) — #1072 GET /api/v1/patient-tasks, GET /patient-tasks/<sr>, POST /patient-tasks/<sr>/report
- /Users/martiningvar/T7_sidewinder/gateway.pdhc/gateway_app/app/api/__init__.py — #1072 register patient_tasks routes
- /Users/martiningvar/T7_sidewinder/gateway.pdhc/gateway_app/app/api/auth.py — #1072 require_patientapp_key also opens /patient-tasks; marks its views (patientapp_key_door) for the inventory test
- /Users/martiningvar/T7_sidewinder/gateway.pdhc/gateway_app/app/services/report_ingestion.py — #1072 enrichment (Step 5b) and OUT_OF_SCALE (Step 6b) lifted into enrich_from_transaction_map / split_out_of_scale, behaviour unchanged
- /Users/martiningvar/T7_sidewinder/gateway.pdhc/gateway_app/app/services/cdr_forwarder.py — #1072 is_patient_task_row; required-field set and source_service for task rows
- /Users/martiningvar/T7_sidewinder/gateway.pdhc/gateway_app/tests/test_patient_tasks_1072.py (NEW)
- /Users/martiningvar/T7_sidewinder/gateway.pdhc/gateway_app/tests/test_patient_card_1049.py — #1072 route inventory test (the key opens exactly /patient-card + 3 /patient-tasks rules)
- /Users/martiningvar/T7_sidewinder/gateway.pdhc/progress.md, changed_files.md — #1072

- 2026-12-04 #1028 (phase 4 of #1015): EPS_* only - the IPS_* environment fallback is removed; fallback tests flipped to "never read"; .env.example note

## 2026-12-30 — T-0021: a resent patient task is stored once (test only)
- gateway_app/tests/test_clinical_note_t0012.py
- changed_files.md

## 2026-12-30 — T-0022: Clinical Note review findings 1, 3, 5 and the T-0020 missing unit
- gateway_app/app/api/observations.py — Clinical Notes dropped from the analysis Bundle, before total, audit and spärr counts
- gateway_app/app/services/clinical_note.py — is_note_resource; submit_provider requires an active ServiceRequest (and CarePlan, when its status is given); a client's patient_org_guid is dropped from a note
- gateway_app/app/services/sr_context.py — fetch(fresh=True) skips the cache; care_plan_status
- gateway_app/app/services/patient_tasks.py — no review marker on a note (form or observation); the transaction's unit on a form's measurement
- gateway_app/app/services/report_ingestion.py — no review marker on a note; the note keeps patient_org_guid
- gateway_app/app/services/cdr_forwarder.py — a note's stored patient_org_guid is used when request.pdhc cannot be asked
- gateway_app/docs/api_documentation.md — SR_NOT_ACTIVE, CARE_PLAN_NOT_ACTIVE
- gateway_app/tests/test_clinical_note_t0012.py, gateway_app/tests/test_observations_endpoint.py
- changed_files.md

## 2027-01-01 — T-0017: contract scope check for provider QuestionnaireResponse reports
- gateway_app/app/services/report_ingestion.py — every coded answer, and a review answer keyed by a GUID linkId, must be in the contract's return_scope; otherwise the whole report is refused (403 SCOPE_VIOLATION, audited). items_not_forwarded in the answer and the audit row
- gateway_app/docs/api_documentation.md, gateway_app/docs/gateway_technical_guide.md
- gateway_app/tests/test_qr_contract_scope_t0017.py (NEW)
- changed_files.md

## 2027-01-01 — T-0029: units on provider QuestionnaireResponse measurements
- gateway_app/app/services/report_ingestion.py — a numeric answer keeps the unit on its own valueQuantity, else gets the order transaction's; never a Clinical Note or a non-numeric answer. _add_unit moved here from patient_tasks.py
- gateway_app/app/services/patient_tasks.py — imports _add_unit; behaviour unchanged
- gateway_app/docs/api_documentation.md
- gateway_app/tests/test_qr_units_t0029.py (NEW)
- changed_files.md

## 2027-01-01 — T-0030: a provider Clinical Note requires an active CarePlan
- gateway_app/app/services/clinical_note.py — submit_provider: 403 CARE_PLAN_NOT_ACTIVE unless the linked CarePlan's status is exactly `active`; a missing status no longer passes. Deploy request.pdhc's T-0030 first
- gateway_app/app/services/sr_context.py — care_plan_status docstring
- gateway_app/docs/api_documentation.md
- gateway_app/tests/test_clinical_note_t0012.py
- changed_files.md

## 2027-01-01 — T-0034: a patient's stated unit is kept on a task form's measurement
- gateway_app/app/services/patient_tasks.py — a numeric answer keeps the unit on its own valueQuantity, else gets the order transaction's; never a Clinical Note or a non-numeric answer
- gateway_app/docs/api_documentation.md
- gateway_app/tests/test_patient_units_t0034.py (NEW)
- changed_files.md

## 2027-01-01 — T-0034 (review blocker B1): a stated unit without a code
- gateway_app/app/services/report_ingestion.py — a valueQuantity with only `unit` or only `code` gets the other half from the order when it names the order's unit; a different `unit` alone is used for both, so observation.unit is never empty. A malformed item `code` no longer fails the request; a padded GUID linkId is checked against the contract scope
- gateway_app/app/services/patient_tasks.py — passes the transaction to _add_quantity_unit
- gateway_app/docs/api_documentation.md
- gateway_app/tests/test_patient_units_t0034.py, test_qr_units_t0029.py, test_qr_contract_scope_t0017.py
- changed_files.md
