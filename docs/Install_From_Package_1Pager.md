# Install padb-tools from a package (1 page)

Use this when you have no Git or repository access. You receive a copy of the tool folder: a **zip file**, or the published copy on the network share (`\\srsnas01.srs.is.keysight.com\prod\MIDRF3\SG6311A\padb-tools\tools`). There is no separate installer program yet; the package is the tool folder plus a setup script.

## You need

- Windows 10/11 and **Python 3.14** from python.org, with the **py launcher** ticked. Python is the one thing the package does not include.
- Optional: **PADB-R.NET**. Not needed for padbloader parquet files. Without it the web app greys out extraction jobs.
- Producing parquet files with padbloader needs a PADB/Oracle login (padbloader's own requirement).

## Steps

1. Copy the folder to a local drive. **Do not run it from the share** (slow, and the web app writes files). From the share, in PowerShell:

```powershell
robocopy "\\srsnas01.srs.is.keysight.com\prod\MIDRF3\SG6311A\padb-tools\tools" C:\apps\padb\tools /E /XD .git __pycache__
```

   From a zip: right-click the file, **Extract All**, and choose `C:\apps\padb\tools`. The folder that contains `padb_run.py` must be the one you end up in.

2. Check the machine, then install:

```powershell
cd C:\apps\padb\tools
powershell -ExecutionPolicy Bypass -File scripts\setup.ps1 -CheckOnly
powershell -ExecutionPolicy Bypass -File scripts\setup.ps1 -CreateConfig
```

   The first command changes nothing and lists what is missing. The second installs the Python packages (needs internet or a pip mirror) and creates the per-user config and data folders. No PADB on this machine? Add `-NoPadb`. Want the PDF report? Add `-Pdf`.

3. Start the web app: double-click `webapp\Start_web.bat`, then open http://127.0.0.1:5000.

4. Drop a padbloader `.parquet` on the drop zone, tick the algorithms, click **Generate Plot Jobs**, then **Run Selected**. Walkthrough: `docs\Web_App_Quick_Start.md`.

## Update later

Copy the new package over the old folder (same robocopy command, or extract the new zip over it), run `scripts\setup.ps1` again, restart `Start_web.bat`, and press Ctrl+F5. Your job files and results live outside the tool folder, so they are not touched.

## If something fails

- `py` not found: reinstall Python with the py launcher ticked.
- No internet for pip: ask for a wheel folder, or install on a machine that has access.
- A package fails to import: re-run `setup.ps1`; it names the package.
