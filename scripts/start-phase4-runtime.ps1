$ErrorActionPreference = "Stop"

$mutex = [Threading.Mutex]::new($false, "Local\GSTPhase4Runtime")
if (-not $mutex.WaitOne(0)) {
    exit 2
}

$root = Split-Path -Parent $PSScriptRoot
$runtime = Join-Path $root ".phase4-runtime"
New-Item -ItemType Directory -Force -Path $runtime | Out-Null

$env:MODEL_SERVICE_TOKEN = -join ((1..48) | ForEach-Object {
    "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789"[(Get-Random -Maximum 62)]
})
$env:HF_HUB_OFFLINE = "1"

$modelPython = Join-Path $root ".model-venv\Scripts\python.exe"
$appPython = Join-Path $root ".venv\Scripts\python.exe"

$model = Start-Process -FilePath $modelPython -WorkingDirectory $root -WindowStyle Hidden -PassThru `
    -ArgumentList @("-m", "uvicorn", "model_service.main:app", "--host", "127.0.0.1", "--port", "8100") `
    -RedirectStandardOutput (Join-Path $runtime "model.stdout.log") `
    -RedirectStandardError (Join-Path $runtime "model.stderr.log")
$model.Id | Set-Content (Join-Path $runtime "model.pid")

$ready = $false
$deadline = (Get-Date).AddMinutes(10)
while ((Get-Date) -lt $deadline) {
    try {
        $health = Invoke-RestMethod -Uri "http://127.0.0.1:8100/health" -TimeoutSec 3
        if ($health.status -eq "ready") {
            $ready = $true
            $health | ConvertTo-Json -Compress | Set-Content (Join-Path $runtime "model.health.json")
            break
        }
    } catch {
        Start-Sleep -Seconds 3
    }
}
if (-not $ready) {
    "Model did not become ready." | Set-Content (Join-Path $runtime "startup.error.log")
    exit 1
}

$worker = Start-Process -FilePath $appPython -WorkingDirectory $root -WindowStyle Hidden -PassThru `
    -ArgumentList @("-m", "celery", "-A", "backend.app.workers.extract:app", "worker", "-Q", "gst-extraction", "--pool=solo", "--concurrency=1", "--loglevel=INFO") `
    -RedirectStandardOutput (Join-Path $runtime "worker.stdout.log") `
    -RedirectStandardError (Join-Path $runtime "worker.stderr.log")
$worker.Id | Set-Content (Join-Path $runtime "worker.pid")

$beat = Start-Process -FilePath $appPython -WorkingDirectory $root -WindowStyle Hidden -PassThru `
    -ArgumentList @("-m", "celery", "-A", "backend.app.workers.extract:app", "beat", "--loglevel=INFO", "--schedule", (Join-Path $runtime "celerybeat-schedule")) `
    -RedirectStandardOutput (Join-Path $runtime "beat.stdout.log") `
    -RedirectStandardError (Join-Path $runtime "beat.stderr.log")
$beat.Id | Set-Content (Join-Path $runtime "beat.pid")

@{
    model = $model.Id
    worker = $worker.Id
    beat = $beat.Id
} | ConvertTo-Json | Set-Content (Join-Path $runtime "processes.json")

try {
    while ($true) {
        Start-Sleep -Seconds 15
    }
} finally {
    $mutex.ReleaseMutex()
    $mutex.Dispose()
}
