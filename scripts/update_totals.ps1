# The daily totals update: loads last night's games, then results, lines and injuries, grades
# past predictions and predicts the next games. Safe to run by hand at any time:
#     powershell -ExecutionPolicy Bypass -File scripts\update_totals.ps1
# What happened is written to logs\totals_daily.log.

$projectRoot = Split-Path -Parent $PSScriptRoot
Set-Location $projectRoot
$python = Join-Path $projectRoot ".venv\Scripts\python.exe"
$log = Join-Path $projectRoot "logs\totals_daily.log"
$env:PYTHONUTF8 = "1"
New-Item -ItemType Directory -Force (Split-Path $log) | Out-Null

function Write-Log($message) {
    "$(Get-Date -Format 'yyyy-MM-dd HH:mm:ss') | $message" | Out-File $log -Append -Encoding utf8
}

# Runs one step; if it fails, waits two minutes and tries once more. Returns $true if it worked.
function Invoke-Step($arguments) {
    foreach ($try in 1, 2) {
        cmd /c "`"$python`" -W ignore $arguments >> `"$log`" 2>&1"
        if ($LASTEXITCODE -eq 0) { return $true }
        Write-Log "FAILED (try $try): $arguments"
        if ($try -eq 1) { Start-Sleep -Seconds 120 }
    }
    return $false
}

Write-Log "===== update started"

# Just woken up? Give the wifi up to 5 minutes.
for ($i = 0; $i -lt 30; $i++) {
    if (Test-NetConnection "site.api.espn.com" -Port 443 -InformationLevel Quiet -WarningAction SilentlyContinue) { break }
    Start-Sleep -Seconds 10
}

$failed = @()
foreach ($job in "players", "schedule", "game_logs", "usage", "team_logs", "team_scoring") {
    if (-not (Invoke-Step "src\run_job.py $job")) { $failed += $job }
}
# Predict even if a load failed: slightly older averages beat having no prediction at all.
if (-not (Invoke-Step "totals\run.py daily")) { $failed += "totals" }

if ($failed) { Write-Log "===== update finished WITH PROBLEMS: $($failed -join ', ')"; exit 1 }
Write-Log "===== update finished OK"
exit 0
