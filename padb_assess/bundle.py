"""The sign-off bundle (docs/V4_PLAN.md section 7, item 4): one folder that makes a spec decision reviewable and reproducible later.

    res = build_bundle(cfg, out_dir=None, force=False, pdf=False, strict=False)    # -> {"problems", "warnings", "dir", "manifest", "ready"}
    rep = verify_bundle(bundle_dir, cfg=None)                                      # independent re-check; cfg adds the yield recomputation
    rows = yield_rows(frame, scenarios_doc, removals, min_units, confidence)       # the yield table (every scenario x slice)
    diff = diff_scenarios(a, b)                                                    # plain-language differences between two scenarios

The folder (`<results>/<stem>_signoff_<stamp>` unless `out_dir`) holds, each hashed in `manifest.json` (written last):
    manifest.json        format, tool, created, source fingerprint (sha256), every file (size + sha256), scenario list + differences,
                         decision counts, WHO approved WHAT and WHEN, the cleaned-data verification, warnings, `ready`
    SIGNOFF.txt / summary.html (/ summary.pdf with `pdf`)    the same facts for a person
    yield_tables.csv     every scenario x slice: units, unit yield with its interval as collected and after the approved removals, and
                         the change against the FIRST scenario
    the job, scenarios.json, decisions.json, the interactive report, and (when present) the cleaned parquet with its record and report.
    site_comparison.csv / .html   only when the data has a Site dimension: each site's yield side by side (padb_assess.sites)

Rules (pinned by qa/qa_assess_stage7e.py): it only READS the source, the job and the results (they are copied, never moved); an existing
bundle folder is never overwritten without `force`; the folder is written under a temporary name and renamed; unapproved removals /
reruns, a missing report, a cleaned parquet that is missing / stale / fails its verification are WARNINGS that clear `ready` (`strict`
refuses to write instead); nothing here changes a decision or a statistic.
"""
from __future__ import annotations

import csv
import datetime
import html
import io
import json
import math
import shutil
from pathlib import Path

from . import VERSION
from .apply import fingerprint, sha256_file, verify_cleaned
from .engine import evaluate, load_frame
from .formats import approved_removals, load_json, slice_key, validate_decisions, validate_scenarios
from .job import ensure_scenarios
from .recommend import pick_scenario

FORMAT = 1
TABLE_COLS = ["scenario", "slice", "units_collected", "yield_collected", "ci_lo_collected", "ci_hi_collected", "units_cleaned", "yield_cleaned",
              "ci_lo_cleaned", "ci_hi_cleaned", "units_removed", "inconclusive", "yield_cleaned_change_vs_first"]


def _g(v):
    return "" if v is None or (isinstance(v, float) and not math.isfinite(v)) else "%.6g" % v


def _slice_text(sl):
    return "; ".join("%s=%s" % (k, v) for k, v in sl.items()) or "(all)"


def yield_rows(frame, sdoc, removals, min_units, confidence):
    """-> [dict per (scenario, slice)] in scenario file order then the engine's slice order. Deterministic."""
    out, base = [], {}
    for i, (name, scen) in enumerate(sdoc["scenarios"].items()):
        ev = evaluate(frame, scen, removed=removals, min_units=min_units, confidence=confidence, name=name)
        for s in ev["slices"]:
            c, k = s["collected"], s["cleaned"]
            if i == 0:
                base[s["key"]] = k["unit_yield"]
            b = base.get(s["key"])
            ch = (k["unit_yield"] - b) if (b is not None and k["unit_yield"] == k["unit_yield"] and b == b) else None
            out.append({"scenario": name, "slice": _slice_text(s["slice"]), "units_collected": c["units"], "yield_collected": _g(c["unit_yield"]),
                        "ci_lo_collected": _g(c["ci"][0]), "ci_hi_collected": _g(c["ci"][1]), "units_cleaned": k["units"], "yield_cleaned": _g(k["unit_yield"]),
                        "ci_lo_cleaned": _g(k["ci"][0]), "ci_hi_cleaned": _g(k["ci"][1]), "units_removed": s["n_removed"],
                        "inconclusive": "yes" if s["inconclusive"] else "no", "yield_cleaned_change_vs_first": _g(ch) if i else ""})
    return out


