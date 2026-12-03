# GST Invoice Extractor and Validator — MVP blueprint

## 1. Product boundary

Accept printed purchase invoices in English or mixed Hindi-English. One file represents one invoice and may contain multiple pages. A batch accepts up to 10 files, each up to 10,000,000 bytes. Preserve Unicode throughout.

The first automatic approval path covers ordinary domestic INR tax invoices. Special supplies, ambiguous place of supply, unsupported adjustments and insufficient evidence go to review. Display “Passed configured checks” in the UI. An approved invoice is an internal workflow decision, not a certification of GST compliance.

## 2. Architecture

                         React + TypeScript
                                 |
                            HTTPS gateway
                                 |
                              FastAPI
                        /        |         \
               PostgreSQL    S3 / MinIO    Redis rate limits
                 |              ^
            outbox relay        |
                 |              |
             Redis broker --> Celery worker --> private inference service
                                 |                   |
                                 |             model adapter
                                 |             Qwen2-VL initially
                                 v
                          validation engine
                                 |
                             PostgreSQL

Component                  Responsibility
React                      Upload, poll jobs, review pages, edit, export, dashboard
Gateway                    TLS, request limits, security headers
FastAPI                    Authentication, workspace authorization, API contracts
PostgreSQL                 Jobs, revisions, sessions, audit, outbox, deletion tasks
Private S3 / MinIO         Encrypted source objects and sanitized page previews
Outbox relay               Publish committed job IDs, retry undelivered events
Redis                      Celery transport and rate-limit counters
Celery worker              Scan, sanitize, render, extract, validate, persist
Model service              Bounded private inference on sanitized page images
Validation engine          Versioned rule configuration, findings, approval gate
Maintenance worker         Recover stale leases, purge files, reconcile orphan objects

Backend layout
backend/app/api/            FastAPI routers, dependencies and exception handlers
backend/app/services/       Auth, upload, review, dashboard, export and deletion
backend/app/models/         SQLAlchemy tables
backend/app/schemas/        Pydantic request and response models
backend/app/workers/        Celery tasks, relay and recovery
backend/app/validators/     Rule evaluator and versioned configuration
backend/alembic/            Database migrations
backend/tests/              Unit, API and integration tests
model_service/              Model adapter, inference endpoint and evaluation
frontend/                   React and TypeScript
contracts/                  Shared invoice contract
tests/                      Cross-service contract and end-to-end tests

## 3. Ownership and database schema

A workspace is the security boundary. Signup creates a workspace and its owner.
Members can process shared invoices. Only the owner manages membership, deletes
invoices or deletes the workspace. A user may belong to several workspaces.
Every business query includes the authorized workspace ID. Check current membership
on every request. A guessed ID in another workspace returns 404.

PostgreSQL conventions
- All IDs are UUIDs. Times use timestamptz. Hashes use bytea.
- PK = primary key, FK = foreign key, UQ = unique constraint, IX = index.
- Workspace-owned parent tables expose UQ(workspace_id,id). Child references to
  them use composite FKs, so a cross-workspace reference fails at the database.
- Invoice-owned rows cascade on purge. Audit records have independent retention.
- JSONB invoice documents follow contracts/invoice.schema.json.

