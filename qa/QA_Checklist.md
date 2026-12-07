# PADB Tools — Manual Browser QA Checklist

Use this checklist after running `qa_padb.py` to verify the generated HTML plots
visually and interactively. Open each file directly in a browser (no server needed).

Test data: `SG6311A_Harmonics_*` in the harmonics V2 results folder.

---

## Automated QA

Run first:
```
python "C:\apps\padb\tools\qa_padb.py" --keep
```
- [ ] All checks PASS
- [ ] `qa_output/` folder contains 6+ HTML files

---

## Parquet viewer (`padb_viewer.py` / `PADB_Viewer.exe`) -- manual spot check

Automated: `py qa_viewer_ui.py`, `py qa_viewer_scale.py`, `py qa_limits.py` (all in `qa_selfcheck.py`). Before handing a new exe to users, eyeball once on a real results folder:

- [ ] Start it on a results folder: the header shows the file, row count and engine (**duckdb**), and the plot draws.
- [ ] The **Conditions:** row shows one dropdown button per condition; open one, untick a value -- the badge shows `1/2`, the count drops, and the same box is unticked in the full list under **Conditions**; tick it in the list and the row clears.
- [ ] Untick a **Condition** value -- the status line's point count drops; untick Site/Temp -- the plot updates without pressing Update.
- [ ] **Group by** a condition -- one colour per value, legend count matches; hover shows serial + conditions.
- [ ] **Segment step** Next/Prev through *Named bands* -- the window and the plot follow each step; **Edit bands**: change a band edge, **Apply** -- the band button counts and the stepper follow, the band file on disk changed; an invalid edit (min above max) is refused with a message and nothing changes.
- [ ] **Edit limits**: add a range with an upper limit, **Apply** -- the amber *limit overrides ACTIVE* flag appears, Failing total changes, **Show limits** draws the override; open a **Stat Summary** band view -- it uses the override; **Clear all** -- everything returns to the data's own limits.
- [ ] Reload the page -- window, filters, Group by and the segment position come back; **Reset all** returns the defaults.
- [ ] A very large window on a big dataset returns the **"Band too large"** card, not a hang.

---

## Pre-flight CSV check (before building V2 plots)

Run `padb_csv_check.py` against the extracted Scatter CSV **before** trusting any of the V2 HTML below — it catches orphaned numeric columns, inverted spec rows, and high-cardinality Group data as a fast command-line check rather than a confusing plot:
```
python "C:\apps\padb\tools\padb_csv_check.py" path\to\Scatter.csv
```
- [ ] Exit code 0 (no WARN/FAIL) — or any WARN/FAIL is understood and expected for this pod
- [ ] Grouping-item presence check confirms Serial/Port/Limit are found; if Segment-by Spec/Uncertainty will be used, confirms those are found too

---

## `SG6311A_Harmonics_stat_summary.html`

### On load
- [ ] Plot renders without console errors (F12 → Console)
- [ ] 4 coloured traces visible (2 harmonics × 2 ports)
- [ ] Mean line and TI band visible for each trace
- [ ] Spec limit lines (horizontal dashed) present if limits exist in data

### Condition filter
- [ ] Uncheck one harmonic → those traces disappear
- [ ] Re-check → traces return
- [ ] All/none buttons work

### Serial filter
- [ ] Serial filter panel visible with 9 DUT checkboxes
- [ ] Uncheck 1 DUT → statistics table n count drops by 1
- [ ] Mean shifts slightly (other DUT values)
- [ ] Re-check → stats return to original

### Show points
- [ ] "Show points" checkbox appears in filter bar
- [ ] Check it → small dots appear overlaid on each trace
- [ ] Dots match the trace colour
- [ ] Uncheck one serial → those dots turn grey (not hidden)
- [ ] Hover over a dot → shows serial number and value

### Frequency sliders
- [ ] Drag min slider right → X axis zooms in from left
- [ ] Arrow keys step the slider one frequency point at a time

### Log X
- [ ] Toggle log X → X axis switches to log scale
- [ ] Toggle back → returns to linear

### Autoscale Y
- [ ] After zooming/filtering the X axis, "Autoscale Y" rescales the Y axis to fit the visible data without changing the frequency zoom

### Statistics table
- [ ] Click "Statistics Table" → table expands below plot
- [ ] Per-condition, per-frequency: n, mean, σ, NP TI bounds, outliers visible
- [ ] Click "Statistics Table" again → table collapses
- [ ] (fixed 2026-08-30) On a pod with no spec at all and `spec_direction` unset/auto: "Spec Spt" and "Margin" columns show BOTH `↓lo / ↑hi` values, matching what the plot itself already shows — not silently defaulting to the upper value only

### CSV export
- [ ] Click CSV button → file downloads
- [ ] Open CSV — rows have condition, frequency, mean, TI bounds

