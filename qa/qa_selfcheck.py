r"""qa_selfcheck.py -- one-command self-assessment gate.

Run this after every significant tool change. It runs the fast, deterministic,
browser-free QA suites, compares each suite's verified-correctness counts to a
saved baseline (qa_baseline.json), and prints a scorecard + a single verdict:

  GREEN  -- nothing regressed vs baseline and coverage did not shrink.
  RED    -- a regression: a suite's FAIL count rose or its PASS count dropped
            (a behaviour that was verified-correct at baseline no longer is).
            Exit 1. This is the "further testing warranted" signal.
  AMBER  -- a suite could not run (e.g. dead headless browser), so a regression
            *could* be hidden -- "unverified", not a pass. Exit 3.

Honesty notes (deliberate, do not "improve" into false precision):
  * There is NO single fabricated "correctness %". The only numbers reported are
    real, reproducible check counts. "Correctness" here means *verified*
    correctness -- the behaviours the suites actually encode. GREEN means "no
    known check regressed", NOT "the tool is provably correct"; it is only as
    strong as the checks that exist (see the coverage gaps in CLAUDE.md).
  * qa_padb's baseline includes its 4 known/expected FAILs -- those are the
    baseline, so they are not counted as regressions; only a change from it is.

Usage:
  py qa/qa_selfcheck.py                 # run + compare to baseline + verdict
  py qa/qa_selfcheck.py --update-baseline   # snapshot current counts as the new
                                         # baseline (do this ONLY after a
                                         # deliberate, reviewed coverage change)
  py qa/qa_selfcheck.py --json          # machine-readable scorecard on stdout

The browser-dependent interactive/render tiers (qa_filters, qa_view_sweep) are
NOT part of this deterministic core -- run those against real pages when a view/
JS change needs behavioural verification; they self-report ENV-UNAVAILABLE
(exit 3) when the headless browser is down.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import time
import sys
from pathlib import Path

QA = Path(__file__).resolve().parent             # qa/ -- the QA scripts and the baseline
HERE = QA.parent                                 # the repository root (the product code lives there)
PY = sys.executable
BASELINE_PATH = QA / "qa_baseline.json"

# Core modules whose mere import/compile must never break.
_COMPILE_TARGETS = [
    "padb_plots.py", "padb_v2.py", "padb_run.py", "padb_config.py", "padb_nodata.py",
    "padb_viewer.py", "padb_viewsel.py", "build_viewer.py", "qa_padb.py", "qa_viewer.py",
    "qa_js_segments.py", "qa_stats_recompute.py", "qa_webapp.py",
    "qa_regressions.py", "qa_filters.py", "padb_subpop.py", "qa_subpop.py",
    "padb_testpoint_reduce.py", "qa_testpoint_reduce.py",
    "padb_sentinel.py", "qa_sentinel.py",
    "qa_crossview.py", "qa_filter_equiv.py", "qa_viewer_ui.py", "qa_viewer_job.py", "qa_viewer_litebox.py", "qa_viewer_limits.py", "qa_run_dates.py", "qa_palette.py", "padb_palette.py", "qa_memory_budget.py", "qa_convert_site.py", "qa_viewer_guardbands.py", "qa_viewer_export.py", "qa_curve_lines.py", "qa_master_audit.py", "master_audit.py", "qa_refdata.py", "padb_refdata.py", "qa_env_pairing.py", "qa_webgl_fallback.py", "qa_label_entities.py", "qa_separate_results.py", "qa_gf_storage.py", "qa_segment_steps.py", "qa_segment_steps_views.py", "qa_gf_busy.py", "qa_viewer_segswitch.py", "qa_pdf_protocol_error.py", "qa_viewer_layout.py", "qa_pooled_sweep.py", "padb_pooled_sweep.py", "qa_webapp_interface.py", "padb_interface.py", "qa_webapp_audit.py", "webapp_audit.py", "webapp_audit_cases.py", "webapp_audit_cases_intake.py", "webapp_audit_ui.py", "webapp_audit_ui_flows.py", "webapp_audit_ui_flows2.py", "qa_first_contact.py", "padb_first_contact.py", "qa_webapp_refdata.py", "qa_audit_smoke.py", "qa_gate_tiers.py", "gate_ledger.py", "gate_tiers.py", "ship_check.py", "qa_family_check.py", "padb_family_check.py", "qa_registry.py", "qa_viewer_parity.py", "qa_loader_hz.py", "qa_plausibility.py", "qa_loader_nox.py", "qa_loader_status.py", "qa_loader_xrank.py", "qa_loader_setup.py", "qa_step_setup.py", "qa_site_compare.py", "qa_zombie_pid.py", "scorecard.py", "known_good.py", "qa_webapp_bands.py", "padb_plausibility.py", "qa_viewer_scale.py", "qa_limits.py", "padb_limits.py", "qa_core.py", "qa_separation.py", "qa_filter_interchange.py", "qa_limits_inpage.py", "qa_limits_views.py", "qa_filters_pages.py", "qa_parity.py", "qa_tiers.py", "padb_tiers.py", "qa_jobschema.py", "padb_jobschema.py", "qa_websecurity.py", "qa_watch.py", "padb_watch.py", "qa_bigdata.py", "qa_truth.py", "qa_histogram.py", "qa_jobs_table.py", "qa_assess_stage0.py", "qa_assess_stage1.py", "qa_assess_stage2.py", "qa_assess_stage3.py", "qa_assess_stage4.py", "qa_assess_stage4b.py", "qa_assess_stage5.py", "qa_assess_stage6.py", "qa_assess_stage7a.py", "qa_assess_stage7b.py", "padb_assess/suggest.py", "qa_assess_stage7c.py", "padb_assess/drift.py", "qa_assess_stage7d.py", "padb_assess/evidence.py", "qa_gondor_convert.py", "qa_gondor_record.py", "padb_assess/gondor_record.py", "qa_assess_stage7e.py", "padb_assess/bundle.py", "padb_assess_bundle.py", "qa_assess_stage7f.py", "padb_assess/reduce_link.py", "padb_assess/watch_hook.py", "padb_assess_reduce.py", "qa_assess_stage7f3.py", "padb_assess/sites.py", "padb_assess_sites.py", "qa_assess_normality.py", "padb_assess/normality.py", "padb_assess_normality.py", "qa_webapp_assess_tools.py", "qa_webapp_chain.py", "qa_assess_pretest.py", "padb_assess/pretest.py", "padb_assess_pretest.py", "qa_assess_rollup.py", "padb_assess/rollup.py", "padb_assess_rollup.py", "qa_assess_sensitivity.py", "padb_assess/sensitivity.py", "padb_assess_sensitivity.py", "qa_assess_earlywarn.py", "padb_assess/earlywarn.py", "padb_assess_earlywarn.py", "padb_assess/gondor_convert.py", "padb_gondor_evidence.py", "qa_assess_multiresult.py", "padb_assess/capability.py", "padb_make_assess_job.py", "assess_fixtures.py", "padb_assess/__init__.py", "padb_assess/formats.py", "padb_assess/job.py", "padb_assess/engine.py", "padb_assess/stats.py", "padb_assess/classify.py", "padb_assess/recommend.py", "padb_assess/apply.py", "padb_assess_apply.py", "padb_assess/report.py", "padb_assess/report_js.py", "padb_assess/sanity.py", "padb_assess/samplesize.py", "padb_assess.py", "padb_sizeguard.py", "padb_settings.py", "padb_loader_stream.py", "padb_core/lockio.py", "padb_names.py", "padb_analyze.py", "make_analysis_bundle.py",
    "padb_core/__init__.py", "padb_core/columns.py", "padb_core/conditions.py", "padb_core/filterspec.py",
    "padb_core/limits.py", "padb_core/engine.py",
    "padb_csv_to_parquet.py", "qa_csv_to_parquet.py",
    "padb_loader_adapter.py", "qa_loader_adapter.py",
    "padb_compress.py", "qa_compress.py",
    "webapp/padb_web.py",
]


def _find(name: str) -> str:
    """A compile target / suite script given by bare name: the repository root first, then qa/."""
    for base in (HERE, QA):
        if (base / name).exists():
            return str(base / name)
    return name


def _run(argv: list[str], timeout: int = 300) -> tuple[int, str]:
    # a suite script is named bare ("qa_core.py"); it lives in qa/. cwd stays the repository root.
    if argv and argv[0].endswith(".py") and (QA / argv[0]).is_file():
        argv = [str(QA / argv[0])] + list(argv[1:])
    try:
        # a saved web-app interface mode (padb_interface) must not change what a suite sees: the suites run in "both"
        # (qa_webapp_interface sets its own modes through the saved key, which it points at a throwaway config)
        env = dict(os.environ)
        env.setdefault("PADB_INTERFACE_MODE", "both")
        p = subprocess.run([PY, *argv], cwd=str(HERE), capture_output=True,
                           text=True, timeout=timeout, env=env)
        return p.returncode, (p.stdout or "") + (p.stderr or "")
    except subprocess.TimeoutExpired as e:
        return 124, f"[timeout after {timeout}s] {e}"
    except Exception as e:   # never let one suite abort the gate
        return 125, f"[runner error] {e}"


def _pp(rx: str, out: str) -> tuple[int, int] | None:
    m = re.search(rx, out)
    return (int(m.group(1)), int(m.group(2))) if m else None


def _suite_compile() -> dict:
    present = [_find(t) for t in _COMPILE_TARGETS if (HERE / t).exists() or (QA / t).exists()]
    rc, out = _run(["-m", "py_compile", *present])
    ok = rc == 0
    return {"name": "compile", "passed": len(present) if ok else 0,
            "failed": 0 if ok else len(present), "env": False,
            "detail": f"{len(present)} modules" if ok else out.strip().splitlines()[-1:] or ["compile error"]}


_SELECT: set[str] | None = None     # tiered run: only these suite names execute (None = all); the rest come back as skipped


def _suite(name: str, argv: list[str], rx: str, timeout: int = 300) -> dict:
    if _SELECT is not None and name not in _SELECT:
        return {"name": name, "passed": 0, "failed": 0, "env": False, "skipped": True, "dur": 0.0}
    t0 = time.time()
    r = _suite_retry(name, argv, rx, timeout)
    r["dur"] = round(time.time() - t0, 1)
    return r


def _suite_retry(name: str, argv: list[str], rx: str, timeout: int = 300) -> dict:
    """Run a suite; one that produced NO summary line (crash / timeout, not env-unavailable) is run once more.
    A browser suite can lose a Page.goto to machine load in a long full run (qa_viewer_ui, qa_assess_stage6 each passed alone);
    a real crash fails both attempts and stays RED, and the first attempt's output is kept in the result."""
    r = _suite_once(name, argv, rx, timeout)
    if r.get("failed") and not r.get("passed") and not r.get("env") and r.get("fails") and str(r["fails"][0]).startswith("exit code"):
        r2 = _suite_once(name, argv, rx, timeout)
        r2["retried"] = True
        r2["first_attempt"] = r["fails"]
        if not (r2.get("failed") and not r2.get("passed")):
            r2["detail"] = (r2.get("detail") or "") + " (passed on retry)"
        else:
            r2["fails"] = ["FAILED TWICE -- first attempt:"] + r["fails"][:12] + ["second attempt:"] + (r2.get("fails") or [])
        return r2
    return r


