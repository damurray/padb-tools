# Install padb-tools from the repository (1 page)

Use this when you have Bitbucket or GitHub access and want to receive updates with `git pull`.

## You need

- Windows 10/11 and **Python 3.14** from python.org, with the **py launcher** ticked (3.11 or newer works, but the pinned package versions were tested on 3.14).
- **Git**, with access to the repository.
- Optional: **PADB-R.NET** (`C:\Program Files\KEYSIGHT\PADB-R.NET\PADB-R.exe`). Only needed to extract from a `.pod`. Without it, plots, the viewer and assessment all work from padbloader `.parquet` files, and the web app greys out extraction jobs.
- Producing parquet files with padbloader needs a PADB/Oracle login. That is padbloader's own requirement, not padb-tools'.

## Steps

1. Clone (use whichever remote you can reach):

```powershell
git clone ssh://git@bitbucket.it.keysight.com:7999/etmsxline/keysight.of.padb-tools.git C:\apps\padb\tools
```

   or `git clone https://github.com/damurray/padb-tools.git C:\apps\padb\tools`

2. Check the machine, then install:

```powershell
cd C:\apps\padb\tools
powershell -ExecutionPolicy Bypass -File scripts\setup.ps1 -CheckOnly
powershell -ExecutionPolicy Bypass -File scripts\setup.ps1 -CreateConfig
```

   `-CheckOnly` changes nothing. The second command installs `requirements.txt` and creates the per-user config and data folders. No PADB on this machine? Add `-NoPadb`. Want the PDF report? Add `-Pdf` (about 150 MB, installs Chromium).

3. Start the web app: double-click `webapp\Start_web.bat`, then open http://127.0.0.1:5000.

4. Drop a padbloader `.parquet` (or a `.pod`) on the drop zone, tick the algorithms, click **Generate Plot Jobs**, then **Run Selected**. Walkthrough: `docs\Web_App_Quick_Start.md`.

## Update later

```powershell
cd C:\apps\padb\tools
git pull
powershell -ExecutionPolicy Bypass -File scripts\setup.ps1
```

Then restart `webapp\Start_web.bat` and press Ctrl+F5 in the browser (the Python server does not reload itself).

## If something fails

- `py` not found: reinstall Python with the py launcher ticked.
- A package fails to import: re-run `setup.ps1`; it names the package.
- Port 5000 busy: `Start_web.bat` frees it first; close the old window if it persists.
- Do not move the top-level `.py` files: scheduled tasks store the absolute path of `padb_run.py`.
