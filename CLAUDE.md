# PADB Tools — Developer Context for Claude Code

Read automatically at session start. **This file is kept short on purpose (rules + digests); the full text of the long sections lives in `docs/dev/` (`views.md`, `job_keys.md`, `tools.md`, `assess.md`, `webapp.md`, `viewer.md`, `qa.md`) -- read the matching file before changing that area.** Captures non-obvious decisions, layout, and gotchas not apparent from the code. **Detailed fix history lives in `CHANGELOG.md` and git**; this file keeps the durable *rules*. Dates in parentheses are when a rule landed.

---

> **Repository layout (2026-11-24):** product code and the runnable tools stay at the TOP LEVEL (they import each other by bare name, and `padb_scheduler.py` bakes the absolute path of `padb_run.py` into Windows scheduled tasks -- never move an entry point). Everything else has a home: `qa/` (ALL test code + `qa_baseline.json` + `QA_GUIDE.md`; run `py qa/qa_selfcheck.py`), `docs/` (guides, cheatsheets, case studies, training, `V3_PLAN.md`, `images/`), `examples/` (`jobs/` reference jobs, `bands/` the standard SG6311A band file), `scripts/` (help-PDF builder, Windows launch repair, memory backup), `archive/` (superseded code). **A QA script finds the repository with `HERE = Path(__file__).resolve().parent.parent` (the repo root) and reaches its own folder with `Path(__file__).resolve().parent` -- keep that idiom in new QA files; bare-name QA-to-QA imports work because a script's own folder is on `sys.path`.** `CHANGELOG.md` entries before 2026-11-24 name files by their OLD top-level paths (history is not rewritten).

> **Branding (2026-11-23):** the Keysight logo lives in `padb_brand.py` (embedded data URI; `logo_img(height)`), used by the viewer header, results `index.html`, the web app header, the help PDFs and the PDF report cover -- not inside the interactive plot pages. The source art is `assets/keysight-logo.png`; keep it on a light background and do not recolour it.

> **Branch note (2026-11-23):** `develop` = the v2.5 line (tag `v2.5`). **`v3.0`** is the redesign branch -- see `docs/V3_PLAN.md` and `padb_core/` (stage 1: condition index, FilterSpec, limits-as-data view, DuckDB `Dataset`, proven against the v2 code by `qa/qa_core.py`). Nothing in v2 depends on `padb_core` yet; consumers move onto it stage by stage.

## What this repo is

`padb-tools` automates PADB-R.exe — Keysight's RF characterisation database tool — to run headlessly, collect CSV outputs, and generate self-contained interactive HTML plots for SG6311A signal-generator data. It replaces the internal PADB::Simple tool with a modern, reproducible, publishable pipeline.

**Key constraint:** every HTML plot is fully self-contained (no server, no CDN — Plotly.js embedded inline). Engineers open results directly from a Windows share (`\\srsnas01...`). This is why giant datasets need the parquet viewer (below) rather than a bigger HTML.

---

## File locations

| What | Where |
|---|---|
| This repo | `C:\apps\padb\tools\` |
| Job configs | `C:\Users\damurray\OneDrive - Keysight Technologies\Documents\Padb\Data\*.json` |
| PADB results | `...\Documents\Padb\Data\*_results\` |
| Raw PADB output | `...\Documents\Padb\R-Plots\` |
| PADB logs | `...\Documents\Padb\Logs\Padb_Err_*.err` |
| Python | `C:\Users\damurray\AppData\Local\Python\bin\python3.14.exe` |
| PADB-R.exe | `C:\Program Files\KEYSIGHT\PADB-R.NET\PADB-R.exe` |
| GitHub | `https://github.com/damurray/padb-tools.git` (also a `bitbucket` remote; see workflow below) |

**Job configs and results are NOT in the repo** — they live in OneDrive. The repo is tool source only.

**Commit/publish workflow (standing):** after committing, push to **both** `origin` and `bitbucket`, then robocopy the tree to the `\\srsnas01...\SG6311A\padb-tools\tools` share for non-Bitbucket users (robocopy via PowerShell — Git Bash mangles UNC paths; robocopy exit 0–7 = success, 3 = files copied). Commit messages end with the attribution line the session gives (currently `Co-Authored-By: Claude Sonnet 5.5 <noreply@anthropic.com>`). **Never use non-ASCII in `print()`** — throws `UnicodeEncodeError` on this console's cp1252 codepage (use `->` not `→`, `--` not `—`).

---

## Architecture

```
job.json → padb_run.py → PADB-R.exe → results/padb/*.csv
                       → padb_plots.py → results/plots/*.html → index.html (gallery) → publish to \\srsnas01...
padb_v2.py (Interactive/V2): one Type=80 CSV → generate_report() → the 6 interactive views
padb_scheduler.py → Windows Task Scheduler → padb_run.py (overnight)
webapp/padb_web.py → local Flask UI over the above
```

**Dispatch:** `padb_run.py` calls plot functions by name via `getattr(padb_plots, plot_type)`. A new public `def my_type(csv_path, cfg, output_html)` in `padb_plots.py` is automatically available in job.json `secondary_plots` — no `padb_run.py` change.

**CLI:** `py padb_run.py job.json` (full) · `--plots-only` (redo HTML) · `--no-publish` · `--dry-run`. V2: `py padb_v2.py <plot_job.json>` (honors `publish_to`; `--no-publish` / `--auto-bands` / `--pdf-report` / `--pdf-apply-filter` / `--pdf-filter-site` override without touching the file).

