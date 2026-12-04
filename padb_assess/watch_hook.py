"""Watcher integration (docs/V4_PLAN.md section 7, item 7): for a watched stream marked `assess`, build the spec-assessment report right
after the analysis, and leave every decision for a person.

    out = assess_analyses(analyses, res_dir, purpose=None, timeout=1800, runner=None)
    -> [{"name", "status": "ok"|"skipped"|"failed", "assess_job", "report", "decisions", "problems": [...]}]

For each finished analysis (status `ok`, with its plot job) it writes `<res_dir>/assess/<stem>_assess_job.json` (padb_make_assess_job,
an existing job is kept) and runs `padb_assess.py` on it in its own process: recommendations are merged into decisions.json as NOT
approved (approved:false, nobody named), and the interactive report is built. It never approves, applies, removes or bundles anything:
approving and `padb_assess_apply.py` stay a human step. Any failure here is recorded and returned; it never raises, and the caller
must not let it change the analysis' own status. `giant` analyses (too big to build here) and analyses without a plot job are skipped
with the reason.
"""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent.parent


def _default_runner(argv, timeout):
    proc = subprocess.run(argv, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout, cwd=str(HERE))
    return proc.returncode, (proc.stdout or "") + (proc.stderr or "")


def assess_analyses(analyses, res_dir, purpose=None, timeout=1800, runner=None):
    from padb_make_assess_job import make_assess_job
    from .job import load_assess_job
    run = runner or _default_runner
    out = []
    for a in analyses or []:
        name = a.get("name")
        r = {"name": name, "status": "skipped", "assess_job": None, "report": None, "decisions": None, "problems": []}
        out.append(r)
        try:
            if a.get("status") != "ok":
                r["problems"].append("analysis status is %r: no assessment" % a.get("status"))
                continue
            if not a.get("job"):
                r["problems"].append("no plot job recorded for this analysis: no assessment")
                continue
            made = make_assess_job(a["job"], out_dir=Path(res_dir) / "assess", purpose=purpose)
            r["problems"] += made["problems"]
            if not made["path"]:
                r["status"] = "failed"
                continue
            r["assess_job"] = made["path"]
            code, text = run([sys.executable, str(HERE / "padb_assess.py"), made["path"]], timeout)
            if code != 0:
                r["status"] = "failed"
                r["problems"].append("padb_assess exited %s: %s" % (code, ([l for l in text.splitlines() if l.strip()] or ["no output"])[-1][:300]))
                continue
            cfg, _ = load_assess_job(made["path"])
            if cfg:
                rep = Path(cfg["results_dir"]) / (Path(made["path"]).stem.replace("_assess_job", "").replace("_job", "") + "_assess.html")
                r["report"] = str(rep) if rep.exists() else None
                r["decisions"] = cfg["decisions_file"] if Path(cfg["decisions_file"]).exists() else None
            r["status"] = "ok" if r["report"] else "failed"
            if not r["report"]:
                r["problems"].append("padb_assess finished but no report was written")
        except Exception as exc:        # noqa: BLE001 -- never let the assessment break the watcher
            r["status"] = "failed"
            r["problems"].append("%s: %s" % (type(exc).__name__, str(exc)[:200]))
    return out