def table_csv(rows):
    buf = io.StringIO()
    w = csv.DictWriter(buf, fieldnames=TABLE_COLS, lineterminator="\n")
    w.writeheader()
    w.writerows(rows)
    return buf.getvalue()


def _unc(u):
    if u in (None, "stored"):
        return "stored"
    if isinstance(u, dict) and u.get("mode") == "total":
        return "total %s" % u.get("value")
    if isinstance(u, dict) and u.get("mode") == "split":
        return "split mu %s + denv %s + gb %s" % (u.get("mu"), u.get("denv"), u.get("gb"))
    return str(u)


def diff_scenarios(a, b):
    """-> [text] what differs between scenario dicts `a` and `b` (empty = the same effective setup)."""
    out = []
    for k in ("spec_hi", "spec_lo"):
        if a.get(k) != b.get(k):
            out.append("%s %s -> %s" % (k, "data's own" if a.get(k) is None else a.get(k), "data's own" if b.get(k) is None else b.get(k)))
    if _unc(a.get("uncertainty")) != _unc(b.get("uncertainty")):
        out.append("uncertainty %s -> %s" % (_unc(a.get("uncertainty")), _unc(b.get("uncertainty"))))
    ra, rb = a.get("ranges") or [], b.get("ranges") or []
    if ra != rb:
        out.append("ranges %d -> %d%s" % (len(ra), len(rb), "" if len(ra) != len(rb) else " (edited)"))
    return out


def _decision_summary(ddoc):
    ds = ddoc.get("decisions", [])
    by = {"remove": 0, "rerun": 0, "keep": 0}
    ap = {"remove": 0, "rerun": 0, "keep": 0}
    who = {}
    for d in ds:
        by[d["action"]] += 1
        if d.get("approved") is True:
            ap[d["action"]] += 1
            k = (str(d.get("by", "")).strip(), str(d.get("when", "")).strip())
            who[k] = who.get(k, 0) + 1
    return {"total": len(ds), "by_action": by, "approved": ap, "unapproved_remove": by["remove"] - ap["remove"], "unapproved_rerun": by["rerun"] - ap["rerun"],
            "approvals": [{"by": k[0], "when": k[1], "count": n} for k, n in sorted(who.items())]}


def _applied_keys(items):
    return sorted((str(d.get("serial")), slice_key(d.get("slice"))) for d in items)


def _text(m):
    L = ["SIGN-OFF BUNDLE (padb_assess %s, format %d)" % (VERSION, FORMAT), "created %s" % m["created"], "",
         "Source: %s (%s rows, sha256 %s)" % (m["source"]["name"], m["source"].get("rows", "?"), m["source"]["sha256"]), "Job: %s" % m["job"]["name"], ""]
    L.append("Scenarios (%d):" % len(m["scenarios"]["names"]))
    for n in m["scenarios"]["names"]:
        d = m["scenarios"]["diff_vs_first"].get(n)
        L.append("  - %s%s" % (n, "" if not d else " (vs %s: %s)" % (m["scenarios"]["names"][0], "; ".join(d))))
    dd = m["decisions"]
    L += ["", "Decisions: %d (remove %d, rerun %d, keep %d); approved: remove %d, rerun %d, keep %d" % (
        dd["total"], dd["by_action"]["remove"], dd["by_action"]["rerun"], dd["by_action"]["keep"], dd["approved"]["remove"], dd["approved"]["rerun"], dd["approved"]["keep"])]
    L.append("Not yet approved: %d removal(s), %d rerun(s)" % (dd["unapproved_remove"], dd["unapproved_rerun"]))
    for a in dd["approvals"]:
        L.append("  approved by %s on %s: %d decision(s)" % (a["by"] or "(nobody named)", a["when"] or "(no date)", a["count"]))
    c = m["cleaned"]
    L += ["", "Cleaned data: %s" % ("not present" if not c["present"] else ("verified" if c["verified"] else "NOT verified"))]
    L += ["", "READY: %s" % ("yes" if m["ready"] else "NO")] + ["  warning: %s" % w for w in m["warnings"]]
    L += ["", "Files:"] + ["  %-44s %12d  %s" % (f["name"], f["size"], f["sha256"][:16]) for f in m["files"]]
    return "\n".join(L) + "\n"