**`padb_plots.py` structure gotcha:** several giant JS blocks are *module-level* raw-string constants (`_AV_FREQ_JS`, `_STAT_SUMMARY_JS`, `_ENV_SUMMARY_JS`, `_ENV_COVERAGE_JS`, `_STAT_BOXPLOT_INTERACTIVE_JS`, `_SUMPLOT_JS`, `_HISTOGRAM_JS`, `_COMMON_JS`, `_AUTO_FILTER_SHARED_JS`, `_SITE_PANEL_SHARED_JS`) sitting *between* `def`s. A "nearest preceding def" heuristic misattributes lines inside them — confirm with `grep -n "^_[A-Z_]*_JS = r"` / `^def `.

---

## Active job families (as of 2026-07-22)

Spur families (`clock_leakage_env_v2` / `harmonics_env_v2` / `line_related_env_v2` / `closein_env_v2`, plus V1 `clockspurs_job` etc.), `amplitude_job`, `absphase_noise_job` / `phase_noise_de_v2`, `maxpower3_*_v2` (4 hand jobs), `vswr_v2` / `return_loss_v2` (Room-only). All explicit publish under `\\srsnas01...\SG6311A\`; jobs with no `publish_to` use the **Default publish location** (below). The 4 `env_v2` jobs actually have `publish_to` **absent → default** `...\padb-tools-results\<results_dir>` (an older CLAUDE.md note about a `publish_to:""` opt-out on them was stale). Results-dir paths in these jobs are **relative** (resolved against the job file's dir).

**MaxPower3** is the first non-spur (dBm, one-sided-lower-spec) family; its pod has `Limits_YLimit=None` (no spec limits), worked around per-job via `spec_direction`. Canonical "no spec limits, one-sided" example = the 4 `MaxPower3_*_v2_job.json` (all `"spec_direction":"lo"`), not `maxpower3_leveled_linear_job.json`.

**Verification pattern** for JS/DOM fixes: render headlessly and dump the post-JS DOM rather than guessing from source. Headless **Edge is dead on this box** (`--headless --print-to-pdf`/`--dump-dom` exit 0, write nothing) — use the **in-app browser** or Playwright/Chromium instead (see PDF report). When a browser QA tier is unavailable it honest-exits 3 (env, not a gap).

---

## job.json keys (reference)

Every key is optional and defaults to prior behaviour (no existing pod's output changes unless it sets the key). **When you add a key add it to `padb_jobschema.SCHEMA`** (`qa_jobschema` JS-COVERAGE fails otherwise). Full text of every key: `docs/dev/job_keys.md`.

- **Spec / limits:** `spec_direction` (`lo|hi|both|none|auto`; a real CSV limit ALWAYS wins and hides the selector), `spec_interp` (display only: step/linear/spline), `curve_lines` (scatter: one line per distinct limit/spec/uncertainty curve, opt-in, appended block so off = byte-identical), `hist_limit_hi/lo`, `limits_file` / `limit_overrides` (`padb_limits.py` is the ONE definition; applied right after load, later range wins, never fails a build), `uncertainty_includes` (`unknown|mu_denv|mu|nothing`; the DB stores ONE rolled-up M.U.+DEnv+GB and `spec = limit + uncertainty`; no key = `nothing` = old arithmetic).
- **Axes / labels:** `x_label`, `x_unit`, `x_col`, `env_coverage_y_label`.
- **Extraction:** `subex` (relative-date sentinels; `TestRun_RunStatus:{All}` fixes "rc 0 but no CSV"), `unique_output_filenames`, `force_output_csv`, `compare_csv` + `primary_site`, `mode` (`interactive` default / `simple`; `legacy` retired).
- **Size / speed (all plot-transparent):** `scatter_decimate(_toggle)`, `binary_encode` (Value float32 only -- **Frequency is deliberately NOT float32**, it is the band-segment axis), `parallel_views` (+ `parallel_workers`), `compress_data` (synchronous, in place, byte-identical decode), `parquet_path` (first-class source, never exported over), `export_parquet`, `tiering` / `tier_budget_s`.
- **Pages:** `views` (explicit list overrides auto-selection), `auto_bands` (default ON; an existing `bands.json` always wins; true RF-carrier axis -> canonical SG6311A bands), `filters_file` / `filter_config` (panels only, never the data), `build_pdf_report` family, `csv` vs `csv_file` (V1).
- **Publish:** no `publish_to` = default share `padb-tools-results\<results_dir>`; `""`/false/null opts out.
- **Build-speed rule:** never filter a DataFrame per x-value; one `groupby` per condition then dict lookups. Profile with `py-spy` before guessing.

---

## Generators & tools

Full text: `docs/dev/tools.md`.

- **Job generators:** `padb_make_job.py` (`--module` required unless `--no-publish`; never auto-derive the publish subfolder), `padb_make_v2_job.py` (one run job + one `*_v2_job.json` per Type=80 analytic; auto-sets `unique_output_filenames`, `force_output_csv`, x_col/labels), `padb_convert_site.py`, `padb_csv_check.py` (pre-flight), `padb_bands.py` / `padb_make_bands.py`, `padb_csv_to_parquet.py`.
- **padbloader parquet -> jobs:** `padb_loader_adapter.py` (+ web-app drop zone). **First-contact report (2026-12-20):** `padb_first_contact.py` writes `<job>_first_contact.json` beside each job (every guess, rule vs guess, alternatives, flags) and holds the centre-plus-offset rule (total = centre + offset on every row -> x = offset, centre = outer loop; explicit `x_col` wins; pinned by `qa_first_contact`). Rules: the datum is `(algorithm, result)`, never just the algorithm (dBc and dBm were once plotted together); condition columns > 100 distinct stay out of Group; a sweep > 300 distinct x defaults to `["scatter","summary"]`; an existing job file is kept unless `--force`; x-axis order = explicit `x_col`/saved setup -> `c_frequency_offset` -> `c_frequency` -> ... -> `rank_x`; one limit per algorithm, carried only to the main result's units; multi-site files offer opt-in **Treat sites as a compare** (`--sites`, `--primary-site`; only when the schema label is exactly `Site`). Data setup / step-by-condition are switched on by adapter-written keys; **a job without them builds a byte-identical page (ST-OFF)**.
- **Very large files:** `padb_sizeguard.py` + `padb_loader_stream.py` (one builder shared with the pandas path; statistics need whole (condition x x) groups, so only row-range chunking of per-row transforms is exact); `padb_v2` prints `[TOO BIG]` and builds ONLY the viewer objects.
- **Watcher:** `padb_watch.py` (complete = unmodified + stable + `PAR1` + parseable footer; inputs snapshot to `_inputs`; ledger keyed by path/size/mtime; retention deletes only exact `<out>/...` folders with no link on the way).
- **Bulleit gate + scorecard:** `qa/known_good.py` (previous commit vs working tree, byte for byte), `qa/scorecard.py record|show` (per-metric verdicts, NO composite). **Priority: Bulleit (SG6311A) data must never regress; other groups' extensions are gated off for Bulleit.**
- **Misc:** `padb_testpoint_reduce.py` (report-only; gross-failing runs excluded), `padb_batch.py` (the ONE PADB-R launcher; cross-process exclusivity).

---

## v4.0 spec assessment (`padb_assess/`, branch `v4.0`; plan `docs/V4_PLAN.md`, user guide `docs/Spec_Assessment_Guide.md`)

Job kind `analysis:"spec_assessment"`; it never touches the data. Full text: `docs/dev/assess.md`.

- **Layout:** `padb_assess/` (job, engine, classify/recommend, apply, report + report_js, sanity, samplesize, plus capability, drift, purpose, evidence, bundle, reduce_link, sites, normality, pretest, rollup, sensitivity, earlywarn, suggest). CLIs `padb_make_assess_job.py`, `padb_assess.py`, `padb_assess_apply.py`, ...
- **Rules that must not drift:** the unit is the independent sample; strict `>` / `<`, limit-first; Clopper-Pearson; slice = band x temperature x condition dims (`lo <= x < hi`). **The page's JS is a line-for-line port of the Python (engine, sanity, samplesize, capability, drift, normality, suggest, evidence): change one side, change the other** (`qa_assess_stage*` fail otherwise). Only `approved:true` `remove` decisions are ever applied; the report cannot write files.
- **Read/annotate only modules** (bundle, reduce_link, sites, normality, pretest, rollup, sensitivity, earlywarn, evidence) are imported by nothing else; no decision/stat module may import `evidence`. Add new assessment keys to `padb_jobschema.SCHEMA`.
- QA: `qa/qa_assess_stage0..7*.py`, fixtures `qa/assess_fixtures.py`; real-browser tiers honest-exit 3 with no browser.

---

## PADB-R.exe quirks

- **WinForms app** — always `capture_output=False`; `capture_output=True` hangs forever (waits for a GUI message loop).
- Requires a **desktop session** (won't run over SSH without a virtual desktop). Always pass **`-ext r`** (Oracle extraction).
- **`-dir <folder>`** redirects PDF/PNG/CSV there → CSVs land in `results/padb/`, NOT R-Plots (so `_collect_padb_outputs()`'s "no new files in R-Plots" is expected).
- **Timeout:** big pods (Environmental, all temps) need `padb_timeout: 7200`+.
- **An EXITED process can stay listed** (tasklist / WMI) while anything holds a handle to it (e.g. an `R-Host.exe` whose parent died): `HasExited=True`, one thread, ~350 KB, unkillable. Never use "is it in tasklist" as proof of life -- `padb_batch.pid_exited` (GetExitCodeProcess, fails safe to alive) is applied in `_running_pids`, `_orphaned_host_pids` and the webapp's `_pid_running` (2026-12-09, pinned by `qa_zombie_pid`).
- **Two concurrent instances both stall** at zero CPU. **Cross-process exclusivity guard** (`padb_batch.wait_for_exclusive_padb_r()`, called from `PADBBatch.run()` — the one choke point for webapp + CLI): checks the live OS process table (`tasklist`), waits/polls, else raises with the exact `taskkill`. **Idle-GUI exemption:** only PIDs whose command line has `-f <switchfile>` (this tool's convention) count as blocking (`_running_batch_pids` via PowerShell `Get-CimInstance`); a hand-opened PADB window is ignored. Fails safe (treats all as blocking) if command-line probing fails. `--dry-run` never reaches this.

## `_collect_padb_outputs()`

Clears stale `results/padb/` files whose stem has fresh output this run before copying (stops Simple-mode PNG bloat) — stems with **no** fresh output are left (preserves the clock-spurs manual-CSV workaround). A **stale R-Plots leftover never clobbers fresh `-dir` output**: an R-Plots candidate older than `run_start` is skipped when `results/padb/` already has a fresh same-stem file (was silently serving stale data on ~11/16 runs before this).


**"No output" warning accuracy (2026-11-05).** `_collect_padb_outputs` warns "N analytic(s) produced no output" only for real gaps now. (1) **SummaryPlot (Type=90)** analytics write a `.txt` only by design -- a matched `.txt` counts as their output (a **Type=80** with only a `.txt` is still flagged: that is PADB's error-dump convention). (2) PADB writes filenames through a Windows-safe filter (`: * ? " < > | / \` -> `_`), so an OutputFile like `..._:LogScale_AMC2` lands as `...__LogScale_AMC2.csv`; `_win_safe` is applied in `filename_stem_variants`, `_analytic_stems` and `_own_stems`. (3) `find_csvs` is **two-pass**: exact stem matches first, and the 15-char fuzzy-glob fallback may only take a CSV no other analytic matched exactly (it used to take the alphabetically-first prefix match, handing an analytic ANOTHER analytic's CSV and listing it twice). Pinned by `qa_regressions.test_run_output_warnings` (each guard proven to fail when removed).
## Run logs

