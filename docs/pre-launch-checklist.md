# Pre-launch checklist

Release evidence: [MVP finalization verification](mvp-finalization.md), 10–11 December 2026.
Historical CI at `b5da4fb` is not treated as verification of this candidate.

## Verified on the local candidate

- [x] Backend/contract suites: 198 tests and 6 subtests passed.
- [x] Validator coverage 97.91%, service coverage 93.03%, combined 94.39%; CI floor 80%.
- [x] Frontend production build and lint passed.
- [x] Supported PDF table regression, unsupported layouts and MRP/unit-price separation.
- [x] Verified real split PDFs remain separate and pass invoice contracts.
- [x] Mixed invoice identities cannot silently become an approved/exported record.
- [x] Printed labeled HSN and taxes covered without inventing absent values.
- [x] Synthetic browser upload ? scan ? extract ? correct ? save ? approve ? CSV/XML.
- [x] Preview/zoom, finding-to-field focus and correction persistence checked.
- [x] Responsive layouts at 1440/1280/768/390/320px; no page-level horizontal overflow.
- [x] Duplicate handling, corrupt-file and mixed-invoice failure messages checked.
- [x] Upload limits, authorization boundaries, stale revisions and deletion suites pass.
- [x] Four labeled PDF regressions evaluated; saved image prediction scored separately.
- [x] Failed Qwen jobs retained and documented, not omitted from the report.
- [x] Synthetic Tally XML parses and ledger amounts balance to zero.

## Remaining release gates

- [ ] Repeat setup from a clean checkout and verify `/ready`; current checks use the existing stack.
- [ ] Implement and verify complete manual entry/new line items for unreadable or failed sources.
- [ ] Import XML into a disposable TallyPrime company and check reference, date, supplier, taxes and total.
- [ ] Evaluate a representative held-out English/Hindi-English vendor/template cohort, including failures.
- [ ] Establish human-verified metrics provenance before shipping an accuracy dashboard.
- [ ] Verify the pushed candidate's GitHub Actions result (see completion report).

## Before granting production users access

- [ ] Verify a real production deployment; no production target/access is configured for this check.
- [ ] Configure HTTPS, secure cookies, private storage encryption and short-lived preview access.
- [ ] Confirm environment-managed secrets and redacted logs in production.
- [ ] Confirm retention rules for invoices, backups, corrections and any training use.
- [ ] Test backup restoration and worker recovery with an in-progress job.
- [ ] Define authorized access to saved corrections and document any training consent.
- [x] Describe the product as extraction/review software, without filing or compliance guarantees.
