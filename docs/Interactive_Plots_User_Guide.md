# Interactive Plots — User Guide

You've been sent a link to a results page and want to know what you're looking at and how to use it. This guide is written for that: no job.json, no PADB, no pipeline knowledge assumed. If you're the one *generating* these plots, see `Quick_Start.md` / `PADB_Tools_Guide.md` instead.

---

## Opening a results page

Every page is a single, self-contained HTML file — no server, no login, no install. Just open the link (or double-click the file) in any browser (Chrome, Edge, Firefox). It works the same whether it's on a network share or your own machine.

Most results are organized as a gallery: an `index.html` page with links to every individual view. If you were sent a direct link to one view (e.g. `..._scatter.html`), you can still get to the others — look for a link back to the index near the top of the page, or ask whoever sent it for the gallery link.

Pages served by the web app for a padbloader job also carry a **Change x-axis / data setup** button (bottom right; it is added when served, so a saved or published copy does not have it). It opens that job's Data setup in the web app.

**Legend: Right / Below the plot** — a selector above the plot. *Below* lays the legend out horizontally under the plot; after each draw the bottom margin is grown to the legend's real height, so a busy legend never covers the x-axis (very long legends scroll inside the plot area). The choice is remembered for every page.

**Legend: on / auto / off** — next to it. *Auto* hides the legend when there are more than 12 groups (it would cover the plot; hover a point to see its group), *off* hides it, *on* always shows it. Position and visibility are independent. The viewer has the same two controls.

A large view can take a few seconds to parse and draw its data. While it does, the page shows a **"Loading plot data…" spinner** so it never just looks dead — the spinner clears automatically once the plot has rendered. If a page is genuinely enormous (hundreds of MB), see **Large-dataset viewer** below.

Which views a result has depends on the data — not every result has all of them (see **"Why don't I see a Distribution/Env Coverage/Summary view?"** below):

| View | One-line summary |
|---|---|
| **Scatter** | Every individual measurement, plotted raw |
| **Boxplot** | Box-and-whisker summary per condition and temperature |
| **Stat Summary** | Mean/spread statistics per frequency, with pass/fail bounds |
| **Summary** | All-temperature min/max/mean bands, one view for everything |
| **Env Coverage** | How much the environment (temperature) shifts the measurement |
| **Distribution** | Histogram/density curves of how measurements are spread |
| **Reference Statistics** | A "1000 ft" summary — headline counts, a Pareto of worst offenders, and per-group stats |
| **Histogram** | Value-distribution view for tests with no swept axis (e.g. switching speed) |

---

## Controls you'll see on most pages

These same controls show up, in slightly different forms, across most of the six views. Once you know what they do here, you'll recognize them everywhere.

- **Condition filter dropdowns** — checkboxes for each thing the data varies by (e.g. Port, Test Step, AlcState). Uncheck a value to hide it from the plot; check it again to bring it back. "Select all" / "select none" buttons are usually nearby.
  - **Result** *(pages built from a padbloader parquet)* — a padbloader algorithm can produce several results in different units (e.g. Harmonics: a dBc level plus Carrier Power and Impurity Power in dBm). Their plots live on one page, and a **Result** filter chooses which one you're looking at. The **main result is pre-selected**, so dBc and dBm are never drawn on one axis until you tick another result; if you do tick more than one, the units differ — compare them separately. The Result choice is part of Locked filters like any other condition.