Every `padb_run.py` run tees stdout to `results_dir/padb_run_YYYYMMDD_HHMMSS.log` via `_Tee` (survives crashes, works headless, accumulates). `_Tee` doesn't `.flush()`; piped stdout is block-buffered — the webapp forces `PYTHONUNBUFFERED=1` for live logs.

---

## CSV loading & Group parsing

- **Scatter (Type=80) `_load_scatter_csv` / `_load_scatter_for_stats`** — keyword column detection: Frequency (`"frequency"`/`"x value"`), Value (first numeric after frequency, skipping Group/Serial/Station/Limit/metadata), Serial (`serial num/no`, `sn`, `unit id`, `dut id`, or exactly `serial`), Station, Upper/Lower Limit, Group (exactly `"group"`). Also parses `Upper/Lower Spec` and `Upper/Lower Uncertainty` out of the raw Group text into `Spec_Hi/Lo`, `Unc_Hi/Lo` columns (`_extract_group_field`). `Upper_Limit ≈ Upper_Spec − Upper_Uncertainty`; Limit is per-unit-derived (noisy), Spec is the piecewise-constant nominal.
- **Instrument no-data marker (2026-12-23):** `padb_nodata.py` defines ONE rule -- a value of magnitude 9.90e37..9.92e37 (the SCPI 9.91E+37 "not a number") is no measurement, exactly like INT_MAX. Every reader of a measured value uses it (`padb_plots._sfloat`, `padb_core/engine.py`, the viewer's pandas engine, `padb_loader_stream`); a new reader of values must too (`qa_nodata`). Left in, one marker DUT corrupts a cell's mean/SD (1e36), passes every upper limit and blows up the y-range. The test is deliberately narrow (never drop an unrelated large number).
- **Environmental (Type=60) `_load_env_csv`** — reads by exact PADB column name; values >2e9 in UDE/LDE/UDE(Max)/LDE(Max) clamped to NaN (PADB writes INT_MAX on env-compute failure).
- **`_parse_group_kv()`** — splits Group on **2+ spaces** (preserves multi-word keys). Colon-less fragments from PADB's value-padding (`"Frequency (MHz):  10"`) are re-merged before matching (the padding-bug fix; also in `_build_stat_summary_html`'s inline parser). Serial-key detection: name contains `serial`/`unit id`/`dut id`/`s/n`, OR >50% of values match `^[A-Z]{2,3}\d{5,}$`. Serial keys excluded from condition dropdowns; single-distinct-value keys excluded (no info — so a constant grouping item like an all-"P" `Test Event Status` legitimately never appears as a filter). Temperature = a key containing `"temp"` (boxplot) or the `Test Step` column; Room ≈ value closest to 25. Phase-noise serial-collapse (Serial not in Group) auto-handled by reading `df["Serial"]`.

