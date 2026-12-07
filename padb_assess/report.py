"""Build the interactive assessment report `<stem>_assess.html` (docs/V4_PLAN.md section 5).

    out = build_report(cfg, out_path=None, recommend=True)

Self-contained (no server, no CDN). The engine does the heavy work once -- classification per named scenario, the merged
decisions -- and embeds it with the scored rows as plain column arrays; the page does the scenario arithmetic and the
re-tallying itself, so editing a spec, a range or the uncertainty updates every yield instantly. The page's arithmetic is a port of
`engine.evaluate`; qa/qa_assess_stage4.py holds the two together in a real browser.
"""
from __future__ import annotations

import datetime
import html
import json
from pathlib import Path

import numpy as np

from . import VERSION
from .capability import DEFAULT_CPK_TARGET
from .classify import classify
from .engine import _slice_column, load_frame
from .evidence import load_evidence
from .formats import load_json, slice_key, validate_decisions, validate_scenarios
from .job import ensure_scenarios
from .purpose import build_workflow
from .recommend import merge_decisions, pick_scenario
from .report_js import CSS, JS

REMOVAL_WARN = 0.20      # a slice losing more than this share of its units gets a sanity note


def _col(a):
    """float array -> list with NaN as None (JSON has no NaN)."""
    a = np.asarray(a, dtype=float)
    return [None if not np.isfinite(v) else float(v) for v in a]


def _json(o):
    return json.dumps(o, separators=(",", ":"), allow_nan=False).replace("</", "<\\/")


def _z_rel(r):
    from scipy.stats import norm
    return float(norm.ppf(r))


def _ktab(r, c):
    from .samplesize import k_table
    return k_table(r, c)


