"""qa_master_audit -- the master audit's own rules (fast; the audit itself is on demand and slow, see qa/master_audit.py).

  MA-REFUSE   no GREEN gate record for this exact tree -> refused: empty ledger, a RED record, a GREEN record for another tree,
              a GREEN record for another commit
  MA-ALLOW    a GREEN fast-tier or full record whose fingerprint equals the tree -> allowed
  MA-ONDEMAND the audit is in no gate suite list, no tier, no change map (it must never run by itself)
  MA-ORACLE   the audit's own measuring sticks: the statistics oracle on known numbers, a tolerance that catches a 0.05 dB
              error (an earlier relative tolerance of 1e-3 let 0.07 dB through), the band edge rule lo <= x < hi (top edge kept)
Run: py qa/qa_master_audit.py
"""
from __future__ import annotations

import json
import os
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(Path(__file__).resolve().parent))
_PASS: list = []
_FAIL: list = []


def check(desc, cond, detail=None):
    (_PASS if cond else _FAIL).append(desc)
    print(("  PASS  " if cond else "  FAIL  ") + desc + ("" if cond or detail is None else " -- " + str(detail)[:300]))


def main() -> int:
    tmp = Path(tempfile.mkdtemp(prefix="qa_ma_"))
    os.environ["PADB_GATE_LEDGER"] = str(tmp / "ledger.json")
    import gate_ledger
    import master_audit as M

    ok, why = M.guard()
    check("MA-REFUSE: an empty ledger refuses, and says what to run", ok is False and "--tier fast --record" in why, why)
    gate_ledger.record("selfcheck-fast", "RED")
    ok, why = M.guard()
    check("MA-REFUSE: a RED record for this tree refuses", ok is False, why)
    fp = gate_ledger.fingerprint()
    rec = gate_ledger.record("selfcheck-fast", "GREEN")
    d = json.loads((tmp / "ledger.json").read_text(encoding="utf-8"))
    d["latest"]["selfcheck-fast"]["tree"] = "0" * 64
    (tmp / "ledger.json").write_text(json.dumps(d), encoding="utf-8")
    ok, why = M.guard()
    check("MA-REFUSE: a GREEN record for a DIFFERENT tree (an edit after the gate) refuses", ok is False, why)
    d["latest"]["selfcheck-fast"]["tree"] = rec["tree"]
    d["latest"]["selfcheck-fast"]["head"] = "f" * 40
    (tmp / "ledger.json").write_text(json.dumps(d), encoding="utf-8")
    ok, why = M.guard()
    check("MA-REFUSE: a GREEN record for another commit refuses", ok is False, why)
    gate_ledger.record("selfcheck-fast", "GREEN")
    ok, why = M.guard()
    check("MA-ALLOW: a GREEN fast-tier record for exactly this tree allows", ok is True, why)
    (tmp / "ledger.json").unlink()
    gate_ledger.record("selfcheck", "GREEN")
    ok, why = M.guard()
    check("MA-ALLOW: a GREEN full-gate record for exactly this tree allows", ok is True, why)

    sc = (HERE / "qa" / "qa_selfcheck.py").read_text(encoding="utf-8")
    ch = (HERE / "qa" / "qa_changed.py").read_text(encoding="utf-8")
    gt = (HERE / "qa" / "gate_tiers.json").read_text(encoding="utf-8")
    check("MA-ONDEMAND: the master audit is no gate suite and in no tier or change-map target (its own rules, qa_master_audit, are)",
          '_suite("master_audit"' not in sc and '"master_audit"' not in ch and '"master_audit"' not in gt)

    o = M.oracle_stats([1.0, 2.0, 3.0, 4.0])
    check("MA-ORACLE: n/mean/std/min/max/quartiles of 1..4 (std is the SAMPLE std)",
          o["n"] == 4 and o["mean"] == 2.5 and abs(o["s"] - 1.2909944) < 1e-6 and o["min"] == 1.0 and o["max"] == 4.0
          and o["q2"] == 2.5 and abs(o["q1"] - 1.75) < 1e-9 and abs(o["q3"] - 3.25) < 1e-9, o)
    check("MA-ORACLE: the comparison tolerance rejects a 0.05 dB error at -70 dB and accepts rounding noise (1e-5)",
          not M.num_eq(-70.05, -70.0) and M.num_eq(-70.00001, -70.0))
    bands = [{"name": "A", "lo": 0, "hi": 100}, {"name": "B", "lo": 100, "hi": 500}]
    check("MA-ORACLE: band edge rule: 100 -> B only, 0 -> A, the top edge 500 -> B, outside -> none",
          M.band_assign(100, bands) == ["B"] and M.band_assign(0, bands) == ["A"] and M.band_assign(500, bands) == ["B"] and M.band_assign(501, bands) == [])
    g = M.parse_group("Mode: A  Serial Number: SN1\n  Frequency (MHz):  10")
    check("MA-ORACLE: the independent Group parser (2+ spaces, newline, padded value)", g == {"Mode": "A", "Serial Number": "SN1", "Frequency (MHz)": "10"}, g)
    print("\n%s\n  PASS: %d    FAIL: %d" % ("=" * 60, len(_PASS), len(_FAIL)))
    return 1 if _FAIL else 0


if __name__ == "__main__":
    sys.exit(main())
