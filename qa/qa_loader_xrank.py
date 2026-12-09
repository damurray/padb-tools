"""qa_loader_xrank.py -- the swept x axis of a padbloader file is found WITHOUT relying on its column name.

Real case: a test plan whose sweep is `c_frequency_ghz` (82 values) beside settings with 8-16 values; the adapter only knew
`c_frequency` / `c_frequency_offset`, found no x and drew every result as a histogram. Also: timing-only steps made 37 empty
jobs, and `...-EVM Settings` columns (GUID references, not values) polluted the condition filters.

  XR-NAME    the old names still win first (c_frequency_offset, c_frequency): output unchanged
  XR-ALT     c_frequency_ghz is the axis; its unit is read from the label "(GHz)" when the units field is blank
  XR-RANK    an oddly named numeric sweep (c_vgg_v, 20 values vs 3 and 4) wins by ranking, both engines
  XR-AMBIG   two similar sweeps (20 vs 15 values) are NOT guessed: histogram + an X-AMBIGUOUS warning naming both
  XR-SMALL   no column reaches 8 values: no axis (a settings-only file stays a histogram)
  XR-EXPL    an explicit x_col that is itself a c_ column is honoured (it used to give n_x = 0)
  XR-SET     '<guid>:<property>' settings-reference columns are not condition keys
  XR-DUR     a step holding only 'Duration' is skipped by default, built when asked for by name
  XR-LIST    list_algorithms (both engines) reports the same axis and n_x as convert
  TEETH      with the ranking turned off XR-RANK fails; with the ratio rule removed XR-AMBIG fails

Run:  py qa/qa_loader_xrank.py   (exit 1 on FAIL)
"""
import json
import sys
import tempfile
from pathlib import Path

import pandas as pd
import pyarrow as pa
import pyarrow.parquet as pq

HERE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(HERE))
import padb_loader_adapter as ad

_P, _F = [], []
_MULTI = []


def check(desc, cond, detail=""):
    (_P if cond else _F).append(desc)
    print("  %s  %s%s" % ("PASS" if cond else "FAIL", desc, (" -- " + detail) if (detail and not cond) else ""))


def make(path, cols, labels=None, units=None, extra_algos=False):
    """cols = {name: list of values cycled over a grid}; every combination of the columns is one row per serial."""
    import itertools
    names = list(cols)
    rows = []
    t0 = pd.Timestamp("2026-12-01 06:00:00")
    for sn in ("US1", "US2"):
        for k, combo in enumerate(itertools.product(*[cols[n] for n in names])):
            r = {"algorithm": "Meas", "result": "Level", "units": "dBm", "device": "XA", "serial": sn, "run_status": "P",
                 "run_datetime": t0, "value": -20.0 + 0.01 * k, "limit_upper": -10.0, "limit_lower": None, "r_site": "SR"}
            r.update(dict(zip(names, combo)))
            rows.append(r)
    if extra_algos:
        for sn in ("US1", "US2"):
            rows.append({"algorithm": "Set Source", "result": "Duration", "units": None, "device": "XA", "serial": sn,
                         "run_status": "P", "run_datetime": t0, "value": 0.5})
    tbl = pa.Table.from_pandas(pd.DataFrame(rows), preserve_index=False)
    md = dict(tbl.schema.metadata or {})
    for c in names:
        md[("label." + c).encode()] = (labels or {}).get(c, c).encode()
        md[("units." + c).encode()] = (units or {}).get(c, " ").encode()
    pq.write_table(tbl.replace_schema_metadata(md), str(path))
    return path


def conv(src, out, engine, **kw):
    logs = []
    made = ad.convert(str(src), str(out / "r"), str(out / "j"), force=True, log=logs.append, stream=engine, publish_to="", **kw)
    return made, "\n".join(map(str, logs))


def job_of(made):
    return json.load(open(made[0]["job_path"]))