def build_report(cfg, out_path=None, recommend=True, params=None):
    """-> {"problems": [...], "written": path|None, "bytes": int}. Never raises on data problems."""
    res = {"problems": [], "written": None, "bytes": 0}
    frame, pr = load_frame(cfg)
    res["problems"] += pr
    if frame is None:
        return res
    ensure_scenarios(cfg)
    sdoc, errs = load_json(cfg["scenarios_file"], "scenarios")
    bad = list(errs) + (validate_scenarios(sdoc) if not errs else [])
    if bad:
        res["problems"] += ["error: " + b for b in bad]
        return res
    scenarios = sdoc["scenarios"]
    default, _ = pick_scenario(sdoc)
    min_units = int(cfg.get("min_units_per_slice", 6))
    # ---- recommendations per named scenario; decisions = existing file merged with the default scenario's
    recs = {}
    for name, sc in scenarios.items():
        try:
            recs[name] = classify(frame, sc, min_units=min_units, params=params)["decisions"] if recommend else []
        except ValueError as exc:
            res["problems"].append("warning: scenario %r could not be classified: %s" % (name, exc))
            recs[name] = []
    existing = None
    if Path(cfg["decisions_file"]).exists():
        existing, errs = load_json(cfg["decisions_file"], "decisions")
        if errs or validate_decisions(existing):
            res["problems"] += ["error: " + e for e in (errs or validate_decisions(existing))] + ["error: decisions file is invalid: report not built"]
            return res
    merged, _rep = merge_decisions(existing, recs.get(default, []))
    # ---- rows as column arrays
    rows = frame.rows
    dims = frame.slice_dims
    if dims:
        cols = {d: _slice_column(frame, d).astype(str).to_numpy() for d in dims}
        tuples = list(zip(*[cols[d] for d in dims]))
    else:
        tuples = [()] * len(rows)
    def _rank(t):
        out = []
        for d, v in zip(dims, t):
            vals = frame.dim_values.get(d, [])
            out.append(vals.index(v) if v in vals else len(vals))
        return out
    uniq = sorted(set(tuples), key=_rank)
    sid = {t: i for i, t in enumerate(uniq)}
    slices = []
    for t in uniq:
        sl = dict(zip(dims, t))
        slices.append({"dims": sl, "key": slice_key(sl)})
    stations = sorted(rows["station"].astype(str).unique())
    dates = sorted(rows["date"].astype(str).unique())
    stix, dtix = {v: i for i, v in enumerate(stations)}, {v: i for i, v in enumerate(dates)}
    serials = sorted(rows["serial"].astype(str).unique())
    six = {s: i for i, s in enumerate(serials)}
    data = {"n": int(len(rows)), "u": [six[s] for s in rows["serial"].astype(str)], "s": [sid[t] for t in tuples], "x": _col(rows["x"]), "v": _col(rows["v"]),
            "lh": _col(rows["lim_hi"]), "ll": _col(rows["lim_lo"]), "sh": _col(rows["spec_hi"]), "sl": _col(rows["spec_lo"]),
            "uh": _col(rows["unc_hi"]), "ul": _col(rows["unc_lo"]),
            "st": [stix[v] for v in rows["station"].astype(str)], "dt": [dtix[v] for v in rows["date"].astype(str)]}
    job_path = Path(cfg.get("_job_path") or "assess_job.json")
    ev_path = cfg.get("gondor_evidence") or str(Path(cfg["results_dir"]) / "gondor_evidence.json")
    evidence, ev_problems = load_evidence(ev_path if (cfg.get("gondor_evidence") or Path(ev_path).exists()) else None)
    res["problems"] += ev_problems
    wf_section, wf_script, wf_problems = build_workflow(cfg)
    res["problems"] += wf_problems
    meta = {"serials": serials, "slices": slices, "slice_dims": list(dims), "dim_values": frame.dim_values, "x_label": frame.x_label, "x_unit": frame.x_unit,
            "stations": stations, "dates": dates, "reliability": float(cfg.get("reliability", 0.90)), "z_rel": _z_rel(float(cfg.get("reliability", 0.90))), "ktab": _ktab(float(cfg.get("reliability", 0.90)), float(cfg.get("confidence", 0.90))), "target_pct": round(100.0 * float(cfg.get("target_yield", cfg.get("reliability", 0.90))), 6),
            "cpk_target": float(cfg.get("cpk_target", DEFAULT_CPK_TARGET)), "suggest_guard": float(cfg.get("suggest_guard") or 0.0), "suggest_step": float(cfg.get("suggest_step") or 0.0), "min_units": min_units, "confidence": float(cfg.get("confidence", 0.90)), "removal_warn": REMOVAL_WARN,
            "state_key": "%s|%s" % (job_path.stem, len(rows)), "job_name": job_path.name, "title": str(cfg.get("description") or job_path.stem),
            "notes": frame.notes, "gondor_model": cfg.get("gondor_model") or None}
    out = Path(out_path) if out_path else Path(cfg["results_dir"]) / (job_path.stem.replace("_assess_job", "").replace("_job", "") + "_assess.html")
    out.parent.mkdir(parents=True, exist_ok=True)
    page = _page(meta, data, scenarios, default, recs, merged["decisions"], dims, frame, evidence, (wf_section, wf_script))
    out.write_text(page, encoding="utf-8")
    try:
        import padb_compress
        padb_compress.compress_html(out)
    except Exception as exc:                          # compression is an optimisation, never a failure
        res["problems"].append("warning: page not compressed: %s" % exc)
    res["written"], res["bytes"] = str(out), out.stat().st_size
    return res