- **Environmental (Room vs temperature) pairing (2026-12-27):** a delta pairs a temperature reading with the SAME unit's Room reading in the SAME Group in every dimension, run identifiers (`Test Run Datetime`, `Run`) ignored (`padb_plots._pair_group_key`). Environmental runs are a one-off campaign; Room readings from other periods or test groups are not pairs. Used by the Environmental Coverage and Distribution views alike (`qa_env_pairing`); a new view that subtracts Room must use it.

- **No WebGL (2026-12-28):** only the scatter view (and the parquet viewer) draw `scattergl`. `PADB_webglOk()` (shared prelude; `?nogl=1` forces no) switches scatter to SVG traces, keeping min/max per x range plus every failing point above ~30,000 points, with a banner naming the Edge fix (`edge://flags` -> Override software rendering list = Enabled). Pinned by `qa_webgl_fallback`; a new view that draws `scattergl` must use the same probe.

- **Global Filter storage (2026-12-28):** `localStorage['padb_v2_excluded_<title>']` is packed by a `Storage.prototype` shim in `_COMMON_JS` (lists of 3,000+ keys -> `{v:2,d,e,x}` dictionary form); every reader and writer still sees the plain `{v:1,excluded}` list, so never read or write that key's raw text (`PADB_gfRawForTest` is the test hook). `_mergeGf` returns false on a failed save and a failure is never reported as success; `PADB_busyRun(label,fn)` wraps slow GF buttons (`qa_gf_storage`).

## Statistics notes

