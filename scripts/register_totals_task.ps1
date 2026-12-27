# Registers a Windows Task Scheduler task that runs scripts\update_totals.ps1 every day at 7pm.
# Run once from PowerShell:   powershell -ExecutionPolicy Bypass -File scripts\register_totals_task.ps1
# Run it right now:           Start-ScheduledTask -TaskName "nba-totals-daily"
# Remove it again with:       Unregister-ScheduledTask -TaskName "nba-totals-daily"

$projectRoot = Split-Path -Parent $PSScriptRoot
$script = Join-Path $PSScriptRoot "update_totals.ps1"

$action = New-ScheduledTaskAction -Execute "powershell.exe" -WorkingDirectory $projectRoot `
    -Argument "-NoProfile -WindowStyle Hidden -ExecutionPolicy Bypass -File `"$script`""
$trigger = New-ScheduledTaskTrigger -Daily -At 7:00PM
# StartWhenAvailable: if the laptop was off or asleep at 7pm, run as soon as it is next on.
$settings = New-ScheduledTaskSettingsSet -StartWhenAvailable -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries `
    -MultipleInstances IgnoreNew -ExecutionTimeLimit (New-TimeSpan -Hours 1)

Register-ScheduledTask -TaskName "nba-totals-daily" -Action $action -Trigger $trigger -Settings $settings `
    -Description "Load NBA results, lines and injuries, grade past totals predictions and predict the next games" -Force
