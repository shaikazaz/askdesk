# SPEC check (Prompt 9B.8, 2026-12-17)

For every SPEC item: where it lives in the code and at least one test that proves it.
`app/` = apps/api/app, `tests/` = apps/api/tests, `web/` = apps/web. Status: ok / partial / missing / deferred.

| Item | Where in code | Test(s) | Status | Note |
|---|---|---|---|---|
| A1 | app/models, app/api/deps.py | tests/test_idor.py::test_every_table_except_workspaces_has_workspace_id, tests/test_migrations.py, tests/test_attacks.py::test_someone_elses_id_is_404 | ok | |
| A2 | app/api/auth.py, app/services/accounts.py | tests/test_signup.py | ok | |
| A3 | app/api/auth.py, app/services/sessions.py | tests/test_sessions.py (cookie flags, reused refresh token revokes the family) | ok | |
| A4 | app/core/csrf.py | tests/test_csrf.py, tests/test_attacks.py (every state-changing route, exact exempt set) | ok | /csp-report also exempt (D30) |
| A5 | app/api/auth.py | tests/test_password_reset.py | ok | |
| A6 | app/core/ratelimit.py | tests/test_rate_limits.py | ok | |
| A7 | app/api/admin.py | tests/test_roles.py, tests/test_role_matrix.py (also fails on a route hidden from the schema) | ok | |
| A8 | app/api/auth.py (guest) | tests/test_guest.py, tests/test_search_api.py, web/e2e/demo.spec.ts | ok | |
| A9 | app/services/audit.py | tests/test_audit.py, tests/test_publish.py, tests/test_delete_my_data.py | ok | |
| A10 | app/services/twofactor.py, app/api/twofactor.py, app/reset_2fa.py | tests/test_two_factor.py, web/e2e/security.spec.ts | ok | |
| A11 | app/services/sessions.py, app/services/useragent.py | tests/test_devices.py | ok | |
| A12 | app/api/account.py | tests/test_devices.py, web/e2e/security.spec.ts | ok | |
| A13 | app/services/sessions.py | tests/test_devices.py (4th device) | ok | |
| A14 | app/api/deps.py (ReauthDep) | tests/test_two_factor.py, tests/test_delete_my_data.py, web/e2e/security.spec.ts, web/e2e/delete-data.spec.ts | partial | No "publish/unpublish many at once" endpoint exists, so it has no guard (D21, pending owner). Every existing dangerous endpoint has re-auth. |
| A15 | app/core/security.py (password rules) | tests/test_weak_passwords.py | ok | |
| B1 | app/services/files.py, app/services/storage.py | tests/test_files.py, tests/test_storage.py, tests/test_documents_api.py | ok | |
| B2 | app/services/document_states.py | tests/test_document_states.py | ok | |
| B3 | app/services/permissions.py, app/api/documents.py | tests/test_permissions.py, tests/test_documents_api.py | ok | |
| B4 | app/services/publishing.py | tests/test_publish.py, tests/test_models.py | ok | |
| B5 | app/services/publishing.py | tests/test_publish.py, tests/test_needs_review.py | ok | |
| B6 | app/services/permissions.py (preview_drafts) | tests/test_permissions.py, tests/test_search_api.py | ok | |
| B7 | app/ingest/pii.py, app/services/publishing.py | tests/test_pii.py, tests/test_publish.py | ok | |
| C1 | app/tasks/ingest.py, app/services/ingest.py | tests/test_ingest.py | ok | |
| C2 | app/ingest/parsing.py | tests/test_parsing.py | ok | |
| C3 | app/ingest/chunking.py | tests/test_chunking.py | ok | |
| C4 | app/ingest/chunking.py | tests/test_chunking.py::test_header_format | ok | |
| C5 | app/providers (Ollama embedder), migrations | tests/test_ollama_embedder.py, tests/test_migrations.py, tests/test_ingest.py | ok | |
| C6 | app/ingest/ocr.py, parsing.py (tables) | tests/test_ocr.py, tests/test_tables.py | ok | Needed (owner's decision) |
| D1 | app/services/permissions.py | tests/test_canaries.py, tests/test_permissions.py, tests/test_offline_evals.py | ok | Every retrieval path below |
| D2 | app/services/search.py | tests/test_search.py | ok | |
| D3 | app/services/rewrite.py | tests/test_rewrite.py | ok | |
| D4 | app/services/context.py | tests/test_context.py | ok | |
| D5 | app/services/search.py | tests/test_search_fallback.py | ok | |
| D6 | app/services/query_rewrite.py | tests/test_query_rewrite.py | ok | Built, off by default (measured, 8A) |
| D7 | app/services/vocabulary.py | tests/test_vocabulary.py | ok | |
| D8 | app/services/glossary.py, app/api/glossary.py, web/src/pages/Glossary.tsx | tests/test_glossary.py, web/e2e/glossary.spec.ts | ok | |
| D9 | app/ingest, app/services/search.py (rows_to_parents), app/reprocess.py | tests/test_table_rows.py | ok | |
| D10 | app/services/dates.py | tests/test_dates.py, tests/test_prompts.py | ok | |
| D11 | app/services/language.py | tests/test_clarify_language.py | ok | |
| D12 | app/services/clarify.py | tests/test_clarify_language.py | ok | |
| D13 | app/services/catalog.py | tests/test_catalog.py | ok | |
| E1 | app/providers | tests/test_llm_client.py, tests/test_llm_chain.py, tests/test_production_guard.py | ok | |
| E2 | app/prompts, app/services/prompts.py | tests/test_prompts.py | ok | |
| E3 | app/services/citations.py, grounding.py | tests/test_citations.py, tests/test_grounding.py, tests/test_ask_api.py | ok | |
| E4 | app/api/ask.py, app/services/answer.py | tests/test_ask_api.py | ok | |
| E5 | app/services/ask_limits.py | tests/test_ask_limits.py | ok | |
| E6 | app/services/answer.py | tests/test_verified_fallback.py, tests/test_ask_api.py | ok | |
| F1 | app/api/escalations.py | tests/test_escalations.py, web/e2e/trust.spec.ts | ok | |
| F2 | app/api/verified_answers.py | tests/test_verified_answers.py | ok | |
| F3 | app/services/verified.py | tests/test_verified_matching.py | ok | |
| F4 | app/services/publishing.py, app/api/verified_answers.py | tests/test_needs_review.py | ok | |
| G1 | app/api/feedback.py, web/src/chat/Feedback.tsx | tests/test_feedback.py, Feedback.test.tsx, web/e2e/quality.spec.ts | ok | |
| G2 | app/services/insights.py | tests/test_insights.py | ok | |
| G3 | app/services/insights.py, app/services/csv_safe.py | tests/test_insights.py | ok | |
| H1 | evals/demo_*.jsonl, evals/frozen.json | tests/test_eval_freeze.py, tests/test_evals.py | ok | Pilot set in private/ (never in Git) |
| H2 | app/evals | tests/test_evals.py, tests/test_judge.py, tests/test_handgrade.py | ok | Judge is advisory (<80% agreement) |
| H3 | evals/reports, .github/workflows/ci.yml | tests/test_offline_evals.py, tests/test_canaries.py | ok | |
| I1 | app/core/nul_chars.py, app/api/* | tests/test_attacks.py, tests/test_idor.py, web/src/pages/xss.test.tsx, web/e2e/xss.spec.ts | ok | |
| I2 | app/core/headers.py, app/api/csp.py, web/security-headers.ts, docs/deploy/caddy-headers.snippet | tests/test_security_headers.py, web/security-headers.test.ts, web/e2e/csp.spec.ts | ok | Production report-only step happens in Prompt 10 (J1) |
| I3 | .github/workflows/security.yml, docs/SECURITY.md | tests/test_ci_files.py, Security workflow runs | ok | |
| I4 | app/services/retention.py, app/services/data_deletion.py, app/core/logging.py, web/src/pages/Privacy.tsx | tests/test_retention.py, tests/test_delete_my_data.py, tests/test_log_masking.py, web/e2e/privacy.spec.ts, web/e2e/delete-data.spec.ts | ok | |
| J1-J5 | | | deferred | Prompts 10-11 |
| K1 | web/src/pages/*, web/src/chat/* | Chat.test.tsx, Documents.test.tsx, AdminUsers.test.tsx, web/e2e/*.spec.ts | partial | "Basic accessibility": role/label selectors and 44 px targets only; no automatic axe scan. |
| K2 | web/playwright.config.ts, web/public/manifest.webmanifest | web/e2e/k2.spec.ts, helpers.ts (44 px check) | ok | Real-phone checks deferred to Prompt 10 |

## Permission filter (rule 3)
The one filter: `app/services/permissions.py` (`document_filter`, `visible_chunks`).

| Retrieval path | File::function | Through the filter | Test |
|---|---|---|---|
| Vector, keyword, OR-fallback search | services/search.py::_vector_search, _keyword_search | yes | test_canaries.py, test_search_fallback.py |
| Date search | services/search.py::date_search | yes | test_dates.py |
| Table-row parent chunks | services/search.py::rows_to_parents | yes (ids, then visible_chunks) | test_table_rows.py |
| GET /search | api/ask.py::search | yes | test_search_api.py, test_canaries.py |
| /ask retrieval | services/retrieve.py::retrieve | yes | test_canaries.py, test_offline_evals.py |
| Document catalog | services/catalog.py::build_catalog | yes | test_catalog.py |
| Vocabulary build / typo correction | services/vocabulary.py | yes (built as a member) | test_vocabulary.py |
| Glossary expansion | services/glossary.py::unused_terms | yes | test_glossary.py |
| Source viewer | api/sources.py::get_source | yes | test_sources.py |
| Verified answers served to askers | services/verified.py::find_verified_answer | yes (hidden-source check first) | test_verified_fallback.py |
| Closest documents | services/clarify.py::closest_documents | yes (hits from retrieve) | test_clarify_language.py |
| "Newer version" hints | services/freshness.py::newer_versions | yes | test_freshness.py |

No path shows members or guests anything outside the filter. Staff-only routes (documents, escalations, verified-answer management) skip it on purpose; the role matrix keeps members and guests out.

## Other checks
- Role matrix: every route has a row; a new route without one fails; a route hidden from the OpenAPI schema now fails too (9B.8 fix).
- Database: `alembic upgrade head` on an empty database, downgrade and upgrade again; the models match the migrations (autogenerate diff empty); every table but `workspaces` has `workspace_id` (tests/test_migrations.py, 6 passed). One head (0011).
- API and web agree: the exported OpenAPI equals the committed `openapi.json`; regenerated `schema.d.ts` has no diff (59 paths).
- Production safety: fake providers, the dev 2FA key, a short/missing/placeholder JWT secret, a mail catcher SMTP host, missing SMTP login, the dev sender and localhost links are refused when ENV=production (the last four fixed in 9B.8); Gemini only for the demo workspace (provider chain guard).