### Group by
- [ ] "Group by" dropdown present — selecting a single dimension (e.g. SpurType) collapses the condition list to that dimension's distinct values
- [ ] Mean/std/quantiles/outliers update to the pooled values; Shapiro normality dot renders as "Non-normal" (red) for pooled groups, not a real Shapiro result
- [ ] Switching back to "Condition" (the default) restores the original per-condition traces

### Segment by
- [ ] "Segment by: Spec / Limit / Uncertainty" selector present **only if the dataset has a frequency-varying Spec/Limit/Uncertainty** (whole control is omitted for a flat-spec dataset, as of 2026-08-21); when present, Prev/Next buttons jump the frequency range to each contiguous spec band
- [ ] Selecting "Spec" or "Uncertainty" shows zero segments (Prev/Next hidden) if the pod's extraction didn't include those as grouping items — expected, not a bug
- [ ] Segment boundaries respect the current condition/serial/Group-by selection

### Help panel
- [ ] ⓘ Help button opens a panel explaining Filter/Group by/Segment by
- [ ] If the data has inverted Upper/Lower Limit or Spec rows, the panel names which filter-dimension value they're concentrated in

---

## `SG6311A_Harmonics_boxplot.html`

### On load
- [ ] Box plots render for each harmonic × port condition
- [ ] Each temperature shown in a different colour/group
- [ ] Outlier points visible where applicable
- [ ] (fixed 2026-08-30) Narrow the condition filter, reload the page fresh (not just re-run `update()`) → the *initial* render already reflects the narrowed selection, not the full unfiltered set

### Temperature filter
- [ ] Uncheck a temperature → those boxes disappear
- [ ] Re-check → boxes return

### Condition filter (outer)
- [ ] Longform condition list visible (all 14 conditions as checkboxes)
- [ ] Uncheck one condition → that column of boxes disappears
- [ ] Uncheck **every** condition → plot shows nothing (not everything) — regression check for a real bug fixed 2026-08-20 where deselecting all conditions silently fell back to showing all of them

### Group by
- [ ] "Group by" selector present (Condition / Temperature Step / Port / Serial Number / any condition dimension) — defaults to Condition unless the pod has 150+ raw conditions, in which case it defaults to Serial Number
- [ ] With Group by set to **Serial Number** or **Port**, the condition-dimension checkboxes above still work — unchecking a condition narrows the plot and Statistics Table in this mode too, and unchecking every condition shows nothing here as well (regression check for a real bug fixed 2026-08-21 where Group-by-Serial/Port ignored the condition filter entirely)

### Harmonic / Port inner filter
- [ ] Harmonic dropdown selects all or subset of harmonics by checking/unchecking longform rows
- [ ] Port inner filter works similarly

### Serial filter
- [ ] Serial filter panel present
- [ ] Uncheck a DUT → box stats recompute (whiskers may shift)

### Show points
- [ ] "Show points" checkbox in filter bar
- [ ] Check it → individual measurement dots appear on each box
- [ ] Outlier dots remain as open circles, filled dots for inliers
- [ ] Uncheck a serial → those DUT's dots change colour

### Y-range filter
- [ ] "Passing only" radio → boxes outside spec disappear
- [ ] "Upper limit" radio (shown only when TLL display is Upper/Both) → number input appears; entering a value removes raw samples above it before recomputing Q1/Q2/Q3/whiskers
- [ ] "Lower limit" radio (shown only when TLL display is Lower/Both) → same, removes samples below the entered value
- [ ] "All data" → returns to full range
- [ ] TLL display selector (Both/Upper only/Lower only) present only when the CSV has no `Upper_Limit`/`Lower_Limit` at all — switching it hides/shows the Upper limit / Lower limit radios accordingly, and falls back to "All data" if the currently-selected radio becomes hidden
- [ ] (added 2026-08-30) On a pod with no spec at all and no TLL override typed: select "Passing only" → an orange note appears next to the radio saying there's nothing to compare against, and the data is genuinely unchanged. Type a value into either TLL override field → note disappears (or narrows to name only the still-missing side), and the filter now actually trims data.

### Statistics table and CSV
- [ ] Statistics table toggles (same as stat_summary)
- [ ] CSV download works

### Segment by
- [ ] "Segment by: Spec / Limit / Uncertainty" selector present **only if the dataset actually has a frequency-varying Spec/Limit/Uncertainty** (as of 2026-08-21, the whole control is omitted, not just Prev/Next, for a flat/constant-spec dataset — check both a staircase-spec pod and a flat-spec one if available); when present, Prev/Next jumps the frequency range to each contiguous spec band
- [ ] Stepping Prev/Next actually moves the **frequency (x) axis** to the new band, not just the spec lines — including after a manual zoom (fixed 2026-09-02, was stat_summary-specific)

