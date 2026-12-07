# Spec assessment guide (v4.0)

What this is for: you have a dataset of measurements against a datasheet limit and want to answer, with evidence, *"how many units meet the spec, what would the spec have to be, which units are the problem, and how many more units do I need before I can make the claim?"* -- without silently changing the data.

An assessment **never modifies your data**. It reads the dataset, shows the numbers for a spec basis you choose (a *scenario*), recommends what to do with outlying units, and records what *you* approve. Only the separate "apply" step writes a cleaned copy, and only for removals you approved.

## The flow

1. **Have a plot job** for the dataset (a padbloader parquet turned into a job, a compare job, or any `*_v2_job.json` with a `csv_path` / `parquet_path`).
2. **Create the assessment job** -- from the web app (section *3b. Spec assessment*: pick the plot job, optionally name it, **Create assessment job**) or from a terminal:

   ```powershell
   py padb_make_assess_job.py <plot_job.json> [--name STEM] [--slice-by Mode,Port] [--min-units 6] [--confidence 0.90] [--reliability 0.90] [--target-yield 0.90] [--force]
   ```

   It writes `<stem>_assess_job.json` beside the plot job. The job inherits the data source and axis settings through `from_job` (the dataset is described once) and gets its **own** results folder, `<stem>_assess_results` -- the plot job's folder is never touched. Nothing is published. An existing assessment job is **kept** unless you pass `--force`, so a hand-edited one is never clobbered.
3. **Run it.** In the web app set **Kind = Assessments** in the Jobs table, tick it, **Run Selected**; or `py padb_assess.py <assess_job.json>`. This classifies the units, merges recommendations into `decisions.json` (existing decisions are never lost) and builds `<stem>_assess.html`. The **Results** link opens it.
4. **Work in the report** (below): pick or edit a scenario, read the yield table, approve or reject recommendations, check the sanity panel, ask the sample-size questions. **Download decisions.json** when done (a static page cannot write files).
5. **Apply** (optional, only if you want a cleaned copy):

   ```powershell
   py padb_assess_apply.py <assess_job.json> --dry-run
   py padb_assess_apply.py <assess_job.json>
   py padb_assess_apply.py <assess_job.json> --verify
   ```

   Writes `<stem>_cleaned.parquet` (the source rows minus the approved removals; same columns and order), a record of exactly what was applied with fingerprints of the source and the output, and a before/after page. `--verify` re-checks a cleaned file against its source at any later time. Plot the cleaned parquet like any other dataset.

## Job keys (assessment)

