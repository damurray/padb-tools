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
    gate_ledger.record("selfcheck-full", "GREEN")
    ok, why = M.guard()
    check("MA-ALLOW: a GREEN full-gate record for exactly this tree allows", ok is True, why)
    import re as _re
    _sc = (HERE / "qa" / "qa_selfcheck.py").read_text(encoding="utf-8")
    _recorded = set(_re.findall(r'"(selfcheck-[a-z]+)"', _sc[_sc.index("gate_ledger.record("):_sc.index("gate_ledger.record(") + 200]))
    check("MA-KINDS: the guard accepts exactly the gate kinds qa_selfcheck really records (a faked kind once hid that a full gate never unlocked the audit)",
          _recorded and _recorded <= set(M.GATE_KINDS), (_recorded, M.GATE_KINDS))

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
    # the 2026-12-22 harmonics false alarm: the serial lives in its OWN column, not in Group
    import pandas as pd
    csvp = tmp / "serial_col.csv"
    pd.DataFrame({"Group": ["Port: RF1  Mode: 0"] * 4, "Frequency (MHz)": [5400.0] * 4,
                  "Level (dBc)": [-113.0, -117.0, -117.0, -115.0], "Serial Number": ["A", "A", "B", "C"],
                  "Upper Limit (<=)": [-60.0] * 4}).to_csv(csvp, index=False)
    sdf, _k = M.load_source(csvp)
    dv = M.dut_values(M.condition_rows(sdf, {}, 5400.0, temp_room_only=True), [c for c in ("_g_Serial Number", "_g_Port") if c in sdf.columns])
    o2 = M.oracle_stats(list(dv.values()))
    check("MA-SERIAL: a serial kept in its own column (not in Group) is used: 3 DUTs, repeats averaged first (n 3, mean -115.667)",
          o2["n"] == 3 and abs(o2["mean"] - (-115.0 - 117.0 - 115.0) / 3) < 1e-9, o2)
    nanp = tmp / "serial_nan.csv"
    pd.DataFrame({"Group": ["Port: RF1"] * 4, "Frequency (MHz)": [10.0] * 4, "Level (dBc)": [-100.0, float("nan"), -110.0, float("nan")],
                  "Serial Number": ["A", "B", "A", "C"], "Upper Limit (<=)": [-60.0] * 4}).to_csv(nanp, index=False)
    ndf, _k = M.load_source(nanp, drop_blank=False)
    nv = M.dut_values(M.condition_rows(ndf, {}, 10.0), ["_g_Serial Number", "_g_Port"])
    check("MA-NAN: a DUT whose rows are all blank at a frequency is not a DUT there (n 1, mean -105)", len(nv) == 1 and abs(list(nv.values())[0] + 105.0) < 1e-9, nv)
    import itertools
    import numpy as np
    rng = np.random.default_rng(7)
    recs = []
    for mode, ser, f, rep in itertools.product(("A", "B"), ("S1", "S2", "S3"), (10.0, 20.0, 5999.990001), (0, 1)):
        for temp in ("Room", "Hot"):
            v = float(rng.normal(-100, 3)) if rng.random() > 0.25 else float("nan")
            if (mode, ser, f) == ("A", "S3", 20.0):
                v = float("nan")          # a DUT with only blank rows at this cell (must not count as a DUT)
            recs.append({"Group": "Mode: %s  Port: RF1" % mode, "Frequency (MHz)": f, "Level (dBc)": v, "Serial Number": ser,
                         "Test Step": temp, "Upper Limit (<=)": -60.0})
    fastp = tmp / "fast_equiv.csv"
    pd.DataFrame(recs).to_csv(fastp, index=False)
    fdf, _k = M.load_source(fastp, drop_blank=False)
    dk = [c for c in ("_g_Serial Number", "_g_Port") if c in fdf.columns]
    ix = M.CellIndex(fdf, dk)
    diffs = []
    for mode in ("A", "B"):
        for f in (10.0, 20.0, 5999.990001, 30.0):
            cond = {"Mode": mode}
            old = sorted(M.dut_values(M.condition_rows(fdf, cond, f), dk).values())
            new = sorted(ix.values(cond, f))
            if len(old) != len(new) or any(abs(a - b) > 1e-12 for a, b in zip(old, new)):
                diffs.append((mode, f, old, new))
    check("MA-FAST: the indexed oracle (one groupby per condition-key set) equals the per-cell table filter on every cell, incl. blanks, repeats, a Hot temperature and a missing frequency",
          not diffs, diffs[:1])
    check("MA-FAST: the index is built once per condition-key set, not once per cell", len(ix._by_keys) == 1, list(ix._by_keys))
    bdf, _k = M.load_source(nanp)          # same file as MA-NAN: 2 of 4 rows are blank
    check("MA-BLANK: the source the pages are judged against holds only rows with a measurement (2 of 4), and says how many it left out",
          len(bdf) == 2 and bdf.attrs.get("blank_rows") == 2 and bdf["_v"].notna().all(), (len(bdf), bdf.attrs))
    kdf, _k = M.load_source(nanp, drop_blank=False)
    check("MA-BLANK: drop_blank=False keeps every row (the tests that probe blank handling need that)", len(kdf) == 4 and kdf.attrs.get("blank_rows") == 0)
    ctls = ([{"t": "select", "id": "s%d" % i} for i in range(30)] + [{"t": "check", "id": "c%d" % i} for i in range(5)]
            + [{"t": "range", "id": "r%d" % i} for i in range(40)])
    smp = M.sample_controls(ctls, {"select": 8, "check": 10, "range": 6})
    sel = [c["id"] for c in smp if c["t"] == "select"]
    rng_ = [c["id"] for c in smp if c["t"] == "range"]
    check("MA-CAP: a long control list is sampled to the cap per kind, first and last always in, short kinds untouched, document order kept",
          len(sel) == 8 and sel[0] == "s0" and sel[-1] == "s29" and len(rng_) == 6 and rng_[0] == "r0" and rng_[-1] == "r39"
          and len([c for c in smp if c["t"] == "check"]) == 5 and [c["id"] for c in smp] == sorted([c["id"] for c in smp], key=lambda i: [c["id"] for c in ctls].index(i)),
          (sel, rng_))
    check("MA-CAP: under the cap nothing is dropped", M.sample_controls(ctls[:3], {"select": 8}) == ctls[:3])
    import numpy as _np
    r1 = M.random_sample_controls(ctls, 20, _np.random.default_rng(1))
    r1b = M.random_sample_controls(ctls, 20, _np.random.default_rng(1))
    r2 = M.random_sample_controls(ctls, 20, _np.random.default_rng(2))
    order = [c["id"] for c in ctls]
    check("MA-RSAMPLE: n controls at random, no repeats, document order kept; the same seed repeats the draw, another seed draws different ones; n or fewer keeps all",
          len(r1) == 20 and len({c["id"] for c in r1}) == 20 and [c["id"] for c in r1] == sorted([c["id"] for c in r1], key=order.index)
          and r1 == r1b and r1 != r2 and M.random_sample_controls(ctls, 75, _np.random.default_rng(1)) == ctls and M.random_sample_controls(ctls, 100, _np.random.default_rng(1)) == ctls,
          ([c["id"] for c in r1][:5], [c["id"] for c in r2][:5]))
    opn2 = tmp / "offset_job.csv"
    pd.DataFrame({"Group": ["Mode: 1"] * 2, "Frequency Offset (Hz)": [1, 3], "Level (dBc/Hz)": [-85.0, -97.0]}).to_csv(opn2, index=False)
    ojob = M.job_for(opn2, tmp / "o", ["scatter"])
    cjob = M.job_for(tmp / "marker.csv", tmp / "c", ["scatter"], columns=["Group", "Frequency (MHz)", "Level (dBc)"])
    check("MA-OFFJOB: a source whose x is a Frequency Offset column is built with that axis label and unit (so the build writes no RF carrier bands); a carrier source is left as it was",
          ojob.get("x_label") == "Frequency Offset (Hz)" and ojob.get("x_unit") == "Hz" and "x_label" not in cjob and "x_unit" not in cjob, (ojob, cjob))
    mkp = tmp / "marker.csv"
    pd.DataFrame({"Group": ["Port: RF1"] * 3, "Frequency (MHz)": [10.0] * 3, "Level (dBc)": [-100.0, -9.91e37, -110.0],
                  "Serial Number": ["A", "B", "C"], "Upper Limit (<=)": [-60.0] * 3}).to_csv(mkp, index=False)
    mdf, _k = M.load_source(mkp)
    check("MA-NODATA: a row holding the instrument's -9.91e37 'not a number' is left out of the source and counted (2 rows judged, 1 marker)",
          len(mdf) == 2 and mdf.attrs.get("marker_rows") == 1 and float(mdf["_v"].min()) > -1e6, (len(mdf), mdf.attrs))
    hc = M.huge_cells([{"condition": "C1", "freq_stats": [{"freq": 1.0, "mean": -6.6e36, "s": 2.5e37, "q1": -1.0, "dut_vals": []},
                                                          {"freq": 2.0, "mean": -100.0, "s": 1.0, "q1": -101.0, "dut_vals": [{"v": -9.91e37}]},
                                                          {"freq": 3.0, "mean": -100.0, "s": 1.0, "q1": -101.0, "dut_vals": [{"v": -100.0}]}]}])
    check("MA-NODATA: the independent page check flags a cell whose mean/SD is huge AND one whose DUT value is huge, not a normal cell",
          hc == [("C1", 1.0), ("C1", 2.0)], hc)
    check("MA-TOL: the raw-value tolerance accepts float32 rounding at 1e37 and 4-decimal rounding, rejects a real 0.05 dB error",
          M.value_close(-9.9099995e37, -9.91e37) and M.value_close(-70.0001, -70.0) and not M.value_close(-70.05, -70.0))
    check("MA-SERIAL: the serial column is found by the tool's keywords", M.serial_column(["Group", "Serial Number"]) == "Serial Number"
          and M.serial_column(["Group", "DUT ID"]) == "DUT ID" and M.serial_column(["Group", "Frequency (MHz)"]) is None)
    check("MA-XCOL: a carrier Frequency column wins; with only a Frequency Offset column that is the x (phase noise); else the first column",
          M.x_column(["Group", "Frequency (MHz)", "Frequency Offset (Hz)", "V"]) == "Frequency (MHz)"
          and M.x_column(["Group", "Frequency Offset (Hz)", "V"]) == "Frequency Offset (Hz)" and M.x_column(["A", "B"]) == "A")
    opn = tmp / "offset_only.csv"
    pd.DataFrame({"Group": ["Mode: 1  Frequency (MHz):  1000"] * 3, "Frequency Offset (Hz)": [1, 3, 10], "Level (dBc/Hz)": [-85.0, -97.0, -110.0],
                  "Serial Number": ["A", "A", "A"], "Upper Limit (<=)": [None] * 3}).to_csv(opn, index=False)
    odf, _k = M.load_source(opn)
    check("MA-XCOL: a file whose only frequency column is an offset loads (it crashed the audit on EP6), x unit Hz, 3 rows",
          len(odf) == 3 and odf.attrs.get("xunit") == "Hz" and list(odf["_x"]) == [1.0, 3.0, 10.0], (len(odf), odf.attrs))

    class _Pg:
        """A page whose plot catches up with the filters after `lag` reads (a slow redraw)."""
        def __init__(self, lag, mode="markers"):
            self.lag, self.reads, self.pauses, self.mode = lag, 0, 0, mode

        def evaluate(self, js, arg=None):
            if "drawmode" in js:
                return self.mode
            self.reads += 1
            late = 250 if self.mode == "lines" else 400            # in lines mode the count is only bounded (<= 3 x want)
            return {"want": 100, "got": 100 if self.reads > self.lag else late}

        def wait_for_timeout(self, ms):
            self.pauses += 1
    slow = _Pg(lag=3)
    o, waited = M.settled_oracle(slow, limit_ms=5000, step_ms=250)
    check("MA-SETTLE: a redraw that lands late is waited for, not reported as a filter that did nothing", o == {"want": 100, "got": 100} and waited == 750, (o, waited))
    never = _Pg(lag=10 ** 6)
    o, waited = M.settled_oracle(never, limit_ms=1000, step_ms=250)
    check("MA-SETTLE: a plot that never agrees is still reported as a mismatch after the limit (the wait cannot hide a real defect)",
          o == {"want": 100, "got": 400} and waited == 1000, (o, waited))
    ln = _Pg(lag=10 ** 6, mode="lines")
    o, waited = M.settled_oracle(ln, limit_ms=1000, step_ms=250)
    check("MA-SETTLE: draw modes lines/sticks settle on the count bound (got <= 3 x want), not on equality", waited == 0 and o["got"] == 250, (o, waited))
    print("\n%s\n  PASS: %d    FAIL: %d" % ("=" * 60, len(_PASS), len(_FAIL)))
    return 1 if _FAIL else 0


if __name__ == "__main__":
    sys.exit(main())