### Global Filter (GF) buttons
- [ ] "Set filter as GF" / "Set outliers as GF" / "Set delta outliers as GF" each **add** to the existing GF rather than replacing it (set GF twice from different selections, confirm both sets of exclusions remain)
- [ ] "Set outliers as GF" checks outliers at **each currently-selected Temperature checkbox independently**, not Room-only — with all temps checked, confirm the resulting GF includes outliers from non-Room temps too; narrow to just Room first to get Room-only outliers
- [ ] "Clear global filter" empties it
- [ ] "Export GF CSV" downloads a CSV with `Serial,Condition,Temperature,Start_Freq,Stop_Freq,N_Points` columns
- [ ] "Import GF CSV" on a previously-exported file re-merges (adds to) the current GF without erroring
- [ ] "Copy PADB Filter" is a **three-mode dropdown** (Plot view / Global Filter only / Plot + GF); each copies a real PADB-syntax expression to the clipboard (`'Field' = "value"` / `!=` / `IN {...}` / `NOT ( ... )`, `'Serial Number'` unprefixed and all other fields prefixed)
- [ ] "Global Filter only" reproduces the GF's **full captured scope** (harmonic/condition + frequency range + serials), not just a bare `'Serial Number' NOT IN {...}`

### Global Filter (GF) display mode
- [ ] On page load the GF is always in **Exclude** mode (not stuck in "Inspect"/Focus from a prior page); toggling to Inspect shows only the excluded points and displays an amber "⚠ INSPECT MODE" banner above the plot

### Help panel
- [ ] ⓘ Help button opens a panel explaining Filter/Segment by/GF
- [ ] Inverted Upper/Lower Limit or Spec rows (if present) are named by filter-dimension value

---

## `SG6311A_Harmonics_distribution.html`

### On load
- [ ] Delta (relative) mode: plot renders immediately with KDE curves — **no blank page on first load**
- [ ] KDE curves visible for non-Room temperatures in default delta-from-Room mode
- [ ] Spur type badge shows correct count (e.g. "24/24" if all selected, blank if all selected)
- [ ] Chart area has fixed height — delta summary table below is always visible without scrolling

### Mode toggle
- [ ] Toggle from Delta to Absolute → KDE curves update to absolute values
- [ ] Toggle back → returns to delta

### Spur type filter
- [ ] Spur type filter button shows badge when subset selected (e.g. "5/24")
- [ ] Uncheck spurs → only selected spur KDE curves shown in chart
- [ ] "Select all" / "Clear" buttons work; badge updates immediately

### Serial / port filter
- [ ] Uncheck serials → curves recompute with fewer DUTs
- [ ] Badge on serial filter button updates to show count

### Delta summary table
- [ ] Table renders below the chart with per-spur-type delta statistics
- [ ] Table remains visible when chart is present (does not toggle in/out)

### State persistence
- [ ] Adjust filters and frequency range, reload page → filters and range are restored
- [ ] Temperature selections persist across page loads (shared with other plots via `temp_*` key)
- [ ] If all spur types were previously saved as deselected, they are all restored to checked on load

### Segment by
- [ ] "Segment by: Spec / Limit / Uncertainty" selector present **only if the dataset has a frequency-varying Spec/Limit/Uncertainty** (whole control is omitted for a flat-spec dataset, as of 2026-08-21); when present, Prev/Next jumps the frequency range to each contiguous spec band (no "Group by" equivalent exists for this view)

### Help panel
- [ ] ⓘ Help button opens a panel explaining Filter/Segment by

---

## `SG6311A_Harmonics_env_coverage.html` (V2)

### On load
- [ ] UDE/LDE shaded bands render for each condition (coloured, filled, symmetric about zero)
- [ ] Room TI dashed bands visible where room data exists
- [ ] Y-axis scales to the UDE/LDE data range — NOT to TTU/TTL (which may be at large negative dBm values)
- [ ] No console errors (F12)

### P / C / MU controls
- [ ] Adjust P_env slider → UDE/LDE bands widen/narrow
- [ ] Adjust P_room slider → Room TI band changes
- [ ] Enter MU value → when Spec override is set, TTU/TTL lines move by the MU amount
- [ ] Statistics table (if open) updates on every control change

### Spec override inputs
- [ ] Enter a Spec hi value → TTU dotted line appears on the plot
- [ ] Enter a Spec lo value → TTL dotted line appears on the plot
- [ ] TTU/TTL lines do NOT cause Y-axis to rescale (they may extend off the visible area)
- [ ] Clear overrides → TTU/TTL disappear

### Serial / port / temperature filter
- [ ] Serial filter (if >1 DUT): uncheck a serial → UDE/LDE bands recompute
- [ ] Temperature filter: uncheck a temp → that condition's contribution removed from ΔEnv stats
- [ ] Frequency sliders narrow the X range
- [ ] (fixed 2026-08-30) Drag-zoom on the plot → frequency slider/textboxes update to match, and the Statistics Table (if open) narrows to the zoomed range too, not just the plot viewport. Double-click / "Reset axes" → slider returns to the full range.

### Statistics table
- [ ] Click Statistics button → table appears below plot with UDE, LDE, TTU, TTL, Room μ, n columns
- [ ] Rows with TTL below spec or TTU above spec highlighted red
- [ ] CSV export downloads correctly