def _suite_once(name: str, argv: list[str], rx: str, timeout: int = 300) -> dict:
    rc, out = _run(argv, timeout=timeout)
    pf = _pp(rx, out)
    env = ("ENV-UNAVAILABLE" in out) or ("UNVERIFIED" in out) or ("[ENV" in out)
    if pf is None:
        # No summary line parsed -- either it crashed or reported env-only.
        # keep the end of the output (and the exit code) so a RED "0/1" says WHY -- a crash, a timeout, a missing browser --
        # instead of a bare count nobody can debug after the fact (qa_viewer_ui went 0/1 twice in full runs and passed alone)
        tail = [ln.rstrip() for ln in out.strip().splitlines()[-25:]]
        return {"name": name, "passed": 0, "failed": 0 if env else 1, "env": env, "fails": ["exit code %s; last output:" % rc] + tail,
                "detail": (out.strip().splitlines()[-1:] or ["no summary line"])[0]}
    # Keep the failing check lines so a RED gate says WHICH check failed (a bare count cannot be debugged).
    fails = [ln.strip() for ln in out.splitlines()
             if re.match(r"^\s*(FAIL|\[FAIL\])\b", ln) and not re.search(r"(PASS|FAIL)\s*[:=]\s*\d", ln)][:6]
    return {"name": name, "passed": pf[0], "failed": pf[1], "env": env, "fails": fails,
            "detail": f"{pf[0]} pass / {pf[1]} fail" + (" (some UNVERIFIED)" if env else "")}


