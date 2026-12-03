# API v1

Base path /api/v1. Health probes are at the root. JSON unless specified.
W = /workspaces/{workspace_id}. I = W/invoices/{invoice_id}.
All W and I routes require bearer access token and active membership.
Owner-only routes are marked below. IDs are UUIDs. Time is RFC 3339 UTC.
Reject unknown write fields. Return X-Request-ID on every response.

## Authentication and teams

Method and path | Request | Success
--- | --- | ---
POST /auth/signup | {email,password,workspace_name} | 201 {user_id,workspace_id,access_token,expires_in,csrf_token} + refresh cookie
POST /auth/login | {email,password} | 200 {user_id,workspaces:[{id,name,role}],access_token,expires_in,csrf_token} + refresh cookie
POST /auth/refresh | refresh cookie + X-CSRF-Token | 200 {access_token,expires_in,csrf_token} + rotated cookie
POST /auth/logout | refresh cookie + X-CSRF-Token | 204, revoke session and clear cookie
GET /me | bearer token | 200 {id,email,workspaces:[{id,name,role}]}
POST W/invites | owner, {email} | 201 {invite_id,invite_token,expires_at}, token shown once for private sharing
POST /invites/accept | authenticated, {invite_token} | 200 {workspace_id,role}, require verified control of invited address before admission
GET W/members | owner | 200 {items:[{user_id,email,role}]}
DELETE W/members/{user_id} | owner, member target | 204
POST /auth/email-verifications | authenticated, empty body | 202, send expiring single-use verification code to account email
POST /auth/email-verifications/confirm | authenticated, {code} | 204, verify email, enforce expiry and attempt limit
DELETE /me | bearer token, {current_password} | 202 {deletion_id,receipt_token}

Verification challenges require a DB table:
email_challenges(id PK,user_id FK,code_hmac,expires_at,attempts,consumed_at,
created_at), IX(user_id,created_at). users also has email_verified_at nullable.
Send codes through an environment-configured mail adapter.

## Invoices and jobs

Method and path | Request | Success
--- | --- | ---
POST W/invoices | multipart files[], 1–10 files | 200 {items:[UploadResult]} in input order
GET W/invoices | ?status=&cursor=&limit= (1–100) | 200 {items:[{id,job_id,status,created_at}],next_cursor}
GET I | none | 200 {id,job_id,status,revision,document,findings,pages,review_reason}; document and revision nullable before extraction
GET W/jobs/{job_id} | none | 200 {id,invoice_id,status,attempt_count,error,next_retry_at}
POST W/jobs/{job_id}/retry | empty body | 202 {id,status:"queued"} for an eligible failed job
GET I/pages/{page_no}/preview | positive page number | 200 {url,expires_at}
PUT I/draft | {base_revision,document} | 200 {revision,status:"needs_review",findings}
POST I/approve | {base_revision,acknowledged_finding_ids:[]} | 200 {revision,status:"approved"}
GET I/export | ?format=csv or tally_xml &revision=N | 200 attachment, text/csv or application/xml
PUT W/export-settings | owner, {company_name,purchase_ledger,cgst_ledger,sgst_ledger,utgst_ledger,igst_ledger,supplier_ledgers} | 200 {configured:true}
GET W/metrics | ?from=&to=&model_version= | 200 {reviewed_count,auto_approved_count,field_metrics,zero_edit_rate,review_coverage}
DELETE I | owner | 202 {deletion_id,receipt_token}
GET /deletions/{deletion_id} | Authorization: Bearer <receipt_token> | 200 {state:"pending" or "complete"}

Export settings use workspace_export_settings(workspace_id PK/FK,settings JSONB,
updated_at). Deletion tasks store receipt_token_hash and receipt_expires_at.
Receipt authorization is limited to one deletion, including after account removal.

UploadResult is one of:
- {index,outcome:"accepted",invoice_id,job_id,status:"queued"}
- {index,outcome:"duplicate",invoice_id,job_id}
- {index,outcome:"rejected",error:{code,message,details}}

