# padb-tools v4.0 -- Spec Assessment and Data Cleaning

Status: PLAN (nothing built). Branch `v4.0`, cut from `v3.0` once the v3.0 tree is clean.
Written 2026-12-02 from the requirements below. Terms follow `reference_limit_spec_tll_terms`:
**Spec** = datasheet limit; **TLL** = Spec - M.U. - DEnv - G.B.; the database stores ONE rolled-up uncertainty
and `spec = limit + uncertainty` exactly (see CLAUDE.md `uncertainty_includes`).

---

## 1. Goal

For a tagged run / analysis job, answer -- per data slice, per unit -- three questions, then hand back a cleaned dataset:

1. **What is the yield today against a spec?** (datasheet spec, or a proposed one)
2. **Which DUT test data should come out of the distribution BEFORE the spec is assessed, and what is the yield then?**
3. **What would we recommend?** e.g. *re-run serials 1 and 2; remove serial 3 and 4; remove serial 6 in highband only; remove serial 10 in mode 1.*
4. **How many more units do we need** to make a spec claim with a stated confidence (sample-size expansion)?

Output: an interactive report, a human-approved **decisions file**, and a **cleaned parquet** that re-enters the existing
pipeline unchanged (`parquet_path`).

## 2. Hard constraints (what keeps v3.0 quality intact)

- **Additive.** New modules only (`padb_assess*`). Existing views, `padb_run`, `padb_v2`, `padb_plots` are not edited except
  for registering new job keys in `padb_jobschema.SCHEMA` and (stage 5) one webapp panel. No existing output changes.
- **Reads through `padb_core`** (`Dataset`, `FilterSpec`, limits-as-data view, condition index) and the existing parquet
  writer. One definition of every rule; no second copy of the classifier. Where the rule already exists in Python
  (`padb_subpop`, `padb_testpoint_reduce._exclude_gross_runs`, `padb_sentinel`, `padb_limits`) the new code CALLS it.
- **Never mutates the source.** The cleaned parquet is a new file; the source is only read.
- **Recommendations are never applied silently.** Nothing is removed until a person approves it in the decisions file.
- **Standalone report**: self-contained HTML (Plotly inline, no server, no CDN), like every other padb-tools page.
- **QA with teeth**: every new check proven to FAIL on a broken version (mutation), independent oracle for yield/CI/sample
  size, gate stays GREEN, baseline updated.

## 3. Objects

### 3.1 Assessment job (`*_assess_job.json`)
A new job kind (`kind: "assess"`), ADVISORY-validated by `padb_jobschema` like the others. Keys (all new):

| key | meaning |
|---|---|
| `analysis` | `"spec_assessment"` -- the tag that makes a job eligible |
| `data` | `parquet_path` / `csv_path` / `compare_csv` -- same sources as v2 jobs (or `from_job`: take them from an existing `*_v2_job.json`) |
| `slices` | which dimensions define a slice: default = every condition dim + named band + temperature; `slice_by:[...]` to choose |
| `scenarios_file` | the scenarios (3.2); default `<results>/scenarios.json`, created with a `datasheet` scenario if absent |
| `decisions_file` | the decisions (3.3); default `<results>/decisions.json` |
| `min_units_per_slice` | below this a slice is **inconclusive**, never a recommendation (default 6) |
| `confidence`, `reliability` | for yield CI and sample-size maths (default 0.90 / 0.90, as the TI rules) |
| `target_yield` | for the "what spec gives X% yield" and sample-size questions |

### 3.2 Scenario (`scenarios.json`)
A named set of numbers applied live in the report. A scenario is a *description of a spec basis*, never a data change:

```
{"scenarios": {
  "datasheet": {"spec_hi": null, "spec_lo": null, "uncertainty": "stored"},     # use the data's own limits
  "proposed-A": {"spec_hi": 30.0, "uncertainty": {"mode":"split","mu":1.2,"denv":1.0,"gb":0.5}},
  ...}}
```
- Ranges allowed (frequency / band), same edge rule as `limits_file` (`lo <= x < hi`, later range wins, blank side keeps data).
- **Uncertainty modes** (entanglement-safe; the page prints the exact basis used):
  - `stored` -- the data's rolled-up uncertainty, unchanged (default; what `uncertainty_includes:"unknown"` means);
  - `total` -- one number replaces the stored rolled-up value;
  - `split` -- M.U., DEnv, G.B. typed separately; REPLACES the stored value and is labelled "assumption, not stored data".
