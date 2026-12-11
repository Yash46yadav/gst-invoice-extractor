# GST Invoice Extractor and Validator

Upload a printed purchase invoice as a PDF or photo, review the extracted fields beside the original, correct flagged values, and export an approved invoice as CSV or Tally XML. The app supports printed English and Hindi-English invoices.

## How it works

```mermaid
flowchart LR
    User["React review workspace"] --> API["FastAPI"]
    API --> DB["PostgreSQL"]
    API --> Store["MinIO"]
    API --> Queue["Redis and Celery"]
    Queue --> Scan["ClamAV scan"]
    Scan --> Extract["Extraction worker"]
    Extract --> Render["Isolated renderer"]
    Extract --> Model["Qwen vision model"]
    Extract --> DB
```

The worker uses the text layer when it can read the supported invoice fields directly. Image-only invoices use the Qwen fallback. After extraction, the app checks the document against versioned GST validation rules and shows findings for review. Corrections are saved as revisions alongside the original extraction. Approval pins the revision used for export.

## Local setup on Windows

Run the commands from the repository root in PowerShell. You need Docker Desktop in Linux-container mode, Docker Compose, and Python 3.11. You only need Node.js 24 if you plan to build or develop the frontend outside Docker.

### 1. Set up local configuration

On a new checkout, copy `.env.example` to `.env` and set the local PostgreSQL password, S3 credentials, and JWT secret. Keep the PostgreSQL password in `DATABASE_URL` consistent with `POSTGRES_PASSWORD`. Keep an existing `.env` if the local volumes already contain data.

```powershell
if (-not (Test-Path .\.env)) { Copy-Item .\.env.example .\.env }
```

### 2. Cache the Qwen checkpoint

Use this step on a new machine. It downloads the pinned checkpoint once. The model container then uses that cache offline. If you already have the checkpoint, set `GST_HF_HUB_CACHE` to the existing Hugging Face hub cache directory instead.

```powershell
py -3.11 -m venv .model-venv
$modelPy = ".\.model-venv\Scripts\python.exe"
& $modelPy -m pip install huggingface_hub
New-Item -ItemType Directory -Force .\local-data\hf-hub | Out-Null
$env:GST_HF_HUB_CACHE = (Resolve-Path .\local-data\hf-hub).Path
& $modelPy -c "import os; from huggingface_hub import snapshot_download; snapshot_download('Qwen/Qwen2-VL-2B-Instruct', revision='1860c46f12b7449d0f5b426a7474ab715342bc65', cache_dir=os.environ['GST_HF_HUB_CACHE'])"
```

Keep using the same PowerShell tab for the remaining setup. Keep the Windows Phase 4 extraction launcher stopped when using Docker extraction.

### 3. Start the services

The renderer image is built separately. Start the infrastructure, then apply migrations and initialize the private bucket before starting the app and workers.

```powershell
$env:MODEL_SERVICE_TOKEN = (& .\.model-venv\Scripts\python.exe -c "import secrets; print(secrets.token_urlsafe(48))").Trim()

$gstCompose = @(
    "-f", "compose.dev.yml",
    "-f", "compose.app.yml",
    "-f", "compose.renderer.yml",
    "-f", "compose.extraction.yml"
)

docker build -t gst-renderer:phase4 .\renderer
docker compose @gstCompose config --quiet
docker compose @gstCompose up -d --wait postgres redis minio scanner mail
docker compose @gstCompose build api web model
docker compose @gstCompose run --rm --no-deps api python -m alembic upgrade head
docker compose @gstCompose run --rm --no-deps api python -m backend.init_storage
docker compose @gstCompose up -d api web scan-worker scan-relay purge-scheduler
```

Run each setup command only after the previous one succeeds. Start the model separately so you can see whether it loaded before starting the extraction worker.

```powershell
docker compose @gstCompose up -d --no-deps model
docker compose @gstCompose ps model
docker compose @gstCompose logs --tail 30 model
```

Once `model` is healthy:

```powershell
docker compose @gstCompose up -d extraction-worker extraction-beat
curl.exe --noproxy "*" --fail --show-error http://127.0.0.1:8081/ready
```

Open `http://127.0.0.1:8081` and sign in. Upload a synthetic invoice for the first test. To stop the stack while keeping its local data:

```powershell
docker compose @gstCompose stop
```

## MVP release verification (10?11 December 2026)

