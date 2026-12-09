"""scorecard -- a running record of how good each change is, by metric. No composite number: one row per metric, each with
a verdict against the previous record, so a step backward in ANY area is visible.

    py qa/scorecard.py record [--label TEXT] [--full] [--no-gate] [--base REF]
    py qa/scorecard.py show   [--last N]

Metrics (all measured, none estimated):
  TESTS        passed / failed per suite (the core suites for the loader, the stepper/editor, the web app and the viewer;
               --full runs the whole qa_selfcheck gate instead)
  BULLEIT GATE datasets that already work, built with the previous commit and with this tree (qa/known_good.py): same /
               different / error / skipped
  COMPLEXITY   over the product code (top level + packages + webapp): lines, functions, longest function, functions over
               80 lines, the highest and the mean cyclomatic estimate, embedded-JS size in padb_plots.py
Each record is one JSON line in qa/scorecard.jsonl with the commit, whether the tree was dirty, and the date.
Verdict rules: a failing test, a Bulleit-gate difference/error, a lower passed count in a suite, or a higher maximum
cyclomatic estimate / more over-long functions is WORSE; the reverse is BETTER; lines/functions growth is shown as information.
"""
import argparse
import ast
import json
import re
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path

QA = Path(__file__).resolve().parent
HERE = QA.parent
LOG = QA / "scorecard.jsonl"
sys.path.insert(0, str(QA))

CORE = [  # (name, script, summary regex)
    ("qa_loader_xrank", "qa_loader_xrank.py", r"(\d+) passed, (\d+) failed"),
    ("qa_loader_setup", "qa_loader_setup.py", r"(\d+) passed, (\d+) failed"),
    ("qa_step_setup", "qa_step_setup.py", r"(\d+) passed, (\d+) failed"),
    ("qa_loader_adapter", "qa_loader_adapter.py", r"PASS:\s*(\d+)\s+FAIL:\s*(\d+)"),
    ("qa_loader_hz", "qa_loader_hz.py", r"(\d+) passed, (\d+) failed"),
    ("qa_plausibility", "qa_plausibility.py", r"(\d+) passed, (\d+) failed"),
    ("qa_bigdata", "qa_bigdata.py", r"PASS=(\d+)\s+FAIL=(\d+)"),
    ("qa_jobschema", "qa_jobschema.py", r"PASS=(\d+)\s+FAIL=(\d+)"),
    ("qa_webapp", "qa_webapp.py", r"PASS:\s*(\d+)\s+FAIL:\s*(\d+)"),
    ("qa_jobs_table", "qa_jobs_table.py", r"(\d+) passed, (\d+) failed"),
    ("qa_webapp_bands", "qa_webapp_bands.py", r"(\d+) passed, (\d+) failed"),
    ("qa_websecurity", "qa_websecurity.py", r"PASS=(\d+)\s+FAIL=(\d+)"),
    ("qa_viewer_job", "qa_viewer_job.py", r"(\d+) passed, (\d+) failed"),
]


def _git(*a):
    r = subprocess.run(["git", *a], cwd=str(HERE), capture_output=True, text=True)
    return r.stdout.strip()


# ---------------------------------------------------------------- complexity
_BRANCH = (ast.If, ast.For, ast.While, ast.ExceptHandler, ast.IfExp, ast.With, ast.Assert, ast.comprehension)


def _cyclo(fn):
    n = 1
    for node in ast.walk(fn):
        if isinstance(node, _BRANCH):
            n += 1
        elif isinstance(node, ast.BoolOp):
            n += len(node.values) - 1
    return n


def product_files():
    out = []
    for p in sorted(HERE.glob("*.py")):
        out.append(p)
    for d in ("padb_core", "padb_assess", "webapp"):
        out += sorted((HERE / d).glob("*.py"))
    return out


def complexity():
    lines = funcs = over = 0
    longest = (0, "")
    cyc = []
    maxc = (0, "")
    js_bytes = 0
    for p in product_files():
        try:
            src = p.read_text(encoding="utf-8")
            tree = ast.parse(src)
        except (OSError, SyntaxError):
            continue
        lines += sum(1 for ln in src.splitlines() if ln.strip() and not ln.strip().startswith("#"))
        for node in ast.walk(tree):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                funcs += 1
                ln = (node.end_lineno or node.lineno) - node.lineno + 1
                c = _cyclo(node)
                cyc.append(c)
                if ln > longest[0]:
                    longest = (ln, "%s:%s" % (p.name, node.name))
                if ln > 80:
                    over += 1
                if c > maxc[0]:
                    maxc = (c, "%s:%s" % (p.name, node.name))
        if p.name == "padb_plots.py":
            for node in tree.body:
                if isinstance(node, ast.Assign) and any(isinstance(t, ast.Name) and t.id.endswith("_JS") for t in node.targets) \
                        and isinstance(node.value, ast.Constant) and isinstance(node.value.value, str):
                    js_bytes += len(node.value.value)
    return {"lines": lines, "functions": funcs, "longest_function": longest[0], "longest_name": longest[1],
            "functions_over_80": over, "max_cyclomatic": maxc[0], "max_cyclomatic_name": maxc[1],
            "mean_cyclomatic": round(sum(cyc) / max(len(cyc), 1), 2), "embedded_js_kb": round(js_bytes / 1024, 1)}