Use 200 for a processed batch, including mixed outcomes. A malformed request,
oversized envelope or unavailable dependency can fail the entire HTTP request.
An interrupted batch can be resubmitted safely using workspace-scoped hashes.

Finding = {id,rule_id,path,severity,message_code,message,acknowledgeable}.
pages = [{page_no,width,height}]. Field paths are JSON Pointers.
PUT /draft accepts the shared schema. The server owns original confidence, model
metadata, findings and audit identity. For edited leaves set confidence to null.
Reject stale base_revision with 409. Never approve over unresolved blocking rules.
An unreadable invoice can become approved after complete manual entry and checks.
Special cases outside supported rules stay in review and cannot be exported as approved.

CSV produces one row per line, with invoice and tax columns, UTF-8 with BOM.
Tally XML initially targets purchase vouchers for one configured company. A missing
ledger mapping returns 422 with the mapping field path. Never silently create ledgers.

## Internal inference and probes

POST /internal/extract accepts {job_id,pages:[{page_no,image_ref}],schema_version}.
Only authenticated workers may call it. Resolve image_ref from private storage
under that job's prefix. Reject arbitrary URLs. Return {model_version,quality,
document}, where quality is readable, partial or unreadable, and document follows
the shared schema. Internal timeout and resource errors carry stable codes.

GET /health -> 200 {status:"alive"} while the API process can serve requests.
GET /ready -> 200 {status:"ready"} or 503 DEPENDENCY_UNAVAILABLE if a required
API dependency fails its bounded probe. Monitor model/worker readiness separately.

## Error contract

Every HTTP error returns {code,message,details}. details is an object. It may
include a field path, retry_after_seconds or request_id, never rejected field
values. A job failure uses the same shape inside a successful job-status response.

HTTP or scope | Code | User-facing message
--- | --- | ---
400 | INVALID_REQUEST | Check the request format.
401 | INVALID_CREDENTIALS | Email or password is incorrect.
401 | SESSION_EXPIRED | Your session expired. Sign in again.
403 | FORBIDDEN | Your role cannot perform this action.
404 | NOT_FOUND | This item could not be found.
409 | REVISION_CONFLICT | This invoice changed. Reload before saving.
409 | INVALID_STATE | This action is unavailable in the current state.
409 | DUPLICATE_INVOICE | An invoice with this supplier, number and financial year already exists.
413 or per file | FILE_TOO_LARGE | Each file must be 10 MB or smaller.
415 or per file | UNSUPPORTED_FILE | Upload a PDF, JPG or PNG matching its file type.
422 or job | CORRUPT_FILE | This file could not be read. Upload a new copy.
422 or job | PASSWORD_PROTECTED | Upload a copy without password protection.
422 or job | UNSAFE_FILE | This file failed the safety scan.
422 or job | DOCUMENT_LIMIT | This document exceeds the processing limits.
422 | VALIDATION_FAILED | Review the highlighted fields.
422 | LEDGER_MAPPING_MISSING | Configure the missing Tally ledger before exporting.
429 | RATE_LIMITED | Too many requests. Try again after the indicated delay.
503 | DEPENDENCY_UNAVAILABLE | The service is temporarily unavailable. Please retry.
500 | INTERNAL_ERROR | Something went wrong. Use the request ID when contacting support.
job | MODEL_INVALID_OUTPUT | Extraction returned unreadable data after retry. Retry extraction.
job | MODEL_TIMEOUT | Extraction timed out after retries. Retry later.
job | MODEL_OUT_OF_MEMORY | This document exceeded model capacity. Retry later.
review | MANUAL_ENTRY_REQUIRED | Needs manual entry. The document could not be read reliably.
review | PARTIAL_EXTRACTION | Some fields could not be read. Review the highlighted fields.

An exact duplicate upload is a successful duplicate result. Duplicate business
identity is a review finding and blocks approval while unresolved.