# Overnight gate: the FULL self-check (every suite, including the slow browser ones), recorded in the gate ledger.
# Run by hand:   powershell -File scripts\overnight_gate.ps1
# Or on a schedule: see scripts\register_overnight_gate.ps1 (it is NOT registered unless you run it with -Register).
$ErrorActionPreference = "Continue"
$repo = Split-Path -Parent $PSScriptRoot
$logDir = Join-Path $repo "qa\.overnight"
New-Item -ItemType Directory -Force $logDir | Out-Null
$stamp = Get-Date -Format "yyyyMMdd_HHmmss"
$log = Join-Path $logDir "overnight_$stamp.log"
Set-Location $repo
"overnight gate started $(Get-Date -Format s) in $repo" | Out-File $log -Encoding utf8
# a half-finished edit would make the result meaningless: say so in the log rather than test it silently
$dirty = git status --porcelain
if ($dirty) { "NOTE: the working tree has uncommitted changes; the result is recorded against this exact tree" | Out-File $log -Append -Encoding utf8 }
py qa\qa_selfcheck.py --tier full --record 2>&1 | Out-File $log -Append -Encoding utf8
"exit code $LASTEXITCODE; finished $(Get-Date -Format s)" | Out-File $log -Append -Encoding utf8
# keep the last 20 logs
Get-ChildItem $logDir -Filter "overnight_*.log" | Sort-Object LastWriteTime -Descending | Select-Object -Skip 20 | Remove-Item -Force
exit $LASTEXITCODE