def run_all():
    with tempfile.TemporaryDirectory() as td:
        td = Path(td)
        # XR-NAME
        src = make(td / "n.parquet", {"c_frequency": [float(i) for i in range(1, 11)], "c_other": [float(i) for i in range(1, 31)][:20]},
                   {"c_frequency": "Frequency"}, {"c_frequency": "MHz"})
        for eng in ("off", "always"):
            made, _l = conv(src, td / ("n" + eng), eng)
            j = job_of(made)
            check("XR-NAME[%s]: c_frequency still the axis (MHz)" % eng, j.get("x_unit") == "MHz" and j.get("views") != ["histogram"], str(j))
        # XR-ALT
        src = make(td / "a.parquet", {"c_frequency_ghz": [24.2 + 0.1 * i for i in range(12)], "c_power_dbm": [-40.0, -30.0, -20.0]},
                   {"c_frequency_ghz": "Frequency (GHz)", "c_power_dbm": "Power (dBm)"})
        for eng in ("off", "always"):
            made, _l = conv(src, td / ("a" + eng), eng)
            j = job_of(made)
            check("XR-ALT[%s]: c_frequency_ghz is the axis, unit GHz from the label" % eng,
                  j.get("x_unit") == "GHz" and j.get("x_label") == "Frequency (GHz)" and j.get("views") != ["histogram"], str(j))
        # XR-RANK
        src = make(td / "r.parquet", {"c_vgg_v": [0.1 * i for i in range(20)], "c_mode": [1.0, 2.0, 3.0], "c_load": [1.0, 2.0, 3.0, 4.0]},
                   {"c_vgg_v": "Vgg (V)"})
        for eng in ("off", "always"):
            made, lg = conv(src, td / ("r" + eng), eng)
            j = job_of(made)
            check("XR-RANK[%s]: oddly named sweep c_vgg_v wins by ranking (scatter-capable, unit V)" % eng,
                  j.get("x_unit") == "V" and j.get("views") != ["histogram"] and "chosen by ranking" in lg, str(j) + lg[-300:])
        # XR-AMBIG
        src = make(td / "m.parquet", {"c_a": [float(i) for i in range(20)], "c_b": [float(i) for i in range(15)]})
        for eng in ("off", "always"):
            made, lg = conv(src, td / ("m" + eng), eng)
            j = job_of(made)
            w = " ".join(j.get("_adapter_warnings", []))
            check("XR-AMBIG[%s]: similar sweeps are not guessed (histogram + X-AMBIGUOUS naming both)" % eng,
                  j.get("views") == ["histogram"] and "X-AMBIGUOUS" in w and "c_a" in w and "c_b" in w, str(j))
        # XR-SMALL
        src = make(td / "s.parquet", {"c_p": [1.0, 2.0, 3.0], "c_q": [1.0, 2.0, 3.0, 4.0, 5.0]})
        made, lg = conv(src, td / "s", "off")
        check("XR-SMALL: no column reaches 8 values -> no axis, histogram", job_of(made).get("views") == ["histogram"])
        # XR-EXPL
        src = make(td / "e.parquet", {"c_a": [float(i) for i in range(20)], "c_b": [float(i) for i in range(15)]})
        for eng in ("off", "always"):
            made, lg = conv(src, td / ("e" + eng), eng, x_col="c_b")
            j = job_of(made)
            check("XR-EXPL[%s]: explicit c_b is the axis (not n_x = 0)" % eng, j.get("views") != ["histogram"] and j.get("x_col") == "c_b", str(j))
        # XR-SET / XR-DUR
        src = make(td / "g.parquet", {"c_freq_hz_x": [float(i) for i in range(10)], "c_ref_settings": ["abc:Power"]},
                   {"c_freq_hz_x": "Frequency (Hz)", "c_ref_settings": "Input-EVM Settings"}, extra_algos=True)
        made, lg = conv(src, td / "g", "off")
        t = pq.read_table(job_of(made)["parquet_path"]).to_pandas()
        check("XR-SET: the settings-reference column is not in Group", "EVM Settings" not in t["Group"].iloc[0], t["Group"].iloc[0])
        check("XR-DUR: the Duration-only step is skipped by default", len(made) == 1 and "only its own run time" in lg, lg[-300:])
        made2, _l = conv(src, td / "g2", "off", algo_filter="Set Source")
        check("XR-DUR: built when asked for by name", len(made2) == 1)
        # XR-TIME: TEST TIME / PROCEDURE TIME bookkeeping is skipped; a time measurement with limits / a sweep is not
        def clock(path, algo, res, units, limit=None, sweep=False):
            rows = []
            for sn in ("US1", "US2", "US3"):
                for i in range(6):
                    r = {"algorithm": algo, "result": res, "units": units, "device": "XA", "serial": sn, "run_status": "P",
                         "run_datetime": pd.Timestamp("2026-12-01"), "value": 3.0 + i, "limit_upper": limit, "r_site": "SR"}
                    if sweep:
                        r["c_frequency"] = 100.0 * (i + 1)
                    rows.append(r)
            tb = pa.Table.from_pandas(pd.DataFrame(rows), preserve_index=False)
            md = dict(tb.schema.metadata or {}); md[b"label.c_frequency"] = b"Frequency"; md[b"units.c_frequency"] = b"MHz"
            pq.write_table(tb.replace_schema_metadata(md), str(path))
            return path
        mt, lg = None, ""
        try:
            mt, lg = conv(clock(td / "t1.parquet", "TEST TIME RESULTS", "TEST TIME RESULTS", "_Minutes"), td / "t1", "off")
        except ValueError:
            pass
        check("XR-TIME: a minutes-only 'TEST TIME' step is skipped", not mt and "only its own run time" in lg, lg[-200:])
        mt2, _l = conv(clock(td / "t2.parquet", "Switching", "Switching Time", "us", limit=20.0), td / "t2", "off")
        check("XR-TIME: a time measurement WITH a limit is still built", len(mt2) == 1)
        mt3, _l = conv(clock(td / "t3.parquet", "Run", "Run Time", "_Minutes", sweep=True), td / "t3", "off")
        check("XR-TIME: a minutes result with a swept x is still built", len(mt3) == 1)
        # XR-SETTING: a result fixed by the conditions is a setting, not a measurement
        def multi(path, vary_unit=True):
            rows = []
            for si, sn in enumerate(("US1", "US2", "US3")):
                for fi in range(10):
                    for pw in (-30.0, -20.0, -10.0):
                        base = {"algorithm": "Fetch", "device": "XA", "serial": sn, "run_status": "P",
                                "run_datetime": pd.Timestamp("2026-12-01"), "c_f": 1.0 + fi, "c_pw": pw, "c_off": 5.0, "limit_upper": -30.0}
                        rows.append({**base, "result": "EVM (dB)", "units": "dB", "value": -45.0 - 0.1 * fi - 0.37 * si})
                        rows.append({**base, "result": "Channel Power (dBm)", "units": "dBm", "value": pw - 3.0 - 0.21 * si - 0.01 * fi})
                        rows.append({**base, "result": "Receiver Range (dBm)", "units": "dBm",
                                     "value": pw + 5.0 + (0.5 * si if vary_unit else 0.0)})
            tb = pa.Table.from_pandas(pd.DataFrame(rows), preserve_index=False)
            md = dict(tb.schema.metadata or {})
            pq.write_table(tb.replace_schema_metadata(md), str(path))
            return path
        import shutil as _sh
        _keep = Path(tempfile.gettempdir()) / "qa_xrank_multi.parquet"
        _sh.copy(multi(td / "ms0.parquet", vary_unit=False), _keep)
        _MULTI[:] = [_keep]
        for eng in ("off", "always"):
            made, lg = conv(multi(td / "ms.parquet", vary_unit=False), td / ("ms" + eng), eng)
            t = pq.read_table(job_of(made)["parquet_path"]).to_pandas()
            res = sorted(set(x.split("-->")[1] for x in t["Algorithm -> Result"]))
            check("XR-SETTING[%s]: a result that is source power + offset is skipped, the two measurements stay" % eng,
                  res == ["Channel Power (dBm)", "EVM (dB)"] and "fixed by the conditions" in lg, str(res) + lg[-300:])
            made, lg = conv(multi(td / "mv.parquet", vary_unit=True), td / ("mv" + eng), eng)
            t = pq.read_table(job_of(made)["parquet_path"]).to_pandas()
            res = sorted(set(x.split("-->")[1] for x in t["Algorithm -> Result"]))
            check("XR-SETTING[%s]: a result that varies from unit to unit is a measurement and stays" % eng, len(res) == 3, str(res))
            made, lg = conv(multi(td / "mk.parquet", vary_unit=False), td / ("mk" + eng), eng, algorithms=["Receiver Range (dBm)"])
            check("XR-SETTING[%s]: naming the result keeps it" % eng, len(made) == 1 and "fixed by the conditions" not in lg)
        # XR-VIEWER: a sweep job exports the parquet beside its report (viewer link); a histogram-only job does not
        made_s, _l = conv(td / "a.parquet", td / "va", "off")
        made_h, _l = conv(td / "s.parquet", td / "vh", "off")
        check("XR-VIEWER: a swept job sets export_parquet, a histogram-only job does not",
              job_of(made_s).get("export_parquet") is True and "export_parquet" not in job_of(made_h))
        # XR-LISTKIND: the listing flags bookkeeping and settings so the web app can leave them unticked
        for eng in ("pandas", "duckdb"):
            kinds = {x["algorithm"]: x["kind"] for x in ad.list_algorithms(str(_MULTI[0]), engine=eng)}
            check("XR-LISTKIND[%s]: EVM and Channel Power are measurements, Receiver Range is a setting" % eng,
                  kinds == {"EVM (dB)": "measurement", "Channel Power (dBm)": "measurement", "Receiver Range (dBm)": "setting"}, kinds)
        tfile = clock(td / "tk.parquet", "TEST TIME RESULTS", "TEST TIME RESULTS", "_Minutes")
        for eng in ("pandas", "duckdb"):
            k = [x["kind"] for x in ad.list_algorithms(str(tfile), engine=eng)]
            check("XR-LISTKIND[%s]: a minutes-only TEST TIME stream is 'timing'" % eng, k == ["timing"], k)
        dfile = clock(td / "dk.parquet", "Setup", "Duration", None)
        check("XR-LISTKIND: a Duration stream is 'timing'", [x["kind"] for x in ad.list_algorithms(str(dfile), engine="pandas")] == ["timing"])
        # XR-LIST
        src = td / "r.parquet"
        a_, b_ = ad.list_algorithms(str(src), engine="pandas"), ad.list_algorithms(str(src), engine="duckdb")
        check("XR-LIST: pandas and duckdb listings agree and name the ranked axis",
              [(x["x_col"], x["n_x"]) for x in a_] == [(x["x_col"], x["n_x"]) for x in b_] and a_[0]["x_col"] == "c_vgg_v" and a_[0]["n_x"] == 20,
              str(a_) + str(b_))


