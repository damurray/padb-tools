r"""qa_changed -- run only the QA suites a change can affect (the fast loop between edits).

    py qa/qa_changed.py                 # files changed vs HEAD (+ untracked) -> the suites that cover them -> run, compare to baseline
    py qa/qa_changed.py --list          # show the plan, run nothing
    py qa/qa_changed.py --since REF     # changed vs another ref instead of HEAD
    py qa/qa_changed.py --files a.py b.py   # name the files yourself
    py qa/qa_changed.py --suites qa_truth qa_viewer   # add suites by name

This is a SPEED tool, not the gate. It runs the same suites with the same counts as qa_selfcheck and judges them against the
same qa_baseline.json, but only the ones mapped to the files you touched. Before shipping run the full `py qa/qa_selfcheck.py` and
`py qa/known_good.py`. A changed file that no rule covers is reported as UNMAPPED and the advice is the full selfcheck -- the map
never silently runs nothing for code it does not know. Add a rule to RULES when you add a module.
"""
from __future__ import annotations

import argparse
import fnmatch
import json
import subprocess
import sys
from pathlib import Path

QA = Path(__file__).resolve().parent
HERE = QA.parent
sys.path.insert(0, str(QA))
import qa_selfcheck as S  # noqa: E402

# Shared page JS / view builders: everything that renders or checks an HTML page.
_PAGES = ["qa_truth", "qa_regressions", "qa_js_segments", "qa_stats_recompute", "qa_histogram", "qa_filters_pages", "qa_limits_inpage",
          "qa_filter_interchange", "qa_compress", "qa_parity", "qa_limits_views", "qa_jobs_table", "qa_curve_lines", "qa_audit_smoke"]
_VIEWER = ["qa_viewer_export", "qa_viewer_guardbands", "qa_memory_budget", "qa_viewer", "qa_viewer_ui", "qa_viewer_parity", "qa_viewer_job", "qa_viewer_litebox", "qa_viewer_limits", "qa_core", "qa_limits", "qa_limits_views", "qa_viewer_scale"]
_WEBAPP = ["qa_webapp", "qa_webapp_refdata", "qa_webapp_interface", "qa_webapp_audit", "qa_webapp_chain", "qa_jobs_table", "qa_webapp_bands", "qa_websecurity", "qa_webapp_assess_tools"]
_LOADER = ["qa_loader_adapter", "qa_run_dates", "qa_loader_hz", "qa_loader_nox", "qa_loader_status", "qa_loader_xrank", "qa_first_contact", "qa_loader_setup", "qa_step_setup",
           "qa_site_compare", "qa_plausibility", "qa_bigdata", "qa_csv_to_parquet"]
_ASSESS = ["qa_assess_stage0", "qa_assess_stage1", "qa_assess_stage2", "qa_assess_stage3", "qa_assess_stage4", "qa_assess_stage4b",
           "qa_assess_stage5", "qa_assess_stage6", "qa_assess_stage7a", "qa_assess_stage7b", "qa_assess_stage7c", "qa_assess_stage7d",
           "qa_assess_stage7e", "qa_assess_stage7f", "qa_assess_stage7f3", "qa_assess_stage7g", "qa_assess_stage7g_web",
           "qa_assess_normality", "qa_assess_normality_page", "qa_assess_pretest", "qa_assess_rollup", "qa_assess_sensitivity",
           "qa_assess_earlywarn", "qa_assess_multiresult", "qa_gondor_convert", "qa_gondor_record"]

