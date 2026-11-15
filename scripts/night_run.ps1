# Night run: classify the re-split state bills while the laptop is free (resumable; close the window
# in the morning to stop it, nothing is lost).
#
#   powershell -ExecutionPolicy Bypass -File scripts\night_run.ps1
#
# Plug in the original charger and set the laptop to Performance mode first: on battery or in a quiet
# mode the GPU is capped at 25 W and the model runs about 4x slower.
#
# Ollama runs here with one request at a time: the pipeline's 8192-token context with two parallel
# slots needs more than the 8 GB GPU, so part of the model would spill into RAM.
#
# The semantic search index is not rebuilt at each checkpoint (it took over an hour of CPU while the
# GPU sat idle); build it once before the demo: python scripts\build_semantic_index.py

$ErrorActionPreference = "Continue"
$repo = Split-Path -Parent $PSScriptRoot
Set-Location $repo
$host.UI.RawUI.WindowTitle = "Night run: classify state bills (close to stop)"

Write-Host "Restarting Ollama with one parallel slot..."
Get-Process "ollama app", "ollama", "llama-server" -ErrorAction SilentlyContinue | Stop-Process -Force
Start-Sleep 3
$env:OLLAMA_NUM_PARALLEL = "1"
$env:OLLAMA_MAX_LOADED_MODELS = "1"
Start-Process "$env:LOCALAPPDATA\Programs\Ollama\ollama.exe" -ArgumentList "serve" -WindowStyle Minimized
Start-Sleep 6

Write-Host "Speed check (expect about 40 tokens a second; under 15 means the GPU is power-capped)..."
$body = '{"model":"qwen3:8b","prompt":"Count from 1 to 60 in words.","stream":false,"think":false,"options":{"num_predict":150,"num_ctx":8192}}'
try {
    $r = Invoke-RestMethod -Uri "http://localhost:11434/api/generate" -Method Post -Body $body -ContentType "application/json" -TimeoutSec 300
    $tps = [math]::Round($r.eval_count / ($r.eval_duration / 1e9), 1)
    Write-Host "  $tps tokens a second"
    if ($tps -lt 15) { Write-Host "  SLOW: check the charger and Performance mode. Continuing anyway." -ForegroundColor Yellow }
} catch { Write-Host "  speed check failed: $_" -ForegroundColor Yellow }

$env:PYTHONPATH = "src"
$env:PYTHONIOENCODING = "utf-8"
$log = "data\pipeline\logs\night-$(Get-Date -Format yyyyMMdd-HHmm).log"
Write-Host "Classifying (log: $log). Close this window to stop."
.venv\Scripts\python.exe -m navigator.pipeline run --sources refetch --until-done --checkpoint-minutes 90 --max-torf-minutes 15 --no-semantic *>&1 | Out-File -Encoding utf8 $log