def _summary_html(m, rows):
    e = html.escape
    p = ["<!DOCTYPE html><html><head><meta charset='utf-8'><title>Sign-off summary</title><style>body{font:13px Arial;margin:24px}table{border-collapse:collapse}"
         "td,th{border:1px solid #bbb;padding:3px 7px;font-size:12px}th{background:#eee}.w{color:#a40}.ok{color:#070}</style></head><body>",
         "<h1>Spec assessment sign-off</h1><p>Created %s &middot; padb_assess %s</p>" % (e(m["created"]), e(VERSION)),
         "<p><b>Source</b> %s (%s rows)<br><code>sha256 %s</code><br><b>Job</b> %s</p>" % (e(m["source"]["name"]), e(str(m["source"].get("rows", "?"))), e(m["source"]["sha256"]), e(m["job"]["name"])),
         "<h2>Status: <span class='%s'>%s</span></h2>" % ("ok" if m["ready"] else "w", "READY" if m["ready"] else "NOT READY")]
    if m["warnings"]:
        p.append("<ul>%s</ul>" % "".join("<li class='w'>%s</li>" % e(w) for w in m["warnings"]))
    dd = m["decisions"]
    p.append("<h2>Decisions</h2><p>%d total; approved removals %d of %d, reruns %d of %d.</p>" % (dd["total"], dd["approved"]["remove"], dd["by_action"]["remove"], dd["approved"]["rerun"], dd["by_action"]["rerun"]))
    p.append("<table><tr><th>Approved by</th><th>When</th><th>Decisions</th></tr>%s</table>" % "".join(
        "<tr><td>%s</td><td>%s</td><td>%d</td></tr>" % (e(a["by"]), e(a["when"]), a["count"]) for a in dd["approvals"]))
    p.append("<h2>Scenarios</h2><ul>%s</ul>" % "".join("<li>%s%s</li>" % (e(n), e(" -- vs first: " + "; ".join(m["scenarios"]["diff_vs_first"][n])) if m["scenarios"]["diff_vs_first"].get(n) else "")
                                                       for n in m["scenarios"]["names"]))
    p.append("<h2>Unit yield per slice</h2><table><tr>%s</tr>%s</table>" % ("".join("<th>%s</th>" % e(c) for c in TABLE_COLS),
                                                                         "".join("<tr>%s</tr>" % "".join("<td>%s</td>" % e(str(r[c])) for c in TABLE_COLS) for r in rows)))
    p.append("<h2>Files</h2><table><tr><th>File</th><th>Bytes</th><th>sha256</th></tr>%s</table></body></html>" % "".join(
        "<tr><td>%s</td><td>%d</td><td><code>%s</code></td></tr>" % (e(f["name"]), f["size"], e(f["sha256"])) for f in m["files"]))
    return "".join(p)


def _html_to_pdf(src_html, out_pdf):
    """-> None on success, else a note. Playwright + its Chromium, like the other PDF reports; never raises."""
    try:
        from playwright.sync_api import sync_playwright
        with sync_playwright() as pw:
            br = pw.chromium.launch()
            try:
                pg = br.new_page()
                pg.goto(Path(src_html).resolve().as_uri())
                pg.pdf(path=str(out_pdf), format="A4", landscape=True, print_background=True)
            finally:
                br.close()
        return None
    except Exception as exc:
        return "summary.pdf not written: %s" % str(exc).splitlines()[0][:200]


