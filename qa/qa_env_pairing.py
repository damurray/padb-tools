"""qa_env_pairing -- Room and temperature readings are paired the same way in every environmental view (2026-12-27).

Found on the real Harmonics data: Environmental Coverage said "no unit has data at both Room and any temperature" while Distribution counted 4-5 DUTs per
temperature.  Room and hot are separate runs (different Test Run Datetime), so the full Group text never matches (Coverage found zero pairs), and
Distribution joined on serial and frequency alone, subtracting a Room reading taken under another Mode from a hot reading (and counting every
Room x hot combination).  The rule now, in both: a hot reading pairs with the SAME unit's Room reading under the SAME settings, run identifiers ignored.

The fixture has DECOYS, so a wrong pairing cannot give the right number by accident:
  units A, B, C : Room Mode 0 (run 07-15), Room Mode 1 (run 07-15, value +10), hot 55C Mode 0 (run 07-08)  -> three pairs, delta = hot - Room(Mode 0)
  unit D        : hot only (no Room)                                                                           -> never paired
  unit E        : Room only                                                                                    -> never paired
"""
from __future__ import annotations

import json
import re
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(HERE))

import pandas as pd  # noqa: E402

import padb_plots as P  # noqa: E402
import padb_v2 as V  # noqa: E402

_TAG = [""]
_PASS: list = []
_FAIL: list = []


def check(desc, ok, detail=""):
    desc = desc.replace("[%s]", "[" + _TAG[0] + "]")
    if ok:
        _PASS.append(desc)
        print("  PASS  " + desc)
    else:
        _FAIL.append(desc)
        print("  FAIL  " + desc + (" -- " + str(detail) if detail else ""))


FREQS = (10.0, 20.0)
BASE = {"A": -100.0, "B": -90.0, "C": -80.0, "D": -70.0, "E": -60.0}
HOT_SHIFT = {"A": 1.0, "B": 2.0, "C": 4.0, "D": 9.0}


SERIAL_IN_GROUP = True


def _group(serial, mode, run_dt):
    if not SERIAL_IN_GROUP:          # padbloader files: the serial is its own column, the Group text has none
        return "Mode: %d  Port: RF1  Test Event Status: P  Test Run Datetime: %s" % (mode, run_dt)
    return "Serial Number: %s  Mode: %d  Port: RF1  Test Event Status: P  Test Run Datetime: %s" % (serial, mode, run_dt)


def make_csv(path: Path) -> Path:
    rows = []
    for u in "ABCDE":
        for f in FREQS:
            if u != "D":
                rows.append((_group(u, 0, "2026-07-15 10:00:00"), f, BASE[u] + f * 0.01, u, "Room"))
                if u != "E":
                    rows.append((_group(u, 1, "2026-07-15 10:00:00"), f, BASE[u] + f * 0.01 + 10.0, u, "Room"))
            if u in HOT_SHIFT:
                rows.append((_group(u, 0, "2026-07-08 19:00:00"), f, BASE[u] + f * 0.01 + HOT_SHIFT[u], u, "55.0 Deg C"))
    pd.DataFrame(rows, columns=["Group", "Frequency (MHz)", "Level (dBc)", "Serial Number", "Test Step"]).assign(
        **{"Upper Limit (<=)": -60.0}).to_csv(path, index=False)
    return path


def _var(html: str, name: str):
    m = re.search(r"var %s=" % re.escape(name), html)
    dec = json.JSONDecoder()
    return dec.raw_decode(html[m.end():])[0]


def coverage_pairs(df, cfg):
    env_data, _cd, temps, _sers, _ports = P._aggregate_env_coverage_data(df, cfg)
    pairs = {}
    for cd in env_data:
        for dk, d in cd["duts"].items():
            for t, dv in (d.get("deltas") or {}).items():
                vals = [v for v in dv if v is not None]
                if vals:
                    pairs.setdefault(t, {})[d["serial"]] = vals
    return pairs, temps