| key | meaning |
|---|---|
| `analysis` | `"spec_assessment"` -- what makes a job an assessment |
| `from_job` | an existing plot job to inherit data source and axis settings from (the assessment's own keys win) |
| `parquet_path` / `csv_path` / `compare_csv` | the data, if not taken from `from_job` |
| `slice_by` | which condition dimensions define a slice (default: datasheet bands x temperature x condition dimensions) |
| `scenarios_file`, `decisions_file` | default `scenarios.json`, `decisions.json` in the results folder |
| `min_units_per_slice` | fewer units than this = *inconclusive*, never a recommendation (default 6) |
| `confidence`, `reliability` | for yield intervals and sample-size claims (default 0.90 / 0.90) |
| `result` | for a padbloader file with several results per algorithm (e.g. harmonics dBc + Carrier/Impurity Power dBm): the ONE result to assess (default: the plot job's `result_default`, else the only result with limits; otherwise an error lists them). The other results are never scored and `apply` leaves their rows untouched. Generator: `--result` |
| `target_yield` | the unit yield the verdicts and sample-size questions aim for (default = `reliability`) |

All are in the job schema (`padb_jobschema`), so the job editor's Review step and `padb_analyze` validate them.

## Words used in the report

- **Slice** -- one band x temperature x condition combination. **Unit** -- one serial number; *the independent sample*.
- A unit **passes a slice** when none of its scored points in that slice fails (strictly above the upper limit / below the lower). **Unit yield** = passing units / units; the interval is Clopper-Pearson at the chosen confidence. **Point yield** is shown beside it.
- **Scenario** -- a named spec basis (spec, uncertainty) applied live in the page. It changes which limit points are judged against; it never edits data. Uncertainty is *stored* (the database's one rolled-up M.U.+DEnv+GB, the default), a single *total*, or a typed *split* (labelled "assumption, not stored data"). Judging is limit-first, as in every other view.
- **Recommendation** -- `rerun` (looks like a test / fixture / station problem: new data needed, *not* a removal), `remove` (repeatable outlier or unit-specific defect, with the evidence), `keep`. Only decisions you **approve** are ever applied.

## Sanity checks (on by default in the report)

Before trusting a cleaned yield, the report asks: *Where are the removals?* (piled on one station, date or slice value is a test problem, not a unit problem -- one-sided hypergeometric p <= 0.05 with >= 3 removals and >= 3 on that value is flagged); *removed vs kept* (worst-margin distributions on shared bins); *which slices change verdict* when the removals are applied (meets / below target yield / inconclusive, collected vs cleaned); *units removed from several slices* (removed from every slice they were measured in = a unit-level problem).

## Sample size -- "how many more units?"

Per slice, on the **cleaned** units (a removal shrinks n and the page shows the shrunken n beside every claim):

- **Zero-failure demonstration** -- the smallest n with R^n <= 1 - C (22 units at 0.90 / 0.90), independent of the data.
- **With the observed failures** -- the smallest total n for which the one-sided binomial bound on the unit failure rate is under 1 - target, *assuming every added unit passes*.
- **Margin form** -- each unit's worst margin to the limit treated as a normal sample: the smallest n whose one-sided tolerance bound stays on the passing side, or "not reachable at any n" when the mean is already at or beyond the spec. A normality assumption, labelled.
- **Projection to n units** -- exact binomial quantiles of the unit yield and a seeded unit bootstrap of the margin bound. The interval is the answer; it assumes the sample is representative.
- **What-if** -- "+a passing, +b failing units" or "+k units like serial X".
- **Priority** -- the slice that needs the most units is the limiting one; add units there first.

## Process capability (Cpk)

Per slice, on the cleaned units: **Cpk = mean worst margin / (3 x its standard deviation)**. Each unit contributes the margin of its worst scored point to the nearest limit, so a one-sided spec is handled without a special case. Read it as the capability of the unit's **worst point**: it is lower than a Cpk pooled over all points, and it does not mix the spread between frequencies into sigma. **Cp is not given** (a margin carries no spec width). The interval is a seeded bootstrap over units at the job's confidence; it is a little narrow at small n, and Cpk assumes roughly normal margins (the **Normality of margins** section of the page tests that). A slice is **capable** when the *lower* end of its interval is at or above the target (job key `cpk_target`, default 1.33; type another in the box; blank = the job's). *Not demonstrated* means the estimate reaches the target but the lower end does not: more units, not a different spec.

## Spec suggestion

Per slice, on the cleaned units: **the tightest spec under which the units you measured still demonstrate the target unit yield** (the target in the sanity panel, default the job's `target_yield`), at the job's confidence. A unit passes when the spec moves outward by at least the amount its worst point is beyond the limit, so the answer is a *shift* of the spec (negative = it could be tighter) and, where a slice has one spec value, the absolute spec. Two typed inputs: **extra margin (guard)** is added outward to the tightest spec, and **round to a multiple of** rounds the result *outward* (never inward, so rounding can only keep or raise the yield). Defaults come from the job keys `suggest_guard` and `suggest_step`. The page shows, per slice, the yield now, at the tightest spec and at the suggestion, each with its lower bound, and one line giving the single shift that satisfies every conclusive slice and the slice that binds it.

Read it as a statement about *these units*, not about the product: it is a sample-based proposal, a different population needs it re-derived. When a slice has too few units to demonstrate the target whatever the spec (12 units cannot at 0.90 / 0.90; 22 are needed with no failure), it says so: more units, not a different spec. Nothing here changes a verdict or a decision.

## Drift and stability

Before you remove a unit, ask whether the *test* changed. Per slice, over every unit collected (removals do not change this section), the page shows: a **trend of the unit's worst margin over run date** (Kendall tau-b; a negative tau means later units sit closer to or past the limit), and whether the **failing units are piled up on one station or one date** more than chance allows (and whether they sit on the newest date). A slice with a pattern is pointing at the test conditions: re-run before removing. The head line says how many tests were run and how many flags chance alone would give, because the p-values are **not** corrected for the number of slices: a flag is a pointer, not proof. Needs run dates on >= 3 distinct days for the trend and >= 3 failing units for the concentration tests; a slice below the minimum units is shown grey and never flagged. Station and date are the only run attributes the data carries (a condition such as firmware is a slice dimension, i.e. separate slices). Nothing here changes a recommendation or a decision.

## Gondor evidence

Put what Gondor knows about your flagged units next to them. Write a `gondor_evidence.json` next to the results (or name it with the `gondor_evidence` job key) of the form `{"version": 1, "units": {"US65080427": {"facts": [{"kind": "station", "text": "failed on one station only", "date": "2026-11-30", "source": "..."}]}}}`; kinds are station, code, firmware, rerun_reason and note. The "Gondor evidence" section lists every unit failing at least one slice (it follows your scenario edits live) with its facts, and, for units with no facts yet, the Gondor Results Tool command that would look them up (set `gondor_model` to add `--model`). To build the file from the Gondor Results Tool, run `/run-history` for the unit there (focus it on the test you assess), then `py padb_gondor_evidence.py <its history .csv> --out <results folder>\gondor_evidence.json --test <word> [--merge]`: it reads the CSV only and writes the facts (a failure confined to one PC, test code / firmware changes with any result flip, a low-overlap note). A **record-mode** CSV (`--record`) works the same way and its `_failures.csv` beside it is read automatically (or `--failures F.csv`, `--no-failures` to skip): you also get which sub-tests failed (in how many data sets, the worst margin, whether the latest data set still fails, is the first failure, or cleared), datapoint-count changes, aborted runs and a hotter/colder-failing-runs note. A unit keeps at most 50 facts, most useful first; `--test` avoids the cut. Code and firmware are blank for runs whose log the tool did not read. Nothing is searched from the page or by padb-tools: run the command yourself, then add the facts to the file and rebuild. The facts are for your judgement only; they never change a verdict, a recommendation or an approval, and the page is identical without them. A missing or malformed file is a warning.

## Purpose profiles

Set `"purpose": "NPI"` (or Production, Case study, Onboarding) in the assessment job and the page opens with a **Workflow** checklist: which sections to read in which order, what to look for in each, and the cautions for that purpose. Tick steps off as you go (remembered in the browser); a step's name jumps to its section; four steps show a live status line. To change or add profiles, name a JSON file with `purpose_file`: `{"profiles": {"My test": {"title": "...", "goal": "...", "steps": [{"section": "Yield per slice", "look": "..."}], "cautions": ["..."]}}}` (sections must be page headings such as Yield per slice or Export). It is guidance only: it never changes a number, a verdict or a decision.

In the web app, open **3b. Spec assessment** and expand **Purpose / workflow (optional)**: choose a purpose (a preview shows its steps), optionally name a profiles file in the Data folder, then either tick it into **Create assessment job** or use **Apply to this job** on an existing assessment (None removes it). Re-run the assessment to rebuild its report.

## Known differences and limits

- **stat_summary parity.** The assessment starts from the stored *spec*. `stat_summary` in its default mode reads the data's *limit* as the spec, so its TLL is lower by the stored uncertainty. With `uncertainty_includes: "unknown"` (what the padbloader adapter writes) the two agree.
- The page re-does the scenario arithmetic in JavaScript; the Python engine is held equal to it by `qa_assess_stage4*`.
- A page cannot write `decisions.json`: download it from the page into the results folder, then run apply.
- Plots and assessments are separate: re-running the plot job does not touch the assessment, and vice versa.

## Sign-off bundle

When the decisions are approved and `padb_assess_apply.py` has written the cleaned parquet, `py padb_assess_bundle.py <assess_job.json>` gathers everything into one folder `<results>\<stem>_signoff_<stamp>`: the job, scenarios, decisions, the interactive report, the cleaned parquet with its record, `yield_tables.csv` (unit yield per scenario and slice, as collected and after the approved removals, and the change against the first scenario), `SIGNOFF.txt` and `summary.html` (`--pdf` adds `summary.pdf`), and `manifest.json` with the source file's sha256, every file's hash, the differences between scenarios, and who approved what and when. The status line says READY only when every removal and rerun is approved, the report is built, and the cleaned parquet matches the approvals and verifies; otherwise it lists why (`--strict` refuses to write instead). Months later, `py padb_assess_bundle.py --verify <folder> --job <assess_job.json>` re-checks every hash and recomputes the yield table from the bundle's own scenarios and decisions. The bundle only reads and copies; an existing folder is never replaced without `--force`.

## Trimming the test plan on cleaned data

After you have approved removals and run `padb_assess_apply.py`, `py padb_assess_reduce.py <assess_job.json>` runs the test-point reducer (`padb_testpoint_reduce.py`, report only) on the CLEANED parquet instead of the contaminated source. It refuses if the cleaned file was changed after it was written or no longer matches the approvals in decisions.json (`--allow-stale` lets a stale one through with a warning). Options after `--` go to the reducer (`-- --mode target --target-pct 30`). The report lands in `<results>	estpoint_reduce` with a `.source.json` naming the hashes of the cleaned file and the source.

## Assessments from the watcher

Start the watcher with `--assess` (optionally `--assess-purpose NPI`), or set `"assess": true` (and `"assess_purpose"`) for a stream in the streams file. After each successful analysis it writes an assessment job under `<result folder>ssess\`, runs `padb_assess.py`, and records the outcome in the watcher ledger. The recommendations are all UNAPPROVED: a person opens the report, decides, approves, and runs apply. A failed assessment never marks the analysis failed.


## Comparing sites

For data merged from several sites (a compare file, or a `Site: <name>` key in the Group text) run `py padb_assess_sites.py <assess_job.json>`. It writes `<stem>_sites.csv` and `.html` beside the report: for every slice (band, temperature, condition) each site's units, unit yield and interval after your approved removals, and for each other site the difference to the primary site in percentage points. The primary is `--primary SITE`, else `primary_site` in the job, else the first site. Verdicts: **similar** (the intervals overlap), **different** (they do not; a pointer, since many slices are compared), **inconclusive** (a site has fewer units than `min_units_per_slice`; no verdict is given) and **missing** (a site has no units there). It describes only and changes no decision. The sign-off bundle includes the same table when the data has a Site dimension.

## Checking that margins are normal

Cpk and the margin form of the sample-size rule assume the unit worst margins are roughly normal. `py padb_assess_normality.py <assess_job.json>` tests that per slice and writes `<stem>_normality.csv` and `.html` (Shapiro-Wilk W and p, skewness, excess kurtosis, a Q-Q plot), once for the units you keep and once for every collected unit. If removing a unit changes the verdict the row says so (`flips`): a slice that looks normal only after its worst unit was removed is not evidence of normality. With fewer than 20 units the test sees only gross departures, so "no_evidence_against" is weak; every such row carries that note. `--alpha` sets the significance level (default 0.05). It describes only and changes no decision or number. The same test is also on the report page (section **Normality of margins**, recomputed live as you approve removals, with the kept and all-units verdicts side by side).

## Assessment tools in the web app

Panel **3c. Assessment tools** runs the command-line tools from the page: choose an existing assessment job, then build the sign-off bundle, verify a bundle, reduce test points on the cleaned data, compare sites, check normality, propose a pre-test point set, roll yield up across several assessment jobs, see yield sensitivity per removal, or test an early-warning margin. Each appears under Running Jobs with its live log; every tool except the bundle, verify and reduce links its page when it finishes. For rolled-up yield, pick the other assessment jobs in "Also include" (the job chosen at the top is always part of it; it is refused while any joined job is running). They only read the assessment and write new files beside it, and they are refused while that assessment is queued or running. In the **PadbLoader watcher** panel, ticking "also build a spec-assessment report" makes each analysed file also get an assessment report (every recommendation unapproved); the status table links it.

## Pre-test point set

`py padb_assess_pretest.py <job>` answers: if the full sweep is too slow to run on every unit first, which few points would have flagged the units that failed? Per slice it takes the units that stay and picks the fewest points that catch every failing one. Trust the **leave-one-unit-out** rate (would a set built without this unit still have caught it?), not the in-sample 100%. A slice with fewer than three failing units keeps its whole sweep. `--seconds-per-point` shows the time saved per unit. It only knows the failure modes seen in this sample and overfits small samples: use it as a screen to run first, never as the release test.

## Rolled-up yield

`py padb_assess_rollup.py <job> [<job2> ...]` answers: what share of units pass every test they were measured in? Each slice of each job is a test (`--by job` makes each whole job one test). Units are matched on the exact serial string, so jobs from different datasets only line up when they spell serials the same way. By default the population is the units measured in every test (`--mode any` takes every unit and skips tests it was not measured in); approved removals count as not measured (`--collected` ignores them). Read the roll-up beside the **naive product** of the per-test yields: the product assumes independent failures and is usually lower, because the same units tend to fail several tests. **Only-failure** counts the units whose single failing test this is; the test with the most is the limiting test, the one whose fix would raise the roll-up most. A test where every unit was removed drops out of the roll-up, so check the test list.

## Yield sensitivity per removal

`py padb_assess_sensitivity.py <job> [--target-yield 0.90]` shows how much each single removal moves a slice's unit yield. For every failing unit still kept it gives the yield if that unit were removed too; for every approved removal, the yield if the removal were reversed; each with the lower bound, the verdict before and after (meets / below / inconclusive) and whether that one change flips the verdict. The slice table adds **removals to target**: how many failing units would have to be taken out for the yield (or its lower bound) to reach the target, and how many units would be left. Removing a failing unit never lowers a yield, so use the table to see how much of a claim rests on removals: a verdict that flips on one removal is fragile, and a target reached only after removing many units says the slice does not meet it. Early-warning margin (item 4b) is not built yet.

## Early-warning margin

`py padb_assess_earlywarn.py <job> [--points 100,480,700 | --every 4]` asks: if only a few points are measured first, how well does the worst margin there predict the unit's final worst margin over the whole sweep? Pass the points of a pre-test set with `--points`, or let it take every N-th point of each slice. Per slice it gives the correlation (Pearson, Spearman), the least-squares line and its leave-one-unit-out error, and the gap between screening and final margin (a screen is never worse than the final margin, so it is always optimistic about a unit). With enough failing units (`--min-fail`, default 3) it adds a warning rule: flag a unit when its screening margin is at or below the largest screening margin among the failing units, with the units flagged, the false alarms and a leave-one-unit-out catch rate. With about 15 units these are leads, not numbers to quote; failure modes not in the sample are not covered.
