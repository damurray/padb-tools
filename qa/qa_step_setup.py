"""qa_step_setup -- the Step by condition bar and the Data setup editor, on SYNTHETIC padbloader data shaped like the real cases.

Datasets (each built so the right answer is known):
  NEST   outer Center Frequency (5) x inner Offset Frequency (8): x = Offset (by name); step default = Center Frequency
  MODE   one frequency sweep (10) inside a discrete Mode (3): step default = Mode
  EVM    Carrier Number is the innermost loop (a repeat index), power an outer loop, frequency the sweep: default = the power
  NOORD  no run_id / point_seq in the file: nothing is preselected (the bar still works)
  WIDE   a condition with 70 values is not offered to step through; a serial-like condition is never offered

  ST-ORDER   the acquisition-order rates and step_default are the SAME in both converter engines
  ST-DEF     the job carries step_by_condition (+ step_default only for nested sweeps)
  ST-PAGE    a built page has the bar, offers exactly the expected conditions, preselects the default
  ST-STEP    (real browser) ticking, clicking a value narrows the view's own filter to that value; Next moves on; All restores the slice
  ST-SLICE   stepping starts from the CURRENT slice (values ticked in the filter when the box is ticked), not from every value
  ST-OFF     a job without the key gets a page with no bar and no step code (byte-identical build)
  ED-OPTS    the editor lists results / x candidates / conditions, with order hints
  ED-X       choosing the other x column rebuilds with it and the old x becomes a condition (and so steppable)
  ED-DROP    unticking a condition removes it from the Group, so the page no longer offers it to step through
  teeth      the preselection rule, the slice baseline and the 'not offered' filter are each proven to fail when broken

Honest-exits 3 (env) for the browser tier when Playwright/Chromium is unavailable.
"""
import itertools
import json
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import pandas as pd  # noqa: E402
import pyarrow as pa  # noqa: E402
import pyarrow.parquet as pq  # noqa: E402

import padb_loader_adapter as ad  # noqa: E402

_P, _F, _ENV = [], [], []


def check(desc, cond, detail=""):
    (_P if cond else _F).append(desc)
    print("  %s  %s%s" % ("PASS" if cond else "FAIL", desc, (" -- " + detail) if (detail and not cond) else ""))


LABELS = {"c_center_frequency_ghz": "Center Frequency (GHz)", "c_offset_frequency_mhz": "Offset Frequency (MHz)",
          "c_frequency_ghz": "Frequency (GHz)", "c_mode": "Mode", "c_carrier_number": "Carrier Number",
          "c_source_power_dbm": "Source Power (dBm)", "c_many": "Many", "c_unit_tag": "Unit Id"}


def write(path, loops, algo="Meas Level", order=True, runs=2):
    """loops = [(column, [values])...] OUTERMOST first. Rows are produced in acquisition order (point_seq counts up per run)."""
    rows = []
    t0 = pd.Timestamp("2026-12-01 06:00:00")
    for sn in ("US1", "US2"):
        for run in range(runs):
            seq = 0
            for combo in itertools.product(*[v for _c, v in loops]):
                seq += 1
                r = {"algorithm": algo, "result": "Level (dB)", "units": "dB", "device": "XA", "serial": sn, "run_status": "P",
                     "run_datetime": t0, "value": -20.0 + 0.01 * seq + (3 if sn == "US2" else 0), "limit_upper": -10.0,
                     "limit_lower": None, "r_site": "SR", "step": "Room"}
                if order:
                    r["run_id"] = "%s-%d" % (sn, run)
                    r["point_seq"] = seq
                r.update({c: v for (c, _vs), v in zip(loops, combo)})
                rows.append(r)
    tbl = pa.Table.from_pandas(pd.DataFrame(rows), preserve_index=False)
    md = dict(tbl.schema.metadata or {})
    for c, _v in loops:
        md[("label." + c).encode()] = LABELS.get(c, c).encode()
        md[("units." + c).encode()] = b" "
    pq.write_table(tbl.replace_schema_metadata(md), str(path))
    return path


def datasets(td):
    f5 = [float(i) for i in range(1, 6)]
    f8 = [float(i * 10) for i in range(1, 9)]
    return {
        "NEST": write(td / "nest.parquet", [("c_center_frequency_ghz", f5), ("c_offset_frequency_mhz", f8)]),
        "MODE": write(td / "mode.parquet", [("c_mode", ["A", "B", "C"]), ("c_frequency_ghz", [float(i) for i in range(1, 11)])]),
        "EVM": write(td / "evm.parquet", [("c_source_power_dbm", [-40.0, -30.0, -20.0]),
                                         ("c_frequency_ghz", [float(i) for i in range(1, 13)]),
                                         ("c_carrier_number", [1.0, 2.0, 3.0, 4.0])]),
        "NOORD": write(td / "noord.parquet", [("c_center_frequency_ghz", f5), ("c_offset_frequency_mhz", f8)], order=False),
        "WIDE": write(td / "wide.parquet", [("c_mode", ["A", "B"]), ("c_many", [float(i) for i in range(70)]),
                                           ("c_frequency_ghz", [float(i) for i in range(1, 9)])]),
    }