- Yield is limit-first / pass-fail per point as everywhere else (`PADB_specClass`); a scenario changes which limit the point is
  judged against and the TLL shown, using the same arithmetic as `stat_summary`.

### 3.3 Decisions (`decisions.json`) -- the audit trail
One row per `(serial, slice)`:
```
{"serial":"US65080406","slice":{"Band":"HighBand"},"action":"remove|rerun|keep",
 "reason":"...","evidence":{"pts":334,"max_sigma":18.5,"basis":"dist","run":"2026-07-22"},
 "source":"recommended|manual","approved":false,"by":"","when":""}
```
- `rerun` = likely a test / fixture / station problem (fails every point; fails in some runs only; shared with other DUTs at the
  same frequency). It is NOT a removal -- it is a request for new data, and it stays in the as-collected numbers.
- `remove` = repeatable outlier or unit-specific defect, justified by evidence, removable from the cleaned set.
- Only `approved:true` rows are applied. The file is hand-editable (like `bands.json`); the report exports it.

## 4. Analysis engine (`padb_assess.py`, pure Python / DuckDB, no browser)

1. **Slice index.** From `padb_core`'s condition index: `slice = (condition dims x band x temperature)`; units per slice;
   points per unit per slice. Slices below `min_units_per_slice` are flagged inconclusive.
2. **Yield per slice per scenario.** Two denominators, both always shown: **unit yield** (a unit passes a slice if all its points
   pass) and **point yield**. Clopper-Pearson CI on unit yield. As-collected and cleaned side by side.
3. **Unit classification** (reuses existing detectors): gross-failing run (`_exclude_gross_runs` logic), subpopulation / outlier
   (`padb_subpop`, MAD / IQR / Double-MAD bases), systemic vs isolated (shared-frequency test), repeatability
   (`padb_sentinel`: fail -> pass after repair = confirmed, fails-every-point = test issue). Output = `rerun` / `remove` /
   `keep` with the evidence that decided it. Common-cause across units is never auto-removal (same rule as the auto-filter).
4. **Cleaned-set yield** = yield with approved decisions applied; the report shows the delta and the list of removals.
5. **Sensitivity** (3 curves per slice): yield vs spec value; spec needed for `target_yield`; yield vs guard-band.
6. **Sample-size expansion** (section 6).
7. **Cleaned parquet writer** (`padb_assess_apply.py`): source parquet/CSV -> drop rows matching approved `(serial, slice)` rows
   -> same columns, same writer as the sidecar -> `<stem>_cleaned.parquet` + `<stem>_cleaned_decisions.json` (copy of what was
   applied, with the source file's size/mtime/row count and a content hash) + `<stem>_cleaned_report.html`.
   Row-level mask, so "serial 6 in highband only" leaves serial 6 in every other band. Verification: row count in = out +
   removed; every removed row matches an approved decision; no other row changed.

## 5. Interactive report (`<stem>_assess.html`)

Self-contained; the engine pre-computes the heavy per-unit / per-slice summaries and embeds them (like the other aggregate views);
the page does the scenario arithmetic and re-tallying client side, so scenarios are instant.

- **Scenario bar:** pick / clone / edit a scenario (spec, ranges, uncertainty mode and M.U./DEnv/G.B.); the basis line shows the
  exact limit and uncertainty in force.
- **Yield table:** rows = slices; columns = units, unit yield (CI), point yield, as-collected vs cleaned, delta; inconclusive
  slices greyed with the reason. Click a slice -> its units.
- **Recommendations:** per `(serial, slice)`, grouped Re-run / Remove / Keep with the evidence and a tick box; "Approve all
  recommended", "Approve none"; manual add / change; live yield update; per-slice removal count (a sanity check flags a slice
  where more than N% of units would be removed).
- **Sanity panel:** removed-vs-kept distributions overlaid, removals concentrated in one station / date / band (a test problem,
  not a unit problem), slices where cleaning flips pass to fail or fail to pass, units appearing in several slices.
- **Sample-size panel** (section 6).
- **Export:** `decisions.json`, `scenarios.json`, CSV of the yield table, and the exact command to run "apply" (the cleaned parquet
  cannot be written from a static page).
- Same house rules as other pages: Filter -> Plot -> Table coupling, active-filters chip, plot==table, busy overlay, state
  persistence (cleared by Reset), no silent filtering, help panel naming what each control affects and its scope.