The `gst-mvp-finalize` candidate adds the Soft UI sign-in/review workspace, browser
upload, automatic job polling, readable failure messages and explicit retry.
It retains the existing authenticated API and revision-based approval/export flow.
The invoice preview preserves its aspect ratio and supports zoom and keyboard scrolling.
Details are grouped into invoice, vendor, buyer, supply, line-item and total sections.

- Backend and contract suites: **198 passed, 6 subtests passed** on isolated test
  storage/database resources. Validator statement coverage: **97.91%**; services:
  **93.03%**; combined: **94.39%**. CI enforces a combined 80% floor.
- Frontend production build and lint passed.
- A synthetic PDF completed browser upload ? scan ? `pdf-text-v1` extraction ?
  correction ? persisted revision ? approval ? CSV and Tally XML downloads on the
  existing Docker stack. Tally ledger mappings were configured through the owner API.
- Mixed-invoice and corrupt-PDF jobs failed visibly. Duplicate upload reused the
  existing invoice. Different invoice numbers cannot be merged and approved, even
  by correcting a legacy extraction with an invoice-number page conflict.
- Four small labeled synthetic PDFs scored 38/38 applicable printed fields. This is
  a supported-template regression result, **not a general accuracy claim**.
- The saved CPU image sample scored 8/9 applicable fields, omitted unit price and
  added two unprinted values. Dense-image jobs previously timed out on all three
  attempts. Failed jobs were retained; no additional long Qwen run was launched.

See [the detailed verification report](docs/mvp-finalization.md) and
[the release checklist](docs/pre-launch-checklist.md) for scope and blockers.
Actual TallyPrime import and production deployment are **not verified**.

### Repeat local checks

Use a disposable database and bucket, with environment overrides for all backend
services. Do not run integration tests against customer data: workers and recovery
helpers can scan all jobs in the configured database.

```powershell
.\.venv\Scripts\python.exe -m pip install -r backend/requirements-test.txt
.\.venv\Scripts\python.exe -m coverage run --source=backend/app/services,backend/app/validators -m pytest backend/tests tests -q
.\.venv\Scripts\python.exe -m coverage report --fail-under=80
npm.cmd --prefix frontend run build
npm.cmd --prefix frontend run lint
```

For the live browser smoke test, start the existing local stack at port 8081 and
make Playwright plus its Chromium browser available. The test creates a synthetic
account/workspace and keeps its fixtures, credentials, screenshots and exports only
under ignored `local-data/mvp-browser/`. It does not delete existing accounts or data.

```powershell
.\.venv\Scripts\python.exe scripts/generate-smoke-fixtures.py
# Optional: point to an existing installed Playwright module directory.
# $env:GST_PLAYWRIGHT_MODULE = 'C:/path/to/node_modules/playwright'
$env:GST_SMOKE_WIDTH = '1440' # Use 390 to exercise the full workflow at mobile width.
node scripts/browser-smoke.cjs
```

The browser smoke test configures synthetic Tally ledger mappings via the owner
API; it does not create a Tally company or import a voucher. Its timeout-display
check uses a browser-only fixture and does not start Qwen inference.

## Security and limitations

- The local stack uses loopback HTTP. Before exposing it to users, verify HTTPS, storage encryption at rest, and short-lived preview access in the deployment environment.
- Keep `.env`, model tokens, real invoices, and exports out of Git. Store local private files under `local-data/` and use synthetic data for demos.
- The app flags findings for a reviewer. Check the source invoice before approving and exporting. Avoid claiming GST filing compliance or guaranteed extraction accuracy.
- One observed Docker image job took about 14 minutes on CPU. That single run is a smoke result. Inference time and accuracy vary by document and hardware.
- Multi-page sources require a consistent readable invoice number on every extracted page. Conflicting or unconfirmed identities are rejected; upload separate invoices separately.
- The full manual-entry flow for unreadable invoices and a customer accuracy dashboard remain incomplete. No calibrated field confidence or representative accuracy is claimed.
- The MVP covers printed invoices. GST portal filing, GSTR-2B matching, and handwritten invoices are outside its scope.

## Project docs

- `docs/blueprint.md` — architecture and system design
- `docs/api-v1.md` — API contract
- `docs/build-plan.md` — build phases
- `docs/pre-launch-checklist.md` — release verification
- `docs/demo-script.md` — walkthrough and narration