- **Serial / Port filter** — same idea, specifically for excluding individual test units (DUTs) or output ports.
- **Frequency range controls** — a slider and/or two number boxes (min/max) that zoom the X axis to a sub-range. There's usually a **Log X** toggle next to it, for switching the frequency axis between linear and logarithmic scale.
- **Group by** — collapses the legend down to one chosen dimension (e.g. just "SpurType") when the plot otherwise shows a confusing number of near-duplicate lines that only differ by a small technical detail. Switch it back to "Condition" to see everything broken out again. *(Present on Stat Summary, Summary, Env Coverage, and Boxplot.)* On Boxplot, the default auto-switches from "Condition" to "Serial Number" once a pod has a lot of raw (per-unit-fragmented) conditions — over 150 — since a Condition-grouped legend that large would be bigger than the plot itself; below that it still defaults to Condition.
- **Segment by** *(with Prev / Next buttons)* — for data with a spec that changes at different frequency bands (a "staircase" spec), this jumps the frequency range straight to each band in turn. **The whole control is hidden, not just Prev/Next, when the plot's data has no frequency-varying Spec/Limit/Uncertainty at all** — if you don't see a "Segment by" control, that's expected for a flat/constant spec, not a bug. If the control *is* there but Prev/Next don't do anything, see the troubleshooting section below. *(Present on Scatter, Boxplot, Stat Summary, Summary, Env Coverage, and Distribution, whenever the underlying data has something to segment by.)*
  - **Named bands** — if a band file (`bands.json` / `padb_viewer_bands.json`) sits next to the results, "Segment by" also offers a **Named bands** mode that steps the frequency window through *your* named bands (e.g. DAC / Low / Mid / High) instead of the spec staircase — the band name shows in the label, and stepping narrows the plot **and** the tables to that band just like the spec stepper. Set one up with **`py padb_make_bands.py <results-folder>`** (auto-generate an editable starter from the data), `--band "Name:lo:hi"` (type your own), or `--sg6311a` (standard preset); then edit the file to rename/re-range. This is opt-in — no band file, no Named-bands option. (A band file is *not* limited to RF frequency; it just breaks up whatever the swept x-axis is.) In the **parquet viewer** you can also edit the bands live -- see **Large-dataset viewer** below.
  - **Step by condition** *(padbloader data with swept conditions)* — a bar under the lock bar. Tick it, choose a condition (the outer sweep loop is preselected) and **Prev / Next / one button per value** show one value at a time; filter, plot and tables follow. It steps through the values left in the slice you had when you started (narrow first, then step), **All** returns to that slice, and the choice is remembered in the browser for the page. Pages from jobs without a swept x do not have it.
  - **Band buttons** — beside *Segment by* there is one button per named band (empty bands are greyed out). Click one to jump straight to that band: it selects *Named bands* and shows just that window.
  - **Auto Zoom Bands (this plot only)** — every standard page (no band file needed) also offers **Auto Zoom Bands** in *Segment by*. They are built in the page from the x values **currently shown** (log-spaced for a wide frequency span, linear otherwise), one button each, labelled as belonging to this plot only. **Re-split from what is shown** makes a fresh set of sub-bands from just the window you are in (and from the points that survive your filters, e.g. *Failing only*), so you can drill in step by step; **Full range** returns to the whole-data split. Needs at least 8 distinct x values, and is not offered on an *offset* axis. A band owns its lower edge but not its upper one (`lo <= x < hi`); the top band keeps its upper edge.
- **Global Filter (GF)** — a DUT exclusion list that's remembered by your browser and shared across every view of this result set. Set it once (usually from the Boxplot page — see below) and every other view automatically reflects it. It only ever *adds* exclusions until you clear it. **You can now see and manage the GF from any view:** the floating panel (top-right) shows a **🌐 Global Filter** section whenever a GF exists — the point count, a readable summary grouped by unit + port, an **Inspect** toggle, and **Clear GF**. (You still *set* exclusions on the Boxplot; the panel is for viewing/inspecting/clearing anywhere.) The GF has two display modes: the normal **Exclude** mode (the excluded points are hidden), and an **Inspect** mode that flips it around to show *only* the excluded points, so you can look at exactly what you've filtered out. Inspect mode always starts off (Exclude) when you open a page — and while it's on, a prominent amber "⚠ INSPECT MODE" banner sits above the plot so a page showing almost nothing is never mistaken for missing data. If a plot looks nearly empty, check for that banner first. **One more Inspect gotcha:** Inspect still respects your *other* filters, so if you've deselected a condition (say `Test Event Status = F`) that the excluded points live in, Inspect can show nothing — the banner now tells you your filters are hiding the flagged data and to Reset.
- **Help (ⓘ) button** — every main view has one. Click it for a short in-page explanation of that view's own controls, plus an automatic check that flags anything unusual it finds in the data (like a spec that's backwards). If the pod this data came from was configured to extract only a subset of runs (e.g. Room-only), that's also shown here so you know the data was already pre-scoped before it ever reached this page.
- **Statistics Table** — a button that expands a detailed numbers table below the plot (mean, σ, counts, pass/fail bounds, etc., depending on the view). Click again to collapse it.
- **Distribution of table data** *(Boxplot, Per-point table mode only)* — a button that opens a histogram of the values in the per-point table, overlaid by your current *Group by* (with mean/median and spec/limit lines), plus a summary-stats table (n, mean, median, σ, min/max, p5/p95, # fail / n). It honors every current filter and uses **all** the filtered points, not just the first 5000 the table displays. Tick **"KDE overlay + modality hint"** to add a smoothed density curve per group and a *modality* readout — the KDE peak count and a bimodality coefficient (BC > 0.555 leans bimodal) — which helps spot two separate populations. It's an advisory screen, not proof: confirm with the Subpopulation advisory in *Workflow & Recommendations*. **Important:** if you leave it pooled across many frequencies it will warn you — the shape then just reflects how the level changes with frequency, not real sub-populations, so narrow to one frequency (the freq range or a Segment step) for a true single-population / bimodality read.
- **CSV export** — downloads whatever's currently visible (after your filters are applied) as a CSV file, so you can take the exact numbers into Excel or elsewhere.
- **Log X** — switches the frequency axis between linear and logarithmic. Purely visual, doesn't change the data.
- **Autoscale Y** — a dedicated button (on all six views) that rescales just the Y axis to fit whatever's currently shown, without touching your frequency zoom. Handy after you've filtered or zoomed the X axis and the vertical scale no longer fits the visible data.
  - **Three ways back out, and what each does.** The plot's modebar **Autoscale** fits the axes to the data you are looking at **and keeps your frequency filter** (use it after filtering). The modebar **Reset axes** and the **Full range** button go back to the whole data and clear the frequency window. A typed frequency range or Segment step is never widened by Autoscale.
- **🔒 Locked filters** — a small floating panel (top-right of every view) that saves the *common* filters so you don't have to dial them in again on each page. Set up your condition filters (harmonic, mode, site, serial, port, temperature…), frequency range, and All/Passing/Failing on one view, then click **"🔒 Lock these filters."** Every other view **auto-applies the same set when you open it**, and the panel shows what's locked with **Apply** (re-apply here), **Update from this view** (overwrite the lock with this page's current filters), **Clear**, and **Export / Import** (save the lock to a file — use this to carry it to a page you open straight off the network share, where browser storage isn't shared). It's best-effort: a locked filter that doesn't exist on a given view is simply ignored (it never blanks a page), and things that only make sense on one view (group-by, spec segments, table mode, zoom) are deliberately *not* locked. Works from any view to any view.
  - **Pins your exact serial+port population too.** If you'd narrowed serial/port on the Boxplot before locking, Lock also carries that *exact* per-unit population (handled for you via the Global Filter — the plain Serial/Port lists can't express "MY123 RF1 but not RF2"). **Clear** then removes only what the lock added; any Global-Filter entries you set separately are left alone. (This replaces the old separate "Sync this selection to all views" button.)
  - **"applied N" vs "not applied".** After you Apply a lock the panel shows "applied N"; after a Reset / "Show all data" it switches to **"not applied"** (the lock is still saved, just not the current filter) — press **Apply** to re-apply.
  - **A note on two kinds of pass/fail.** `Test Event Status` is the recorded PADB *verdict* (P/F); "Passing/Failing only" is the *spec* pass/fail. If you lock both together (e.g. Test Event Status = P **and** Failing only), the spec filter then applies only within that verdict — so the panel asks you to confirm, since it's usually not what you want.