### Group by
- [ ] "Group by" dropdown collapses conditions to a single dimension; UDE/LDE/TTU/TTL recompute exactly (fully exact, not approximated, since `computeStats()` reruns from pooled raw per-DUT data)
- [ ] "Show excluded" has no visible effect while Group by is active (expected — it compares by object identity, meaningless for pooled conditions)

### Segment by
- [ ] "Segment by: Spec / Limit / Uncertainty" selector present **only if the dataset has a frequency-varying Spec/Limit/Uncertainty** (whole control is omitted for a flat-spec dataset, as of 2026-08-21); when present, Prev/Next jumps the frequency range to each contiguous spec band, respecting the current Group-by selection

### Room/ΔEnv shared population (2026-08-08)
- [ ] Deselect one DUT via the Serial filter → Room `n` and ΔEnv `n` drop together (both, not just ΔEnv)
- [ ] Selecting a single Port does NOT shrink either Room `n` or ΔEnv `n` (port stays excluded from the population on purpose)

### Help panel
- [ ] ⓘ Help button opens a panel explaining Filter/Group by/Segment by

---

## `SG6311A_Harmonics_summary.html` (V2)

### On load
- [ ] Shaded min/max bands and mean lines render for multiple conditions
- [ ] Legend shows condition names
- [ ] No serial number filter present (by design — data is pre-aggregated per condition)

### Condition filter (HarmonicNumber, Port)
- [ ] HarmonicNumber dropdown present — deselecting a harmonic hides those bands
- [ ] Port dropdown present — deselecting RF1 hides RF1 bands

### Show excluded
- [ ] "Show excluded" checkbox present
- [ ] Deselect a harmonic, check "Show excluded" → excluded bands appear dim grey behind selected

### TLL display and Data filter (added 2026-08-04)
- [ ] TLL display selector (Both/Upper only/Lower only) present only when the CSV has no `Upper_Limit`/`Lower_Limit` at all — if the pod has a real spec limit, this selector should be **absent** and the correct side should already be drawn
- [ ] Switching TLL display to "Lower only" → the upper TTL band disappears, lower TTL band appears; Results Table columns switch to TTL↓/Spec Lo/Margin↓; Data filter's "Upper limit" radio disappears and "Lower limit" appears
- [ ] Switching to "Both" → both TTL bands and both sets of table columns appear; both Upper limit and Lower limit radios are available
- [ ] "Passing only" label text matches direction (`TTL ≤ Spec` for Upper, `TTL ≥ Spec` for Lower, `TTL vs Spec` for Both)
- [ ] "Upper limit" filter hides conditions whose max data exceeds the entered value; "Lower limit" hides conditions whose min data falls below it
- [ ] CSV export column set matches the Results Table's current column set

### Global filter (GF) integration
- [ ] If GF is set in boxplot, GF badge appears in summary filter bar
- [ ] In Exclude mode: conditions with GF-flagged DUTs are dimmed/removed
- [ ] In Focus/Inspect mode: only conditions with GF-flagged DUTs are shown
- [ ] Disabling the GF checkbox restores all conditions

### Reset
- [ ] Reset / reset-filters button returns all filters to default

### Group by
- [ ] "Group by" dropdown collapses conditions to a single dimension; mean/min/max are exact (pooled), NP TI (`uttl`/`lttl`) and spec are worst-case across constituent conditions
- [ ] "Show excluded" has no visible effect while Group by is active (expected)

### Segment by
- [ ] "Segment by: Spec / Limit / Uncertainty" selector present **only if the dataset has a frequency-varying Spec/Limit/Uncertainty** (whole control is omitted for a flat-spec dataset, as of 2026-08-21); when present, Prev/Next jumps the frequency range to each contiguous spec band, respecting the current Group-by selection

### Help panel
- [ ] ⓘ Help button opens a panel explaining Filter/Group by/Segment by

---

## Global exclusion filter — cross-plot integration

The boxplot writes excluded DUT+condition keys to `localStorage['padb_v2_excluded']`. Stat_summary, distribution, and summary must all react automatically (via the `storage` event).

**Setup:** Open the boxplot and exclude one or two DUTs by right-clicking outlier points or using the serial filter.

### Stat_summary reaction
- [ ] Orange badge "N globally excl." appears in the stat_summary filter bar (after opening it in the same browser)
- [ ] Mean and TI bounds visibly shift (fewer DUTs included)
- [ ] If "Show points" is on, excluded DUT dots appear in orange-red (not grey or hidden)
- [ ] Badge disappears if exclusions are cleared in the boxplot

### Distribution reaction
- [ ] Orange badge "N globally excl." appears in the distribution filter bar
- [ ] KDE curves recompute — excluded DUTs no longer contribute to the histograms
- [ ] Badge disappears when exclusions are cleared

### Summary reaction
- [ ] Orange badge "N globally excl." appears in the summary filter bar
- [ ] Min/max shaded bands recompute — excluded DUTs' extreme values may vanish
- [ ] Badge disappears when exclusions are cleared