def _page(meta, data, scenarios, default, recs, decisions, dims, frame, evidence=None, workflow=("", "")):
    e = html.escape
    man_dims = "".join('<label>%s <select id="man_dim_%d"><option value="">(any)</option>%s</select></label>'
                       % (e(d), i, "".join('<option>%s</option>' % e(v) for v in frame.dim_values.get(d, []))) for i, d in enumerate(dims))
    notes = "".join("<li>%s</li>" % e(n) for n in meta["notes"])
    return """<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Spec assessment</title>
<style>%(css)s</style></head><body>
<header><h1>Spec assessment</h1><span class="sub">%(title)s</span><span class="sub">%(rows)d points &middot; %(units)d units &middot; %(nsl)d slices</span>
<button id="btn_help" type="button" title="What each control does">&#9432; Help</button><button id="btn_reset" type="button" title="Discard the edits and approvals made in this page and go back to the files it was built from">Reset</button></header>
<main>
<div id="help" class="note"><b>How to read this page.</b> Every number is recomputed in this page from the measured points. A <b>scenario</b> describes a spec basis (a spec, optional frequency ranges,
and how the uncertainty is treated); it never changes the data. The <b>yield table</b> shows, per slice, how many units pass: a unit passes a slice only if every scored point of it in that slice passes.
The independent sample is the unit, so the interval is Clopper-Pearson on units. <b>Recommendations</b> come from the engine for the scenario as saved in the file; ticking one approves it.
Only approved <i>remove</i> decisions change the cleaned data, and only when you run the command at the bottom. Re-run and keep decisions never touch the data.
<ul>%(notes)s</ul></div>
%(wf_section)s<section><h2>Scenario</h2>
<div class="row"><label>Scenario <select id="sc_sel"></select></label><button id="sc_clone" type="button" title="Copy the selected scenario under a new name">New from this</button><button id="sc_del" type="button" title="Remove the selected scenario from this page">Delete</button>
<span class="mut">An empty spec keeps the data's own limit.</span></div>
<div class="row"><label>Upper spec <input type="number" step="any" id="sc_hi" title="Replaces the datasheet upper spec everywhere (before the uncertainty is taken off)"></label>
<label>Lower spec <input type="number" step="any" id="sc_lo" title="Replaces the datasheet lower spec everywhere"></label>
<label>Uncertainty <select id="sc_mode" title="stored = the data's own rolled-up M.U.+DEnv+GB; total = one typed number; split = M.U., DEnv and G.B. typed separately (an assumption, not stored data)"><option value="stored">as stored in the data</option><option value="total">typed total</option><option value="split">typed split</option></select></label>
<span id="sc_total_w"><label>Total <input type="number" step="any" min="0" id="sc_total"></label></span>
<span id="sc_split_w"><label>M.U. <input type="number" step="any" min="0" id="sc_mu"></label><label>DEnv <input type="number" step="any" min="0" id="sc_denv"></label><label>G.B. <input type="number" step="any" min="0" id="sc_gb"></label></span></div>
<details><summary>Ranges (a different spec over part of the x axis; later ranges win where they overlap, edges included)</summary>
<table id="sc_ranges" style="width:auto"></table><button id="sc_add_range" type="button">Add range</button></details>
<div id="sc_err" class="err"></div><div id="basis" class="mut"></div></section>
<div id="notes"></div>
<section><h2>Yield per slice</h2>
<div class="mut">Unit yield with its Clopper-Pearson interval [low-high %%], as collected and with the approved removals applied; click a row for its units. Greyed slices are inconclusive.</div>
<table id="yield_tbl"><thead><tr><th>slice</th><th class="n">units</th><th class="n">unit yield (as collected)</th><th class="n">unit yield (cleaned)</th><th class="n">change</th><th class="n">point yield</th><th class="n">removed</th><th>note</th></tr></thead><tbody id="yield_tbody"></tbody></table>
<div id="units_box" style="display:none"><h3 id="units_title"></h3><table><thead><tr><th>unit</th><th class="n">points</th><th class="n">failing points</th><th>result</th><th>cleaned</th><th>decision</th></tr></thead><tbody id="units_tbody"></tbody></table></div></section>
<section><h2>Recommendations</h2>
<div class="row"><label>Approved by <input type="text" id="by_name" placeholder="your name" title="Required before decisions can be exported with approvals"></label>
<button id="btn_approve_remove" type="button" title="Tick every recommended removal">Approve all removals</button><button id="btn_approve_all" type="button" title="Tick every recommendation (re-run / keep ones never change the data)">Approve all</button><button id="btn_approve_none" type="button">Approve none</button>
<span id="rec_count" class="mut"></span></div>
<div id="recs_body"></div>
<details><summary>Add a decision by hand</summary><div class="row"><label>Unit <input type="text" id="man_ser" size="14"></label>%(man_dims)s
<label>Action <select id="man_act"><option>remove</option><option>rerun</option><option>keep</option></select></label><label>Reason <input type="text" id="man_reason" size="26"></label><button id="man_add" type="button">Add</button><span id="man_msg" class="err"></span></div>
<div class="mut">Leave a slice dimension at (any) to cover every slice of that dimension.</div></details></section>
<section><h2>Sanity checks</h2>
<div class="mut">Look at these before approving: a cleaning that changes the verdict, or that lands on one station or one day, needs a second look. All four follow the approved removals live.</div>
<h3>Where the removals are</h3><div id="san_conc"></div>
<h3>Removed vs kept</h3><div class="row"><span id="san_dist_scope" class="mut"></span><button id="san_dist_all" type="button" title="Show the removed-vs-kept distribution for every slice again">Show all slices</button></div><div id="san_dist"></div>
<h3>Slices whose verdict changes</h3><div class="row"><label>Target unit yield (%%) <input type="number" step="any" min="0" max="100" id="san_target" title="A slice meets the target when its unit yield is at least this; the verdict is compared as collected vs cleaned"></label><span class="mut">meets / below / inconclusive (fewer units than the minimum)</span></div><div id="san_flips"></div>
<h3>Units removed from several slices</h3><div id="san_multi"></div></section>
<section><h2>Sample size</h2>
<div class="mut">How many more units before the spec can be claimed? Per slice, on the cleaned units. Claims are made at <span id="ss_cr"></span>; the target unit yield is <b id="ss_target_show"></b> (set in the verdict panel above).</div>
<div class="row"><label>Project to <input type="number" min="2" max="500" step="1" id="ss_ntarget" title="Project every slice to this many units (2-500): the unit yield and the margin bound you would see if the units measured so far are representative"> units</label>
<label>Add passing <input type="number" min="0" step="1" id="ss_add_pass" title="What-if: add this many PASSING units to every slice"></label><label>Add failing <input type="number" min="0" step="1" id="ss_add_fail" title="What-if: add this many FAILING units to every slice"></label>
<label>or add <input type="number" min="0" step="1" id="ss_like_k" title="What-if: add this many units that behave like the unit named next, in every slice that unit was measured in"> units like <input type="text" size="12" id="ss_like_ser" placeholder="serial"></label></div>
<div id="ss_head"></div>
<table id="ss_tbl"><thead><tr><th class="n">priority</th><th>slice</th><th class="n">units</th><th class="n">failing</th><th class="n">unit yield [interval]</th><th class="n">zero-failure: more units</th><th class="n">with observed failures: more units</th><th>margin form: units needed</th><th>projection (5 / 50 / 95 %%)</th><th>what-if</th></tr></thead><tbody id="ss_tbody"></tbody></table>
<div id="ss_notes"></div></section>
<section><h2>Process capability</h2>
<div class="mut">Cpk per slice on the cleaned units, with a bootstrap interval at <span id="cap_cr"></span>. Capable = the lower end of the interval is at or above the target Cpk.</div>
<div class="row"><label>Target Cpk <input type="number" step="any" min="0" id="cap_target" title="A slice is capable when the lower end of its Cpk interval is at or above this (the job's cpk_target unless typed here)"></label></div>
<table id="cap_tbl"><thead><tr><th>slice</th><th class="n">units</th><th class="n">mean margin</th><th class="n">spread (sd)</th><th class="n">Cpk</th><th class="n">interval</th><th>verdict</th></tr></thead><tbody id="cap_tbody"></tbody></table>
<div id="cap_notes"></div></section>
<section><h2>Normality of margins</h2>
<div class="mut">Cpk and the margin-form sample size assume roughly normal unit worst margins. This tests it per slice (Shapiro-Wilk), on the kept units and on every collected unit.</div>
<table id="nm_tbl"><thead><tr><th>slice</th><th class="n">units</th><th class="n">W</th><th class="n">p</th><th class="n">skew</th><th class="n">excess kurtosis</th><th>verdict (kept)</th><th class="n">units (all)</th><th class="n">p (all)</th><th>verdict (all)</th><th>flips</th><th>note</th><th>Q-Q (kept)</th></tr></thead><tbody id="nm_tbody"></tbody></table>
<div id="nm_notes"></div></section>
<section><h2>Spec suggestion</h2>
<div class="mut">The tightest spec under which the units measured still demonstrate the target unit yield (the target in the sanity panel), per slice, on the cleaned units. Always rounded outward. Nothing here changes a verdict or a decision.</div>
<div class="row"><label>Extra margin (guard) <input type="number" step="any" min="0" id="sg_guard" title="Added outward to the tightest spec (in the data's units). Blank = the job's suggest_guard (default 0)"></label><label>Round to a multiple of <input type="number" step="any" min="0" id="sg_step" title="Spec (or, where a slice has no single spec value, the shift) is rounded OUTWARD to a multiple of this. Blank = the job's suggest_step (default none)"></label></div>
<div class="err" id="sg_err"></div>
<div id="sg_head"></div>
<table id="sg_tbl"><thead><tr><th>slice</th><th class="n">units</th><th class="n">passing units needed</th><th class="n">yield now (lower bound)</th><th>tightest spec</th><th>suggested spec (margin, rounded)</th><th class="n">yield at suggestion (lower bound)</th></tr></thead><tbody id="sg_tbody"></tbody></table>
<div id="sg_notes"></div></section>
<section><h2>Drift and stability</h2>
<div class="mut">Is a slice's problem a test problem rather than a unit problem? Per slice, over every unit collected: a trend of the units' margins over run date, and whether the failing units are piled up on one station or one date.</div>
<div id="dr_head"></div>
<table id="dr_tbl"><thead><tr><th>slice</th><th class="n">units</th><th class="n">failing</th><th>trend of margin over date</th><th>failing units by station</th><th>failing units by date</th><th>pattern</th></tr></thead><tbody id="dr_tbody"></tbody></table>
<div id="dr_notes"></div></section>
<section><h2>Gondor evidence</h2>
<div class="mut">Facts about the units flagged above (failing at least one slice), from a gondor_evidence.json. They are shown for your judgement only: they never change a verdict, a recommendation or an approval. Units with no facts yet are listed below with the Gondor search that would find them (nothing is searched from this page).</div>
<div id="ev_head"></div>
<table id="ev_tbl"><thead><tr><th>unit</th><th>fails slices</th><th class="n">worst margin</th><th>facts</th></tr></thead><tbody id="ev_tbody"></tbody></table>
<div id="ev_req"></div></section>
<section><h2>Export</h2>
<div class="row"><button id="btn_dec" type="button" class="pri">decisions.json</button><button id="btn_scn" type="button">scenarios.json</button><button id="btn_csv" type="button">yield table (CSV)</button></div>
<div class="mut">Save decisions.json over the file next to the job, then run (the cleaned parquet cannot be written from a page):</div><pre id="apply_cmd"></pre></section>
</main>
<script>var ASSESS_META=%(meta)s;
var ASSESS_ROWS=%(rows_json)s;
var ASSESS_SCENARIOS=%(scen)s;
var ASSESS_DEFAULT=%(default)s;
var ASSESS_RECS=%(recs)s;
var ASSESS_DECISIONS=%(decs)s;
var ASSESS_EVIDENCE=%(evid)s;
</script>
<script>%(js)s</script>%(wf_script)s
</body></html>
""" % {"css": CSS, "title": e(meta["title"]), "rows": data["n"], "units": len(meta["serials"]), "nsl": len(meta["slices"]), "notes": notes, "man_dims": man_dims,
       "meta": _json(meta), "rows_json": _json(data), "scen": _json(scenarios), "default": _json(default), "recs": _json(recs), "decs": _json(decisions), "evid": _json(evidence or {}), "js": JS, "wf_section": workflow[0], "wf_script": workflow[1]}
