# What padb-tools does

**padb-tools turns raw RF measurement data from Keysight's PADB database into interactive web pages that engineers can open and explore.** It targets SG6311A signal-generator characterisation data and replaces the older PADB::Simple tool.

Every plot page is fully self-contained: no server and no internet connection are needed (the plotting library is embedded in the page). Engineers open the results straight from the network share.

---

## 1. Getting the data

| Route | How it works |
|---|---|
| **PADB-R.exe** | A job file (`.json`) names a PADB "pod" and a date range. The tool runs PADB-R.exe headlessly, which pulls the measurements from the Oracle database and writes CSV files. |
| **padbloader parquet** | A parquet extract taken straight from Oracle by padbloader. The tool turns it into plot jobs. A folder watcher can process new files automatically. |
| **A CSV or parquet you already have** | Point a plot job at it directly. |

Jobs can run overnight through Windows Task Scheduler. A local web app (`Start_web.bat`) lets you drop in a pod, generate jobs, run them, schedule them and watch their progress. A strip at the top shows how the steps connect (source, dataset, plots, then the optional assessment, derived outputs and publish share) and lights up what each button needs and makes. See `Web_App_Quick_Start.md`. Drop a pod anywhere on the page; if a remembered filter is hiding jobs, an amber banner says so and one button clears it.

## 2. Turning it into plots

Each result becomes a set of interactive HTML pages:

| View | What it shows |
|---|---|
| **Scatter** | Every raw measurement, with spec lines. |
| **Box plot** | Per-condition boxes with outliers, whiskers and a statistics table. |
| **Summary / Stat summary** | Worst-case and mean per condition, tolerance limits (TTL / TLL) and pass/fail counts. |
| **Reference** | A table of the statistics. |
| **Distribution / Env coverage** | How results shift with temperature. Only built when the data has more than one test temperature. |
| **Histogram** | Value distributions for tests with no swept x axis (for example switching speed or detector self-tests). Each measurement is judged against its own limit; a failing-units panel and a serial hover name the failing instruments. |

## 3. Analysis built into the pages

* **Filtering** by condition, serial number, port, temperature, frequency range and pass/fail. Filter, plot and table always show the same population.
* **Global Filter** excludes specific units or points, and carries across all views. **Locked filters** carry your whole selection from one view to the next.
* **Bands and segments.** Step through the data by spec stair, by named bands (for example DAC / Low / Mid / High), or by **Auto Zoom Bands** made from the data you are looking at. A band owns its lower edge but not its upper one (`lo <= x < hi`); the top band keeps its upper edge.
* **Autoscale** fits the axes to the data you are looking at and keeps your filter. **Reset axes** and **Full range** go back to everything.
* **Site comparison** overlays data from several sites (for example Santa Rosa and Malaysia) and checks whether a site's population sits inside the reference site's.
* **Outlier flagging.** An auto-filter can recommend which units to exclude and shows the risk of removing a good one. A subpopulation advisory flags two or more units behaving as a separate distribution.

## 4. Very large datasets

Some data is too big for one HTML page. A local **viewer** (`padb_viewer.py`) reads a compact parquet copy and serves filtered, thinned slices, so the browser never loads the whole set. It can then build any of the full views for the band you are looking at. You can **drill into a window**, and **save what you see** (filters, table view and zoom) as a page a colleague can open where you stopped.

## 5. Trust and publishing

* Pass/fail is judged against each point's own limit. The tool never changes a verdict through display choices such as line shape, binning or compression.
* A large QA suite guards the numbers. Every check is proven by deliberately breaking the code and confirming the check fails.
* Finished results publish to a network share with an index page, and optionally a multi-view PDF report.

## 6. Where it stands

* **v2.5** is the stable line. It is what the production share holds.
* **v3.0** is the redesign branch: a DuckDB engine and parquet as the data contract, the large-dataset viewer, bands and drill-down, and the padbloader integration. It lives in its own `tools-v3` folder on the share.

## 7. Where to look next

| Document | For |
|---|---|
| `GETTING_STARTED.pdf` | A short orientation and how to choose between the two pipelines. |
| `PADB_Tools_Guide.pdf` | The full reference: job keys, plot types, generators. |
| `Interactive_Plots_User_Guide.pdf` | The controls on each interactive view. |
| `PADBLOADER_WITH_PADB_TOOLS.pdf` | Using padbloader parquet files with the tools. |
| `CHANGELOG.pdf` | What changed, and when. |