Table | Columns and constraints
--- | ---
users | id PK, email_normalized UQ, password_hash, created_at
workspaces | id PK, name, deleting_at nullable, created_at
memberships | workspace_id FK, user_id FK, role(owner/member), PK(workspace_id,user_id), IX(user_id), partial UQ(workspace_id) WHERE role='owner'
invites | id PK, workspace_id FK, email_normalized, token_hash UQ, expires_at, used_at nullable, IX(workspace_id,email_normalized)
refresh_sessions | id PK, user_id FK, family_id, token_hash UQ, expires_at, consumed_at nullable, revoked_at nullable, IX(family_id), IX(user_id)
invoices | id PK, workspace_id FK, uploader_id FK nullable, file_sha256, media_type, byte_size, current_revision nullable, supplier_gstin_normalized nullable, invoice_no_normalized nullable, financial_year_start nullable, deleting_at nullable, created_at, UQ(workspace_id,file_sha256), IX(workspace_id,created_at,id)
invoice_objects | id PK, workspace_id, invoice_id FK, kind(source/preview), page_no (0 for source, 1-based for preview), object_key UQ, UQ(workspace_id,invoice_id,kind,page_no)
jobs | id PK, workspace_id, invoice_id FK, status, attempt_count, lease_token nullable, lease_until nullable, next_attempt_at, failure_code nullable, created_at, updated_at, UQ(workspace_id,invoice_id), IX(status,next_attempt_at), IX(status,lease_until)
revisions | workspace_id, invoice_id FK, revision integer, origin(model/reviewer/manual), document JSONB, actor_id FK nullable, model_version nullable, rules_version, created_at, PK(workspace_id,invoice_id,revision)
findings | id PK, workspace_id, invoice_id, revision, rule_id, severity(error/warning), path, message_code, resolution nullable, resolved_by FK nullable, FK(workspace_id,invoice_id,revision) to revisions, IX(workspace_id,invoice_id,revision)
corrections | id PK, workspace_id, invoice_id, revision, path, old_value JSONB, new_value JSONB, editor_id FK nullable, created_at, FK(workspace_id,invoice_id,revision) to revisions, IX(workspace_id,invoice_id,revision)
review_events | id PK, workspace_id, invoice_id, revision, reviewer_id FK nullable, outcome(confirmed/edited), created_at, FK(workspace_id,invoice_id,revision) to revisions, IX(workspace_id,created_at)
outbox | id PK, workspace_id FK, job_id FK, kind, available_at, published_at nullable, IX(available_at) WHERE published_at IS NULL
dead_letters | id PK, workspace_id, job_id FK, reason_code, attempts, created_at, IX(workspace_id,created_at)
deletion_tasks | id PK, workspace_id, requested_by_id nullable, target_kind(invoice/account), target_id, object_keys JSONB, attempts, next_attempt_at, completed_at nullable, IX(next_attempt_at) WHERE completed_at IS NULL
audit_events | id PK, workspace_id nullable, actor_id nullable, action, target_id nullable, request_id, occurred_at, IX(workspace_id,occurred_at)

Additional constraints
- jobs.status is exactly queued, processing, needs_review, approved or failed.
- invoices.(workspace_id,id,current_revision) references revisions, deferred to commit.
- Index (workspace_id,supplier_gstin_normalized,financial_year_start,invoice_no_normalized)
  for duplicate-number detection. Keep both records when different files claim
  the same identity. Flag the conflict and serialize approval for that identity.
- Retain exactly one owner for an active workspace through membership transactions.
- Actor FKs use ON DELETE SET NULL where a different workspace retains its records.
- Deletion tasks survive target removal. Their manifests contain internal keys only.

## 4. Processing, recovery and deletion

1. Authenticate, enforce workspace quota and limits, stream to private quarantine,
   compute SHA-256, verify extension, declared MIME and detected signature.
2. After durable object storage, commit invoice, source key, queued job, audit and
   outbox event in one DB transaction. Acknowledge only after commit. A unique
   hash resolves concurrent duplicate uploads. Remove the losing temporary object.
3. Relay publishes the job ID. A worker claims a time-limited lease. Redelivery
   is safe. Every write checks the lease token and the invoice deletion marker.
4. Scan before parsing. Run PDF decoding and image re-encoding in a sandbox with
   no network and bounded pages, pixels, time and memory. Serve sanitized previews.
5. Extract all pages, validate response structure, apply configured rules, save
   revision and findings atomically. Keep absent or unreadable values null.
6. The worker auto-approves only when all applicable checks pass and required
   confidence meets calibrated thresholds. Until calibration, require review.
7. A reviewer saves a new revision with optimistic concurrency. Revalidate on
   save and approval. Record explicit human confirmations, including zero edits.
8. Export only an approved revision. Record revision ID and export format in audit.

State transitions
queued       -> processing
processing   -> queued          transient failure, delayed retry
processing   -> needs_review    partial, unreadable, uncertain or failed business rule
processing   -> approved        eligible automatic approval
processing   -> failed          permanent file error or exhausted technical retries
failed       -> queued          explicit retry of an eligible failure
needs_review -> approved        reviewer approval after validation
approved     -> needs_review    edit invalidates prior approval

Failure handling
- Invalid JSON: retry generation once, allow one deterministic syntax-only repair,
  then validate the schema again. Never repair a missing amount by inventing one.
