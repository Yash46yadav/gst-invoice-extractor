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

## CI and test results

GitHub Actions runs backend and contract tests against disposable PostgreSQL, Redis, and MinIO services. It also builds the frontend and runs Python and npm dependency audits. Both jobs passed on commit `b5da4fb`. Qwen inference was verified separately.

| Local smoke test | Observed result |
|---|---|
| Text-layer PDF | Saved `TEST-001` and total `100` through `pdf-text-v1`. The invoice reached `needs_review`. |
| Image-only PNG with Docker Qwen | Saved `IMG-A0EB18D8` and total `100`. Unprinted tax fields remained blank. The invoice reached `needs_review` with `PARTIAL_EXTRACTION` in one job attempt. |
| Approved CSV export | Downloaded and matched the expected synthetic invoice values. |
| Tally XML generation | The XML API check verified the purchase voucher reference and balanced ledger amounts. Import into TallyPrime is still pending. |

These are individual smoke-test results. Field-level accuracy and the percentage of invoices needing zero edits require an evaluation set with labeled expected values. The evaluation entry point is `evaluation/score.py`.

## Security and limitations

- The local stack uses loopback HTTP. Before exposing it to users, verify HTTPS, storage encryption at rest, and short-lived preview access in the deployment environment.
- Keep `.env`, model tokens, real invoices, and exports out of Git. Store local private files under `local-data/` and use synthetic data for demos.
- The app flags findings for a reviewer. Check the source invoice before approving and exporting. Avoid claiming GST filing compliance or guaranteed extraction accuracy.
- One observed Docker image job took about 14 minutes on CPU. That single run is a smoke result. Inference time and accuracy vary by document and hardware.
- The MVP covers printed invoices. GST portal filing, GSTR-2B matching, and handwritten invoices are outside its scope.

## Project docs

- `docs/blueprint.md` — architecture and system design
- `docs/api-v1.md` — API contract
- `docs/build-plan.md` — build phases
- `docs/pre-launch-checklist.md` — release verification
- `docs/demo-script.md` — walkthrough and narration