def limit_units_check(td):
    """XR-LIMUNITS: the file attaches one limit to every result of an algorithm; it is carried only to results in the
    main result's units, and a tie in row counts picks the result named in the algorithm as main."""
    src = make(td / "lu.parquet", {"c_frequency_ghz": [float(i) for i in range(1, 13)]},
               labels={"c_frequency_ghz": "Frequency (GHz)"}, units={"c_frequency_ghz": "GHz"})
    df = pq.read_table(str(src)).to_pandas()
    df["algorithm"] = "Fetch Meas Level"
    df["result"] = "Power (dBm)"        # sorts AFTER Level, equal counts
    d2 = df.copy(); d2["result"] = "Level (dB)"; d2["units"] = "dB"; d2["value"] = d2["value"] - 5
    both = pd.concat([df, d2], ignore_index=True)
    tbl = pa.Table.from_pandas(both, preserve_index=False).replace_schema_metadata(pq.read_table(str(src)).schema.metadata)
    pq.write_table(tbl, str(td / "lu2.parquet"))
    for eng in ("off", "always"):
        made, _l = conv(td / "lu2.parquet", td / ("lu_" + eng), eng)
        j = job_of(made); t = pq.read_table(j["parquet_path"]).to_pandas()
        res = t["Group"].str.extract(r"Result: (.*?)  ")[0]
        lim = t["Upper Limit"].notna().groupby(res).sum().to_dict()
        check("XR-LIMUNITS[%s]: main result = the one named in the algorithm" % eng, j.get("result_default") == "Level (dB)", str(j.get("result_default")))
        check("XR-LIMUNITS[%s]: limit only on the main result's units" % eng, lim.get("Level (dB)", 0) > 0 and lim.get("Power (dBm)", 1) == 0, str(lim))