### Persistence
- [ ] Close and reopen stat_summary in a new tab — the badge should still appear (localStorage is persistent)
- [ ] Clear localStorage (`localStorage.removeItem('padb_v2_excluded')` in console) → all badges disappear and all plots restore full data

---

## Cross-plot regression check

After generating a new build, compare the following values against a known-good run:

| Plot | Check |
|---|---|
| stat_summary | Mean at the lowest frequency for each condition |
| stat_summary | TI bounds at the highest frequency |
| boxplot | Q1, Q2, Q3 for Room temp, HarmonicNumber:2, RF1 |
| distribution | KDE peak location for Room condition |
| summary | Max value across all DUTs at mid-frequency |

Record these in a spreadsheet or use `qa_padb.py` which asserts the stat_summary mean automatically.

---

## Cross-Site Comparison (`compare_csv` boxplot/stat_summary/summary pages only)

Applies to a boxplot, `stat_summary`, or `summary` page built from a `compare_csv` job (`"Site"` appears as a real `COND_DIMS` entry) — the Site Population Check reached `stat_summary` and `summary` on 2026-08-19/21, not just boxplot. Skip this section entirely for `env_coverage`/`distribution` pages or a normal single-site page.

### Coverage-gap banner
- [ ] An amber banner appears near the top, above the plot, without needing to click anything
- [ ] It lists real gaps only — a spec/limit value the two sites format with different trailing precision (e.g. `-100.00` vs `-100`) must **not** show up as a false gap on both sides at once

