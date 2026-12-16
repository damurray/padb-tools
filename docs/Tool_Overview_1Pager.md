# padb-tools: from PADB data to a decision (1 page)

**What it is.** A tool that turns RF characterisation data in PADB (Oracle) into interactive, reproducible plots and a statistical read on whether a spec is right. It replaces the internal PADB::Simple tool. Built and proven on the SG6311A; nothing in it is product-specific.

## The problem

Production and validation stations put millions of measurements in PADB. Getting from "new data in the database" to "which units, conditions and frequencies fail, and is the limit itself reasonable" was slow, manual and hard to repeat.

## What it does

| Step | What happens |
|---|---|
| **1. Get the data** | Drives PADB-R headlessly, or reads the parquet files padbloader writes from Oracle. A small job file says what to pull and plot, so a re-run gives the same answer. Runs on a schedule overnight. |
| **2. Plot it** | One self-contained HTML page per view (scatter, box plot, statistical summary, distribution, environmental coverage). Opens straight from a network share; no server needed. |
| **3. Explore it** | Filter by site, temperature, serial number or any test condition. Spec limits are drawn; pass/fail is worked out per point; tolerance intervals and normality recalculate as you filter. Two sites measuring the same test are compared for population shift. |
| **4. Handle giant data** | For files too big for a web page (millions of rows) a local viewer holds a compact parquet copy and serves filtered, zoomed slices, with the same plots for any band. |
| **5. Assess the spec** | Spec assessment recommends whether a limit is too tight, too loose or about right, with the statistics behind it. It never changes data; only decisions you approve are applied. |

## How you use it

Web app (`webapp\Start_web.bat`, then http://127.0.0.1:5000): drop a padbloader `.parquet`, tick the algorithms, **Generate Plot Jobs**, **Run Selected**, open the results. Command line is also available for scheduled runs.

## Why it can be trusted

- About 80 automated QA suites, each shown to fail on a deliberately broken version.
- A reference-data gate compares Bulleit (SG6311A) pages byte for byte against the previous release, so a change cannot quietly alter published results.
- One definition of pass/fail and one fence rule shared by every view, so the plot, the filter and the table always show the same population.

## Value

Minutes, not days, from new data to a decision; the same method across products and sites; engineers spend time on the engineering question instead of on plotting.

**Needs:** Windows 10/11 and Python 3.14; PADB-R.NET is optional (not needed for parquet files). **Install and quick start:** `docs\Install_From_Package_1Pager.md`, `docs\Web_App_Quick_Start.md`.