def offset_name_check():
    """XR-OFFS: an offset sweep written offset_frequency_<unit> is found by name (not out-ranked by a column with more values);
    a plain frequency column still wins over it."""
    cols = ["c_measured_power_dbm", "c_center_frequency_ghz", "c_offset_frequency_mhz", "c_vna_reference_power_dbm"]
    dist = {"c_offset_frequency_mhz": 41}
    cand = {"c_measured_power_dbm": 197, "c_center_frequency_ghz": 64, "c_offset_frequency_mhz": 41, "c_vna_reference_power_dbm": 34}
    check("XR-OFFS: offset_frequency_mhz chosen over a column with more values", ad.pick_x_name(cols, dist, None, cand) == "c_offset_frequency_mhz")
    cols2 = cols + ["c_frequency_ghz"]
    check("XR-OFFS: a plain frequency column still wins when both exist",
          ad.pick_x_name(cols2, {"c_offset_frequency_mhz": 41, "c_frequency_ghz": 31}, None, cand) == "c_frequency_ghz")
    check("XR-OFFS: it is a swept-x candidate column", "c_offset_frequency_mhz" in ad.x_cols_of(cols))
    orig = ad._X_OFFS_RE
    ad._X_OFFS_RE = __import__("re").compile(r"^$")
    try:
        check("TEETH: offset rule removed -> XR-OFFS would fail", ad.pick_x_name(cols, dist, None, cand) != "c_offset_frequency_mhz")
    finally:
        ad._X_OFFS_RE = orig