### Site Population Check panel
- [ ] "Site Population Check" button appears (only when `primary_site` is set and 2+ sites are present)
- [ ] On `summary`, the panel's own text notes it's comparing each DUT's mean blended *across all temperatures in its condition*, not a single temperature's raw points (this view has no per-temperature breakdown) — don't expect it to line up exactly with boxplot's per-temperature version on the same data
- [ ] Opening it shows a one-line summary count, then three tables: **Per-DUT summary**, **Frequency clusters**, **Per-point detail**
- [ ] Per-DUT summary's "Shared w/ other DUTs" and "Suggested triage" columns are populated for every DUT with at least one outside point
- [ ] Frequency clusters table only lists `(site, temp, freq)` combinations with 2+ distinct DUTs affected — sorted by DUT count descending
- [ ] Changing the live k×IQR control (same input boxplot's own outlier detection uses) and reopening the panel changes the fence bounds and verdicts accordingly
- [ ] Toggling condition/serial/port/temperature filters and reopening the panel reflects the new selection
- [ ] Narrowing the frequency range (drag-zoom or the min/max number inputs) and reopening the panel scopes all three tables to that window, with a note in the summary line; resetting to the full range removes the note and restores the full-dataset counts

---

## Zoom bands, Full range and Autoscale (all six frequency views; added 2026-12-02)

Automated: `qa_truth` TR-ZOOM / TR-AUTOSC / TR-SEGHOVER. Eyeball once on any scatter / box plot page with a wide frequency sweep:

- [ ] **Segment by** offers **Auto Zoom Bands (this plot only)**; one button per band appears, labelled as this plot only. Not offered on an *offset* axis or with fewer than 8 distinct x values.
- [ ] Click a zoom band: the plot, the frequency boxes and the table all show just that window (a point exactly on a band's upper edge belongs to the NEXT band; the top band keeps its upper edge).
- [ ] Inside a band press **Re-split from what is shown**: new sub-bands cover only that window. Tick **Failing only**, re-split: the bands are built from the failing points' x values.
- [ ] **Full range** returns to the whole data and clears the frequency window -- including on the **box plot**.
- [ ] Filter (e.g. one serial), then the plot's modebar **Autoscale**: the axes fit the filtered data and the frequency filter is **kept**. Modebar **Reset axes** goes back to everything.
- [ ] Drag-zoom a box, then **Full range**: the data returns, the tables follow.
- [ ] **Summary:** hover the segment label (the "upper / lower" text) -- a tooltip explains what the values are.

## Histogram view -- tests with no swept x (added 2026-12-02)

Automated: `qa/qa_histogram.py` (per-row limits, failing units, serial hover; mutation-proved). Eyeball on a real no-sweep result (RF-detector pod `RDC_RF_Detectors`, switching speed):

- [ ] The page title line says "limits differ by condition" when each condition has its own limit, and shows no single red limit line.
- [ ] **Spec: Fail only** shows ONLY measurements that really fail their own limit (compare a few against the CSV). It must not show a whole detector/condition whose values are fine for its own limit.
- [ ] The **failing-units panel** lists every failing serial with failing / measured counts and the failing condition(s); with nothing failing it says "No failing measurements".
- [ ] Hover a bar: serial list with repeat counts, **FAIL** on failing units, "+N more" past 12. Change a filter or the bins slider: the hover follows.
- [ ] **Statistics** table: per-condition `% out-of-spec` matches the panel; **Export CSV** has `Upper limit` / `Lower limit` columns and `Out of spec` Y only for the failing rows.
- [ ] The pod used `TestRun_RunStatus = {All}` (otherwise failing runs were never extracted).

## Web app (added 2026-12-02)

Automated: `qa_jobs_table` (JT-DROP, JT-BANNER) and `qa_webapp`. After a code update restart `Start_web.bat`, then Ctrl+F5.

- [ ] Drop a `.pod` **on the dashed box**, then again **anywhere else on the page** (header, empty space): both list the pod's analytics and show the Generate section. A failed upload shows an alert.
- [ ] Switch a quick-filter chip on (e.g. **Failed**): an amber banner appears naming it with "showing N of M jobs". Add text in **Find**: the banner names both. Reload: the banner is still there.
- [ ] **Show all jobs** clears chips, Find, List, Mode and Kind; the banner disappears and every job is listed.
- [ ] The data folder shown by `/api/config` / the jobs list is the one you expect (`data_dir` in `padb_config.json`).

## Spec assessment (added 2026-12-03)

Automated: `qa_assess_stage0`-`6`, `7a`-`7g`, `qa_assess_stage7f3`, `qa_assess_normality`, `qa_assess_normality_page`, `qa_gondor_convert`, `qa_gondor_record`, `qa_webapp_assess_tools`, `qa_webapp_chain` (engine, report, sanity, sample size, capability, suggester, drift, evidence, bundle, reduction link, watcher tag, cross-site, normality, web app). Eyeball on a real padbloader dataset; restart `Start_web.bat` first after a code update.

- [ ] Web app **3b. Spec assessment** lists your plot jobs (not run jobs). **Create assessment job** writes `<stem>_assess_job.json` in the Data folder and says so; creating it again says it kept the existing one; **Overwrite** rewrites it.
- [ ] **Kind = Assessments** shows it; **Run Selected** builds `<stem>_assess_results\<stem>_assess.html`; the Results link opens that page. No PADB-R window appears.
- [ ] In the report: the `datasheet` scenario's yield per slice agrees with a spot check against the scatter page (a unit with one failing point fails that slice). A slice with fewer units than the minimum is greyed "inconclusive" with no recommendation.
- [ ] Change the spec in a scenario: yield changes at once, the basis line names the exact limit and uncertainty in force. Reload: the scenario and your approvals are still there; **Reset** clears them.
- [ ] Approve a removal: the cleaned yield updates and the sanity panel shows where it lands (station / date / band) and any slice whose verdict flips.
- [ ] **Download decisions.json** into the results folder, `py padb_assess_apply.py <job> --dry-run` names the same units, then the real run writes `*_cleaned.parquet`; `--verify` says OK. The plot job's own results are unchanged.
- [ ] Sample-size panel: zero-failure n is 22 at 0.90 / 0.90; the limiting slice is the one with the most units still needed.
- [ ] Drift and stability: on data with run dates on several days, pick a slice and check the trend direction by eye (plot the units' worst margins against date); a slice whose failing units all share one station names that station and its "k of K units fail"; one date -> "not testable"; the head line's "flags by chance" is 5 % of the tests run; approving a removal leaves the section unchanged.
- [ ] Purpose profiles: with `"purpose": "NPI"` the Workflow panel is above Scenario, steps link to their sections, ticks survive a reload, the status lines change when you edit the spec; without a purpose there is no panel.
- [ ] Gondor evidence: with no evidence file the section lists every flagged unit as "still to look up" with a `gondor_named.py` command; with a file the facts appear on the right rows (case of the serial does not matter); editing the upper spec far out empties the list; a fact containing `<b>` shows as text; the recommendations and decisions are the same with and without the file.
- [ ] Spec suggestion: pick one slice and check by hand (sort the units' worst margins, take the k-th largest for the k the table states; the tightest shift is minus that margin); a guard of 0.3 moves the suggested spec outward by 0.3 before rounding; a step of 0.5 gives an outer multiple of 0.5; a slice with too few units says "more units, not a different spec"; the typed guard and step survive a reload and Reset clears them.
- [ ] Process capability: spot-check one slice by hand (mean and standard deviation of the units' worst margins, Cpk = mean / (3 sd)); a slice where all units have the same worst margin says "no spread", not a number; typing a larger target turns "capable" into "not demonstrated" / "below target"; the target survives a reload and Reset clears it.

### Gondor record files (added 2026-12-04)

- [ ] `py padb_gondor_evidence.py <run-history csv> --out ev.json`: a `--record` CSV with a `<stem>_failures.csv` beside it is picked up without being named (the output says which files it read); `--no-failures` ignores the failures file.
- [ ] Open the failing-sub-test line for one unit in `ev.json` and check it against the failures CSV by hand: sub-test name, "failed in X of N data sets", worst margin and its date, and whether it is still failing in the latest run.
- [ ] A unit with aborted runs, a datapoint-count change, or failures only in one temperature band shows exactly those facts and no others; re-running with `--merge` replaces only the facts whose source starts `gondor-history:` or `gondor-record:` and leaves any hand-added fact.

### Sign-off bundle and reduction link (added 2026-12-04)

- [ ] `py padb_assess_bundle.py <job>` writes `<results>\<stem>_signoff_<stamp>` holding the job, scenarios, decisions, report, `yield_tables.csv`, SIGNOFF.txt, summary.html and `manifest.json`; with the cleaned parquet applied it also holds the cleaned file and its record. READY is printed only with no warnings.
- [ ] Leave one removal unapproved (or do not build the report): the bundle prints the warning and says NOT READY; `--strict` refuses and writes nothing. Run it again without `--force`: it refuses to overwrite.
- [ ] `yield_tables.csv`: spot-check one slice's units and yield against the report's table for the same scenario; the "change vs first scenario" column is blank for the first scenario.
- [ ] `py padb_assess_bundle.py --verify <bundle> --job <job>` says "verified". Edit one byte of any file in the bundle: it fails and names the file. Edit `yield_tables.csv` AND fix its hash in `manifest.json` by hand: `--verify --job` still fails (the yields are recomputed).
- [ ] `--pdf` writes `summary.pdf` (or says plainly it could not and carries on).
- [ ] `py padb_assess_reduce.py <job>` refuses until `*_cleaned.parquet` exists, is unmodified and was made from the current approvals; with `--allow-stale` it warns and runs. The reducer's own report appears in `<results>\testpoint_reduce` with a `.source.json` naming the hashes.

### Watcher assessment tag (added 2026-12-04)

- [ ] `py padb_watch.py --padbloader --once --out <dir> --assess --assess-purpose NPI` (or the same in the web app's watcher panel): after each analysed file `<result folder>\assess\` holds an assessment job and its report; every decision in `decisions.json` is still `approved: false`; a file whose assessment fails is still marked done, with the problem in the ledger (watcher panel: "assessment: failed" with the reason on hover).

### Cross-site yield (added 2026-12-04)

- [ ] On merged two-site data (a `compare_csv` result, or a `Site:` Group key) `py padb_assess_sites.py <job>` writes `<stem>_sites.csv` / `.html`: one row per band x mode x temperature, each site's units / yield / interval, then "B vs A (pp)" and a verdict. Spot-check one slice: units are distinct serials that stayed, yield = passing / units, difference = B - A in percentage points.
- [ ] A slice with fewer than the minimum units at either site says "inconclusive" (no number judged); a band one site never measured says "missing"; two sites with overlapping intervals say "similar" even when the point yields differ.
- [ ] `--primary <other site>` flips the sign and the column labels; an unknown name prints a note and falls back to the first site. Without a Site dimension it says so and writes nothing. Approve a removal for one site only: only that site's units change.
- [ ] The sign-off bundle of the same job includes `site_comparison.csv` and `.html`; a single-site bundle does not.

### Normality of margins (added 2026-12-04)

- [ ] `py padb_assess_normality.py <job>` writes `<stem>_normality.csv` / `.html`: per slice W, p, skewness, kurtosis and a Q-Q plot for the kept units and for all units. Spot-check one slice: sort the units' worst margins; the Q-Q dots rise roughly along the red line when the verdict is "no_evidence_against" and bend away when it is "not_normal".
- [ ] Every slice under 20 units carries the low-power note. Approve the removal of the worst unit in a slice whose verdict is "not_normal": if the kept-unit verdict changes to "no_evidence_against" the row says "flips = yes".
- [ ] `--alpha 0.2` makes borderline slices "not_normal"; `--alpha 2` is refused; a second run without `--force` refuses to overwrite.

### Assessment tools in the web app (added 2026-12-04)

- [ ] Panel **3c. Assessment tools** lists your assessment jobs (Kind = Assessments) and nothing else; with none, every tool button is greyed.
- [ ] **Build sign-off bundle** (tick PDF, strict, overwrite one at a time), **Reduce test points on cleaned data**, **Cross-site yield** (with and without a Primary site) and **Normality check** (with an Alpha) each appear under Running Jobs with a live log and finish; sites / normality show a Results link that opens the page; a failing run shows "failed" and no link.
- [ ] **Verify bundle** lists the job's `*_signoff_*` folders newest first (no `.part`); choosing one and verifying prints "verified"; picking a different assessment job reloads the list.
- [ ] While that assessment is running or queued, any tool button answers that it is busy; clicking the same tool twice quickly gives one job, not two. Nothing here publishes anything and `webapp_console.log` of the assessment run is not overwritten.
- [ ] **PadbLoader watcher** panel: tick "also build a spec-assessment report" (optionally a purpose) and **Check PadbLoader now**; a later Refresh shows an "assessment" link on each analysis row; a purpose such as `--x` is refused.

### Pre-test / rolled-up yield / sensitivity / early warning in panel 3c (added 2026-12-06)

- [ ] Panel 3c has four more rows: **Pre-test points**, **Sensitivity**, **Early warning**, **Rolled-up yield**. Each button queues a job named "<job> -- <tool>" in Running Jobs, and when it finishes the job links its page (the same page the command line writes).
- [ ] Bad values are refused with a message in the panel and nothing is queued: Min failing units 0, Target yield 1, Every 0, Points "a,b", Confidence 1.
- [ ] **Rolled-up yield**: "Also include" lists the OTHER assessment jobs (not the one chosen at the top); with two ticked the job's log shows three jobs joined. While one of the joined jobs is running the button answers that it is busy.

### Pre-test point set (added 2026-12-05)

- [ ] `py padb_assess_pretest.py <job>` writes `<stem>_pretest.csv`, `_pretest_points.csv` and `.html` and prints points kept, % saved and the leave-one-unit-out catch. The page opens with the "screen, not a release test" warning.
- [ ] Spot-check one slice by hand: list each failing unit's failing x values; every one must share at least one x with the slice's chosen points. A slice with under three failing units says "whole sweep stays in the set".
- [ ] Approve the removal of a failing unit: that unit's points stop influencing the set. `--min-fail 1` reduces every slice; `--seconds-per-point 5` prints full and set time per unit; a second run without `--force` refuses.

### Rolled-up yield (added 2026-12-05)

- [ ] `py padb_assess_rollup.py <job> --by job` writes `<stem>_rollup.csv`, `_rollup_units.csv` and `.html` and prints the headline (roll-up yield, interval, naive products, limiting test).
- [ ] Spot-check by hand: count the units that fail any slice in the per-slice yield tables; roll-up passes = units minus that count (when every unit is in every slice).
- [ ] Two jobs on one set of serials: the roll-up is never above the lowest per-test yield and is at or above the naive product when failures coincide. `--mode any` and `--collected` change the unit count as the page says.

### Yield sensitivity per removal (added 2026-12-05)

- [ ] `py padb_assess_sensitivity.py <job>` writes `<stem>_sensitivity.csv`, `_sensitivity_slices.csv` and `.html` and prints the what-if count and how many single changes flip a verdict.
- [ ] Spot-check one slice by hand: n units, k passing; removing one failing unit gives k of n-1, restoring a removed failing unit gives k of n+1. The page highlights rows that flip a verdict.
- [ ] Approve a removal, rerun: restore rows appear for it. `--target-yield 0.7` changes removals-to-target; a value of 0 or 1 is refused.

### Early-warning margin (added 2026-12-05)

- [ ] `py padb_assess_earlywarn.py <job>` writes `<stem>_earlywarn.csv`, `_earlywarn_units.csv` and `.html` and prints how many slices have a warning threshold and the leave-one-unit-out catch. The page opens with the "leads, not estimates" warning.
- [ ] Spot-check one unit by hand: its worst margin over all points is the final margin, its worst margin over the screening points is the screening margin (never smaller). Flagged = screening margin at or below the threshold.
- [ ] `--points` with the pre-test set's points, `--every 2`, `--min-fail 8` change the screening point counts and which slices have a threshold; `--every 0` and `--points a,b` are refused.

---

## Known limitations (not regressions)

- NP TI is set to null when the serial filter is active — this is by design.
- de_summary has no serial filter — the Environmental (Type=60) CSV is pre-aggregated across all DUTs by PADB itself before extraction, so there are no per-DUT rows to filter in the first place (not a code limitation — see CLAUDE.md).
- summary (V2) has no serial *dropdown* filter, by design — GF already handles per-DUT effects for this view via embedded per-DUT-per-frequency means (`dut_vals`/`dut_info` in `render_summary()`, `padb_v2.py`), recomputed live in JS whenever GF excludes a DUT. A dedicated Serial Number Condition-filter option isn't needed on top of that. (The separate *V1-legacy* `summary_plot()` function — invoked via `secondary_plots` `"type": "summary_plot"` against a real Type=90 CSV, a discouraged V2 data source — does get a Condition-filter Serial Number option automatically when the CSV's Group column has 2+ distinct values, added 2026-08-05. Different function, different code path, not what V2's real `summary` view uses.)
- env_coverage TTU/TTL require Spec override inputs when the source CSV has null Upper_Limit/Lower_Limit columns.
- env_coverage TTU/TTL lines may extend outside the visible Y range — the axis is scaled to UDE/LDE data only, not to TTU/TTL values.
- GF Export/Import CSV's `Start_Freq`/`Stop_Freq`/`N_Points` columns are display-only context — the runtime exclusion match is on (serial, condition, temperature) only, so import does not reconstruct an exact frequency-by-frequency exclusion (by design, not a bug).
- Site Population Check only compares exact-matching frequencies between the two sites — a frequency present in only one site's sweep reports `n/a` rather than attempting a near-match.
- "Segment by: Spec"/"Segment by: Uncertainty" show zero segments if the pod's extraction didn't add `Upper/Lower Spec` or `Upper/Lower Uncertainty` as grouping items — this is a pod-authoring gap, not a code bug. "Segment by: Limit" always works.