def run_suites() -> list[dict]:
    return [
        _suite_compile(),
        _suite("qa_padb", ["qa_padb.py"], r"PASS:\s*(\d+)\s+FAIL:\s*(\d+)"),
        _suite("qa_viewer", ["qa_viewer.py"], r"PASS=(\d+)\s+FAIL=(\d+)"),
        _suite("qa_viewer_job", ["qa_viewer_job.py"], r"(\d+) passed, (\d+) failed"),
        _suite("qa_viewer_litebox", ["qa_viewer_litebox.py"], r"PASS:\s*(\d+)\s+FAIL:\s*(\d+)"),
        _suite("qa_viewer_limits", ["qa_viewer_limits.py"], r"PASS:\s*(\d+)\s+FAIL:\s*(\d+)", timeout=900),
        _suite("qa_nodata", ["qa_nodata.py"], r"PASS:\s*(\d+)\s+FAIL:\s*(\d+)", timeout=300),
        _suite("qa_master_audit", ["qa_master_audit.py"], r"PASS:\s*(\d+)\s+FAIL:\s*(\d+)", timeout=300),
        _suite("qa_refdata", ["qa_refdata.py"], r"PASS=(\d+)\s+FAIL=(\d+)", timeout=300),
        _suite("qa_env_pairing", ["qa_env_pairing.py"], r"PASS=(\d+)\s+FAIL=(\d+)", timeout=300),
        _suite("qa_webgl_fallback", ["qa_webgl_fallback.py"], r"PASS=(\d+)\s+FAIL=(\d+)", timeout=300),
        _suite("qa_label_entities", ["qa_label_entities.py"], r"PASS=(\d+)\s+FAIL=(\d+)", timeout=120),
        _suite("qa_separate_results", ["qa_separate_results.py"], r"PASS=(\d+)\s+FAIL=(\d+)", timeout=120),
        _suite("qa_gf_storage", ["qa_gf_storage.py"], r"PASS=(\d+)\s+FAIL=(\d+)", timeout=600),
        _suite("qa_segment_steps", ["qa_segment_steps.py"], r"PASS=(\d+)\s+FAIL=(\d+)", timeout=300),
        _suite("qa_segment_steps_views", ["qa_segment_steps_views.py"], r"PASS=(\d+)\s+FAIL=(\d+)", timeout=600),
        _suite("qa_gf_busy", ["qa_gf_busy.py"], r"PASS=(\d+)\s+FAIL=(\d+)", timeout=300),
        _suite("qa_viewer_segswitch", ["qa_viewer_segswitch.py"], r"PASS=(\d+)\s+FAIL=(\d+)", timeout=600),
        _suite("qa_pdf_protocol_error", ["qa_pdf_protocol_error.py"], r"PASS=(\d+)\s+FAIL=(\d+)", timeout=600),
        _suite("qa_viewer_layout", ["qa_viewer_layout.py"], r"PASS=(\d+)\s+FAIL=(\d+)", timeout=600),
        _suite("qa_pooled_sweep", ["qa_pooled_sweep.py"], r"PASS=(\d+)\s+FAIL=(\d+)", timeout=600),
        _suite("qa_webapp_interface", ["qa_webapp_interface.py"], r"PASS=(\d+)\s+FAIL=(\d+)", timeout=600),
        _suite("qa_webapp_audit", ["qa_webapp_audit.py"], r"PASS=(\d+)\s+FAIL=(\d+)", timeout=300),
        _suite("qa_webapp_refdata", ["qa_webapp_refdata.py"], r"PASS=(\d+)\s+FAIL=(\d+)", timeout=600),
        _suite("qa_audit_smoke", ["qa_audit_smoke.py"], r"PASS=(\d+)\s+FAIL=(\d+)", timeout=600),
        _suite("qa_gate_tiers", ["qa_gate_tiers.py"], r"PASS=(\d+)\s+FAIL=(\d+)", timeout=600),
        _suite("qa_memory_budget", ["qa_memory_budget.py"], r"PASS:\s*(\d+)\s+FAIL:\s*(\d+)", timeout=900),
        _suite("qa_convert_site", ["qa_convert_site.py"], r"PASS:\s*(\d+)\s+FAIL:\s*(\d+)"),
        _suite("qa_viewer_export", ["qa_viewer_export.py"], r"PASS:\s*(\d+)\s+FAIL:\s*(\d+)", timeout=900),
        _suite("qa_viewer_guardbands", ["qa_viewer_guardbands.py"], r"PASS:\s*(\d+)\s+FAIL:\s*(\d+)", timeout=900),
        _suite("qa_palette", ["qa_palette.py"], r"PASS=(\d+)\s+FAIL=(\d+)", timeout=600),
        _suite("qa_run_dates", ["qa_run_dates.py"], r"PASS:\s*(\d+)\s+FAIL:\s*(\d+)", timeout=900),
        _suite("qa_family_check", ["qa_family_check.py"], r"PASS:\s*(\d+)\s+FAIL:\s*(\d+)"),
        _suite("qa_registry", ["qa_registry.py"], r"PASS:\s*(\d+)\s+FAIL:\s*(\d+)"),
        _suite("qa_viewer_parity", ["qa_viewer_parity.py"], r"(\d+) passed, (\d+) failed"),
        _suite("qa_loader_hz", ["qa_loader_hz.py"], r"(\d+) passed, (\d+) failed"),
        _suite("qa_plausibility", ["qa_plausibility.py"], r"(\d+) passed, (\d+) failed"),
        _suite("qa_loader_nox", ["qa_loader_nox.py"], r"(\d+) passed, (\d+) failed"),
        _suite("qa_loader_status", ["qa_loader_status.py"], r"(\d+) passed, (\d+) failed"),
        _suite("qa_loader_xrank", ["qa_loader_xrank.py"], r"(\d+) passed, (\d+) failed"),
        _suite("qa_first_contact", ["qa_first_contact.py"], r"PASS:\s*(\d+)\s+FAIL:\s*(\d+)", timeout=300),
        _suite("qa_loader_setup", ["qa_loader_setup.py"], r"(\d+) passed, (\d+) failed"),
        _suite("qa_step_setup", ["qa_step_setup.py"], r"(\d+) passed, (\d+) failed", timeout=900),
        _suite("qa_site_compare", ["qa_site_compare.py"], r"(\d+) passed, (\d+) failed", timeout=600),
        _suite("qa_zombie_pid", ["qa_zombie_pid.py"], r"(\d+) passed, (\d+) failed"),
        _suite("qa_webapp_bands", ["qa_webapp_bands.py"], r"(\d+) passed, (\d+) failed"),
        _suite("qa_viewer_ui", ["qa_viewer_ui.py"], r"PASS=(\d+)\s+FAIL=(\d+)", timeout=900),
        _suite("qa_curve_lines", ["qa_curve_lines.py"], r"PASS:\s*(\d+)\s+FAIL:\s*(\d+)", timeout=900),
        _suite("qa_limits_views", ["qa_limits_views.py"], r"PASS=(\d+)\s+FAIL=(\d+)", timeout=900),
        _suite("qa_filters_pages", ["qa_filters_pages.py"], r"PASS=(\d+)\s+FAIL=(\d+)", timeout=900),
        _suite("qa_parity", ["qa_parity.py"], r"PASS=(\d+)\s+FAIL=(\d+)", timeout=900),
        _suite("qa_tiers", ["qa_tiers.py"], r"PASS=(\d+)\s+FAIL=(\d+)", timeout=900),
        _suite("qa_jobschema", ["qa_jobschema.py"], r"PASS=(\d+)\s+FAIL=(\d+)", timeout=900),
        _suite("qa_websecurity", ["qa_websecurity.py"], r"PASS=(\d+)\s+FAIL=(\d+)", timeout=900),
        _suite("qa_watch", ["qa_watch.py"], r"PASS=(\d+)\s+FAIL=(\d+)", timeout=1500),
        _suite("qa_bigdata", ["qa_bigdata.py"], r"PASS=(\d+)\s+FAIL=(\d+)", timeout=1800),
        _suite("qa_truth", ["qa_truth.py"], r"PASS=(\d+)\s+FAIL=(\d+)", timeout=900),
        _suite("qa_histogram", ["qa_histogram.py"], r"PASS=(\d+)\s+FAIL=(\d+)", timeout=600),
        _suite("qa_assess_stage0", ["qa_assess_stage0.py"], r"PASS=(\d+)\s+FAIL=(\d+)", timeout=600),
        _suite("qa_assess_stage1", ["qa_assess_stage1.py"], r"PASS=(\d+)\s+FAIL=(\d+)", timeout=600),
        _suite("qa_assess_stage2", ["qa_assess_stage2.py"], r"PASS=(\d+)\s+FAIL=(\d+)", timeout=600),
        _suite("qa_assess_stage3", ["qa_assess_stage3.py"], r"PASS=(\d+)\s+FAIL=(\d+)", timeout=900),
        _suite("qa_assess_stage4", ["qa_assess_stage4.py"], r"PASS=(\d+)\s+FAIL=(\d+)", timeout=900),
        _suite("qa_assess_stage4b", ["qa_assess_stage4b.py"], r"PASS=(\d+)\s+FAIL=(\d+)", timeout=1200),
        _suite("qa_assess_stage5", ["qa_assess_stage5.py"], r"PASS=(\d+)\s+FAIL=(\d+)", timeout=1500),
        _suite("qa_assess_stage6", ["qa_assess_stage6.py"], r"PASS=(\d+)\s+FAIL=(\d+)", timeout=900),
        _suite("qa_assess_stage7a", ["qa_assess_stage7a.py"], r"PASS=(\d+)\s+FAIL=(\d+)", timeout=1200),
        _suite("qa_assess_stage7b", ["qa_assess_stage7b.py"], r"PASS=(\d+)\s+FAIL=(\d+)", timeout=1200),
        _suite("qa_assess_stage7c", ["qa_assess_stage7c.py"], r"PASS=(\d+)\s+FAIL=(\d+)", timeout=1200),
        _suite("qa_assess_stage7d", ["qa_assess_stage7d.py"], r"PASS=(\d+)\s+FAIL=(\d+)", timeout=1200),
        _suite("qa_assess_stage7g", ["qa_assess_stage7g.py"], r"PASS=(\d+)\s+FAIL=(\d+)", timeout=1200),
        _suite("qa_assess_stage7g_web", ["qa_assess_stage7g_web.py"], r"PASS=(\d+)\s+FAIL=(\d+)", timeout=1200),
        _suite("qa_gondor_convert", ["qa_gondor_convert.py"], r"PASS=(\d+)\s+FAIL=(\d+)", timeout=600),
        _suite("qa_gondor_record", ["qa_gondor_record.py"], r"PASS=(\d+)\s+FAIL=(\d+)", timeout=600),
        _suite("qa_assess_stage7e", ["qa_assess_stage7e.py"], r"PASS=(\d+)\s+FAIL=(\d+)", timeout=900),
        _suite("qa_assess_stage7f", ["qa_assess_stage7f.py"], r"PASS=(\d+)\s+FAIL=(\d+)", timeout=1200),
        _suite("qa_assess_stage7f3", ["qa_assess_stage7f3.py"], r"PASS=(\d+)\s+FAIL=(\d+)", timeout=1200),
        _suite("qa_assess_normality", ["qa_assess_normality.py"], r"PASS=(\d+)\s+FAIL=(\d+)", timeout=1200),
        _suite("qa_assess_normality_page", ["qa_assess_normality_page.py"], r"PASS=(\d+)\s+FAIL=(\d+)", timeout=1200),
        _suite("qa_webapp_assess_tools", ["qa_webapp_assess_tools.py"], r"PASS=(\d+)\s+FAIL=(\d+)", timeout=1200),
        _suite("qa_webapp_chain", ["qa_webapp_chain.py"], r"PASS=(\d+)\s+FAIL=(\d+)", timeout=600),
        _suite("qa_assess_pretest", ["qa_assess_pretest.py"], r"PASS=(\d+)\s+FAIL=(\d+)", timeout=1200),
        _suite("qa_assess_rollup", ["qa_assess_rollup.py"], r"PASS=(\d+)\s+FAIL=(\d+)", timeout=1200),
        _suite("qa_assess_sensitivity", ["qa_assess_sensitivity.py"], r"PASS=(\d+)\s+FAIL=(\d+)", timeout=1200),
        _suite("qa_assess_earlywarn", ["qa_assess_earlywarn.py"], r"PASS=(\d+)\s+FAIL=(\d+)", timeout=1200),
        _suite("qa_assess_multiresult", ["qa_assess_multiresult.py"], r"PASS=(\d+)\s+FAIL=(\d+)", timeout=900),
        _suite("qa_jobs_table", ["qa_jobs_table.py"], r"PASS=(\d+)\s+FAIL=(\d+)", timeout=600),
        _suite("qa_limits_inpage", ["qa_limits_inpage.py"], r"PASS=(\d+)\s+FAIL=(\d+)", timeout=900),
        _suite("qa_filter_interchange", ["qa_filter_interchange.py"], r"PASS=(\d+)\s+FAIL=(\d+)", timeout=900),
        _suite("qa_separation", ["qa_separation.py"], r"PASS=(\d+)\s+FAIL=(\d+)", timeout=900),
        _suite("qa_core", ["qa_core.py"], r"PASS=(\d+)\s+FAIL=(\d+)", timeout=900),
        _suite("qa_limits", ["qa_limits.py"], r"PASS=(\d+)\s+FAIL=(\d+)"),
        _suite("qa_viewer_scale", ["qa_viewer_scale.py"], r"PASS=(\d+)\s+FAIL=(\d+)", timeout=900),
        _suite("qa_js_segments", ["qa_js_segments.py"], r"PASS:\s*(\d+)\s+FAIL:\s*(\d+)"),
        _suite("qa_stats_recompute", ["qa_stats_recompute.py"], r"PASS:\s*(\d+)\s+FAIL:\s*(\d+)"),
        _suite("qa_webapp", ["qa_webapp.py"], r"PASS:\s*(\d+)\s+FAIL:\s*(\d+)"),
        _suite("qa_regressions", ["qa_regressions.py"], r"PASS:\s*(\d+)\s+FAIL:\s*(\d+)"),
        _suite("qa_subpop", ["qa_subpop.py"], r"PASS:\s*(\d+)\s+FAIL:\s*(\d+)"),
        _suite("qa_testpoint_reduce", ["qa_testpoint_reduce.py"], r"PASS:\s*(\d+)\s+FAIL:\s*(\d+)"),
        _suite("qa_sentinel", ["qa_sentinel.py"], r"PASS:\s*(\d+)\s+FAIL:\s*(\d+)"),
        _suite("qa_csv_to_parquet", ["qa_csv_to_parquet.py"], r"PASS:\s*(\d+)\s+FAIL:\s*(\d+)"),
        _suite("qa_loader_adapter", ["qa_loader_adapter.py"], r"PASS:\s*(\d+)\s+FAIL:\s*(\d+)"),
        _suite("qa_compress", ["qa_compress.py"], r"PASS:\s*(\d+)\s+FAIL:\s*(\d+)"),
    ]