## 6. Sample-size expansion

The independent sample is the **unit** (DUT averaging rule), not the point. Questions answered per slice and scenario:

1. **Units still needed to demonstrate the spec** at `confidence` / `reliability`:
   - zero-failure demonstration: `n >= ln(1-C) / ln(R)` (22 units for 0.90/0.90... independent of data);
   - with the observed unit failures `f`: smallest `n` such that the one-sided binomial bound on the failure rate is below `1-R`;
   - **margin form** for continuous data: with the observed mean / sigma (or order statistics), the smallest `n` for which the
     tolerance-interval bound (parametric k-factor, or NP TI where n >= ~39 for P=C=0.90) sits inside the spec -- shown with a
     "not reachable at any n" answer when the observed mean is already beyond spec.
2. **Projection:** bootstrap by unit (resample DUTs, not points) to n' units -> distribution of unit yield and of the TI bound at
   n'. Labelled a projection that assumes the sample is representative; the bootstrap CI is reported, not a point estimate.
3. **What-if add units:** type "+k passing units" / "+k units like serial X" to see the yield and CI move. Pure scenario arithmetic.
4. **Per-slice priority:** which slice is limiting (largest n needed, or widest CI) -> where the next units are most valuable.
5. **Guard rails:** a slice with too few units says so; small-n NP TI is `n/a`; a normality warning falls back to NP (same as
   stat_summary); removals shrink n and the page shows the shrunken n beside every claim (cleaning must not hide that the claim
   now rests on fewer units).

## 7. Further capabilities (proposed -- my case, each separable)

Ranked by value / cost. Each is optional; the core (3-6) stands without them.

1. **Process capability** (Cp / Cpk, and a one-sided Cpk for one-sided specs) per slice with a bootstrap CI. Engineers already
   speak in Cpk for spec proposals; it turns "yield" into "margin". Low cost: mean / sigma already computed.
2. **"What spec would we propose?" suggester.** From the cleaned distribution + `target_yield` + the uncertainty basis, propose
   the tightest spec that still gives the target yield with margin, per slice, with the rounding convention typed by the user.
   Directly serves the spec-setting (NPI) workflow the pods are named for. Medium cost (reuses sensitivity curve).
3. **Cross-site and run-to-run comparison inside the report.** Yield per site/run side by side, with the Site Population Check
   verdict, so an onboarding site's removals are judged against the reference. Reuses the compare machinery.
4. **Scenario diff + sign-off bundle.** One folder = source hash, scenarios, decisions, yield tables, report, cleaned parquet, and a
   short PDF summary (Playwright, as the existing PDF reports). This is what makes a spec decision reviewable and reproducible
   months later; it is also where the "approved by / when" fields pay off. Low-medium cost.
5. **Test-point reduction link.** Once slices are clean, hand the cleaned parquet to `padb_testpoint_reduce` (the all-runs study)
   so the test plan is trimmed on clean data, not contaminated data. Zero new maths.
6. **Drift / stability check** across run date within a slice (is the "bad" unit the newest run? a station change?). Cheap
   when `Test Run Datetime` is present; very strong evidence for `rerun` vs `remove`.
7. **Watcher integration.** `padb_watch` already produces analyses from padbloader files; an `assess` tag would produce the
   report automatically for tagged streams and leave the decisions file for a human. Only after the manual flow is trusted.
8. (Global Filter export moved to core -- see section 9 (d).)
9. **Rolled-up yield across tests** (worklist 5, DONE 2026-12-05, `padb_assess/rollup.py`, `padb_assess_rollup.py`). Joins per-(serial, slice)
   pass/fail of one or more assessment jobs on the serial string: a unit passes only if it passes every test it was measured in
   (`--mode all` = units in every test, `any`; `--by slice|job`; removals count as not measured unless `--collected`). Shows the naive
   product of per-test yields beside it (independence assumed), only-failure counts and the limiting test. Describes only.

Deliberately NOT included: automatic removal without approval; any change to how existing views classify pass/fail;
removing common-cause (multi-unit) outliers automatically; a server component.

## 8. Stages (each ends GREEN gate + mutation-proved checks; commit only on request)