- Model timeout/OOM: bounded retries with exponential backoff and jitter, then
  atomically mark failed and insert a dead letter. An operator can retry later.
- Unreadable: save an empty draft and show “Needs manual entry”. Partial: retain
  readable values and flag missing paths. Both use needs_review.
- DB/storage outage before acceptance: return 503. A sweeper removes abandoned
  staged objects after a grace period. Retrying a committed upload returns its ID.
- Outage after acceptance: retain source and job. Recover expired leases. Reconcile
  queued jobs even if Redis loses a message after the relay marks it published.
- Delete: hide immediately, revoke application access, stop new leases, wait for
  in-flight writes to drain, purge source, previews, revisions and dependent rows.
  Retry partial purges. A deletion receipt completes only after verification.
  Purge object versions if versioning is enabled. Document backup expiry separately.
- Account delete: purge owned workspaces, remove other memberships, revoke sessions
  and erase user credentials. Preserve other owners’ invoices. Delete workspace audit
  rows on workspace purge. Keep only a short-lived opaque deletion receipt.

## 5. Validation and accuracy contracts

Rules are data in versioned configuration. Each rule has an ID, effective dates,
applicability, parameters, severity and message code. Persist the applied version.

Group | Required checks
--- | ---
GSTIN | Length, state-code allowlist by effective date, PAN pattern, remaining format and checksum. Distinguish missing, malformed and not applicable.
Supply | Compare printed supplier state to GSTIN state. Use supplier location and place of supply for routing. Support CGST + SGST or applicable UTGST versus IGST. Flag mixed regimes. Route exceptional or ambiguous cases to review.
Math | Use Decimal. Compare each component with taxable value × component percentage / 100. Reconcile line sums, tax totals, supported adjustments and signed round-off. Configure currency precision and tolerances. Missing is distinct from zero.
Date | Require a real calendar date. Preserve an ambiguous source date as a review finding. Derive the Indian financial year from the normalized date.
Duplicate | Check exact file hash on upload and supplier GSTIN + normalized invoice number + financial year on review. Exclude the current invoice.
Confidence | Report a score per extracted scalar when calibrated evidence exists. Unknown confidence is null and requires review for required fields. Never use model self-rating alone to enable approval.

Dashboard
- Field accuracy = correct first-extraction values / human-verified applicable
  field instances. Compare normalized dates, decimal values and Unicode text.
  Count missing required predictions as errors. Align line items by stable row ID.
  Score added/missing rows and report row detection separately.
- Zero-edit rate = human-reviewed invoices whose approved values equal the first
  extraction / all human-reviewed invoices. Count each invoice once per cohort.
- Report sample size, model version, language mix and reviewed coverage. Empty
  denominators return null. Show automatic approvals separately.
- Production review metrics are selection-biased. Use a held-out labeled set for
  release claims. Split by vendor/template and exclude evaluation data from training.

## 6. Security and privacy decisions

- Argon2id passwords, 10-minute access JWT, rotating refresh token in a Secure,
  HttpOnly SameSite cookie. Validate Origin and CSRF token for cookie-authenticated
  actions. Rotate atomically and revoke the token family on reuse.
- Authorize workspace membership and role server-side. Use bound SQL parameters.
  Pydantic validates bodies, form metadata, path and query values.
- TLS for public and internal network hops in production. Encrypt object storage,
  database volumes and backups at rest. Production startup requires configured keys.
- Presign preview reads for 60 seconds. Treat signed URLs as bearer secrets. Use
  Cache-Control: no-store. Never log query strings, filenames, GSTINs or amounts.
- Limit login, upload, inference concurrency and exports. Explicit CORS origins,
  CSP, HSTS in production, nosniff and frame restrictions.
- JSON logs contain IDs, event codes, timings and status. Scrub validation errors,
  model traces, exception messages and access logs before emission.
- Keep corrections tenant-private. Training reuse requires documented permission,
  de-identification, retention controls and a deletion process. Production invoices
  must never enter a shared training set by default.
- Environment variables hold secrets. Commit placeholder names in .env.example.
  CI runs pip-audit and npm audit. Record exceptions with expiry.
- CSV export neutralizes spreadsheet formula injection. Tally export uses an XML
  serializer and configured ledger mappings. Verify against an actual Tally company
  before advertising import compatibility.