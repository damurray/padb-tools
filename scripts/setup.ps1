<#
.SYNOPSIS
  Set up (or check) a machine for padb-tools.

.DESCRIPTION
  1. Finds Python through the `py` launcher (the web app's Start_web.bat and the scheduler use `py`).
  2. Installs requirements.txt (and, with -Pdf, requirements-optional.txt plus Chromium for the PDF report).
  3. Checks every package imports, PADB-R.exe is installed, the data folders exist, and the publish share is reachable.
  4. Optionally creates the per-user config (padb_config.json) and the folders it names (-CreateConfig).

  Nothing is changed by -CheckOnly. Output is ASCII only (this console is cp1252).

.NOTES
  PADB-R.exe is NOT required. Without it the web app, plots, viewer and assessment all work from padbloader parquet
  files; only extraction from PADB (pods, padb_run.py) is unavailable (the web app greys those jobs out). A missing
  PADB-R.exe is reported as INFO, never as a failure. This script does not check Oracle access: producing parquet files
  with padbloader needs a PADB/Oracle login, which is padbloader's own requirement.

.EXAMPLE
  powershell -ExecutionPolicy Bypass -File scripts\setup.ps1
  powershell -ExecutionPolicy Bypass -File scripts\setup.ps1 -Pdf -CreateConfig
  powershell -ExecutionPolicy Bypass -File scripts\setup.ps1 -CheckOnly
#>
[CmdletBinding()]
param(
    [switch]$CheckOnly,      # report only: install nothing, create nothing
    [switch]$Pdf,            # also install the PDF-report packages and Chromium (about 150 MB)
    [switch]$CreateConfig,   # write padb_config.json and create the folders it names, when missing
    [switch]$NoPadb          # this machine has no PADB (parquet / padbloader use only): skip the PADB checks quietly
)

$ErrorActionPreference = 'Continue'   # native-command stderr must not abort the script
$Repo = Split-Path -Parent $PSScriptRoot
$script:Problems = New-Object System.Collections.Generic.List[string]
$script:Warnings = New-Object System.Collections.Generic.List[string]

function Say($tag, $msg) { Write-Host ("  [{0}] {1}" -f $tag, $msg) }
function Fail($msg) { Say 'FAIL' $msg; $script:Problems.Add($msg) }
function Warn($msg) { Say 'WARN' $msg; $script:Warnings.Add($msg) }

Write-Host ""
Write-Host "padb-tools setup  (repo: $Repo)"
Write-Host ""

# ---- 1. Python -------------------------------------------------------------
Write-Host "Python"
$py = Get-Command py -ErrorAction SilentlyContinue
if (-not $py) {
    Fail "The 'py' launcher was not found. Install Python 3.14 from python.org (tick 'py launcher'), then run this again."
} else {
    $ver = (& py -c "import sys; print('%d.%d.%d' % sys.version_info[:3])").Trim()
    $parts = $ver.Split('.')
    $major = [int]$parts[0]; $minor = [int]$parts[1]
    if ($major -lt 3 -or ($major -eq 3 -and $minor -lt 11)) {
        Fail "Python $ver is too old: pandas 3 needs 3.11 or newer (the pinned versions were tested on 3.14)."
    } elseif ($major -eq 3 -and $minor -ne 14) {
        Warn "Python $ver found. The pinned versions were tested on 3.14.6; other versions may need different pins."
        Say 'OK' "Python $ver"
    } else {
        Say 'OK' "Python $ver"
    }
}

# ---- 2. Packages -----------------------------------------------------------
if ($script:Problems.Count -eq 0) {
    Write-Host ""
    Write-Host "Packages"
    if ($CheckOnly) {
        Say 'SKIP' "-CheckOnly: nothing installed"
    } else {
        Say '...' "py -m pip install -r requirements.txt"
        & py -m pip install --disable-pip-version-check -r (Join-Path $Repo 'requirements.txt')
        if ($LASTEXITCODE -ne 0) { Fail "pip could not install requirements.txt (see the messages above)." }
        if ($Pdf) {
            Say '...' "py -m pip install -r requirements-optional.txt"
            & py -m pip install --disable-pip-version-check -r (Join-Path $Repo 'requirements-optional.txt')
            if ($LASTEXITCODE -ne 0) { Fail "pip could not install requirements-optional.txt." }
            else {
                Say '...' "py -m playwright install chromium"
                & py -m playwright install chromium
                if ($LASTEXITCODE -ne 0) { Warn "Chromium did not install; the PDF report will be skipped (nothing else is affected)." }
            }
        }
    }
    # Import check: these are the modules the pages and the web app import.
    $core = 'flask','werkzeug','numpy','pandas','pyarrow','duckdb','scipy','plotly','psutil','tkinter'
    foreach ($m in $core) {
        & py -c "import $m" 2>$null
        if ($LASTEXITCODE -eq 0) { Say 'OK' "import $m" }
        elseif ($m -eq 'tkinter') { Warn "tkinter is missing: the scheduler window will not open (reinstall Python with 'tcl/tk' ticked)." }
        else { Fail "cannot import '$m' -- run this script without -CheckOnly." }
    }
    foreach ($m in 'playwright','pypdf') {
        & py -c "import $m" 2>$null
        if ($LASTEXITCODE -eq 0) { Say 'OK' "import $m (PDF report)" }
        else { Say 'INFO' "$m not installed: the PDF report is off (re-run with -Pdf to enable it)." }
    }
}

# ---- 3. PADB and folders ----------------------------------------------------
Write-Host ""
Write-Host "PADB and folders"
$cfg = $null
if ($script:Problems.Count -eq 0) {
    $cfgJson = & py -c "import sys, json; sys.path.insert(0, r'$Repo'); import padb_config as c; d = c.load_defaults(); print(json.dumps({'path': str(c.CONFIG_PATH), 'exists': c.CONFIG_PATH.exists(), 'padb_exe': d.get('padb_exe'), 'data_dir': d.get('data_dir'), 'padb_output_dir': d.get('padb_output_dir'), 'padb_logs_dir': d.get('padb_logs_dir'), 'publish_root': d.get('publish_root')}))" 2>$null
    if ($LASTEXITCODE -eq 0 -and $cfgJson) { $cfg = $cfgJson | ConvertFrom-Json }
    else { Warn "Could not read padb_config.py defaults; skipping the folder checks." }
}
if ($cfg) {
    if ($cfg.exists) { Say 'OK' "config file: $($cfg.path)" }
    else { Say 'INFO' "no config file yet ($($cfg.path)); built-in defaults are in use." }

    if ($NoPadb) { Say 'INFO' "-NoPadb: PADB checks skipped (parquet / padbloader use only)" }
    elseif (Test-Path $cfg.padb_exe) { Say 'OK' "PADB-R.exe: $($cfg.padb_exe)" }
    else { Say 'INFO' "PADB-R.exe not found at $($cfg.padb_exe). That is fine for parquet / padbloader use; only extraction from PADB (pods, padb_run.py) is unavailable. If PADB is installed elsewhere, set padb_exe in the config; pass -NoPadb to silence this." }

    foreach ($k in 'data_dir','padb_output_dir','padb_logs_dir') {
        $p = $cfg.$k
        if (Test-Path $p) { Say 'OK' "$k : $p" }
        elseif ($CreateConfig -and -not $CheckOnly) { New-Item -ItemType Directory -Force -Path $p | Out-Null; Say 'MADE' "$k : $p" }
        else { Warn "$k does not exist: $p  (re-run with -CreateConfig to create it)" }
    }

    if ($CreateConfig -and -not $CheckOnly -and -not $cfg.exists) {
        $obj = [ordered]@{ padb_exe = $cfg.padb_exe; padb_output_dir = $cfg.padb_output_dir; padb_logs_dir = $cfg.padb_logs_dir; data_dir = $cfg.data_dir; publish_root = $cfg.publish_root }
        $obj | ConvertTo-Json | Set-Content -Path $cfg.path -Encoding ASCII
        Say 'MADE' "config file: $($cfg.path)"
    }

    # The publish share is only needed to publish; reaching it is a courtesy check (a slow share is not a failure).
    if ($cfg.publish_root) {
        if (Test-Path $cfg.publish_root) { Say 'OK' "publish share reachable: $($cfg.publish_root)" }
        else { Warn "publish share not reachable: $($cfg.publish_root)  (plots still build; publishing will fail until it is)" }
    }
}

# ---- summary ----------------------------------------------------------------
Write-Host ""
if ($script:Problems.Count -gt 0) {
    Write-Host "Result: NOT READY -- $($script:Problems.Count) problem(s):"
    $script:Problems | ForEach-Object { Write-Host "   - $_" }
    exit 1
}
if ($script:Warnings.Count -gt 0) {
    Write-Host "Result: READY, with $($script:Warnings.Count) warning(s) listed above."
} else {
    Write-Host "Result: READY."
}
Write-Host "Start the web app:  webapp\Start_web.bat   (then open http://127.0.0.1:5000/)"
exit 0
