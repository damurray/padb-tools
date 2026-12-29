# PADB Cross-Site Comparison — One-Page Steps

Compares two sites' data (e.g. an established site vs. a newly-stood-up site's first production units) without hand-merging CSVs. A corner case — mainly useful once, the first time a new site comes online — built on top of the normal Interactive (V2) pipeline, not a separate tool.

## 1. Have two already-extracted CSVs

Each site needs its own scatter CSV already produced by the normal extract step — same pod (or that pod's site-converted counterpart, see `padb_convert_site.py` in `PADB_Tools_Guide.md`) run at each site. If you haven't extracted one or both yet, do that first — see `Interactive_Mode_Cheatsheet.md` steps 1–2.

## 2. Fastest path — the webapp

```
py C:\apps\padb\tools\webapp\padb_web.py
```
- Open **"3a. Compare sites (two extracted PADB-R CSVs)"** — collapsed by default, click the header to expand.
- Pick a CSV for **Site A** and **Site B** (auto-discovered from every already-extracted CSV on disk), give each a short name (e.g. `SR` / `AMC2`), and pick the **Primary site** — the reference population for the Site Population Check.
- Long CSV lists: use the **filter box** to narrow both dropdowns by name (same idea as the Jobs table's Name filter), and **Refresh CSVs** to re-scan disk without reloading the page (e.g. after a new extraction lands). The dropdowns and Description field are wide enough for long file names.
- Click **Check compatibility** first (shows "Checking..." while it runs). It always warns (never blocks) on soft gaps — missing temperatures/ports, non-overlapping frequency ranges. It **blocks** on a genuine measurement-unit mismatch (e.g. dBc vs. dBm) *or* an x-axis unit/column mismatch (e.g. one site's CSV is carrier frequency in MHz, the other is offset frequency in Hz) — check **Override and proceed anyway** if you're sure that's what you actually want.
- Click **Create & Run** (shows "Creating & queuing..." while it runs). Builds the job.json and queues it — no hand-written file needed. If Site A's real x-axis isn't the tool's own MHz-carrier-frequency default, `x_col`/`x_label`/`x_unit` are set automatically in the generated job.json so the axis isn't mislabeled. If another compare job is already running, this one queues behind it — the status card shows `queued (N ahead)`, not just a bare "queued". New jobs default to **local-only** (no publish) on purpose.

## 3. Or write the job.json by hand

```json
{
  "description": "SG6311A <Analysis> — SR vs AMC2",
  "title_prefix": "SG6311A <Analysis> Compare",
  "compare_csv": {
    "SR": "C:\\path\\to\\sr_run_results\\padb\\Scatter.csv",
    "AMC2": "C:\\path\\to\\amc2_run_results\\padb\\Scatter.csv"
  },
  "primary_site": "SR",
  "results_dir": "your_analysis_compare_results",
  "publish_to": ""
}
```
- `compare_csv` replaces `csv_path` entirely — 2+ site names required. Every backslash doubled, same as any other job.json.
- `primary_site` defaults to the first key if omitted. It only matters for the Site Population Check (below, on boxplot/`stat_summary`/`summary`) — no effect on any other view.
- Omit `"views"` for the normal auto-detection (Room-only → `scatter`+`boxplot`+`reference`+`summary`+`stat_summary`; multi-temp → all six) — same rule as any other V2 job. A no-swept-x compare (switching speed) auto-routes to a `histogram` instead.
- Set `publish_to` explicitly (even to a real path) — an ad-hoc comparison shouldn't silently inherit the default publish location. A compare job with no `publish_to` at all now defaults to a `PADB-Compare` share tree (added 2026-08-24), same pattern as `PADB-Simple`/`PADB-Interactive` for other job types — `"publish_to": ""` opts out.
- If the two sites' x-axis isn't the default MHz carrier frequency, set `x_col`/`x_label`/`x_unit` by hand to match your sibling non-compare job.json (e.g. `"x_col": "Frequency Offset (Hz)"`) — the webapp's Create & Run does this automatically, but a hand-written job.json needs it set explicitly.

## 4. Run it

```
py C:\apps\padb\tools\padb_v2.py "C:\path\to\your_analysis_compare_job.json"
```
No separate extraction step — both CSVs already exist. Re-run this alone any time you tweak the job.json; nothing here touches PADB-R.exe.

## 5. Review — what's different from a normal V2 page

Open `results_dir\index.html` → the boxplot, `stat_summary`, or `summary` view. Two things only appear on these three, not on a single-site page or on `env_coverage`/`distribution`:
- **Coverage-gap banner** (always visible, above the plot) — lists what one site has that the other doesn't (e.g. missing temperatures/ports). Numeric formatting differences between sites (e.g. `-100.00` vs `-100`) never falsely show up as a gap.
- **"Site Population Check" button** — tests each non-primary-site DUT's value at each frequency/temperature against the k×IQR fence built from the primary site's own population there (same fence/k×IQR control the page's own outlier detection already uses). Three tables, in order:
  1. **Per-DUT summary** — checked/outside counts, high/low split, and a **suggested triage tag**: station/systemic issue (shared with other DUTs) beats bad DUT (isolated, toward-failing) beats isolated-worth-a-look beats below-population/benign beats ambiguous. A suggestion, not a verdict. **Boxplot only** (added 2026-08-24): also **Dup runs** / **Genuinely repeated freqs** columns — a DUT's "Checked" count can be inflated either by genuinely broader condition coverage or by real repeat measurements, and these columns tell the two apart instead of leaving it ambiguous.
  2. **Frequency clusters** — every point where 2+ distinct DUTs are simultaneously outside. Several independent DUTs failing at the identical spot points at the station/fixture, not any one DUT.
  3. **Per-point detail** — every checked point, for drill-down, tagged high/low and (for a one-sided spec) **"OUTSIDE (benign)"** when the deviation is on the side that can't fail spec — a real population difference, not a compliance concern. **Boxplot only**: **"SR dup pts"** / **"Site dup pts"** columns (both sides, added 2026-08-24) list which DUTs at that point have more than one raw row (e.g. `US65080419×2`), so you can tell if the fence's own `n` is inflated by a repeated unit.
- Narrowing the frequency range (drag-zoom or the number inputs) scopes all three tables to that window — a note in the summary line says so.
- **Export CSV (All)** / **Export CSV (Outside only)** (added 2026-08-24, all three views) download the per-point detail table as-is, with a metadata header (timestamp, primary site, frequency window).

See `Interactive_Plots_User_Guide.md` → **Cross-Site Comparison** for the plain-language version, and `PADB_Tools_Guide.md` → **Cross-Site Comparison (`compare_csv`)** for the full mechanism.

## 6. Known gaps

- The Site Population Check is now on **all six views** — `boxplot`, `stat_summary`, `summary`, `env_coverage`, `distribution`, and `histogram` (switching-speed compares). `env_coverage`/`distribution` add a selectable fence basis (Room vs ΔEnv-drift / Absolute vs ΔTemp) and a live `k`; `histogram` has no Global Filter, so it cleans via CSV export/edit/import instead.
- The check compares only exact-matching frequencies between the two sites' sweeps — a frequency present in only one site reports `n/a`, not a near-match guess.
