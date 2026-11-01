<#
.SYNOPSIS
  Registers (or removes) the nightly pipeline run in Windows Task Scheduler.

.DESCRIPTION
  Every day at 2:00 am the task activates .venv and runs
      python -m navigator.pipeline run --sources federal,legiscan --max-llm-minutes 240 --max-torf-minutes 60
  from the repo, appending the console output to data\pipeline\logs\nightly.log (each run also writes
  its own JSON summary in data\pipeline\logs\). The task runs as you, only while you are signed in
  (Ollama must be running for classification), in a hidden window (closing a visible console would
  kill the run), starts as soon as possible if 2:00 am was missed, is
  stopped after 6 hours, and never starts a second copy while one is running (the run's lock file
  guards against overlap as well).

.EXAMPLE
  .\scripts\schedule_nightly.ps1            # register (or update) the task
  .\scripts\schedule_nightly.ps1 -Show      # print what would be registered; change nothing
  .\scripts\schedule_nightly.ps1 -Unregister
#>
param(
    [string]$At = "2:00am",
    [int]$MaxLlmMinutes = 240,
    [int]$MaxTorfMinutes = 60,
    [string]$TaskName = "AI Legislation Navigator - nightly pipeline",
    [switch]$Show,
    [switch]$Unregister
)

$ErrorActionPreference = "Stop"
$repo = Split-Path -Parent $PSScriptRoot
$activate = Join-Path $repo ".venv\Scripts\Activate.ps1"
$log = Join-Path $repo "data\pipeline\logs\nightly.log"

if ($Unregister) {
    Unregister-ScheduledTask -TaskName $TaskName -Confirm:$false
    Write-Output "Removed scheduled task '$TaskName'."
    return
}
if (-not (Test-Path $activate)) { throw "No virtual environment at $activate (see README, Recipe 1)." }

$command = "Set-Location -LiteralPath '$repo'; & '$activate'; " +
           "New-Item -ItemType Directory -Force -Path (Split-Path '$log') | Out-Null; " +
           "python -m navigator.pipeline run --sources federal,legiscan --max-llm-minutes $MaxLlmMinutes " +
           "--max-torf-minutes $MaxTorfMinutes *>> '$log'"
$action = New-ScheduledTaskAction -Execute "powershell.exe" `
    -Argument "-NoProfile -NonInteractive -WindowStyle Hidden -ExecutionPolicy Bypass -Command `"$command`"" -WorkingDirectory $repo
$trigger = New-ScheduledTaskTrigger -Daily -At $At
# Local wall-clock time with no UTC offset, so 2:00 am stays 2:00 am across daylight-saving changes
# (with an offset, the task drifts an hour twice a year).
$trigger.StartBoundary = (Get-Date $At).ToString("yyyy-MM-dd'T'HH:mm:ss")
$settings = New-ScheduledTaskSettingsSet -StartWhenAvailable -MultipleInstances IgnoreNew `
    -ExecutionTimeLimit (New-TimeSpan -Hours 6)

if ($Show) {
    Write-Output "Task:     $TaskName"
    Write-Output "When:     daily at $At (runs late if the computer was off)"
    Write-Output "Runs:     powershell.exe $($action.Arguments)"
    Write-Output "Log:      $log"
    return
}

Register-ScheduledTask -TaskName $TaskName -Action $action -Trigger $trigger -Settings $settings `
    -Description "Ask GovInfo/Congress.gov what changed, classify new AI sections locally, update the graph." -Force | Out-Null
Write-Output "Registered '$TaskName': daily at $At. Output: $log"
