# MVP finalization verification

Verification performed on 10–11 December 2026 in the existing Windows/PowerShell
Docker stack. Branch: `gst-mvp-finalize`. This is a locally verified candidate,
not a production-launch or GST-compliance certification.

## Reviewed and shipped

- Preserved the positioned single-page PDF table route and renderer isolation.
  Synthetic tests cover four rows, totals, unsupported/ambiguous layouts and
  quantities, and MRP remaining distinct from unit price. Fractional, signed or
  unit-suffixed quantities cannot silently be concatenated into integers.
- Preserved the verified real PDF behavior: the single-page sample still has four
  rows; the two split invoices have four and two rows and remain separate. Contract
  checks pass; MRP-only unit prices remain blank. Real source files are not committed.
- Added explicit labeled HSN/tax extraction without deriving amounts or rates.
  Ambiguous duplicates and absent values remain blank. Arbitrary table HSN/tax
  layouts are not claimed as supported.
- Reject mixed invoice numbers before PDF rendering completes and at page-model
  assembly. Multi-page image predictions with missing identity are also rejected.
  Legacy source identity conflicts block approval and export after corrections.
- Completed the existing Soft UI workspace with grouped fields, scrollable table,
  framed proportional preview, zoom, keyboard focus and responsive layouts.
- Added authenticated PDF/PNG/JPEG upload (1–10 files, 10 MB each), duplicate/rejected
  feedback, job polling and safe failed-job messages with explicit retry where allowed.
  No automatic user-level retry is triggered for a terminal failure.
- Added portable synthetic fixture/browser-smoke scripts and CI coverage enforcement.

## Checks and evidence

| Check | Actual result |
| --- | --- |
| Backend + contract suites | 198 passed; 6 subtests passed; one upstream Starlette/httpx deprecation warning |
| Validator coverage | 234/239 statements, 97.91% |
| Service coverage | 574/617 statements, 93.03% |
| Combined coverage | 808/856 statements, 94.39%; every service file above 80% |
| Frontend | Production build and lint passed |
| Live browser | Sign-in, upload, extraction, preview/zoom, findings focus, correction, persisted revision, approval, CSV and XML downloads passed |
| Responsive | 1440, 1280, 768, 390 and 320px checked; no page-level horizontal overflow; wide tables scroll inside their frame |
| Duplicate upload | Existing invoice reused |
| Mixed-source upload | Failed with `MULTIPLE_INVOICES`, one extraction attempt; approval blocked |
| Corrupt upload | Failed with `CORRUPT_FILE`, one extraction attempt; readable error displayed |
| Tally XML | Parsed one purchase voucher, reference preserved; ledger amounts 118.00, -100.00, -9.00, -9.00 sum to zero |
| Isolation | Test runs used newly named databases/buckets and a separate Redis DB; no existing invoices or volumes removed |

Screenshots, JUnit XML, coverage JSON and synthetic exports remain in ignored
`local-data/`. They are local evidence, not public release assets. The test account
and its synthetic data remain available for inspection.

## Extraction evaluation — keep cohorts separate

| Cohort | Sample size | Applicable-field score | Exact expected-document match | Other observations |
| --- | --- | --- | --- | --- |
| Current labeled PDF regression | 4 PDFs, 38 fields | 38/38 (100%) | 4/4 | English, Hindi-English, multiple item rows, ambiguous date; no missing/extra rows or spurious fields |
| Saved simple CPU image run | 1 PNG, 9 fields | 8/9 (88.89%) | 0/1 | Missing unit price, two spurious fields; 747.82 seconds upload-to-result, one attempt |
| Dense real image | Not a labeled accuracy sample | No usable completed prediction | Not scored | Existing job exhausted three attempts with `MODEL_TIMEOUT`; not retried |
| Earlier image evaluation/recovery | Failed run retained | Not scored | Not scored | `MODEL_UNAVAILABLE`, three attempts; excluded from successful-field denominator, explicitly reported here |

Current local PDF renderer times were 0.42–0.81 seconds per synthetic file. They do
not measure end-to-end queue latency or Qwen inference. The image result is a saved
run of pinned Qwen2-VL-2B revision `1860c46f12b7449d0f5b426a7474ab715342bc65`,
not a fresh image run under this candidate. No repeated long model runs were made.
The unvalidated local prompt experiment in `model_service/main.py` was preserved
but excluded from release commits; no accuracy improvement is attributed to it.

The four PDFs are small supported-template regressions, not a representative
held-out vendor set. The exact-match metric above is not the percentage of complete
GST invoices that can be approved without edits: missing required printed fields
still require review. Failed jobs must stay visible alongside successful scores.

## Accuracy dashboard decision

Deferred the customer-facing accuracy dashboard. The repo has an offline scorer
and a small local synthetic label set, but lacks a reliable production cohort with
human-verified per-field truth, language/template labels and reviewed coverage.
Approved corrections alone cannot establish that every unchanged field was checked.
Showing a customer accuracy percentage from this data would overstate evidence.
`evaluation/score.py` remains the reproducible offline entry point; a future dashboard
must expose sample size, model/version, cohort provenance, missing/extra rows,
failed jobs, reviewed coverage and null denominators.

## Remaining blockers and limitations

1. **TallyPrime import:** no installation, running process or disposable company was
   found on this computer. XML generation is verified; an actual import is not.
2. **Production deployment:** no target environment/access was supplied. HTTPS,
   secure cookies, at-rest encryption, backup restoration, production retention and
   production access controls have not been verified. Local Docker is not production.
3. **Dense images:** CPU Qwen remains unreliable/slow. Terminal errors are displayed,
   with explicit retry only; retries are not evidence of successful extraction.
4. **Manual entry:** existing extracted values can be corrected, but creating a full
   invoice with new rows from an unreadable/failed source is not implemented.
5. **Clean checkout rehearsal:** current existing-stack verification does not prove
   a fresh installation or restore. Preserve that as a separate launch gate.
6. **Tally mapping UI:** mappings can be configured through the owner API; the MVP
   review screen reports missing mappings, but does not contain a mapping editor.

## Git and CI

Feature commits and the final remote Actions result are recorded in the completion
report. Only explicit source, test, workflow, script and documentation paths are
staged. Real PDFs/PNGs, `.env`, local-data, exports, tokens, model cache and volumes
remain outside the commits.
