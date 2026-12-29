# padb-tools Quick Start (web app)

From a `.pod` file or a padbloader `.parquet` to interactive plots, in about ten minutes. This is the short path. The CLI walkthrough is `Quick_Start.md`, and the full reference is `PADB_Tools_Guide.md`.

## The idea

padb-tools turns **source data** into **analysis data objects**. Every other operation works on those objects.

```
Source -> Dataset -> Plots -> Assessment -> Derived -> Publish share
(pod / parquet)  (CSV / parquet)  (interactive views)  (optional)  (optional)  (optional)
```

The strip at the top of the web app draws this chain. Hover any panel or button and the stages it **needs** (dashed blue) and **makes** (solid red) light up. Tick exactly one job in the Jobs table and the strip shows how far that job has got. Assessment, Derived and Publish share are optional.

## 1. One-time setup

Install Python 3.14 (with the py launcher), then run the setup script from the tool folder:

```powershell
powershell -ExecutionPolicy Bypass -File scripts\setup.ps1 -CheckOnly
powershell -ExecutionPolicy Bypass -File scripts\setup.ps1 -CreateConfig
```

- The first command changes nothing and lists what is missing. The second installs `requirements.txt` and creates your config and data folders.
- A `.pod` extract needs PADB-R.NET at `C:\Program Files\KEYSIGHT\PADB-R.NET\PADB-R.exe` and a real Windows desktop session.
- A padbloader `.parquet` needs neither. On a machine without PADB add `-NoPadb`; the web app greys out the extraction jobs.
- Add `-Pdf` for the PDF report (installs Playwright and Chromium, about 150 MB).
- Full install steps: `Install_From_Repository_1Pager.md` (Git) or `Install_From_Package_1Pager.md` (zip or share copy).

## 2. Start the web app

Double-click `webapp\Start_web.bat`, then open http://127.0.0.1:5000. It frees port 5000 first, so restarting is safe. After updating the code, restart it and press Ctrl+F5.

## 3. Get data in (panel 1)

- **A pod:** drop the `.pod` on the drop zone.
- **A padbloader or padb-tools parquet:** drop the `.parquet` on the zone, or use the "use a parquet already on disk" option.
  1. Tick the algorithms you want.
  2. Choose which plots to generate. Every applicable view starts ticked.
  3. Click **Generate Plot Jobs**. Leave "Run the plots now" ticked to queue them straight away.

  3b. **Run dates.** Beside the algorithm list, tick **Only runs from** and set From / To to keep just the runs in that window (whole days, both ends included; the default is runs from 2026-07-01 on). Untick it for every run. The window is written into the job's name and kept when you rebuild with Data setup.
  4. If a plot is not what you expect (wrong x-axis, a condition that should not be a filter), tick its row and press **Data setup**, choose, **Apply**, then **Rebuild plots now**. The choice is remembered. Details: `PADBLOADER_WITH_PADB_TOOLS.md` section 5.1.1.

## 4. Generate a job (panel 2, pods only)

Pick **Interactive** (the default, full plot set) or **Simple** (native PADB PNG/PDF only). Give a **Folder name** or a **Share path**. Publishing is off unless you give one. Click **Generate Job**. The jobs appear in the Jobs table.

## 5. Run it (panels 4 and 5)

Tick the jobs and click **Run Selected**. Panel 5, Running Jobs, shows the live log, elapsed time and a Cancel button. A run job extracts first, then builds its plot jobs automatically.

When a job finishes, its **Results** link opens the gallery `index.html`. Each view is one self-contained HTML file, so you can open it straight from a share.

## 6. Use the results

See `Interactive_Plots_User_Guide.md`. In short:

- Filters and **Segment by** narrow the data. Plot, tables and filters always show the same population.
- Pass/fail is judged against each point's own limit.
- Padbloader data with an inner and an outer loop gets a **Step by condition** bar: one value of a condition at a time (the outer loop is preselected), within the slice you have selected.
- Plot pages opened from the web app have a **Change x-axis / data setup** button (bottom right) that opens Data setup for that job.
- A page too big for a browser gets the parquet viewer instead, via the **Open in viewer** button on the index.

## Memory budget

Open **Memory budget** under the drop zone (or the **Memory:** link in the viewer's header) to cap how much memory conversions and the viewer may use. Auto (the default) uses what is free. A number between 1 GB and the machine's RAM is saved in `padb_config.json` and also sizes the viewer's database engine; the environment variable `PADB_MAX_LOAD_GB`, if set, wins.

## 7. Optional next steps

| Want to | Use |
|---|---|
| Compare two sites from two extracted files | Panel 3a, **Compare sites (two extracted PADB-R CSVs)** |
| Compare the sites already inside one padbloader parquet | Tick **Treat sites as a compare** in panel 1 when you drop it |
| Judge a spec: yield, capability, drift, suggested limits | Panel 3b, **Spec assessment** (`Spec_Assessment_Guide.md`) |
| Sign-off bundle, cleaned data, normality, pre-test points, rolled-up yield | Panel 3c, **Assessment tools** |
| Watch PadbLoader's scheduled files automatically | **PadbLoader watcher** panel |
| PDF report, test-point reduction, scheduling, site conversion | **More actions** under the Jobs table |
| Copy results to the share | Tick **Publish** on the run, or set a Share path when generating |

## If something looks wrong

- **Run finished but no CSV:** add `"TestRun_RunStatus": "{All}"` to the job's `subex` block.
- **Scatter plot says "WebGL is not supported" (managed Edge):** the browser has WebGL blocked. New pages now draw a slower fallback and say so in a yellow banner (very large plots show the lowest and highest value in each x range plus every failing point; the tables and statistics still use every point). To get the full fast plot, in Edge open `edge://flags`, set **Override software rendering list** to **Enabled**, then restart Edge. The parquet viewer shows the same banner.
- **A button does nothing:** the server is older than the page. Restart `Start_web.bat`, then Ctrl+F5.
- **Not sure what a control affects:** hover it and read the chain strip.
- **Anything else:** `PADB_Tools_Guide.md`, or `GETTING_STARTED.md` for the map of all the docs.