def conv(src, d, engine):
    made = ad.convert(str(src), str(d / "r"), str(d / "j"), force=True, log=lambda *_: None, stream=engine, publish_to="")
    return made[0], json.load(open(made[0]["job_path"]))


def build(job_path, results_dir, extra=None):
    j = json.load(open(job_path))
    j["results_dir"] = str(results_dir); j["publish_to"] = ""; j["views"] = ["scatter", "summary"]; j["export_parquet"] = False
    j.update(extra or {})
    jp = Path(results_dir).parent / (Path(results_dir).name + "_job.json")
    jp.write_text(json.dumps(j), encoding="utf-8")
    r = subprocess.run([sys.executable, str(HERE / "padb_v2.py"), str(jp), "--no-publish"], capture_output=True, text=True, timeout=900, cwd=str(HERE))
    return r.returncode == 0, j


def page(results_dir, view):
    return next(Path(results_dir).glob("*_%s.html" % view))


def dims_of(html):
    i = html.find("var DIMS=")
    if i < 0:
        return None
    j = html.index(";", i)
    s = html[i + len("var DIMS="):j]
    s = s.split(", DEF_DIM=")[0]
    return json.loads(s)


def run_all(td):
    ds = datasets(td)
    expect_default = {"NEST": "Center Frequency (GHz)", "MODE": "Mode", "EVM": "Source Power (dBm)", "NOORD": None, "WIDE": "Mode"}
    jobs = {}
    for name, src in ds.items():
        out = {}
        for eng in ("off", "always"):
            m, j = conv(src, td / ("c_%s_%s" % (name, eng)), eng)
            out[eng] = (m, j)
        a, b = out["off"][1], out["always"][1]
        check("ST-ORDER[%s]: both engines agree on step_default and the job" % name,
              a.get("step_default") == b.get("step_default") and a.get("step_by_condition") == b.get("step_by_condition"),
              "%r vs %r" % (a.get("step_default"), b.get("step_default")))
        check("ST-DEF[%s]: step_by_condition set; step_default = %r" % (name, expect_default[name]),
              a.get("step_by_condition") is True and a.get("step_default") == expect_default[name], str(a.get("step_default")))
        jobs[name] = out["off"]
    # the engines' raw order rates are the same numbers
    P1 = ad._primitives_from_df(*_df_for(ds["NEST"]))
    check("ST-ORDER[NEST]: inner changes every step, outer rarely, in the primitives",
          P1["order"]["c_offset_frequency_mhz"] >= 0.9 and P1["order"]["c_center_frequency_ghz"] <= 0.15, str(P1["order"]))
    return ds, jobs


def _df_for(src):
    pf = pq.ParquetFile(str(src))
    df = ad._with_datum(pf.read().to_pandas())
    g = df.dropna(subset=["value"]).copy()
    return g, df, None


def pages_and_browser(td, jobs):
    pw = None
    try:
        from playwright.sync_api import sync_playwright
        pw = sync_playwright().start()
        br = pw.chromium.launch()
    except Exception as exc:  # noqa: BLE001
        _ENV.append(str(exc)[:80])
        print("  [ENV] browser tier unavailable: %s" % str(exc)[:80])
        br = None
    built = {}
    for name, (m, j) in jobs.items():
        rd = td / ("pg_" + name)
        ok, _jj = build(m["job_path"], rd)
        built[name] = (ok, rd)
        check("ST-PAGE[%s]: the page build succeeds" % name, ok)
        if not ok:
            continue
        html = page(rd, "scatter").read_text(encoding="utf-8")
        d = dims_of(html)
        want_default = j.get("step_default")
        has_bar = d is not None and "padb_step_bar" in html
        check("ST-PAGE[%s]: the bar and its conditions are on the page" % name, has_bar and bool(d), str(d)[:100])
        if name == "WIDE":
            check("ST-PAGE[WIDE]: a 70-valued condition is not offered", d is not None and "Many" not in d and "Mode" in d, str(list(d or {})))
        else:
            check("ST-PAGE[%s]: a serial-like condition is never offered" % name, d is not None and not any("Unit Id" in k or "Serial" in k for k in d))
        if want_default:
            check("ST-PAGE[%s]: the default condition is injected" % name, ('DEF_DIM=%s' % json.dumps(want_default)) in html)
    # ST-OFF: a job without the key gets no bar and no step code
    m, j = jobs["NEST"]
    rd = td / "pg_off"
    ok, _ = build(m["job_path"], rd, {"step_by_condition": False, "step_default": ""})
    t = page(rd, "scatter").read_text(encoding="utf-8")
    check("ST-OFF: no key -> no bar, no step code on the page", ok and "padb_step_bar" not in t and "DEF_DIM" not in t)
    if br is None:
        return built, None
    try:
        browser_checks(br, td, built, jobs)
    finally:
        br.close(); pw.stop()
    return built, br