| stage | deliverable | proof |
|---|---|---|
| 0 (DONE 2026-12-02) | branch `v4.0`; this plan reviewed; `kind:"assess"` + keys in `SCHEMA`; empty `padb_assess` package; fixtures: synthetic datasets with KNOWN yields, KNOWN outlier units, KNOWN systemic cases, a banded sweep | `qa_jobschema` JS/key coverage; fixture generator test |
| 1 (engine DONE 2026-12-02; stat_summary parity deferred to Stage 4) | slice index + yield engine (unit / point yield, CI, scenarios, uncertainty modes) | independent numpy/scipy oracle on the fixtures; stored-uncertainty arithmetic == `stat_summary`'s four modes |
| 2 (DONE 2026-12-02) | unit classification -> recommendations + decisions file; calls existing detectors | known-outlier recovery; systemic never auto-removed; inconclusive slices; parity with `padb_subpop` / `_exclude_gross_runs` |
| 3 (DONE 2026-12-02) | cleaned-parquet writer + verification (`apply`) | row accounting; every removed row justified; re-analysed through `padb_v2` == independent recompute; mask is unit x slice exact |
| 4 (DONE 2026-12-02; sanity panel + stat_summary parity DONE 2026-12-03 as stage 4b) | interactive report (scenario editor, yield table, recommendations, sanity panel, export) | real-browser checks vs the engine and oracle; plot==table; every control proven by mutation |
| 5 (DONE 2026-12-03) | sample-size panel (+ engine) | closed-form oracle (binomial / k-factor / NP TI), bootstrap CI coverage check on simulated data |
| 6 (DONE 2026-12-03: `padb_make_assess_job.py`, web app Kind = Assessments + panel 3b, `docs/Spec_Assessment_Guide.md`, `qa_assess_stage6`) | `qa_webapp`, `qa_jobs_table`, doc checks; gate GREEN |
| 7e (DONE 2026-12-04) | sign-off bundle (`padb_assess/bundle.py`, `padb_assess_bundle.py`) | `qa_assess_stage7e` |
| 7f parts 1-2 (DONE 2026-12-04) | test-point reduction link; watcher `assess` tag | `qa_assess_stage7f` |
| Worklist 1 (DONE 2026-12-04) | per-slice normality check of unit worst margins (`padb_assess_normality.py`) | `qa_assess_normality` |
| 7f part 3 (DONE 2026-12-04) | cross-site unit yield side by side (`padb_assess_sites.py`, bundle) | `qa_assess_stage7f3` |
| Worklist 2, 4a, 4b, 5 (DONE 2026-12-05) | pre-test point set (e1036e8); rolled-up yield (4cd8d18); yield sensitivity (6584556); early-warning margin (e393697) | `qa_assess_pretest`, `qa_assess_rollup`, `qa_assess_sensitivity`, `qa_assess_earlywarn` |
| 7+ | section 7 extras, in the order the user picks | per extra |

## 9. Risks and open questions

- **Entangled uncertainty off Room.** `split` mode overrides the stored rolled-up value; it must always be labelled as an
  assumption. Default stays `stored`.
- **Yield flattery.** Cleaned yield is only ever shown next to as-collected yield, with n and the removed units. Report text
  never says "yield" without saying which.
- **Large datasets.** The slice index must run on the DuckDB path (millions of rows); the report embeds per-unit / per-slice
  summaries, not raw points. Giant inputs follow the `padb_sizeguard` rules.
- **Slice explosion.** Dimension x band x temperature can produce thousands of slices; the report needs sorting / filtering
  and a "worst first" default (limiting slice first).
- **Resolved 2026-12-02 (David):**
  (a) Default slices = datasheet bands: the band file if present (`bands.json` / canonical SG6311A bands), else the spec's own
  frequency-varying segments, else a data-derived split flagged "edit me"; a datasheet that bands on a condition uses the
  carrier-axis band files; offset axes get no bands; edge rule `lo <= x < hi`.
  (b) A unit fails a slice if any of its runs fails there (runs listed); statistical outliers are a SEPARATE flag (a unit can pass
  every point and still be an outlier).
  (c) `rerun` means RE-TEST at the station, so the output is a **re-test list** (serial, band, reason, evidence), not a PADB
  filter; the existing fail -> pass-after-repair logic confirms it from the new runs; an extraction serial-list filter pulls just
  those units' new data afterwards.
  (d) **Global Filter export is CORE (was extra 8):** approved `(serial, slice)` decisions expand to GF entries (band -> the
  measured frequency boxes, serial, port, condition, temp) so the existing views show the cleaned population with no parquet
  round trip. The GF is browser-local, so the decisions file stays the authority and the cleaned parquet the durable output;
  re-export when the band file changes.