None of these controls change the underlying result file — you're only changing what's displayed in your own browser. Reloading the page resets most filters (though a few, like GF and some frequency ranges, are remembered).

---

## Scatter

**What it shows:** every individual measurement point, plotted against frequency. This is the closest thing to "raw data" — one dot (or line) per unit per measurement.

**Good for:** spotting an obviously bad unit, seeing exactly which frequencies are out of spec, sanity-checking that the data looks like what you'd expect before trusting any of the statistics views.

**Controls specific to this view:**
- **Group by** *(a different one from the shared list above — this is a display grouping, e.g. by serial number or by test step, not a statistical pooling)* — changes how traces are colored/split. Defaults to whichever dimension has the fewest distinct values, so the legend starts out as small as possible — switch it if you want a different breakdown.
- **Sort** — reorders traces by name, by "worst first", or by median. **Worst first** ranks by the largest *error relative to spec* — the trace whose worst point sits furthest past (or closest to) its limit comes first. When the data has no spec limits at all, it falls back to ordering by highest raw value.
- A dashed (or, for a frequency-varying spec, stepped) red line marks the spec limit(s), when the data has them.

**Hover** over any point to see its exact frequency, value, and group label.

---

## Boxplot

**What it shows:** one box-and-whisker per condition, split out by temperature. The box covers the middle 50% of measurements (Q1–Q3), the whiskers extend to the typical range, and dots beyond the whiskers are outliers.

**Good for:** comparing spread across temperatures at a glance, and finding exactly which unit produced an outlier (hover over an outlier dot to see its serial number).