def main(argv=None) -> None:
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass
    ap = argparse.ArgumentParser(description="Deterministic self-assessment gate with baseline delta.")
    ap.add_argument("--update-baseline", action="store_true",
                    help="Snapshot current counts as the new baseline (after a reviewed coverage change).")
    ap.add_argument("--json", action="store_true", help="Emit the scorecard as JSON.")
    ap.add_argument("--tier", choices=("fast", "full"), default="full",
                    help="full (default) = every suite; fast = the suites not classed slow (qa/gate_tiers.json) plus any slow suite "
                         "qa_changed maps to the changed files (an unmapped changed file runs everything).")
    ap.add_argument("--only", nargs="*", help="run just these suites (plus compile)")
    ap.add_argument("--plan", action="store_true", help="print which suites would run and exit")
    ap.add_argument("--record", action="store_true", help="write the result to the gate ledger (qa/.gate_ledger.json) for ship_check")
    args = ap.parse_args(argv)

    global _SELECT
    deferred, why = [], "full tier: every suite"
    if args.tier == "fast" or args.only:
        import qa_changed, gate_tiers
        names = [sp["name"] for sp in qa_changed._all_specs()]
        if args.only:
            bad = [n for n in args.only if n not in names]
            if bad:
                print("unknown suite name(s): " + ", ".join(bad)); sys.exit(2)
            run, deferred, why = list(args.only), [n for n in names if n not in args.only], "--only"
        else:
            run, deferred, why = gate_tiers.fast_selection(qa_changed.changed_files("HEAD"), names)
        _SELECT = set(run)
        if args.update_baseline:
            print("refusing --update-baseline on a partial run (use the full tier)"); sys.exit(2)
    if args.plan:
        print("  " + why)
        print("  runs (%d): %s" % (len(_SELECT) if _SELECT is not None else -1, ", ".join(sorted(_SELECT)) if _SELECT is not None else "all"))
        print("  deferred (%d): %s" % (len(deferred), ", ".join(deferred)))
        sys.exit(0)

    results = run_suites()
    results = [r for r in results if not r.get("skipped")]
    baseline = {}
    if BASELINE_PATH.exists():
        try:
            baseline = json.loads(BASELINE_PATH.read_text(encoding="utf-8")).get("suites", {})
        except (OSError, json.JSONDecodeError):
            baseline = {}

    if args.update_baseline:
        snap = {"suites": {r["name"]: {"passed": r["passed"], "failed": r["failed"]} for r in results}}
        BASELINE_PATH.write_text(json.dumps(snap, indent=2), encoding="utf-8")
        print(f"Baseline written to {BASELINE_PATH.name}:")
        for r in results:
            print(f"  {r['name']:<16} {r['passed']} pass / {r['failed']} fail")
        sys.exit(0)

    # Verdict logic
    regressions, amber = [], []
    rows = []
    for r in results:
        b = baseline.get(r["name"])
        delta = ""
        status = "ok"
        if b is not None:
            dp, df = r["passed"] - b["passed"], r["failed"] - b["failed"]
            delta = f"pass {dp:+d}, fail {df:+d}"
            # Regression: verified-correct behaviour lost (more fails, or fewer passes
            # not explained by env). An env-skip that merely couldn't run isn't a
            # regression -- it's amber.
            if df > 0 or (dp < 0 and not r["env"]):
                status = "REGRESSED"; regressions.append(r["name"])
            elif dp > 0:
                status = "coverage+"    # more checks pass than baseline (good; consider --update-baseline)
        else:
            delta = "(no baseline)"
        # AMBER only when a suite couldn't produce ANY verified result (env, 0 passed).
        # A suite whose browser-free core passed but whose optional browser re-check
        # was env-skipped (passed>0 + env) is GREEN with a footnote, not amber --
        # otherwise the gate is stuck amber on every browser-flaky day for no real
        # loss of guarantee.
        env_blocking = r["env"] and r["passed"] == 0
        if env_blocking:
            if status == "ok":
                status = "UNVERIFIED"
            amber.append(r["name"])
        elif r["env"] and status == "ok":
            status = "ok*"   # core verified; optional browser re-check skipped
        rows.append({**r, "delta": delta, "status": status,
                     "baseline": (f"{b['passed']}/{b['failed']}" if b else "-")})

    if args.json:
        print(json.dumps({"suites": rows,
                          "verdict": ("RED" if regressions else "AMBER" if amber else "GREEN")}, indent=2))
    else:
        print("\n  QA self-check scorecard (verified-correctness vs baseline)")
        print("  " + "-" * 72)
        print(f"  {'suite':<16}{'baseline':>10}{'current':>12}   {'delta':<20}status")
        print("  " + "-" * 72)
        for r in rows:
            cur = f"{r['passed']}/{r['failed']}"
            print(f"  {r['name']:<16}{r['baseline']:>10}{cur:>12}   {r['delta']:<20}{r['status']}")
        print("  " + "-" * 72)

    verdict = "RED" if regressions else ("AMBER" if amber else "GREEN")
    mark = {"GREEN": "GREEN [OK]", "AMBER": "AMBER [unverified]", "RED": "RED [regression]"}[verdict]
    for r in rows:
        if r.get("fails") and r["failed"] > 0 and r["status"] in ("REGRESSED", "UNVERIFIED"):
            print(f"\n  {r['name']} -- failing checks (first {len(r['fails'])}):" if r["passed"] else f"\n  {r['name']} -- produced no result; exit code and the end of its output:")
            for ln in r["fails"]:
                print("    " + ln[:200])
    if deferred:
        print(f"\n  TIER: fast -- {why}")
        print(f"    deferred to the overnight tier: {', '.join(deferred)}")
    print(f"\n  VERDICT: {mark}" + (" (fast tier)" if deferred else ""))
    if regressions:
        print(f"    Regressed vs baseline: {', '.join(regressions)} -- further testing warranted.")
    if amber and not regressions:
        print(f"    Could not fully verify: {', '.join(amber)} -- treat as unverified, not passed.")
    if any(r["status"] == "ok*" for r in rows):
        print("    (ok* = suite's browser-free core passed; an optional browser re-check "
              "was skipped -- environment, not a gap in the primary guarantee.)")
    if verdict == "GREEN":
        print("    No known check regressed. (GREEN = nothing verified-correct broke, "
              "NOT a proof of overall correctness -- only as strong as the checks that exist.)")
    print("    Interactive/render tiers (qa_filters / qa_view_sweep / qa_gf_crossview) are "
          "separate browser-dependent checks -- run them on affected pages for behavioural "
          "and cross-view-consistency changes.")
    if args.record:
        try:
            import gate_ledger
            gate_ledger.record("selfcheck-fast" if deferred else "selfcheck-full", verdict,
                               {"run": [r["name"] for r in rows], "deferred": deferred, "regressed": regressions,
                                "durations": {r["name"]: r.get("dur", 0.0) for r in rows}})
        except Exception as e:      # recording must never change the verdict
            print("    (could not record to the gate ledger: %s)" % e)
    sys.exit(1 if regressions else (3 if amber else 0))


if __name__ == "__main__":
    main()