def _rename_dir(src, dst, tries=10, wait=0.3):
    """Rename a folder just written. Windows can refuse for a moment (a scanner / indexer still holds a file), so retry briefly."""
    import time
    for i in range(tries):
        try:
            Path(src).rename(dst)
            return
        except OSError:
            if i == tries - 1:
                raise
            time.sleep(wait)


def _parquet_rows(path):
    """Row count from a parquet footer (cheap); None for any other source (a CSV's rows are not counted here)."""
    if str(path).lower().endswith(".parquet"):
        try:
            import pyarrow.parquet as pq
            return pq.ParquetFile(str(path)).metadata.num_rows
        except Exception:
            return None
    return None


def _copy(src, dst, files, role):
    shutil.copy2(src, dst)
    files.append({"name": Path(dst).name, "role": role, "size": Path(dst).stat().st_size, "sha256": sha256_file(dst)})


def _site_files(frame, sdoc, removals, min_units, conf, cfg, tmp, files):
    """When the data has a Site dimension, add the cross-site yield comparison (site_comparison.csv / .html). Nothing otherwise."""
    from .sites import compare_frame, rows_csv, site_dim, site_html
    if site_dim(frame.slice_dims) is None:
        return
    res, _errs = compare_frame(frame, sdoc, removals, min_units, conf, None, cfg.get("primary_site"))
    if res is None or res["site_dim"] is None:
        return
    for name, text in (("site_comparison.csv", rows_csv(res)), ("site_comparison.html", site_html(res, "Cross-site unit yield"))):
        (tmp / name).write_text(text, encoding="utf-8", newline="")
        files.append({"name": name, "role": "cross-site yield", "size": (tmp / name).stat().st_size, "sha256": sha256_file(tmp / name)})


