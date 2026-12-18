"""ship_check -- may THIS working tree be committed and shipped?   py qa/ship_check.py [--max-overnight-age-h 48]

Reads the gate ledger (qa/.gate_ledger.json) and answers, in one screen:
  FAST        the last fast-tier (or full) self-check is GREEN *and was run on exactly this tree* (an edit after it fails this)
  KNOWN_GOOD  the Bulleit comparison is clean (0 different, 0 error, 0 skipped) *on exactly this tree*
  OVERNIGHT   the last full run: its verdict, how many commits ago and how old.  RED = fail (fix it, or ship with --accept-overnight-red
              and say so); older than --max-overnight-age-h = WARNING only (a stale overnight is a risk, not a failure)
Exit 0 = ship; 1 = not yet.  The check never runs a gate itself -- it only checks that one ran, on this tree.
"""
from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

QA = Path(__file__).resolve().parent
sys.path.insert(0, str(QA))
import gate_ledger as L  # noqa: E402


def _age(at: float) -> str:
    h = (time.time() - at) / 3600
    return "%.1f h ago" % h if h < 48 else "%.1f days ago" % (h / 24)


def check(max_overnight_age_h: float = 48, accept_overnight_red: bool = False, cwd=None) -> tuple[bool, list[str]]:
    """-> (ok, lines)."""
    fp = L.fingerprint(cwd)
    lines, ok = [], True

    def same_tree(e):
        return e["tree"] == fp["tree"] and e["head"] == fp["head"]

    fast = L.latest("selfcheck-fast") or None
    full = L.latest("selfcheck-full") or None
    # the most recent of the two tiers run on THIS tree counts as the fast gate (a full run is a stronger fast run)
    cands = [e for e in (fast, full) if e and same_tree(e)]
    best = max(cands, key=lambda e: e["at"]) if cands else None
    if best is None:
        newest = max([e for e in (fast, full) if e], key=lambda e: e["at"], default=None)
        why = "no self-check recorded" if newest is None else "the last self-check (%s, %s) was run on a DIFFERENT tree: something changed after it" % (newest["verdict"], _age(newest["at"]))
        lines.append("FAST        NOT READY -- %s. Run: py qa/qa_selfcheck.py --tier fast --record" % why)
        ok = False
    elif best["verdict"] != "GREEN":
        lines.append("FAST        NOT READY -- %s on this tree (%s)" % (best["verdict"], best["kind"]))
        ok = False
    else:
        d = best.get("detail", {})
        lines.append("FAST        ok -- GREEN on this tree (%s, %s suite(s) run%s, %s)" % (
            best["kind"], len(d["run"]) if isinstance(d.get("run"), list) else d.get("run", "?"),
            (", %d deferred" % (len(d["deferred"]) if isinstance(d["deferred"], list) else d["deferred"])) if d.get("deferred") else "", _age(best["at"])))

    kg = L.latest("known_good")
    if kg is None or not same_tree(kg):
        lines.append("KNOWN_GOOD  NOT READY -- %s. Run: py qa/known_good.py --record" %
                     ("not run" if kg is None else "it was run on a DIFFERENT tree (%s, %s)" % (kg["verdict"], _age(kg["at"]))))
        ok = False
    elif kg["verdict"] != "GREEN":
        lines.append("KNOWN_GOOD  NOT READY -- %s: %s" % (kg["verdict"], kg.get("detail", {}).get("summary", "")))
        ok = False
    else:
        lines.append("KNOWN_GOOD  ok -- %s (%s)" % (kg.get("detail", {}).get("summary", "clean"), _age(kg["at"])))

    if full is None:
        lines.append("OVERNIGHT   WARNING -- no full run has ever been recorded: nothing covers the slow suites. Run: py qa/qa_selfcheck.py --record")
    else:
        n = L.commits_since(full["head"], cwd)
        where = "at the current commit" if n == 0 else ("%d commit(s) ago" % n if n is not None else "on a commit not in this history")
        age_h = (time.time() - full["at"]) / 3600
        if full["verdict"] == "RED":
            lines.append("OVERNIGHT   %s -- the last full run was RED (%s, %s): %s" % (
                "accepted" if accept_overnight_red else "NOT READY", where, _age(full["at"]),
                "; ".join(full.get("detail", {}).get("regressed", [])[:6]) or "see its log"))
            ok = ok and accept_overnight_red
        elif age_h > max_overnight_age_h:
            lines.append("OVERNIGHT   WARNING -- the last full run is %s (%s): older than %g h, the slow suites are not covered" % (_age(full["at"]), where, max_overnight_age_h))
        else:
            lines.append("OVERNIGHT   ok -- %s, %s, %s" % (full["verdict"], where, _age(full["at"])))
    lines.append("SHIP: %s" % ("YES" if ok else "NOT YET"))
    return ok, lines


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--max-overnight-age-h", type=float, default=48)
    ap.add_argument("--accept-overnight-red", action="store_true", help="ship although the last full run was RED (say why in the commit message)")
    a = ap.parse_args(argv)
    ok, lines = check(a.max_overnight_age_h, a.accept_overnight_red)
    print("\n".join(lines))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
