# Register (or update) the night run on Windows: a scheduled task at 03:00, run as the current user, only while
# signed in. StartWhenAvailable stays off: a missed night is caught up the next night, never at boot
# Output goes to data\night.log. Run once in PowerShell from the repo folder:
#   powershell -ExecutionPolicy Bypass -File scripts\night\register-windows.ps1
$root = Split-Path -Parent (Split-Path -Parent $PSScriptRoot)
$python = Join-Path $root ".venv\Scripts\python.exe"
$log = Join-Path $root "data\night.log"
$action = New-ScheduledTaskAction -Execute "cmd.exe" -WorkingDirectory $root `
    -Argument "/c `"`"$python`" -m memory_layer.night >> `"$log`" 2>&1`""
$trigger = New-ScheduledTaskTrigger -Daily -At 3am
$settings = New-ScheduledTaskSettingsSet -ExecutionTimeLimit (New-TimeSpan -Hours 3) -DontStopIfGoingOnBatteries -AllowStartIfOnBatteries
Register-ScheduledTask -TaskName "memory-layer night run" -Action $action -Trigger $trigger -Settings $settings `
    -Description "memory-layer: ingest, finder, repeats, morning note (memory_layer/night.py)" -Force
Get-ScheduledTask -TaskName "memory-layer night run" | Get-ScheduledTaskInfo