# (glob on the repo-relative path with forward slashes, suites). First match wins per file; a file may match several rules via MULTI.
RULES: list[tuple[str, list[str]]] = [
    ("padb_palette.py", _PAGES + ["qa_palette", "qa_viewer_ui", "qa_histogram"]),
    ("padb_plots.py", _PAGES + ["qa_viewer_ui", "qa_palette", "qa_nodata", "qa_env_pairing", "qa_webgl_fallback", "qa_label_entities", "qa_gf_storage", "qa_segment_steps", "qa_segment_steps_views", "qa_gf_busy"]),
    ("padb_nodata.py", _PAGES + _VIEWER + _LOADER + ["qa_nodata"]),
    ("qa/qa_nodata.py", ["qa_nodata"]),
    ("padb_v2.py", _PAGES + ["qa_viewer_job", "qa_tiers", "qa_viewer_parity", "qa_family_check"]),
    ("padb_family_check.py", ["qa_family_check"]),
    ("qa_selfcheck.py", ["qa_registry", "qa_gate_tiers"]),
    ("qa/gate_*.py", ["qa_gate_tiers"]),
    ("qa/gate_tiers.json", ["qa_gate_tiers"]),
    ("qa/ship_check.py", ["qa_gate_tiers"]),
    ("qa/master_audit.py", ["qa_master_audit", "qa_audit_smoke", "qa_refdata"]),
    ("qa/qa_audit_smoke.py", ["qa_audit_smoke"]),
    ("padb_refdata.py", ["qa_refdata", "qa_audit_smoke", "qa_webapp_refdata"]),
    ("qa/qa_webapp_refdata.py", ["qa_webapp_refdata"]),
    ("qa/qa_refdata.py", ["qa_refdata"]),
    ("qa/qa_env_pairing.py", ["qa_env_pairing"]),
    ("qa/qa_webgl_fallback.py", ["qa_webgl_fallback"]),
    ("qa/qa_label_entities.py", ["qa_label_entities"]),
    ("padb_make_v2_job.py", ["qa_separate_results", "qa_jobschema"]),
    ("qa/qa_separate_results.py", ["qa_separate_results"]),
    ("qa/qa_gf_storage.py", ["qa_gf_storage"]),
    ("qa/qa_segment_steps.py", ["qa_segment_steps"]),
    ("qa/qa_segment_steps_views.py", ["qa_segment_steps_views"]),
    ("qa/qa_gf_busy.py", ["qa_gf_busy"]),
    ("qa/qa_viewer_segswitch.py", ["qa_viewer_segswitch"]),
    ("padb_pdf_report.py", ["qa_pdf_protocol_error"]),
    ("qa/qa_pdf_protocol_error.py", ["qa_pdf_protocol_error"]),
    ("qa/qa_viewer_layout.py", ["qa_viewer_layout"]),
    ("padb_interface.py", ["qa_webapp_interface", "qa_webapp", "qa_webapp_chain", "qa_jobs_table", "qa_websecurity"]),
    ("qa/qa_webapp_interface.py", ["qa_webapp_interface"]),
    ("qa/webapp_audit*.py", ["qa_webapp_audit", "qa_master_audit"]),
    ("qa/qa_webapp_audit.py", ["qa_webapp_audit"]),
    ("padb_first_contact.py", _LOADER),
    ("qa/qa_first_contact.py", ["qa_first_contact"]),
    ("qa/qa_pooled_sweep.py", ["qa_pooled_sweep"]),
    ("padb_pooled_sweep.py", ["qa_pooled_sweep", "qa_first_contact"]),
    ("qa/known_good.py", ["qa_gate_tiers", "qa_refdata"]),
    ("qa/qa_selfcheck.py", ["qa_registry", "qa_gate_tiers"]),
    ("qa_changed.py", ["qa_registry"]),
    ("qa_baseline.json", ["qa_registry"]),
    ("qa_registry.py", ["qa_registry"]),
    ("padb_csv_check.py", ["qa_family_check"]),
    ("qa_family_check.py", ["qa_family_check"]),
    ("padb_refstats.py", _PAGES),
    ("padb_compress.py", ["qa_compress"]),
    ("padb_viewer.py", _VIEWER + ["qa_nodata", "qa_webgl_fallback", "qa_viewer_layout", "qa_viewer_segswitch"]),
    ("padb_viewsel.py", _VIEWER),
    ("padb_core/*", _VIEWER + ["qa_filters_pages", "qa_nodata"]),
    ("padb_bands.py", ["qa_viewer", "qa_truth", "qa_viewer_ui", "qa_webapp_bands"]),
    ("padb_limits.py", ["qa_limits", "qa_limits_views", "qa_limits_inpage", "qa_core"]),
    ("padb_loader_adapter.py", _LOADER + ["qa_pooled_sweep"]),
    ("padb_loader_stream.py", _LOADER + ["qa_nodata"]),
    ("padb_convert_site.py", ["qa_convert_site"]),
    ("padb_sizeguard.py", ["qa_bigdata", "qa_loader_adapter", "qa_memory_budget"]),
    ("padb_csv_to_parquet.py", ["qa_csv_to_parquet"]),
    ("padb_jobschema.py", ["qa_jobschema"]),
    ("padb_tiers.py", ["qa_tiers"]),
    ("padb_batch.py", ["qa_zombie_pid", "qa_webapp"]),
    ("padb_watch.py", ["qa_watch"]),
    ("padb_subpop.py", ["qa_subpop"]),
    ("padb_testpoint_reduce.py", ["qa_testpoint_reduce"]),
    ("padb_sentinel.py", ["qa_sentinel"]),
    ("padb_assess/*", _ASSESS),
    ("padb_assess*.py", _ASSESS),
    ("padb_make_assess_job.py", _ASSESS),
    ("gondor_*.py", ["qa_gondor_convert", "qa_gondor_record"]),
    ("webapp/*", _WEBAPP),
    ("padb_run.py", ["qa_padb", "qa_regressions", "qa_webapp"]),
    ("padb_make_*.py", ["qa_padb", "qa_webapp", "qa_jobschema"]),
    ("padb_config.py", ["qa_padb", "qa_webapp", "qa_memory_budget"]),
    ("padb_settings.py", ["qa_memory_budget", "qa_separation", "qa_bigdata", "qa_webapp_interface", "qa_refdata", "qa_webapp_refdata"]),
    ("padb_brand.py", ["qa_regressions"]),
]
# Files that change no behaviour: nothing to run (the compile check still does).
IGNORE = ["*.md", "docs/*", "examples/*", "assets/*", "archive/*", "scripts/*", "qa/scorecard.jsonl", "qa/qa_baseline.json",
          "qa/known_good.json", "qa/QA_GUIDE.md", "*.pdf", "*.png", "*.txt", ".gitignore", "CHANGELOG.md"]


