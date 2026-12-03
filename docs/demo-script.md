# GST Invoice Extractor demo

## Before recording

- Start the app and open the review workspace.
- Have a complete synthetic purchase invoice ready to upload.
- Keep one previously approved synthetic invoice ready for export.
- Keep the completed image-only test open in a second tab. Its saved invoice number is `IMG-A0EB18D8`, its total is `100`, and its unprinted taxes are blank.

## Walkthrough

| Time | On screen | Say |
|---|---|---|
| 0:00–0:25 | Open the workspace. | “This app helps accountants turn purchase invoices into reviewable data. You can upload a printed PDF or an invoice photo.” |
| 0:25–0:50 | Upload a synthetic PDF and show the job status. | “The upload is checked and queued. The worker extracts fields from the PDF text when it can, and uses a vision model for invoice images.” |
| 0:50–1:35 | Open the original invoice preview and the extracted fields. | “The original is on the left and extracted values are on the right. I can see which fields are missing or flagged and compare them against the page.” |
| 1:35–2:10 | Correct a visible field and save. Approve the complete invoice once validation passes. | “I correct the value from the source and save a review revision. Approval ties the export to the reviewed version.” |
| 2:10–2:45 | Download CSV and Tally XML from an approved invoice. | “The approved data is available as CSV and Tally XML. We verified XML generation and the ledger totals. Import into TallyPrime is still pending.” |
| 2:45–3:10 | Show the previously completed image-only test. | “This image was processed using Qwen in Docker. It read the invoice number and total, left unprinted taxes blank, and sent the result for review.” |

Use the completed image result during the recording so the demo can continue while a fresh CPU inference job runs in the background.