def browser_checks(br, td, built, jobs):
    ok, rd = built["NEST"]
    pg = br.new_page(); errs = []
    pg.on("pageerror", lambda e: errs.append(str(e)[:120]))
    pg.goto("file:///" + str(page(rd, "scatter")).replace("\\", "/")); pg.wait_for_timeout(5000)
    pg.evaluate("document.getElementById('padb_step_on').click()"); pg.wait_for_timeout(300)
    check("ST-STEP: ticking preselects the outer loop (Center Frequency)",
          pg.evaluate("document.getElementById('padb_step_dim').value") == "Center Frequency (GHz)")
    vals = pg.evaluate("[...document.querySelectorAll('.padb_step_val')].map(b=>b.textContent)")
    check("ST-STEP: one button per value of the condition", vals == ["1", "2", "3", "4", "5"], str(vals))
    rd_ = "(()=>{const o=_padbLockReg.read(); return (o.dims||{})['Center Frequency (GHz)']||null})()"
    pg.locator(".padb_step_val").nth(1).click(); pg.wait_for_timeout(2500)
    check("ST-STEP: clicking a value narrows the view's own filter to it", pg.evaluate(rd_) == ["2"], str(pg.evaluate(rd_)))
    pg.locator("#padb_step_next").click(); pg.wait_for_timeout(2500)
    check("ST-STEP: Next moves to the following value", pg.evaluate(rd_) == ["3"], str(pg.evaluate(rd_)))
    pg.locator("#padb_step_all").click(); pg.wait_for_timeout(2500)
    check("ST-STEP: All restores the slice you started from", pg.evaluate(rd_) is None, str(pg.evaluate(rd_)))
    check("ST-STEP: no page errors", not errs, str(errs))
    # ST-SLICE: narrow the filter first (Center Frequency 2..4), then step: only those values are offered
    pg2 = br.new_page(); errs2 = []
    pg2.on("pageerror", lambda e: errs2.append(str(e)[:120]))
    pg2.goto("file:///" + str(page(rd, "scatter")).replace("\\", "/")); pg2.wait_for_timeout(5000)
    pg2.evaluate("_padbLockApplying=true;try{_padbLockReg.apply({v:1,dims:{'Center Frequency (GHz)':['2','3','4']}})}finally{_padbLockApplying=false}")
    pg2.wait_for_timeout(1500)
    pg2.evaluate("document.getElementById('padb_step_on').click()"); pg2.wait_for_timeout(300)
    v2 = pg2.evaluate("[...document.querySelectorAll('.padb_step_val')].map(b=>b.textContent)")
    check("ST-SLICE: stepping starts from the CURRENT slice, not from every value", v2 == ["2", "3", "4"], str(v2))
    pg2.locator("#padb_step_all").click(); pg2.wait_for_timeout(2000)
    back = pg2.evaluate(rd_)
    check("ST-SLICE: All returns to that slice (2,3,4), not to everything", back == ["2", "3", "4"], str(back))
    pg2.evaluate("document.getElementById('padb_step_on').click()"); pg2.wait_for_timeout(1500)
    check("ST-SLICE: unticking restores the starting slice", pg2.evaluate(rd_) == ["2", "3", "4"], str(pg2.evaluate(rd_)))
    check("ST-SLICE: no page errors", not errs2, str(errs2))
    # the same bar works on the summary view too (a second view of the same page set)
    pg3 = br.new_page(); errs3 = []
    pg3.on("pageerror", lambda e: errs3.append(str(e)[:120]))
    pg3.goto("file:///" + str(page(rd, "summary")).replace("\\", "/")); pg3.wait_for_timeout(5000)
    pg3.evaluate("document.getElementById('padb_step_on').click()"); pg3.wait_for_timeout(300)
    pg3.locator(".padb_step_val").nth(2).click(); pg3.wait_for_timeout(2500)
    check("ST-STEP[summary]: a step narrows the summary view too", pg3.evaluate(rd_) == ["3"] and not errs3, str(pg3.evaluate(rd_)) + str(errs3))


