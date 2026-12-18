# Registers (or removes) the nightly Windows scheduled task that runs scripts\overnight_gate.ps1.
#   powershell -File scripts\register_overnight_gate.ps1                 # DRY RUN: prints what it would do, changes nothing
#   powershell -File scripts\register_overnight_gate.ps1 -Register       # creates the task PADB_OvernightGate (current user, 01:30 daily)
#   powershell -File scripts\register_overnight_gate.ps1 -Remove         # deletes it
# Runs as the current user, only while logged on (the browser suites need a desktop session). It is NOT registered by anything else.
param([switch]$Register, [switch]$Remove, [string]$Time = "01:30")
$task = "PADB_OvernightGate"
$script = Join-Path $PSScriptRoot "overnight_gate.ps1"
if ($Remove) { schtasks /Delete /TN $task /F; exit $LASTEXITCODE }
$cmd = "powershell.exe -NoProfile -ExecutionPolicy Bypass -File `"$script`""
if (-not $Register) {
  "DRY RUN -- nothing changed. With -Register this would create:"
  "  task      $task   (current user, daily at $Time, only when logged on)"
  "  command   $cmd"
  "  existing  " + ((schtasks /Query /TN $task 2>$null) -join " ")
  exit 0
}
schtasks /Create /TN $task /TR $cmd /SC DAILY /ST $Time /RL LIMITED /F
exit $LASTEXITCODE
