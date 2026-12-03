# Build plan and acceptance gates

## Phase 1 — Blueprint
- [ ] Accept the ownership model, upload limits and approval boundary.
- [ ] Review schema, API routes and job transitions.
- [ ] Run the invoice contract tests.

## Phase 2 — Backend core
- [ ] Bootstrap FastAPI, Pydantic settings, SQLAlchemy and Alembic.
- [ ] Implement auth, rotating sessions, email verification, invitations and roles.
- [ ] Implement scoped upload, private quarantine, scan interface and hash deduplication.
- [ ] Add durable dispatch, worker leases, recovery, status routes and health probes.
- [ ] Test concurrent duplicate uploads, refresh reuse, tenant isolation and recovery.

## Phase 3 — Validation engine
- [ ] Add versioned rules with source references and effective dates.
- [ ] Implement GSTIN, supply routing, tax math, date and duplicate checks.
- [ ] Test each rule with valid, invalid, missing and boundary inputs.
- [ ] Enforce at least 80% coverage separately for validators and services.

## Phase 4 — Model service and evaluation
- [ ] Implement isolated page rendering, Qwen2-VL adapter and bounded inference.
- [ ] Cover blur, mixed-language text, multi-page items, partial output and bad JSON.
- [ ] Test timeout, OOM, backoff, dead letters and worker restart.
- [ ] Evaluate against held-out invoices, calibrate confidence and publish sample counts.
- [ ] Enable automatic approval only after reviewing the measured false-approval rate.
- [ ] Consider LoRA only after measuring baseline errors and confirming training rights.

## Phase 5 — Review UI
- [ ] Implement React/TypeScript auth, upload, status polling and team access.
- [ ] Show page preview beside fields, red failures and yellow uncertainty with text labels.
- [ ] Add manual entry, revision conflicts, corrections, approval and deletion.
- [ ] Add accuracy dashboard and keyboard-accessible review flow.

## Phase 6 — Export
- [ ] Implement approved-revision CSV and Tally purchase-voucher XML.
- [ ] Add ledger settings, decimal formatting, escaping and audit events.
- [ ] Test Unicode and spreadsheet formula handling.
- [ ] Import fixtures into a disposable Tally company and reconcile voucher totals.

## Phase 7 — Hardening and failure tests
- [ ] Verify file validation, scan failures, parser isolation and resource limits.
- [ ] Test cross-tenant access, CSRF, rate limits, stale jobs and storage/DB outages.
- [ ] Verify hard deletion, object versions, log redaction and audit retention.
- [ ] Test every documented error code and user-facing recovery message.
- [ ] Exercise backup restore and purge reconciliation.

## Phase 8 — Packaging and delivery
- [ ] Deliver Dockerfiles, Docker Compose, .env.example, migrations and seed command.
- [ ] Deliver GitHub Actions for ruff, black, mypy, tests, coverage and dependency scans.
- [ ] Run end-to-end upload -> extract -> correct -> approve -> export -> delete.
- [ ] Deliver README with Windows setup, security notes, limitations and measured results.
- [ ] Deliver pre-launch checklist and repeatable English/Hindi-English demo script.