def changed_files(since: str) -> list[str]:
    def git(*a):
        return subprocess.run(["git", *a], cwd=str(HERE), capture_output=True, text=True).stdout.splitlines()
    files = set(git("diff", "--name-only", since)) | set(git("ls-files", "-o", "--exclude-standard"))
    return sorted(f.replace("\\", "/") for f in files if f.strip())


def plan(files: list[str], extra: list[str]) -> tuple[list[str], list[str], list[str]]:
    """(suite names in selfcheck order, unmapped files, files ignored)"""
    want, unmapped, ignored = set(extra), [], []
    for f in files:
        if any(fnmatch.fnmatch(f, g) for g in IGNORE):
            ignored.append(f); continue
        stem = Path(f).stem
        if f.startswith("qa/") and f.endswith(".py"):
            # a QA script that changed: that suite (qa_selfcheck/qa_changed/known_good/scorecard are tools, not suites)
            if stem in {s["name"] for s in _all_specs()}:
                want.add(stem)
            else:       # a QA-folder tool: a rule may still name it by its full path (qa/gate_*.py)
                for g, suites in RULES:
                    if fnmatch.fnmatch(f, g):
                        want.update(suites); break
            continue
        hit = False
        for g, suites in RULES:
            if fnmatch.fnmatch(f, g):
                want.update(suites); hit = True; break
        if not hit:
            unmapped.append(f)
    order = [s["name"] for s in _all_specs()]
    return [n for n in order if n in want], unmapped, ignored