def order_check():
    """XR-ORDER: the order evidence (how often a column changes between consecutive measurements of a run)."""
    rows = []
    for rid in (1, 2):
        seq = 0
        for outer in (10.0, 20.0, 30.0):
            for inner in (1.0, 2.0, 3.0, 4.0):
                seq += 1
                rows.append({"run_id": rid, "point_seq": seq, "_datum": "R", "c_outer": outer, "c_inner": inner, "c_const": 5.0})
    g = pd.DataFrame(rows).sample(frac=1.0, random_state=3)       # shuffled: it must sort by (run, point_seq) itself
    ev = ad.order_evidence(g, ["c_outer", "c_inner", "c_const"])
    check("XR-ORDER: the inner loop changes at every step", ev["c_inner"]["rate"] == 1.0 and "innermost" in ev["c_inner"]["tag"], str(ev))
    check("XR-ORDER: the outer loop changes rarely", ev["c_outer"]["rate"] < 0.3 and "innermost" not in ev["c_outer"]["tag"], str(ev))
    check("XR-ORDER: a constant column never changes", ev["c_const"]["rate"] == 0.0)
    check("XR-ORDER: no acquisition order in the file -> no evidence", ad.order_evidence(g.drop(columns=["point_seq"]), ["c_inner"]) == {})
    ad2 = ad.order_evidence
    orig = ad.order_evidence
    try:
        ad.order_evidence = lambda g_, c_: {c: {"rate": 1.0, "tag": "x"} for c in c_}
        check("TEETH: evidence not computed from the data -> XR-ORDER would fail", ad.order_evidence(g, ["c_outer"])["c_outer"]["rate"] != ev["c_outer"]["rate"])
    finally:
        ad.order_evidence = orig


def teeth():
    with tempfile.TemporaryDirectory() as td:
        td = Path(td)
        src = make(td / "r.parquet", {"c_vgg_v": [0.1 * i for i in range(20)], "c_mode": [1.0, 2.0, 3.0]}, {"c_vgg_v": "Vgg (V)"})
        amb = make(td / "m.parquet", {"c_a": [float(i) for i in range(20)], "c_b": [float(i) for i in range(15)]})
        orig = ad.rank_x
        ad.rank_x = lambda cand: (None, [])
        try:
            made, _l = conv(src, td / "t1", "off")
            check("TEETH: ranking turned off -> XR-RANK would fail (histogram)", job_of(made).get("views") == ["histogram"])
        finally:
            ad.rank_x = orig
        if _MULTI:
            origs = ad.setting_like_datums
            ad.setting_like_datums = lambda g: {}
            try:
                made, _l = conv(_MULTI[0], td / "t3", "off")
                t = pq.read_table(job_of(made)["parquet_path"]).to_pandas()
                check("TEETH: setting detection off -> the setting-like result is built (XR-SETTING would fail)",
                      len(set(x.split("-->")[1] for x in t["Algorithm -> Result"])) == 3)
            finally:
                ad.setting_like_datums = origs
        ratio = ad.X_RANK_RATIO
        ad.X_RANK_RATIO = 1.0
        try:
            made, _l = conv(amb, td / "t2", "off")
            check("TEETH: ratio rule removed -> XR-AMBIG would fail (a guess is made)", job_of(made).get("views") != ["histogram"])
        finally:
            ad.X_RANK_RATIO = ratio


if __name__ == "__main__":
    run_all(); teeth()
    offset_name_check(); order_check()
    with tempfile.TemporaryDirectory() as _d:
        limit_units_check(Path(_d))
    print("\nqa_loader_xrank: %d passed, %d failed" % (len(_P), len(_F)))
    sys.exit(1 if _F else 0)
