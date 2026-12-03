# Pre-launch checklist

## Verified locally or in CI

- [x] GitHub Actions backend, frontend, and dependency audit steps passed on `b5da4fb`.
- [x] Text-layer PDF extracted the expected invoice number and total.
- [x] Image-only PNG reached review through Docker Qwen on CPU with BF16.
- [x] Workspace access boundaries and safe error responses exercised.
- [x] Approval blocks invalid data and rejects a stale review revision.
- [x] Approved CSV export and Tally XML generation verified with synthetic data.
- [x] Invoice deletion completed through the scheduler in a local test.

## Verify against the release candidate

- [ ] Follow the root README from a clean checkout and confirm `/ready` returns `ready`.
- [ ] Upload, review, correct, approve, and export one complete synthetic invoice through the UI.
- [ ] Confirm upload limits, corrupt-file errors, duplicate handling, and the manual-entry path.
- [ ] Import a generated purchase voucher into a disposable TallyPrime company and check the reference, date, supplier, GST ledgers, and total.
- [ ] Run a labeled evaluation set with printed English and Hindi-English documents. Record field-level accuracy, zero-edit rate, and extraction time.
- [ ] Measure validator and service coverage against the 80% target.

## Verify before granting real users access

- [ ] Configure HTTPS and secure production cookies. Confirm private storage encryption and short-lived preview access.
- [ ] Confirm secrets come from the deployment environment and logs omit invoice contents, GSTINs, amounts, and credentials.
- [ ] Verify workspace isolation, deletion of invoice and account objects, and the intended retention policy for backups and training data.
- [ ] Test backup restoration and recovery from a worker restart with a job in progress.
- [ ] Document who can access saved corrections and whether they may be used for training.
- [ ] Describe the product as invoice extraction and review software. Keep filing and GST compliance claims out of release copy.