- **NP TI** (`_nonparametric_ti`, scipy beta.cdf): tightest symmetric order-stat bounds meeting P/C; needs n≥~39 for P=C=0.90; `null` when a serial filter is active (no client recompute).
- **DUT averaging:** each DUT contributes one point per (condition×frequency) — repeats averaged first; population stats are over DUT averages (so table `n` = #DUTs).
- **Whiskers:** unfiltered = max-inlier (Python `_box_stats`, Tukey fence); with a live Y/serial filter = fence convention (client recompute).
- **`stat_summary` Spec↓** is entered as a positive magnitude (`|Spec↓|`), internally negated.
- **TTL vs TLL** (not spelling variants): **Spec Hi/Lo** = datasheet limit; **TTL↑/↓** (PADB "Total Tolerance Limit", CSV `Upper/Lower TTL (est)`) = what the data supports (mean±k·σ or NP-TI + MU/DEnv budget), summary's `uttl`/`lttl`; **TLL↑/↓** (this team's term) = spec adjusted backward by MU/DEnv/guard, stat_summary's `tll_up`/`tll_lo`. Boxplot/summary's manual override actually overrides **Spec Hi/Lo** ("Spec override" is the accurate name; not yet renamed in code).

---

## Interactive HTML patterns

- **Embed big JS as module-level raw strings** (`_X_JS = r"""..."""`); inject Python data as `var X=...;` constants before the block — never f-string the JS body.
- **Plotly.js in `<head>`** (`_get_plotlyjs()`), never after the plot div (inline `Plotly.newPlot` would run before Plotly is defined).
- **Toggle panels via `style.display`**, not CSS class toggling (class toggling silently fails in Plotly-embedded pages). Stats panels start `style="display:none"`.
- **Fixed trace count per `update()`** — use empty `x:[],y:[]` not conditional omission (`Plotly.react()` matches by index; mismatched counts attach fill bands to the wrong trace).
- **TI/fill bands must be `type:'scatter'`, not `scattergl`** — `fill:'tonexty'` is silently ignored by WebGL.
- **`_COMMON_JS` shared prelude** (in every view): the single source for cross-view rules — `PADB_num`, `PADB_specClass` (the ONLY `>hi/<lo` classifier; side-aware, one-sided fails only on the present side), `PADB_isFail` (derived), `PADB_pct`/`PADB_fence` (the single Tukey fence), and the busy-overlay/spinner helpers. Every Site spec-classifier and fence helper delegates here — pinned by `qa_regressions` so a feature can't land in one view and miss others.
- **Lone points must stay visible in `lines`/`sticks` draw modes** (scatter `buildTraces`, 2026-09-24): a series with a single point draws no line (needs ≥2 pts) and a single measurement is a zero-length stick — both render *nothing* while the row still shows in the data table (e.g. a lone failing DUT in a narrow band → the "plot shows only serial X but the table has others" report). Fix: lines mode uses `lines+markers` when `<2` points; sticks mode uses `lines+markers` when any x has a single value (`mn===mx`). Markers mode was always fine. (Existing built HTML must be rebuilt to get this — traces bake at build time.)
- **`scattergl` markers can *look* like they cross the spec line when zoomed out** — a WebGL float32 + marker-pixel artifact on huge-Y-range pages (phase noise), NOT a data/coordinate bug. Judge pass/fail from the Statistics Table (numeric), not eyeballed markers. Left as WebGL (SVG scatter would make big pods sluggish). Often compounds with the spec-line caveat (points belong to a different measurement's limit).
- **stat_summary mean-marker RED OUTLINE = failing frequency (David 2026-09-28).** The mean marker's **fill** colour is *normality* (green=Normal / orange=Marginal / red=Non-normal), which reads as "pass" (green) to users — but a frequency **fails on its tolerance-interval bound (the red ✕), not its mean**, so a green mean dot can sit within spec on a "Failing only" plot and look like it doesn't belong. Fix: the mean marker now gets a **red outline** (`marker.line` per-point colour/width arrays: `#c00`/2.2 for a failing freq, else white/1) so failing points are unmistakable regardless of the normality fill; the normality legend gained a hollow red-ring **"fails spec (TI)"** swatch. Verified: under Failing-only every plotted mean marker is red-outlined (18/18); plot data still == the grouped table exactly. Pinned by `test_stat_summary_failing_marker_outline`.

---

## Views & interactive features (durable rules)

Full text with the history behind each rule: `docs/dev/views.md` (read the matching paragraph before changing that behaviour). Most controls are duplicated per view (own `localStorage`); fixes generally apply to all six V2 views (`scatter`, `stat_summary`, `boxplot`, `distribution`, `env_coverage`, `summary`) plus `histogram`. **Legacy exclusion boundary:** `distribution()` (V1), `_build_env_summary_html`/`_ENV_SUMMARY_JS`, `stat_boxplot(interactive=False)` are excluded from feature work.

- **Zoom/pan:** every `update()` re-`react()`s; a manual zoom survives via `_liveAxisRange`; `uirevision` does NOT work in this Plotly build. Drag-zoom syncs the frequency boxes and tables.
- **Freq-range rounding:** every programmatic freq setter rounds OUTWARD (`Math.floor/ceil` / `_floor_dec`), never `toFixed` (inward rounding emptied sparse segments). Filtering reads the text box, not the slider.
- **Segment by / Named bands / Auto Zoom Bands:** `getSpecSegments` takes BOTH hi/lo arrays; capture the condition baseline ONCE per stepping run (no compounding across steps); a named-band step scopes the FREQUENCY window only; band owns `lo <= x < hi`, top band keeps its upper edge; zoom bands: a band with < 2 distinct x joins its lower neighbour and the stepped window starts at the band's first data point (Python `padb_bands.auto_bands` == page `PADB_autoBandsJS`; keep equal); a dead basis shows a hint (`PADB_segHint`); offset axes get no bands. Shared refs are `typeof`-guarded so the legacy `distribution()` is untouched.
- **Group by** collapses/pools by any combination; exact for plain per-DUT aggregates, worst-case across constituents for order-stat/normality/NP-TI/spec; deselecting every condition shows nothing.
- **Global Filter (GF):** cross-view, additive, point-precise `(serial, cond, port, temp, freq_label)`, in `localStorage['padb_v2_excluded']`; Inspect mode resets to exclude on every load; a GF matching nothing shows an amber warning; only "Clear global filter" wipes it (Reset never does).
- **Locked filters (cross-view):** a view-agnostic `{dims, freq, passfail}` matched by dimension LABEL, best-effort, only narrowed dims; Serial/Port route to each view's own controls; the badge says "not applied" after any filter change (`PADB_lockMarkUnapplied`) and **stays "applied" after Apply on a slow page (apply flag held until the deferred update has run)**; a verdict (`Test Event Status`) + Passing/Failing combination prompts; "Keep only" writes the exact serial+port population to the GF and Clear removes only what the lock added.
- **Spec lines:** > 3 distinct limit values along x -> step mask (`_isMaskDataset` from the WHOLE dataset); > 3 conflicting flat values -> suppressed with a datasheet note (scatter); `spec_interp` is display only; pass/fail is always per-point vs the row's own limit.
- **Tables:** auto-refresh below 150 conditions else a manual Refresh button (spinner-wrapped); per-point mode + "# fail / n"; per-point detail tables cap at 5000 rows; Site check, auto-filter/workflow and subpopulation advisory are advisory and FENCE-ONLY; boxplot distribution panel is advisory.
- **Cross-view consistency:** the Filter -> Plot -> Table population must be identical (route new controls through the view's single update path); an active-filters chip + persisted display state per view (Reset clears); busy overlay / "Updating plot" chip (`_BUSYUPD_JS`) and the legend control (`_LEGEND_JS`: Right / Below, grows to the legend's measured height; the summary view has its OWN control and hides a legend too tall to fit, with a note).
- **JS in Python raw strings:** write backslash-n as the two characters, never a real newline; syntax-check every page (`new Function(src)` / the QA).

**Quick start (2026-12-07):** `docs/Web_App_Quick_Start.md` is the web-app-first one-pager (linked from README, `docs/README.md`, `GETTING_STARTED.md`); `docs/Quick_Start.md` is the older V1 command-line walkthrough. Update both when the flow changes.
**Dependency chain (2026-12-06, v4.0).** The web app shows how its operations connect: `webapp/static/chain.js` draws Source -> Dataset -> Plots -> Assessment -> Derived -> Publish share (the last three are OPTIONAL: an unbuilt one reads "not run (optional)" in grey, not red), every operation carries `data-chain-reads` / `data-chain-writes` (stage ids `source,dataset,plots,assess,derived,publish`; panels get a Needs/Makes line, buttons a tooltip), pointing at one lights what it reads / makes, and ticking ONE job shows its stage states from read-only `GET /api/chain` (`_chain_state`, disk only, never the network). **A new page operation must be marked and added to `TABLE` in `qa/qa_webapp_chain.py`** (86; 20 mutations).
**Web app (2026-12-02).** `webapp/static/app.js` once lost the head of `const POD_THEAD =` (commit 06ea1ba) so every pod drop threw -- always syntax-check it (`qa_jobs_table` JT-DROP drops a pod on the zone, the body and a heading). A file dropped anywhere is taken as a drop. The Jobs table persists chips/List/Mode/Kind/Find in `localStorage`, so an amber banner (`#jobFilterBanner`, JT-BANNER) names whatever narrows the table. The data folder is `data_dir` in `padb_config.json` (here `C:\temp\data`, not the OneDrive Data folder). **The v3.0 share copy is `...\SG6311A\padb-tools\tools-v3` (a snapshot; `git archive` -> tar -> robocopy /E, never into the production `tools` folder; in PowerShell do not pipe `git archive` into `tar`).**

---

## `histogram` view

CSV-driven value distribution for tests with **no numeric swept x** (switching speed etc. — `~Device Family [T] (1 x 1)`). Reads the Type=80 analytic's own raw-value CSV (Type=70 native histograms emit no per-measurement CSV — keep the Type=80 analytics as the data source). Overlaid per-condition histograms (`barmode:'overlay'`, shared `xbins`, Freedman–Diaconis auto-bins), spec lines, stats (n/mean/median/p95/p99/max/%out-of-spec). Export CSV (per-measurement, filter-respecting, `Out of spec` flag), Pass/Fail filter (`_hIsFail`), in-page Import CSV (`_hApplyImport`), CLI re-plot (`--csv`). Clean exports keep the spec out of the data (carried via `hist_limit_hi/lo`). Cross-site compare overlays per-`(Site×dims)` with a per-combination stats table + Site Population Check. Routed at build time by `_is_non_sweep_x` in `padb_make_v2_job.py` (`views:["histogram"]`); `generate_report` branches on `views==["histogram"]` before `load_scatter`. Shared `_finish_report` does index+publish for both paths.

---

## Large-dataset viewer (parquet + `padb_viewer.py`)

Self-contained HTML cannot hold millions of points; the parquet sidecar (zstd, ~100x smaller) + local `padb_viewer.py` answers server-side filtered, decimated queries. Full text: `docs/dev/viewer.md`.

- **Custom plots == standard plots:** a band/custom view is a `padb_v2` build of a slice; it merges the job's recorded settings (`padb_viewer_job.json`, keys from `padb_jobschema.SCHEMA` minus `VIEWER_JOB_EXCLUDE`) and the view list comes from `padb_viewsel.py` -- never hard-code a view list in the viewer.
- **Engines:** DuckDB default (`--engine pandas` fallback), parity-tested; spec-segment ties -> first in source order. Every filter is ONE `FilterSpec` (`padb_core/filterspec.py`) so a new filter reaches the plot, counts and all band views at once.
- **Overview decimation:** min/max per x bucket; with few occupied buckets the spare budget is spent in stripes (so an 11-x sweep is not drawn as 22 points); extremes always kept.
- **Controls:** Site / Temperature / Serial / Group by are `dd-panel` dropdowns; x window = number boxes + sliders; band editor, limit editor, persistence per dataset (`padb_viewer_state:<parquet>:<rows>`).
- **Pages the viewer serves load Plotly from `/plotly.js`** (not self-contained); Save view inlines it. Band edges `lo <= x < hi`, top band keeps its upper edge. `build_viewer.py` -> `PADB_Viewer.exe` (never commit the binary).

---

## Comprehensive PDF report (`padb_pdf_report.py`)

Opt-in (`build_pdf_report`/`--pdf-report`) multi-view PDF (cover + every view with its table expanded) built at build time by **printing the real self-contained pages via Playwright + bundled Chromium** (headless Edge is dead here). One-time: `py -m pip install playwright pypdf` + `py -m playwright install chromium`. Crash-hardened: fresh page per view, hardened launch args, browser relaunch-on-crash → skip the offending (giant) view. `check_environment()` gates it; failure is non-fatal (`_log_note`, never fails extraction/plot/publish). Filter-aware mode (`--pdf-apply-filter`) runs each view's auto-filter workflow first (cleaned population); scatter/distribution stay the full cloud; cover gets "as collected" + "filtering applied" sections. On-demand from already-built results; site scope (`--pdf-filter-site`). Webapp has a "Build PDF report" checkbox + on-demand button. Index links + `_publish` copies `*_report.pdf`. **The same `scripts/build_help_pdfs.py` Playwright approach builds the doc PDFs** (GETTING_STARTED, Interactive_Plots_User_Guide, PADB_Tools_Guide, CHANGELOG); those PDFs are git-ignored local artifacts carried to the share via robocopy. **TODO:** a "protocol error" (CDP drop) can still surface on a ~46 MB compare page's `page.pdf()` — make it catch/skip like a renderer crash and gate per-view print by the size threshold.

---

## Web app (`webapp/padb_web.py`)

**Interface mode (2026-12-21):** `padb_interface.py` + the header **Data sources** selector (`interface_mode` in `padb_config.json`: `both` default / `padb_r` / `padbloader`). The page hides the off source (`data-source` tags + one CSS rule) AND the server refuses its operations (403; table `SOURCE_OF`) -- a new operation of one source must be added to that table and tagged. Mode `both` is byte-identical to the old page. `PADB_INTERFACE_MODE` overrides (the QA gate pins `both`); pinned by `qa_webapp_interface`.

Local Flask on 127.0.0.1:5000. Full text (job editor, bands editor, job lists, loopback guard, subprocess lifetime): `docs/dev/webapp.md`.

- **Run model:** one background worker + `queue.Queue` is the serialization point; `kind` = run / plot / assess; an interactive `*_run_job.json` auto-chains its `*_v2_job.json` siblings; publish is opt-in per run (default `--no-publish`).
- **Subprocess lifetime:** `_stream()` tails a temp file (not a PIPE) with `PYTHONUNBUFFERED=1`; a restart does not kill a running job.
- **Editing:** only `*_job.json` directly in `DATA_DIR`; save refused (409) while the job is queued/running; timestamped `.bak_*` backup first; atomic write; files must be BOM-free UTF-8.
- **Loopback guard:** `_loopback_guard` refuses non-loopback Host and cross-origin state-changing requests; **do not add CORS headers; do not bind beyond 127.0.0.1.**
- **Gotchas:** after a code update restart `webapp\Start_web.bat` and Ctrl+F5 (templates/JS reload from disk, `padb_web.py` does not); `static/app.js` once lost the head of `const POD_THEAD =` -- always syntax-check it (`qa_jobs_table` JT-DROP); a new page operation must be marked `data-chain-reads/writes` and added to `TABLE` in `qa/qa_webapp_chain.py`.

---

## Scheduler (`padb_scheduler.py`)

tkinter GUI over `schtasks` for `*_job.json` in the Data dir. Weekly/Daily, runs as the current user (network paths accessible), task name `PADB_{stem}`, orphan detection. `Start_web.bat` double-click-launches the webapp (frees port 5000 first).

---

## Common gotchas

- **rc 0 but no CSV / no data** → add `"TestRun_RunStatus":"{All}"` to `subex` (pods default to passing-only). A tens-of-seconds run with native PNG/PDF but 0 CSV → `force_output_csv` (analytic has CSV output disabled), not a date-range issue.
- **CSV not found after a run** → check `results/padb/` for a slightly-different name; switch `csv`→`csv_file`.
- **Clock spurs env CSV** is placed manually in `clockspurs_results/padb/` and referenced via `csv_file` (its SummaryPlot writes no CSV) — a pod limitation, expected.
- **de_summary/summary_plot serial filter:** de_summary (Type=60) is pre-aggregated — no per-DUT rows, no serial filter. V2 `summary` (`render_summary`, Type=80) has no serial *dropdown* but embeds `dut_vals`/`dut_info` so GF exclusions affect its numbers. V1 `summary_plot` re-adds a serial-like key to `cond_keys` when it has 2+ values.
- **Non-ASCII in `print()`** → `UnicodeEncodeError` (cp1252). ASCII only in status/error text.
- **A second numeric swept dimension** (a pod repeating a sweep at N amplitudes) is silently pooled — no way to isolate it yet (open question below).

---

## QA toolchain — see `qa/QA_GUIDE.md`

`qa/QA_GUIDE.md` is the guide. **Fast loop:** `py qa/qa_changed.py` (only the suites the changed files can affect; `--list` shows the plan; an unmapped file says run the full gate). **Before shipping:** `py qa/qa_selfcheck.py` (baseline-delta GREEN/RED/AMBER vs `qa/qa_baseline.json`), `py qa/known_good.py` (Bulleit gate; the base side is cached in `qa/.kg_cache`), `py qa/scorecard.py record`. **Gate tiers (2026-12-18):** `py qa/qa_selfcheck.py --tier fast --record` (every suite not classed slow in `qa/gate_tiers.json`, plus any slow suite `qa_changed` maps to the changed files; an UNMAPPED changed file runs everything) + `py qa/known_good.py --record` block a ship; `py qa/qa_selfcheck.py --record` (full tier, the default) is the overnight run (`scripts/overnight_gate.ps1`; the scheduled task is NOT registered -- `scripts/register_overnight_gate.ps1` is a dry run unless given `-Register`). `py qa/ship_check.py` says whether the tree about to be committed is the tree the gates passed on (a fingerprint; an edit after the gate fails it) and shows the last overnight result. Reclassify with `py qa/gate_tiers.py --from-ledger --threshold 120` after a full run on a quiet machine. A suite with no summary line is rerun once (browser load flakes); a suite that fails twice stays RED. **Master audit (on demand):** `py qa/master_audit.py` -- slow whole-surface audit on synthetic + real Harmonics data; in no tier, refuses unless the ledger holds a GREEN gate for this exact tree (see QA_GUIDE). **Web app audit (on demand, 2026-12-21):** `py qa/webapp_audit.py` -- every route/field/control derived from the app, synthetic data, PADB-R.exe never launched, same GREEN-gate guard; **a new route, request field or control needs an audit case** (`qa_webapp_audit` fails the gate for a route/field with none; the control check runs only in the audit). **Reference data (2026-12-20):** the gate and the audits read the per-user registry `padb_reference_data.json` (`padb_refdata.py`; web app **Reference data** panel; none registered = built-in lists, unchanged); `qa/qa_audit_smoke.py` runs a slice of the master audit in the fast tier. Full text (suite descriptions + the durable cross-view rules): `docs/dev/qa.md`.

- **QA must have teeth:** prove a check FAILS on a broken version (mutation); update `qa/qa_baseline.json` when adding pins. Do not edit `padb_plots.py` while a mutation run is going (it seds and restores the file).
- **Blank/absent condition dimension = not applicable = no constraint**, never excluded (a dim one site leaves null must not drop that site).
- **Pass/fail filter is point-granular in every view**; Failing == exact complement of Passing; with no spec basis anywhere the filter stays enabled and an amber note points at the Spec override.
- Browser tiers honest-exit 3 when no browser is available (environment, not a gap). Add new suites to `qa/qa_selfcheck.py` + the baseline + the map in `qa/qa_changed.py`.

---

## Open questions / future work

- **Selectable x-axis / secondary numeric dimension** — a pod with a genuine second swept numeric column can't expose it (full selectable x-axis = big rework; or expose as a filter dimension). Revisit when it recurs.
- **Intelligent test-point reduction** (scoped, gated on a loadable per-instrument-family **band-edge config** — JSON keyed by family, resolved config-style, hard-preserving hardware band breaks). Importance-weighted keep (band breaks / spec transitions / fails+outliers / local extremes), condition-aware with floors, display-vs-stats split (never silently thin the stats path). Complementary to the parquet viewer. See `project_testpoint_reduction` memory.
- **PDF report CDP "protocol error"** on a ~46 MB compare page (see PDF report section).

---

## Dev-environment gotcha: Claude desktop won't launch ("Another program is currently using this file")

Claude desktop is an MSIX package that auto-updates overnight; the update can't swap the package while a process still holds it, so it parks a **deferred registration** (AppXDeployment event 658→419/`0x80073D02`) and the next launch fails. The real persistent blocker is **`CoworkVMService`** (DisplayName "Claude"): a LocalSystem Auto service whose binary is *inside* the package folder — it survives closing the GUI and isn't named `claude.exe`, so Task Manager / `Get-Process claude` miss it (why a reboot seemed like the only fix). Its ACL grants Authenticated Users `SERVICE_STOP` (no admin needed). **Fix without rebooting:** run `scripts/fix_claude_launch.ps1` from a **plain PowerShell window** (not a terminal inside Claude — it stops that service and reaps the terminal's host): it stops `CoworkVMService`, reaps `claude`/`cowork-svc`, and forces the parked registration via `Add-AppxPackage -RegisterByFamilyName -MainPackage Claude_pzs8sxrjxfjjc`. If it still fails, sign out of Windows and back in. **Prevent:** quit from the tray (right-click → Quit), not the window X. (Unrelated to the webapp stdout-pipe fix; neither is a Job Object cascade.)