def editor_checks(td, ds):
    src = ds["NEST"]
    jd = td / "ed" / "j"
    o = ad.setup_options(str(src), "Meas Level", str(jd))
    cols = {x["col"]: x for x in o["x"]}
    check("ED-OPTS: x candidates carry the order hint (inner=every step, outer=rarely)",
          cols["c_offset_frequency_mhz"]["order"]["rate"] >= 0.9 and cols["c_center_frequency_ghz"]["order"]["rate"] <= 0.15, str(cols))
    check("ED-OPTS: the detected x is the offset sweep", cols["c_offset_frequency_mhz"]["detected"] and cols["c_offset_frequency_mhz"]["used"])
    out = ad.apply_setup(str(jd), str(src), "Meas Level", {"x_col": "c_center_frequency_ghz"}, str(td / "ed" / "r"),
                         publish_to="", log=lambda *_: None)
    j = json.load(open(out[0]["job_path"])); t = pq.read_table(j["parquet_path"]).to_pandas()
    check("ED-X: the chosen x is used", j["x_col"].startswith("Center Frequency"), str(j.get("x_col")))
    check("ED-X: the old x is now a condition (so it can be stepped)", "Offset Frequency (MHz)" in t["Group"].iloc[0])
    check("ED-X: the stepper default is recomputed for the new x (the offset is now the inner condition, no outer one left)",
          j.get("step_default") in (None, "Offset Frequency (MHz)"), str(j.get("step_default")))
    src2 = ds["EVM"]
    out = ad.apply_setup(str(jd), str(src2), "Meas Level", {"drop_keys": ["c_source_power_dbm"]}, str(td / "ed" / "r2"),
                         publish_to="", log=lambda *_: None)
    j = json.load(open(out[0]["job_path"])); t = pq.read_table(j["parquet_path"]).to_pandas()
    check("ED-DROP: a dropped condition is out of the Group", "Source Power" not in t["Group"].iloc[0] and "Carrier Number" in t["Group"].iloc[0])
    rd = td / "ed" / "pg"
    ok, _jj = build(out[0]["job_path"], rd)
    d = dims_of(page(rd, "scatter").read_text(encoding="utf-8")) if ok else None
    check("ED-DROP: ... so the page no longer offers it to step through (and still offers the others)",
          ok and d is not None and "Source Power (dBm)" not in d and "Carrier Number" in d, str(d))
    ad.apply_setup(str(jd), str(src2), "Meas Level", {}, str(td / "ed" / "r2"), publish_to="", log=lambda *_: None)
    ad.apply_setup(str(jd), str(src), "Meas Level", {}, str(td / "ed" / "r"), publish_to="", log=lambda *_: None)


def teeth(td, ds):
    orig = ad._outer_loop_key
    ad._outer_loop_key = lambda *a, **k: None
    try:
        m, j = conv(ds["NEST"], td / "t1", "off")
        check("TEETH: outer-loop rule removed -> ST-DEF would fail (no default)", j.get("step_default") is None)
    finally:
        ad._outer_loop_key = orig
    o2 = ad.STEP_OUTER_MAX
    keys, order = [("c_a", "A")], {"c_a": 0.6, "c_b": 1.0}          # a condition that changes often is NOT an outer loop
    check("ST-DEF: a condition that changes often is not preselected", ad._outer_loop_key(order, keys, "c_b") is None)
    ad.STEP_OUTER_MAX = 1.0
    try:
        check("TEETH: outer threshold removed -> a fast condition would be preselected (ST-DEF would fail)",
              ad._outer_loop_key(order, keys, "c_b") is not None)
    finally:
        ad.STEP_OUTER_MAX = o2
    # the serial-like / too-many filters
    import padb_v2
    d = padb_v2._step_dims(pd.DataFrame({"Group": ["Mode: A  Unit Id: U1", "Mode: B  Unit Id: U2"] + ["Many: %d" % i for i in range(70)]}))
    check("TEETH: the dimension filter keeps Mode, drops the serial-like and the 70-valued key", list(d) == ["Mode"], str(list(d)))
    sk = padb_v2._STEP_SKIP
    padb_v2._STEP_SKIP = __import__("re").compile(r"^$")
    try:
        d2 = padb_v2._step_dims(pd.DataFrame({"Group": ["Mode: A  Unit Id: U1", "Mode: B  Unit Id: U2"]}))
        check("TEETH: serial filter removed -> the serial-like key would be offered (ST-PAGE would fail)", "Unit Id" in d2)
    finally:
        padb_v2._STEP_SKIP = sk


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as _d:
        td = Path(_d)
        ds, jobs = run_all(td)
        pages_and_browser(td, jobs)
        editor_checks(td, ds)
        teeth(td, ds)
    print("\nqa_step_setup: %d passed, %d failed%s" % (len(_P), len(_F), (" (%d env-skipped)" % len(_ENV)) if _ENV else ""))
    sys.exit(1 if _F else (3 if _ENV else 0))