def build_bundle(cfg, out_dir=None, force=False, pdf=False, strict=False):
    res = {"problems": [], "warnings": [], "dir": None, "manifest": None, "ready": False}
    frame, pr = load_frame(cfg)
    res["problems"] += pr
    if frame is None:
        return res
    ensure_scenarios(cfg)
    sdoc, e1 = load_json(cfg["scenarios_file"], "scenarios")
    bad = list(e1) + (validate_scenarios(sdoc) if not e1 else [])
    ddoc, e2 = load_json(cfg["decisions_file"], "decisions") if Path(cfg["decisions_file"]).exists() else ({"decisions": []}, [])
    bad += list(e2) + (validate_decisions(ddoc) if not e2 else [])
    if bad:
        res["problems"] += ["error: " + b for b in bad]
        return res
    src = cfg.get("parquet_path") or cfg.get("csv_path")
    if not src or not Path(src).exists():
        res["problems"].append("error: the source file %s is not there" % src)
        return res
    results = Path(cfg["results_dir"])
    job_path = Path(cfg["_job_path"])
    stem = Path(src).stem
    removals = approved_removals(ddoc)
    warns = []
    dsum = _decision_summary(ddoc)
    if dsum["unapproved_remove"] or dsum["unapproved_rerun"]:
        warns.append("%d removal(s) and %d rerun(s) are not approved yet" % (dsum["unapproved_remove"], dsum["unapproved_rerun"]))
    report = results / (job_path.stem.replace("_assess_job", "").replace("_job", "") + "_assess.html")
    if not report.exists():
        warns.append("the interactive report %s has not been built" % report.name)
    cdir = {"present": False, "verified": False, "checks_failed": []}
    c_pq, c_js, c_html = results / (stem + "_cleaned.parquet"), results / (stem + "_cleaned_decisions.json"), results / (stem + "_cleaned_report.html")
    src_fp = fingerprint(src, _parquet_rows(src))
    if c_pq.exists() and c_js.exists():
        cdir["present"] = True
        crec, ce = load_json(str(c_js), "cleaned record")
        if ce:
            warns.append("the cleaned record %s cannot be read: %s" % (c_js.name, "; ".join(ce)))
        else:
            if _applied_keys(crec.get("applied", [])) != _applied_keys([{"serial": s, "slice": sl} for s, sl in removals]):
                warns.append("the cleaned parquet was made from different approvals than decisions.json holds (apply again)")
            else:
                try:
                    vr = verify_cleaned(src, c_pq, crec, cfg)
                except Exception as exc:                      # an unreadable parquet / source is a failed verification, not a crash
                    vr = {"ok": False, "checks": [("cleaned parquet and source can be read", False, str(exc).splitlines()[0][:200])]}
                cdir["checks_failed"] = [c[0] for c in vr["checks"] if not c[1]]
                cdir["verified"] = vr["ok"]
                if not vr["ok"]:
                    warns.append("the cleaned parquet fails its verification: %s" % "; ".join(cdir["checks_failed"]))
    elif removals:
        warns.append("%d approved removal(s) but no cleaned parquet beside the results (run padb_assess_apply.py)" % len(removals))
    if strict and warns:
        res["problems"] += ["error: not ready (strict): " + w for w in warns]
        res["warnings"] = warns
        return res
    stamp = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
    dest = Path(out_dir) if out_dir else results / ("%s_signoff_%s" % (stem, stamp))
    if dest.exists() and any(dest.iterdir()) and not force:
        res["problems"].append("error: %s already exists and is not empty (force to replace it)" % dest)
        return res
    tmp = dest.with_name(dest.name + ".part")
    if tmp.exists():
        shutil.rmtree(tmp)
    tmp.mkdir(parents=True)
    files = []
    try:
        min_units, conf = int(cfg.get("min_units_per_slice", 6)), float(cfg.get("confidence", 0.90))
        rows = yield_rows(frame, sdoc, removals, min_units, conf)
        (tmp / "yield_tables.csv").write_text(table_csv(rows), encoding="utf-8", newline="")
        files.append({"name": "yield_tables.csv", "role": "yield tables", "size": (tmp / "yield_tables.csv").stat().st_size, "sha256": sha256_file(tmp / "yield_tables.csv")})
        _site_files(frame, sdoc, removals, min_units, conf, cfg, tmp, files)
        _copy(job_path, tmp / job_path.name, files, "job")
        _copy(cfg["scenarios_file"], tmp / "scenarios.json", files, "scenarios")
        if Path(cfg["decisions_file"]).exists():
            _copy(cfg["decisions_file"], tmp / "decisions.json", files, "decisions")
        else:
            (tmp / "decisions.json").write_text(json.dumps(ddoc, indent=2) + "\n", encoding="utf-8")
            files.append({"name": "decisions.json", "role": "decisions", "size": (tmp / "decisions.json").stat().st_size, "sha256": sha256_file(tmp / "decisions.json")})
        if report.exists():
            _copy(report, tmp / report.name, files, "report")
        if cdir["present"]:
            for f, role in ((c_pq, "cleaned data"), (c_js, "cleaned record"), (c_html, "cleaned summary")):
                if f.exists():
                    _copy(f, tmp / f.name, files, role)
        names = list(sdoc["scenarios"])
        first = sdoc["scenarios"][names[0]]
        man = {"format": FORMAT, "tool": "padb_assess " + VERSION, "created": datetime.datetime.now().isoformat(timespec="seconds"),
               "job": {"name": job_path.name, "sha256": sha256_file(job_path)}, "source": src_fp,
               "scenarios": {"names": names, "default": pick_scenario(sdoc)[0], "diff_vs_first": {n: diff_scenarios(first, sdoc["scenarios"][n]) for n in names[1:]}},
               "decisions": dsum, "cleaned": cdir, "warnings": warns, "ready": not warns, "files": files}
        (tmp / "SIGNOFF.txt").write_text(_text(man), encoding="utf-8", newline="")
        (tmp / "summary.html").write_text(_summary_html(man, rows), encoding="utf-8", newline="")
        for n, role in (("SIGNOFF.txt", "text summary"), ("summary.html", "summary page")):
            files.append({"name": n, "role": role, "size": (tmp / n).stat().st_size, "sha256": sha256_file(tmp / n)})
        if pdf:
            note = _html_to_pdf(tmp / "summary.html", tmp / "summary.pdf")
            if note:
                res["warnings"].append(note)
            else:
                files.append({"name": "summary.pdf", "role": "summary pdf", "size": (tmp / "summary.pdf").stat().st_size, "sha256": sha256_file(tmp / "summary.pdf")})
        (tmp / "manifest.json").write_text(json.dumps(man, indent=2) + "\n", encoding="utf-8", newline="")
        if dest.exists():
            shutil.rmtree(dest)
        _rename_dir(tmp, dest)
    except Exception as exc:
        shutil.rmtree(tmp, ignore_errors=True)
        res["problems"].append("error: could not write the bundle: %s" % exc)
        return res
    res.update(dir=str(dest), manifest=man, ready=man["ready"])
    res["warnings"] = warns + res["warnings"]
    return res