# ---------------------------------------------------------------- tests
def tests(full=False):
    import qa_selfcheck as sc
    out = {}
    if full:
        for r in sc.run_suites():
            out[r["name"]] = {"passed": r.get("passed", 0), "failed": r.get("failed", 0), "env": bool(r.get("env"))}
        return out
    for name, script, rx in CORE:
        r = sc._suite(name, [script], rx, timeout=900)
        out[name] = {"passed": r.get("passed", 0), "failed": r.get("failed", 0), "env": bool(r.get("env"))}
        print("  %-20s %s" % (name, r["detail"]), flush=True)
    return out


def gate(base):
    out = QA / "_known_good_last.json"
    r = subprocess.run([sys.executable, str(QA / "known_good.py"), "--base", base, "--json", str(out)], cwd=str(HERE),
                       capture_output=True, text=True)
    try:
        d = json.load(open(out, encoding="utf-8"))
    except (OSError, ValueError):
        return {"same": 0, "different": 0, "error": 1, "skipped": 0, "detail": (r.stderr or r.stdout)[-200:]}
    finally:
        out.unlink(missing_ok=True)
    c = d["counts"]
    return {"same": c["SAME"], "different": c["DIFFERENT"], "error": c["ERROR"], "skipped": c["SKIP"], "base": d["base"],
            "bad": [row[0] for row in d["rows"] if row[1] in ("DIFFERENT", "ERROR")]}


def record(a):
    rec = {"when": datetime.now().strftime("%Y-%m-%d %H:%M"), "commit": _git("rev-parse", "--short", "HEAD"),
           "dirty": bool(_git("status", "--porcelain")), "label": a.label or _git("log", "-1", "--format=%s")[:70]}
    print("complexity ...", flush=True)
    rec["complexity"] = complexity()
    print("tests ...", flush=True)
    rec["tests"] = tests(a.full)
    if not a.no_gate:
        print("Bulleit gate (vs %s) ..." % a.base, flush=True)
        rec["gate"] = gate(a.base)
    with open(LOG, "a", encoding="utf-8") as fh:
        fh.write(json.dumps(rec) + "\n")
    print("recorded.\n")
    show(argparse.Namespace(last=2))


def _load():
    if not LOG.exists():
        return []
    return [json.loads(x) for x in LOG.read_text(encoding="utf-8").splitlines() if x.strip()]


def _verdict(cur, prev):
    """-> list of (metric, current, previous, verdict)."""
    rows = []
    ct, pt = cur["tests"], (prev or {}).get("tests", {})
    failed = sum(v["failed"] for v in ct.values())
    passed = sum(v["passed"] for v in ct.values())
    ppassed = sum(v["passed"] for v in pt.values()) if prev else None
    drops = [n for n, v in ct.items() if n in pt and v["passed"] < pt[n]["passed"]]
    v = "WORSE" if failed or drops else ("BETTER" if prev and passed > ppassed else "same")
    rows.append(("tests passed", passed, ppassed, v + ((" (failing: %d)" % failed) if failed else "") + ((" (fewer in: %s)" % ",".join(drops)) if drops else "")))
    rows.append(("suites run", len(ct), len(pt) if prev else None, "info"))
    g, pg = cur.get("gate"), (prev or {}).get("gate")
    if g:
        bad = g["different"] + g["error"]
        rows.append(("Bulleit gate: same", g["same"], pg["same"] if pg else None,
                     "WORSE (%s)" % ", ".join(g.get("bad", [])[:2]) if bad else ("same" if (not pg or g["same"] == pg["same"]) else "BETTER")))
        rows.append(("Bulleit gate: skipped", g["skipped"], pg["skipped"] if pg else None, "WORSE (coverage lost)" if pg and g["skipped"] > pg["skipped"] else "info"))
    c, pc = cur["complexity"], (prev or {}).get("complexity")
    def cmp(key, worse_if_up=True, label=None):
        p_ = pc[key] if pc else None
        if p_ is None or c[key] == p_:
            vv = "same" if p_ is not None else "info"
        else:
            up = c[key] > p_
            vv = ("WORSE" if up else "BETTER") if worse_if_up else "info"
        rows.append((label or key, c[key], p_, vv))
    cmp("max_cyclomatic", label="max cyclomatic (%s)" % c["max_cyclomatic_name"])
    cmp("functions_over_80", label="functions over 80 lines")
    cmp("longest_function", label="longest function (%s)" % c["longest_name"])
    cmp("mean_cyclomatic")
    cmp("lines", worse_if_up=False, label="code lines")
    cmp("functions", worse_if_up=False)
    cmp("embedded_js_kb", worse_if_up=False, label="embedded JS (KB)")
    return rows


def show(a):
    recs = _load()
    if not recs:
        print("no records yet -- run: py qa/scorecard.py record")
        return
    recs = recs[-a.last:]
    prevs = [None] + recs[:-1]
    if len(recs) < 2 or True:
        allr = _load()
        idx = len(allr) - len(recs)
        prevs = [allr[idx - 1] if idx > 0 else None] + recs[:-1]
    for rec, prev in zip(recs, prevs):
        print("== %s  %s%s  %s" % (rec["when"], rec["commit"], "+dirty" if rec["dirty"] else "", rec["label"]))
        for m, cur, p, v in _verdict(rec, prev):
            arrow = "" if p is None else "  (was %s)" % p
            print("   %-46s %8s%s   %s" % (m, cur, arrow, v))
        print()


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("record"); r.add_argument("--label"); r.add_argument("--full", action="store_true")
    r.add_argument("--no-gate", action="store_true"); r.add_argument("--base", default="HEAD")
    s = sub.add_parser("show"); s.add_argument("--last", type=int, default=2)
    a = ap.parse_args()
    record(a) if a.cmd == "record" else show(a)


if __name__ == "__main__":
    main()