**Controls specific to this view:**
- **Temperature filter** — show/hide specific temperature conditions.
- **Group by (Condition / Temperature Step / Port / Serial Number / any condition dimension)** — defaults to Condition for most pods, but auto-switches to Serial Number once a pod has over 150 raw conditions (the legend would otherwise be bigger than the plot). Condition-dimension filters (the checkboxes above) still work correctly no matter which Group by mode is active — unchecking every value always shows nothing, in every mode.
- **TLL display (Both / Upper only / Lower only)** — only appears when the data has no built-in spec limit; lets you pick which side of the tolerance band to display.
- **Data filter (All data / Passing only / Failing only)** — a straightforward pass/fail split: show every measurement, only the ones that pass the effective spec, or only the ones that fail it (the exact complement of Passing). If "Passing only"/"Failing only" has nothing to compare against for this data (no spec at all, and no Spec override typed in), an orange note appears next to the radios saying so — see the FAQ below.
- **Trim raw samples (above / below)** — a separate, always-available data-cleaning control (two optional number boxes) that drops raw samples beyond a hard value *before* the box statistics (Q1/Q2/Q3/whiskers) are computed. It's independent of the pass/fail filter and of the Spec override, so you can combine it with either — e.g. "Failing only" *and* trim off a known-bad region. Leave both blank for no trim. (This used to be mixed into the Data-filter radio group as "Upper/Lower limit," which was confusing — it's now cleanly separated.)
- **Spec↑ / Spec↓ override** — type a value to set the pass/fail threshold used by Passing/Failing only (and draw a manual limit line), for data that carries no spec of its own. This sets the *threshold*; it does not remove any data (that's what Trim does).
- **Show points** — overlays every individual measurement as a small dot on top of its box, so you can see the raw data behind the summary.
- **Collapse dup runs** — off by default. If a unit was genuinely measured more than once at the exact same point (same condition, port, and temperature), this averages those repeats into one point before the box statistics are computed, so that unit doesn't quietly count twice. See **"Why does the Statistics Table show a DUT count larger than the number of units I tested?"** below.
- **Global Filter buttons** — this is the page where you actually *set* the Global Filter. They're **grouped by intent** so it's clear which way each goes:
  - **Keep only ▸ "Keep only what's shown"** *(include)* — saves the **inverse** of what's currently on screen, so every view then shows exactly this slice (your conditions, frequency range, serial/port, temperature *and* pass/fail). Stepped into a named band, it keeps that band's shown slice and excludes the rest — clear the frequency range first if you want to keep a population across all bands. This is also how you pin an exact per-unit serial+port population.
  - **Exclude ▸ "Set filter as GF" / "Exclude the locked slice" / "Set outliers as GF" / "Set delta outliers as GF"** *(exclude)* — add the shown/selected slice to the exclusion list so those points disappear from every view. All *add to*, not replace, whatever's already set. "Set filter as GF" now respects the pass/fail filter — under "Failing only" it captures only the failing measurements.
  - Plus **"Clear global filter"**, **"Export GF CSV" / "Import GF CSV"** (save/reload your exclusion list as a file), and **"Copy PADB Filter"** — a dropdown that builds a real PADB filter expression (matching PADB's own syntax, ready to paste into its filter box) in one of three modes:
  - **Plot view** — the filter that reproduces exactly what this page is currently narrowed to (condition, Serial, Port, Frequency, Temperature).
  - **Global Filter only** — the filter that reproduces the Global Filter's *full captured scope* on its own (the harmonic/condition, frequency range, and serials it was built from — not just a bare serial-number exclusion). This stays fixed to what the GF captured; changing other plot controls afterward doesn't alter it.
  - **Plot + GF** — both combined: the current plot view *and* the Global Filter. Note "Set outliers as GF" checks each *currently-selected Temperature checkbox* independently — with every temperature checked (the default), it isn't Room-only; narrow to just Room first if that's what you want. "Set delta outliers as GF" is the genuinely different, always-non-Room metric (temperature sensitivity relative to each DUT's own Room baseline).
- **Site Population Check** — only appears on a page comparing two sites (see **Cross-Site Comparison** below). Tests each new-site DUT's value at each frequency/temperature against the established site's own range there, with a per-DUT summary and a table flagging any frequency where multiple DUTs are affected at once (the strongest signal that something's off with the station/setup, not any one DUT). Also on the **Stat Summary** and **Summary** pages, not just Boxplot.

---

## Stat Summary

**What it shows:** for each condition, a mean line, a shaded band showing the statistical spread, and (when there's enough data) tolerance-interval bounds — the range that's expected to contain most of the population with high confidence. Pass/fail lines show where the spec sits relative to that. The mean marker's **fill colour is normality** (green = Normal, orange = Marginal, red = Non-normal) — *not* pass/fail. Because a frequency fails on its tolerance-interval bound rather than its mean, a passing-looking green dot can still be a fail; so **a failing frequency's mean marker carries a red outline** (see the "fails spec (TI)" swatch in the legend) to make fails unmistakable regardless of the normality colour.

**Good for:** the main "is this measurement good enough" statistical view — one glance tells you whether the population, not just individual units, is comfortably inside spec.

**Controls specific to this view:**
- **Serial number filter** — uncheck specific units to exclude them; the statistics recompute live.
- **TI / NP-TI toggles** — show or hide the two different styles of statistical bound.
- **Show points** — overlays individual per-unit measurements; excluded units show up in grey rather than disappearing, so you can still see the full picture.
- **Show excluded** — shows conditions you've filtered out as faint grey traces in the background, for comparison.

---

## Summary

**What it shows:** the same idea as Stat Summary, but rolled up across *every* temperature at once — a min/max band, a tolerance band, and a mean line, per condition.

**Good for:** a single view that answers "across every temperature this unit was ever tested at, does it stay in spec?" without needing to flip through per-temperature pages.

**Note:** there's no per-unit (serial number) filter dropdown on this page — that's intentional (this view combines all units together before drawing). To exclude a specific unit here, set it via the Global Filter on the Boxplot page instead — it'll be picked up automatically.

**Controls specific to this view:**
- **TLL display / Data filter** — same idea as Boxplot's version of these controls.
- **Show excluded** — same as above, faint grey bands for filtered-out conditions.
- **Legend: inside plot / right of plot / below plot / hidden** — where the legend sits. *inside plot* (the default) keeps it on the plot; *right of plot* puts it beside the plot; *below plot* lays it out horizontally under the plot; *hidden* drops it. Pick *right*, *below* or *hidden* when you want the plot itself as large as possible.

---

## Env Coverage

**What it shows:** how much a measurement shifts purely because of temperature (or another environmental variable), separate from the spec itself. Shows the room-temperature spread alongside the extra spread introduced by temperature, and how much spec margin is left over after accounting for both.

**Good for:** answering "is temperature eating into my margin?" — useful when a unit passes at room temperature but you're worried about hot/cold extremes.

**Controls specific to this view:**
- **P / C sliders** — adjust the statistical confidence level used for the bands (ask whoever generated the data if you're not sure what these should be set to).
- **M.U. input** — a measurement-uncertainty value that gets subtracted from the spec to show the true remaining margin.
- **Spec hi / Spec lo override** — lets you type in spec values by hand if the underlying data doesn't already have them.
- **Temperature filter** — include/exclude specific non-room temperatures.

Zooming in on the plot (drag a box, or scroll) now also narrows the Statistics Table to match — the same behavior Stat Summary and Boxplot already had. Double-click the plot (or use the "Reset axes" button) to go back to the full range.

---

## Distribution

**What it shows:** curves showing how measurements are distributed — either their absolute values, or how much they shift relative to room temperature ("delta").

**Good for:** understanding the *shape* of a spread, not just its range — e.g. spotting whether a "bad" measurement is a genuine outlier or just the normal tail of a wide distribution.

**Controls specific to this view:**
- **Delta vs. Absolute toggle** — switch between "shift from room temperature" and "actual measured value" views.
- **Spur type filter** — for pods with multiple spur types, isolate one or a few at a time.
- **Delta summary table** — a small table below the chart with per-type statistics.

---

## Reference Statistics

**What it shows:** a "1000 ft view" of a single dataset rather than a plot of every point — headline **Overall** and **pass / fail** counts, a **Pareto chart** ranking groups by how many fails/outliers each contributes, and a **per-group descriptive-stats table** (n / mean / std / median / min / max / IQR-outliers). Below that, a **value-distribution histogram** (coloured by pass/fail when a pass/fail rule applies) and an **outlier-points table** — the actual 1.5×IQR-fence points behind the Overall count, sorted by deviation, with a CSV export.

**Good for:** a fast "how healthy is this dataset, and which group is the worst offender?" overview *before* drilling into Scatter/Boxplot — and for reporting a single set of headline numbers.

**Why the counts are trustworthy:** everything on this page is recomputed **live under the filter bar** and over **every** measured point (this view aggregates rather than drawing 40,000 markers, so it never decimates). The Pareto chart, the tables and the headline numbers therefore always agree with each other and with whatever filters you've set.

**How pass/fail is decided** (first available wins): the pod's own status field (e.g. a "Test Run Status" of P/F) → the CSV's Upper/Lower spec limits → a manual override limit you type in (useful for a compare dataset with no spec). If none of those exist, the page shows counts and distributions without a pass/fail split.

**Controls specific to this view:**
- **Group by** — which dimension the Pareto chart and the per-group table break down by.
- Standard filter bar (conditions, serial, temperature, frequency) — narrows every number, table and chart together.
- **Auto-filter preview** — the same *basis / level* control as the plot views, but here it only *previews* the before/after impact on the headline numbers (total / pass / fail / outliers / mean / median / std). It never writes the Global Filter — apply a real clean on a plot view; it flows back here automatically.

**Note:** this view honours the shared cross-view **Global Filter** point-precisely, so a unit you excluded on the Boxplot page drops out of these numbers too. It's part of the default set for room-temperature-only data (Scatter + Boxplot + Reference Statistics + Summary + Stat Summary).

---

## Histogram (switching-speed and other no-swept-axis tests)

**What it shows:** a value-distribution view for tests that produce **one number per measurement with no swept axis** — the classic case is **switching speed** (a population of switching times in µs against an upper limit), where there's nothing meaningful to put on an X axis, so a Scatter or Boxplot-vs-frequency can't be drawn. It overlays a histogram per condition, with the spec limit marked, plus a statistics table (n / mean / median / p95 / p99 / max / **% out-of-spec**).

**Each measurement is judged against its own limit.** When the test has a different Upper/Lower Limit per condition (for example one limit per detector), every row is compared with *its own* limit, not one global limit. The red spec lines are drawn only when every shown row shares one limit; otherwise a note says pass/fail uses each measurement's own limit. When all rows share one limit the page behaves as it always did.

**Why it's a special case:** most views plot *value vs. frequency (or another swept parameter)*. Switching-speed-style pods have no such axis, so this is the view they route to automatically — you'll see it *instead of* Scatter/Boxplot for those tests, not alongside them.

**Good for:** "what does the spread of switching times look like, and what fraction is over the limit?" — and, in a cross-site compare, overlaying each site's distribution.

**Controls specific to this view:**
- **Bins slider + Auto** — histogram bin width (Auto uses a Freedman–Diaconis rule).
- **Spec: All / Pass only / Fail only** — filter to just the passing or failing measurements (shown only when the data has a spec limit).
- **Failing units panel** *(under the plot)* — lists each failing **serial number**, how many of its measurements failed out of how many were measured, and **which condition(s)** failed and by how much past the limit, worst unit first. It respects the condition and serial filters but not Pass/Fail, so a unit's measured total stays its real total. If nothing fails it says so.
- **Hover a bar** — names the units in that bin: serial, a repeat count if a unit has several measurements there, failing units first and marked **FAIL**, at most 12 shown then "+N more". It follows the filters and the bin count. (Pages whose data has no serial numbers keep the plain count hover.)
- **Export CSV / Import CSV** — export the currently-filtered rows (one per measurement, with each unit's serial, its own Upper/Lower limit when limits differ by condition, and an out-of-spec flag), or load an edited CSV back into the open page. Because the histogram has **no** shared Global Filter, this export-edit-import round-trip is how you carry a cleaned population to another site or hand it off.
- **Auto-filter bad DUTs** — same control as the plot views, but its exclusions apply to **this page only** (see the Auto-filter section) — undo with **"Clear auto-exclusion"**.

---

## Auto-filter bad DUTs (Workflow & Recommendations)

**What it is:** on the population views (**Boxplot, Stat Summary, Summary, Env Coverage,** and **Histogram**) there's an **"Auto-filter bad DUTs"** control (a *basis* and *level* dropdown) plus a **⚙ Workflow & Recommendations** button. It finds clearly-bad units statistically and excludes them, but only after showing you exactly what it will remove and why.

**How it works:**
- Pick a **basis** (Distribution / IQR fence / Double-MAD for data with no trusted spec; Spec / TLL when there's a datasheet limit) and a **level** (Off / Conservative / Moderate / Aggressive). Leaving level on **Off** does nothing.
- Once level is not Off, a **Preview** panel lists every flagged DUT with its reason and a false-removal risk. **Nothing is excluded until you click Apply** (or **Run recommended workflow**, which applies only the unambiguous "auto" set for you). A unit is only auto-excluded if its false-removal risk is under 5%; systemic patterns (several units bad at the same point) and benign cases (away from the failing side) are never auto-removed — they're listed for you to judge.
- The **⚙ Workflow & Recommendations** button analyzes the dataset and suggests a starting basis/level, walks you through the steps, and offers a one-click **Run** and an offline **Generate PDF report**.

**How do I know it's applied?** There's no always-on badge — instead:
- The **plot itself changes** (the excluded points are gone).
- The **Auto-filter Preview panel** and the **Workflow audit box** report it explicitly: *"Auto-excluded N DUTs (M points)."*

**How do I undo it?** Click the red **undo button** in the auto-filter controls. It's fully reversible:
- On **Boxplot / Stat Summary / Summary / Env Coverage** the button is **"Clear global filter"** — because on those views the clean is written to the shared **Global Filter**, so **every** view (including Scatter and Distribution) reflects it. Clearing it removes the exclusion everywhere.
- On the **Histogram** the button is **"Clear auto-exclusion"** — the histogram has **no** shared Global Filter, so its auto-filter affects **only that page**. Clearing it undoes just the histogram. (To carry a histogram clean to another site, use **Export CSV**, edit, and **Import CSV** — the histogram's cleaning vehicle instead of a Global Filter.)

> If a histogram (or any page) has no "Auto-filter bad DUTs" control at all, it was built with an older version of the tool — rebuild it to get the feature.

---

## Cross-Site Comparison

Some result pages combine data from two sites — e.g. an established site's data against a newer site's first production units — instead of just one. You'll know because the pages will have an extra "Site Population Check" button, and "Site" will show up as its own filter dimension alongside the usual conditions. Want to build one of these yourself? See `Compare_Mode_Cheatsheet.md` for the one-page steps.

**What Site Population Check tells you:** for each new-site DUT, whether its measurements at each frequency/temperature fall inside the range the established site's own units produced there. Anything outside that range is worth a look — the table it shows breaks that down further:
- If one specific DUT is flagged repeatedly across many frequencies, while its own site's other units look fine — that's likely a bad unit.
- If *several different* units from the new site are all flagged at the *same* frequency — that points at something about the site/station/fixture, not any one unit, since it's unlikely several independent units would fail identically by coincidence.
- A DUT flagged as "below" the established range (rather than toward the side that would actually fail spec) usually isn't a compliance problem — it's just a real difference worth being aware of (e.g. a calibration offset), not something urgent.

The table's "Suggested triage" column reflects this reasoning, but it's a suggestion to guide where you look first, not a final verdict — use your own judgment alongside it.

There's also an always-visible amber banner near the top noting anything one site has that the other doesn't (e.g. a temperature or port the new site hasn't tested yet) — worth checking whether that's expected for where that site's test plan currently stands.

**On the Boxplot page specifically**, two extra columns help tell apart "this DUT was measured under more real test conditions than others" from "this DUT's own measurement was genuinely repeated": **Dup runs** / **Genuinely repeated freqs** in the per-DUT table, and **"SR dup pts"** in the per-point detail table (listing which established-site units, if any, have more than one raw measurement at that exact point, e.g. `US65080419×2`). See the FAQ below for why this distinction matters.

**Export CSV (All)** / **Export CSV (Outside only)** buttons (Boxplot, Stat Summary, and Summary) download the per-point detail table exactly as shown, so you can take the flagged points into Excel or elsewhere.

### What's new in comparison mode

Recent additions, if you're returning to a compare after a while:

- **Site Population Check is now on every view.** It started on Boxplot / Stat Summary / Summary; it's since been added to **Env Coverage, Distribution, and Histogram** too. So whichever view a compare lands on (including a switching-speed compare, which routes to Histogram), you get the same fence-membership check.
- **Pick what the fence is built from — "Site check vs:".** A selector on each view lets you check the new site against the established site's own spread (**fence**), against the **spec** limit, or **both**. On Env Coverage and Distribution you also choose the *basis* — Env Coverage: room-temperature baseline vs. ΔEnv (temperature-drift); Distribution: absolute value vs. ΔTemp — and there's a **live "k" control** to tighten or loosen the fence (higher k = looser, fewer points flagged).
- **Auto-filter can be scoped by site.** On a compare, the **Auto-filter bad DUTs** control gets a **site scope** dropdown — **Reference only** (default: only clean the established site), **Onboarding only** (only the new site), or **Both**. The preview shows the false-removal **risk per site** so you can make an informed choice rather than cleaning a site you didn't mean to.
- **Subpopulation advisory.** The **⚙ Workflow & Recommendations** panel now flags when **two or more units behave as a separate distribution** from the rest — the tell-tale of a real unit/station/condition problem that per-unit calibration didn't iron out. It complements the Site Population Check (which catches subtle *overlapping* shifts); this one catches genuinely *separated* clusters. It's advisory only — it never filters anything.
- **Compatibility check before you build.** When you create a compare through the web app, a **Check compatibility** step warns about soft gaps (missing temperatures/ports, non-overlapping frequency ranges) and *blocks* a genuine unit mismatch (e.g. dBc vs. dBm, or carrier-MHz vs. offset-Hz x-axes) unless you explicitly override — so two datasets that shouldn't be overlaid don't get silently merged.
- **Giant compares open in the viewer.** A large cross-site merge can produce a page too big for a browser; those folders ship a compact `.parquet` and the **Large-dataset viewer** (below) instead.

---

## Large-dataset viewer (optional)

Every view above is a single self-contained HTML file, which is what makes it so easy to open and share. The trade-off is that all the data is embedded in that one file — so a genuinely huge analytic (a wide phase-noise offset sweep, a big cross-site compare, millions of points) can produce a page too large for a browser to open comfortably.

For those cases only, a results folder may include a **compact `.parquet` sidecar** and a **"Large-dataset viewer (optional)"** section on its `index.html`, with **Open in viewer** and **Open folder** buttons. The viewer is a small local program that reads the parquet and draws only the slice you're looking at, so it stays fast no matter how big the dataset is.

- **You only need this if the interactive HTML plots are too slow or too large to open comfortably.** The HTML plots have all the same analysis — if they open fine for you, ignore the viewer entirely.
- **Open in viewer** works when the page is opened through the local web app. Otherwise, open the folder and double-click **`Open_in_viewer.bat`**, or drop **`PADB_Viewer.exe`** into the folder and double-click it (a browser can't launch a program from a link).
- The viewer opens in your browser at a `localhost` address. What you can do there:
  - **Window and filters** -- the x/frequency range, **Site** and **temperature** checkboxes (they apply as you tick them), **Conditions** (a row of filter dropdowns, one per `Key: value` in the test's Group text, exactly like the filters on the HTML pages; the **Conditions** button opens the same filters as a full checkbox list -- both always agree), and **Show: All / Passing / Failing**. **Group by** colours the points by Site, Serial, Temperature or any condition (it does not filter). **Hover** shows the serial, temperature and the point's conditions. The main plot is a min/max envelope, so the status line's point count is the number to trust when a filter doesn't visibly move the picture. **Autoscale / Reset axes** and drag-zoom drive the window and re-query, so zooming in refines detail.
  - **Show limits** draws the data's upper/lower limit; **Edit limits** lets you **override** the limits over x-ranges (leave a side blank to keep the data's own value there). Passing/Failing, the limit line and every band view follow when you press **Apply**; **Clear all** puts the data's own limits back. An amber **limit overrides ACTIVE** flag shows while any are in force. The data file itself is never changed -- the overrides are saved in `padb_viewer_limits.json` beside it.
  - **Segment step** (Prev / Next) walks the window through spec/limit stairs or your **named bands**; **Edit bands** lets you add, rename and re-range the bands live (saved to the shared band file).
  - **Band-view buttons** (Scatter, Boxplot, Stat Summary, Summary) build the full interactive page for just the current window, with your filters and any limit overrides applied. A window that is too big gets a "Band too large" card -- narrow it or pick a band.
  - Your choices are **remembered** in the browser for next time; **Reset all** clears them.

---

## Frequently asked questions

**The results page says "Limit overrides active" -- what does that mean?**
Whoever built this page supplied a limits file (`limits_file` in the job) that replaces the data's own upper/lower limit over some x-ranges, so the limit line and every Passing/Failing verdict on this page follow *that* file, not (only) the limits recorded with the measurements. The banner on `index.html` names the file and how many rows were affected. Ask the page's author which limits were intended; to see the data's own verdicts, rebuild the page without the key.

**Why don't I see a Distribution or Env Coverage view for this result?**
Those two views compare each measurement against its room-temperature baseline, so they only exist when the data covers *more than* room temperature. A room-temperature-only result gets **Scatter, Boxplot, Reference Statistics, Summary, and Stat Summary** — Summary and Stat Summary are useful for room-only data too (they're per-condition stats and pass/fail bounds, which need no temperature deltas), so they now appear by default even with no environmental data. Only Distribution and Env Coverage are held back until there's multi-temperature data. Multi-temperature results get all of them. (This is a change from older builds, where Summary/Stat Summary were sometimes withheld for room-only data.)

**Why don't I see a "Segment by" control at all, or why did it find nothing to tab through?**
Segment by only produces Prev/Next stops when the spec itself genuinely changes at different frequency bands (a "staircase"). If the spec is flat across the whole frequency range — even if the raw numbers look like they vary slightly per unit — there's only one "segment," so there's nothing to page between, and the control disappears entirely rather than showing an inert selector. This isn't a bug; it means the spec for this particular measurement really is constant.

**The Help (ⓘ) button says something about "inverted" rows — what does that mean?**
It means the data has rows where the upper spec limit is numerically lower than the lower spec limit for some units — backwards from the normal convention. This is a data/entry issue with the specific test run, not something wrong with the plot. The Help panel will usually tell you which serial number, port, or other value the odd rows are concentrated in — that's the fastest way to go investigate.

**Why does the Statistics Table show a DUT count larger than the number of units I tested?**
It's counting raw measurement rows, not distinct units — if a unit was genuinely measured more than once at the exact same point, it counts twice. A "Dup runs" column (Boxplot's Statistics Table, and the Site Population Check's per-DUT table on a comparison page) tells you how much of the count is from real repeats rather than independent units — and importantly, it *sums across every duplicated unit*, so a value like "3" can mean either "one unit measured 3 times" or "three different units each measured twice," which is why the Site Population Check lists them out by name instead of just a number (e.g. `US65080419×2, US66060602×2`). A unit tested on two ports (RF1/RF2) is *not* a duplicate — those are two independent measurements and are never counted as repeats of each other. On Boxplot, check "Collapse dup runs" to average real repeats into one point and remove the extra weight from the box statistics; Stat Summary and Summary already do this automatically, with no toggle needed.

**Why do some pages show an amber "Statistical note" banner about noisy data?**
Env Coverage, Distribution, Stat Summary, and Summary all compute a tolerance-interval-style bound (or, for Distribution, a density curve) that assumes a reasonably well-behaved, low-noise set of measurements. That's always true of the method, not something specific to your data, so the note is shown on every page for these views as a standing reminder — with few units, high measurement noise, or a visibly scattered spread, treat the bound shown as a guide, not a guarantee, and cross-check against the Scatter or Boxplot view for that same data.

**I set Boxplot's Data filter to "Passing only" (or "Failing only") and nothing changed.**
Check whether an orange note appeared next to the radios. Passing/Failing only filter against the spec — if this measurement has no spec limit in the data *and* you haven't typed a value into the **Spec↑/Spec↓ override**, there's genuinely nothing to compare against, so it correctly leaves the data unchanged and tells you why. Type a value into the Spec override to set the pass/fail threshold. (To simply drop raw samples beyond a hard value regardless of pass/fail, use the separate **Trim raw samples: above/below** boxes instead — they take a typed value directly and work on their own.)

**Why does Stat Summary's table sometimes only show one spec value ("Spec Spt") instead of both?**
It shows one side (↓ or ↑) when the measurement is genuinely one-sided (e.g. a guaranteed-minimum-power spec), and shows both when the direction is unclear either way — meaning both sides are genuinely relevant, matching what the plot itself already shows. If you were seeing only the upper side even though the plot clearly shows both, that's a bug that's since been fixed — reload the page.

**Why doesn't this view have a "serial number" filter?**
A few views (Summary, and always for Env Coverage's room/delta baseline) pre-combine every unit's data before drawing, so there's no per-unit toggle to expose. If you need to exclude a specific unit from those views, set the Global Filter on the Boxplot page instead — it applies everywhere automatically.

**A control doesn't seem to do anything when I click it.**
Try a hard reload of the page first (Ctrl+Shift+R, or Cmd+Shift+R on Mac) — a stale cached copy of an older version of the page is the most common cause of a control looking broken. If it still doesn't respond after that, it's worth reporting.

**Can I break anything by clicking around?**
No. Every control here only changes what your browser displays — it never modifies the underlying result files. Feel free to explore.

---

## Where to go for more help

- Something looks *wrong* with the data itself (not just confusing) — contact whoever generated the result.
- You want to understand the statistics being shown in more depth — see the **Understanding the Statistics** section of `PADB_Tools_Guide.md`.
- You want to generate or regenerate these plots yourself — see `Quick_Start.md` (or `Interactive_Mode_Cheatsheet.md` for the short version).
