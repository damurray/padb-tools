"""gate_tiers -- which QA suites block a ship (FAST tier) and which run overnight (FULL tier only).

    py qa/gate_tiers.py --show                   # the classification and the measured durations
    py qa/gate_tiers.py --from-ledger [--threshold 90]   # re-classify from the durations of the last full run

The FAST tier = every suite that is not slow, plus any slow suite `qa_changed` maps to the files being changed.  A changed file the map
does not know runs EVERYTHING (the map never silently runs nothing for code it does not know).  The FULL tier = every suite
(`qa_selfcheck --tier full`, the default), run overnight and recorded in the gate ledger.  Slow = measured seconds above the threshold
(default 90), stored with the measurements in qa/gate_tiers.json, so the split is data and not folklore.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

QA = Path(__file__).resolve().parent
sys.path.insert(0, str(QA))

TIERS_PATH = QA / "gate_tiers.json"
DEFAULT_THRESHOLD_S = 90


def load(path: Path | None = None) -> dict:
    p = Path(os.environ.get("PADB_GATE_TIERS") or path or TIERS_PATH)
    try:
        d = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        d = {}
    return {"threshold_s": d.get("threshold_s", DEFAULT_THRESHOLD_S), "slow": sorted(d.get("slow") or []),
            "measured": d.get("measured") or {}, "measured_at": d.get("measured_at")}


def fast_selection(changed: list[str], all_names: list[str], plan=None, tiers: dict | None = None):
    """-> (names to run in the fast tier, deferred names, reason).  `plan(changed, [])` is qa_changed.plan: (suites, unmapped, ignored)."""
    tiers = tiers if tiers is not None else load()
    slow = set(tiers["slow"])
    if plan is None:
        import qa_changed
        plan = qa_changed.plan
    mapped, unmapped, _ign = plan(changed, [])
    if unmapped:
        return list(all_names), [], "unmapped file(s) %s: running every suite" % ", ".join(unmapped[:4])
    run = [n for n in all_names if n not in slow or n in set(mapped)]
    deferred = [n for n in all_names if n not in set(run)]
    return run, deferred, "fast tier: %d suite(s), %d slow suite(s) deferred to the overnight tier" % (len(run), len(deferred))


def classify(measured: dict, threshold_s: float) -> list[str]:
    return sorted(n for n, s in measured.items() if s is not None and s > threshold_s)


def save(measured: dict, threshold_s: float, path: Path | None = None) -> dict:
    import time
    d = {"threshold_s": threshold_s, "slow": classify(measured, threshold_s),
         "measured": {k: round(v, 1) for k, v in sorted(measured.items())}, "measured_at": time.strftime("%Y-%m-%d")}
    Path(path or TIERS_PATH).write_text(json.dumps(d, indent=1) + "\n", encoding="utf-8")
    return d


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--show", action="store_true")
    ap.add_argument("--from-ledger", action="store_true", help="classify from the durations the last full run recorded")
    ap.add_argument("--threshold", type=float, default=None)
    a = ap.parse_args(argv)
    t = load()
    if a.from_ledger:
        import gate_ledger
        e = gate_ledger.latest("selfcheck-full")
        dur = (e or {}).get("detail", {}).get("durations")
        if not dur:
            print("no full run with durations in the ledger yet: run `py qa/qa_selfcheck.py --record` first")
            return 1
        t = save(dur, a.threshold or t["threshold_s"])
        import time
        print("classified from the full run of %s" % time.strftime("%Y-%m-%d %H:%M", time.localtime(e["at"])))
    print("threshold %ss; %d slow suite(s) (overnight tier unless a changed file maps to them):" % (t["threshold_s"], len(t["slow"])))
    for n in t["slow"]:
        print("  %-28s %7.1f s" % (n, t["measured"].get(n, 0)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