def verify_bundle(bundle_dir, cfg=None):
    """Independent re-check of a bundle folder. -> {"ok": bool, "checks": [(name, ok, detail)]}. With `cfg` (the job) and an unchanged
    source it also recomputes the yield table from the bundle's own scenarios + decisions and compares it with yield_tables.csv."""
    d = Path(bundle_dir)
    checks = []

    def chk(name, ok, detail=""):
        checks.append((name, bool(ok), str(detail)[:300]))
    mp = d / "manifest.json"
    if not mp.exists():
        chk("manifest.json present", False, str(mp))
        return {"ok": False, "checks": checks}
    try:
        man = json.loads(mp.read_text(encoding="utf-8"))
    except ValueError as exc:
        chk("manifest.json is valid JSON", False, exc)
        return {"ok": False, "checks": checks}
    chk("manifest.json is valid JSON with a known format", man.get("format") == FORMAT, man.get("format"))
    listed = {f["name"] for f in man.get("files", [])}
    for f in man.get("files", []):
        p = d / f["name"]
        chk("%s: present, size and sha256 as listed" % f["name"], p.exists() and p.stat().st_size == f["size"] and sha256_file(p) == f["sha256"])
    extra = sorted(x.name for x in d.iterdir() if x.is_file() and x.name not in listed and x.name != "manifest.json")
    chk("no file in the folder that the manifest does not list", not extra, extra)
    if (d / "decisions.json").exists():
        dd, _ = load_json(str(d / "decisions.json"), "decisions")
        chk("decision counts in the manifest match decisions.json", dd is not None and _decision_summary(dd) == man.get("decisions"))
    if cfg is not None and (d / "scenarios.json").exists() and (d / "decisions.json").exists() and (d / "yield_tables.csv").exists():
        src = cfg.get("parquet_path") or cfg.get("csv_path")
        same = bool(src) and Path(src).exists() and sha256_file(src) == man.get("source", {}).get("sha256")
        chk("the source file is the one the bundle was made from (sha256)", same, "the source changed since: the yield check below is skipped" if not same else "")
        if same:
            frame, _ = load_frame(cfg)
            sdoc, _ = load_json(str(d / "scenarios.json"), "scenarios")
            ddoc, _ = load_json(str(d / "decisions.json"), "decisions")
            if frame is not None and sdoc and ddoc:
                rows = yield_rows(frame, sdoc, approved_removals(ddoc), int(cfg.get("min_units_per_slice", 6)), float(cfg.get("confidence", 0.90)))
                chk("yield_tables.csv equals a fresh computation from the bundle's scenarios + decisions", table_csv(rows) == (d / "yield_tables.csv").read_text(encoding="utf-8"))
                if (d / "site_comparison.csv").exists():
                    from .sites import compare_frame, rows_csv
                    sres, _e = compare_frame(frame, sdoc, approved_removals(ddoc), int(cfg.get("min_units_per_slice", 6)), float(cfg.get("confidence", 0.90)), None,
                                             cfg.get("primary_site"))
                    chk("site_comparison.csv equals a fresh computation", sres is not None and rows_csv(sres) == (d / "site_comparison.csv").read_text(encoding="utf-8"))
    return {"ok": all(c[1] for c in checks), "checks": checks}