_SPECS: list[dict] | None = None


def _all_specs() -> list[dict]:
    """Every suite the selfcheck knows, discovered by running its list with _suite replaced by a recorder (nothing runs)."""
    global _SPECS
    if _SPECS is None:
        rec: list[dict] = []
        real_suite, real_compile = S._suite, S._suite_compile
        S._suite = lambda name, argv, rx, timeout=300: rec.append({"name": name, "argv": argv, "rx": rx, "timeout": timeout}) or {"name": name}
        S._suite_compile = lambda: {"name": "compile"}
        try:
            S.run_suites()
        finally:
            S._suite, S._suite_compile = real_suite, real_compile
        _SPECS = rec
    return _SPECS


def main(argv=None) -> None:
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass
    ap = argparse.ArgumentParser(description="Run only the QA suites the changed files can affect.")
    ap.add_argument("--since", default="HEAD")
    ap.add_argument("--files", nargs="*")
    ap.add_argument("--suites", nargs="*", default=[])
    ap.add_argument("--list", action="store_true")
    a = ap.parse_args(argv)

    files = [f.replace("\\", "/") for f in a.files] if a.files else changed_files(a.since)
    names, unmapped, ignored = plan(files, a.suites)
    unknown = [n for n in a.suites if n not in {s["name"] for s in _all_specs()}]
    print("  changed: %d file(s) (%d need no suite)" % (len(files), len(ignored)))
    for f in files:
        print("    %s%s" % (f, "   [no behaviour: skipped]" if f in ignored else ("   [UNMAPPED]" if f in unmapped else "")))
    print("  suites to run (%d of %d): %s" % (len(names), len(_all_specs()), ", ".join(names) or "(none -- compile only)"))
    if unknown:
        print("  unknown suite name(s): " + ", ".join(unknown)); sys.exit(2)
    if unmapped:
        print("  UNMAPPED: %s\n  -> no rule covers these; run the full `py qa/qa_selfcheck.py` (or add a rule to RULES)." % ", ".join(unmapped))
    if a.list:
        sys.exit(0)

    baseline = {}
    try:
        baseline = json.loads(S.BASELINE_PATH.read_text(encoding="utf-8")).get("suites", {})
    except (OSError, json.JSONDecodeError):
        pass
    results = [S._suite_compile()]
    specs = {s["name"]: s for s in _all_specs()}
    for n in names:
        sp = specs[n]
        print("  running %s ..." % n, flush=True)
        results.append(S._suite(sp["name"], sp["argv"], sp["rx"], sp["timeout"]))
    bad, amber = [], []
    print("\n  %-26s %10s %10s   status" % ("suite", "baseline", "current"))
    for r in results:
        b = baseline.get(r["name"])
        cur = "%d/%d" % (r["passed"], r["failed"])
        status = "ok"
        if b is not None and (r["failed"] > b["failed"] or (r["passed"] < b["passed"] and not r["env"])):
            status = "REGRESSED"; bad.append(r["name"])
        elif r["env"] and r["passed"] == 0:
            status = "UNVERIFIED"; amber.append(r["name"])
        elif b is not None and r["passed"] > b["passed"]:
            status = "coverage+ (update baseline)"
        print("  %-26s %10s %10s   %s" % (r["name"], ("%d/%d" % (b["passed"], b["failed"])) if b else "-", cur, status))
        if status == "REGRESSED":
            for ln in (r.get("fails") or [])[:4]:
                print("      " + ln[:180])
    verdict = "RED" if bad else ("AMBER" if amber else "GREEN")
    print("\n  qa_changed: %s%s" % (verdict, "  (UNMAPPED files present: run the full selfcheck)" if unmapped else ""))
    print("  This is the fast loop. Ship with the full `py qa/qa_selfcheck.py` and `py qa/known_good.py`.")
    sys.exit(1 if bad else (3 if amber else 0))


if __name__ == "__main__":
    main()
