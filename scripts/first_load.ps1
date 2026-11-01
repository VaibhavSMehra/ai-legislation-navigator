<#
.SYNOPSIS
  Starts the first full load (federal + every state) as a one-off Task Scheduler job that runs
  until everything is classified, summarized and TORF-scored.

.DESCRIPTION
  Runs, once, from the repo with .venv active:
      python -m navigator.pipeline run --sources federal,legiscan --until-done --checkpoint-minutes 120 --max-torf-minutes 30
  It keeps the computer awake while it works, exports the graph every 2 hours (the app picks up
  each export with GRAPH_RELOAD=on), and stops by itself when the queue and the TORF backlog are
  empty (TORF scoring is capped at 30 minutes; the nightly runs score the rest). Output: data\pipeline\logs\first-load.log, plus a JSON run summary. It runs as you while you
  are signed in (Ollama must be up), on battery too, with no time limit. The nightly job skips its
  run while this one holds the pipeline lock.

  Running it as a scheduled task (not from a terminal) means it keeps going if the terminal closes.

.EXAMPLE
  .\scripts\first_load.ps1           # register and start it
  .\scripts\first_load.ps1 -Status   # is it running? last lines of its log
  .\scripts\first_load.ps1 -Stop     # stop it (resume later by running this script again)
#>
param(
    [int]$CheckpointMinutes = 120,
    [int]$MaxTorfMinutes = 30,
    [string]$TaskName = "AI Legislation Navigator - first load",
    [switch]$Status,
    [switch]$Stop
)

$ErrorActionPreference = "Stop"
$repo = Split-Path -Parent $PSScriptRoot
$activate = Join-Path $repo ".venv\Scripts\Activate.ps1"
$log = Join-Path $repo "data\pipeline\logs\first-load.log"

if ($Status) {
    $t = Get-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue
    if (-not $t) { Write-Output "Not registered."; return }
    $i = $t | Get-ScheduledTaskInfo
    Write-Output "State: $($t.State) | Started: $($i.LastRunTime) | Last result: $($i.LastTaskResult)"
    if (Test-Path $log) { Get-Content $log -Tail 8 | Where-Object { $_ -notmatch "key=" } }
    return
}
if ($Stop) {
    Stop-ScheduledTask -TaskName $TaskName
    Write-Output "Stopped '$TaskName'. Work done so far is kept; run this script again to resume."
    return
}
if (-not (Test-Path $activate)) { throw "No virtual environment at $activate (see README, Recipe 1)." }

$command = "Set-Location -LiteralPath '$repo'; & '$activate'; " +
           "New-Item -ItemType Directory -Force -Path (Split-Path '$log') | Out-Null; " +
           "python -m navigator.pipeline run --sources federal,legiscan --until-done --checkpoint-minutes $CheckpointMinutes " +
           "--max-torf-minutes $MaxTorfMinutes *>> '$log'"
$action = New-ScheduledTaskAction -Execute "powershell.exe" `
    -Argument "-NoProfile -NonInteractive -WindowStyle Hidden -ExecutionPolicy Bypass -Command `"$command`"" -WorkingDirectory $repo
$settings = New-ScheduledTaskSettingsSet -ExecutionTimeLimit (New-TimeSpan -Seconds 0) -MultipleInstances IgnoreNew `
    -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries
Register-ScheduledTask -TaskName $TaskName -Action $action -Settings $settings `
    -Description "One-off: load federal and state bills and classify everything (python -m navigator.pipeline run --until-done)." -Force | Out-Null
Start-ScheduledTask -TaskName $TaskName
Write-Output "Started '$TaskName'. Progress: .\scripts\first_load.ps1 -Status  (log: $log)"