def distribution_pairs(df, cfg):
    html = P._build_env_distribution_html(df, cfg, "t")
    dd = _var(html, "DUT_DELTA")
    temps = _var(html, "NON_ROOM_TEMPS") if "var NON_ROOM_TEMPS=" in html else None
    out = {}
    for row in dd:                      # [spur][temp] -> entries per serial
        for ti, ents in enumerate(row):
            for e in ents:
                if e:
                    out.setdefault(ti, {})[e["serial"]] = (e["mean"], e["n"])
    return out, html


def run_layout(tag):
    tmp = Path(tempfile.mkdtemp(prefix="qa_envpair_"))
    csv = make_csv(tmp / "env.csv")
    cfg = {"title": "t", "x_unit": "MHz"}
    df = V.load_scatter(csv, cfg)

    cov, temps = coverage_pairs(df, dict(cfg))
    hot = [t for t in cov if t != "Room"]
    check("[%s] EP-COV: Coverage pairs the three units that have Room and hot, though the two runs share no Group text",
          len(hot) == 1 and sorted(cov[hot[0]]) == ["A", "B", "C"], {t: sorted(v) for t, v in cov.items()})
    t0 = hot[0] if hot else None
    want = {u: [HOT_SHIFT[u]] * len(FREQS) for u in "ABC"}
    got = {u: [round(v, 3) for v in cov[t0][u]] for u in "ABC"} if t0 else {}
    check("[%s] EP-COV-VALUE: each delta is hot minus the SAME unit's Room reading under the SAME Mode (the Mode 1 decoy, +10, is not used)",
          got == want, got)
    check("[%s] EP-COV-NOPAIR: a hot-only unit (D) and a Room-only unit (E) are never paired", t0 and "D" not in cov[t0] and "E" not in cov[t0])

    dist, _html = distribution_pairs(df, dict(cfg))
    d0 = dist.get(0, {})
    check("[%s] EP-DIST: Distribution pairs the same three units", sorted(d0) == ["A", "B", "C"], d0)
    check("[%s] EP-DIST-VALUE: the mean delta of each unit is hot minus Room under the same Mode, and n counts the frequency points once each (2), "
          "not every Room x hot combination",
          all(abs(d0[u][0] - HOT_SHIFT[u]) < 1e-3 and d0[u][1] == len(FREQS) for u in "ABC" if u in d0) and len(d0) == 3, d0)
    check("[%s] EP-CROSS: Coverage and Distribution pair the same units", t0 and sorted(cov[t0]) == sorted(d0))

    # the key rule itself
    k1 = P._pair_group_key(_group("A", 0, "2026-07-15 10:00:00"))
    k2 = P._pair_group_key(_group("A", 0, "2026-07-08 19:00:00"))
    k3 = P._pair_group_key(_group("A", 1, "2026-07-15 10:00:00"))
    check("[%s] EP-KEY: the run identifier is ignored, a setting (Mode) is not", k1 == k2 and k1 != k3, (k1, k2, k3))
    check("[%s] EP-KEY-SERIAL: drop_serial removes only the serial (checked where the serial is in the Group text)",
          not SERIAL_IN_GROUP or (
              P._pair_group_key(_group("A", 0, "x"), drop_serial=True) == P._pair_group_key(_group("B", 0, "y"), drop_serial=True)
              and P._pair_group_key(_group("A", 0, "x")) != P._pair_group_key(_group("B", 0, "x"))))
    check("[%s] EP-IDENT: run tags are identifiers; Site, Process Center, Test Event Status, Mode and Port are settings",
          all(P._is_run_identifier_dim(k) for k in ("Test Run Datetime", "Run", "Test Run Number", "Timestamp"))
          and not any(P._is_run_identifier_dim(k) for k in ("Site", "Process Center", "Test Event Status", "Mode", "Port", "Vernier")))



def main():
    global SERIAL_IN_GROUP
    for tag, flag in (("serial in Group", True), ("serial in its own column", False)):
        SERIAL_IN_GROUP = flag
        _TAG[0] = tag
        run_layout(tag)
    print("\nPASS=%d FAIL=%d" % (len(_PASS), len(_FAIL)))
    sys.exit(1 if _FAIL else 0)


if __name__ == "__main__":
    main()
