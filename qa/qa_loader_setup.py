"""qa_loader_setup -- the Data setup (result / swept x / conditions) for padbloader jobs.

  SU-NOOP    no saved setup: the converted data is identical to what the same conversion gave before (only the job gains
             `padbloader_source`), in both engines
  SU-X       a saved x_col moves the swept axis (job x_col / label), the old axis becomes an ordinary condition
  SU-RES     a saved result_default sets the job's result_default
  SU-DROP    a saved drop_key leaves that condition out of Group
  SU-FORGET  an empty setup forgets it (back to the detected output)
  SU-ONLY    applying regenerates ONLY that algorithm: a sibling algorithm's files are untouched
  SU-OPTS    setup_options lists results / x candidates / conditions, with detected vs used
  SU-WEB     /api/job-setup GET + POST (flask test client): validation, 409 while active, restore on failure, has_setup flag
  teeth: each rule is proven to fail when broken
"""
import json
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

_P, _F = [], []


def check(desc, cond, detail=""):
    (_P if cond else _F).append(desc)
    print("  %s  %s%s" % ("PASS" if cond else "FAIL", desc, (" -- " + detail) if (detail and not cond) else ""))


def fixture(path):
    """Two algorithms. 'Meas Level' has results Level (dB) + Power (dBm), swept GHz, a power condition and a mode condition."""
    import itertools
    rows = []
    t0 = pd.Timestamp("2026-12-01 06:00:00")
    for algo in ("Meas Level", "Other Test"):
        for sn in ("US1", "US2"):
            for k, (f, p, m) in enumerate(itertools.product([float(i) for i in range(1, 13)], [-30.0, -20.0, -10.0, 0.0, 10.0],
                                                            ["A", "B", "C"])):
                for res, un, off in (("Level (dB)", "dB", 0.0), ("Power (dBm)", "dBm", -5.0)) if algo == "Meas Level" else (("Reading (V)", "V", 0.0),):
                    rows.append({"algorithm": algo, "result": res, "units": un, "device": "XA", "serial": sn, "run_status": "P",
                                 "run_datetime": t0, "value": -20.0 + 0.01 * k + off + (3 if sn == "US2" else 0),
                                 "limit_upper": -10.0, "limit_lower": None, "r_site": "SR",
                                 "c_frequency_ghz": f, "c_power": p, "c_mode": m})
    tbl = pa.Table.from_pandas(pd.DataFrame(rows), preserve_index=False)
    md = dict(tbl.schema.metadata or {})
    for c, lab in (("c_frequency_ghz", "Frequency (GHz)"), ("c_power", "Input Power (dBm)"), ("c_mode", "Mode")):
        md[("label." + c).encode()] = lab.encode()
        md[("units." + c).encode()] = b" "
    pq.write_table(tbl.replace_schema_metadata(md), str(path))
    return path


def conv(src, d, engine, slice_=None):
    return ad.convert(str(src), str(d / "r"), str(d / "j"), force=True, log=lambda *_: None, stream=engine, publish_to="",
                      slice_=slice_)


def mine(made, algo):
    return next(m for m in made if m["algorithm"] == algo)


def job(m):
    return json.load(open(m["job_path"]))


def table(m):
    return pq.read_table(job(m)["parquet_path"]).to_pandas()


def run_all(td):
    src = fixture(td / "su.parquet")
    for eng in ("off", "always"):
        d = td / ("n_" + eng)
        base = conv(src, d, eng)
        b = mine(base, "Meas Level")
        bj, bt = job(b), table(b)
        check("SU-OPTS[%s]-pre: baseline swept GHz, result_default Level" % eng,
              bj["x_col"].startswith("Frequency") and bj["result_default"] == "Level (dB)", str(bj.get("x_col")))
        check("SU-NOOP[%s]: job records its padbloader source" % eng,
              bj.get("padbloader_source", {}).get("algorithm") == "Meas Level" and Path(bj["padbloader_source"]["path"]).name == "su.parquet")
        # a second conversion with an empty setup file present is identical (no setup = no change)
        (d / "j").mkdir(exist_ok=True)
        (d / "j" / ad.SETUP_FILE).write_text("{}", encoding="utf-8")
        again = mine(conv(src, d, eng), "Meas Level")
        check("SU-NOOP[%s]: empty setup file -> identical data" % eng, table(again).equals(bt))

        opts = ad.setup_options(str(src), "Meas Level", str(d / "j"))
        check("SU-OPTS[%s]: results/x/conditions listed, detected == used" % eng,
              {r["name"] for r in opts["results"]} == {"Level (dB)", "Power (dBm)"}
              and [x["col"] for x in opts["x"] if x["used"]] == ["c_frequency_ghz"]
              and {c["col"] for c in opts["conditions"]} >= {"c_power", "c_mode"}
              and all(c["in_group"] for c in opts["conditions"] if not c["too_many"]), json.dumps(opts)[:300])

        # X: a saved x_col moves the axis; the old axis becomes a condition
        out = ad.apply_setup(str(d / "j"), str(src), "Meas Level", {"x_col": "c_power"}, str(d / "r"), publish_to="",
                             log=lambda *_: None)
        m = mine(out, "Meas Level"); j = job(m); t = table(m)
        grp = t["Group"].iloc[0]
        check("SU-X[%s]: x axis is the chosen column" % eng, j["x_col"].startswith("Input Power"), str(j.get("x_col")))
        check("SU-X[%s]: old axis is now a condition in Group" % eng, "Frequency (GHz)" in grp and "Input Power" not in grp, grp[:120])
        # the saved choice is applied by a LATER plain conversion too ("remember going forward")
        later = mine(conv(src, d, eng), "Meas Level")
        check("SU-X[%s]: remembered on the next conversion" % eng, job(later)["x_col"].startswith("Input Power"))

        # RES + DROP together
        out = ad.apply_setup(str(d / "j"), str(src), "Meas Level",
                             {"result_default": "Power (dBm)", "drop_keys": ["c_mode"]}, str(d / "r"), publish_to="", log=lambda *_: None)
        m = mine(out, "Meas Level"); j = job(m); t = table(m)
        check("SU-RES[%s]: result_default is the chosen result" % eng, j["result_default"] == "Power (dBm)", str(j.get("result_default")))
        check("SU-DROP[%s]: dropped condition is not in Group" % eng, "Mode:" not in t["Group"].iloc[0], t["Group"].iloc[0][:140])
        check("SU-DROP[%s]: x went back to detected (setup replaced, not merged)" % eng, j["x_col"].startswith("Frequency"))

        # FORGET -> back to detected
        out = ad.apply_setup(str(d / "j"), str(src), "Meas Level", {}, str(d / "r"), publish_to="", log=lambda *_: None)
        m = mine(out, "Meas Level")
        check("SU-FORGET[%s]: empty setup -> identical to the detected output" % eng, table(m).equals(bt) and job(m)["result_default"] == "Level (dB)")
        check("SU-FORGET[%s]: nothing left in the setup file" % eng, "Meas Level" not in ad.load_setup(str(d / "j")))

        # ONLY: applying one algorithm leaves the sibling's files alone
        other = mine(base, "Other Test")
        before = (Path(other["job_path"]).read_bytes(), Path(job(other)["parquet_path"]).read_bytes())
        ad.apply_setup(str(d / "j"), str(src), "Meas Level", {"x_col": "c_power"}, str(d / "r"), publish_to="", log=lambda *_: None)
        after = (Path(other["job_path"]).read_bytes(), Path(job(other)["parquet_path"]).read_bytes())
        check("SU-ONLY[%s]: the sibling algorithm's job and data are untouched" % eng, before == after)
        ad.apply_setup(str(d / "j"), str(src), "Meas Level", {}, str(d / "r"), publish_to="", log=lambda *_: None)


def web(td):
    sys.path.insert(0, str(HERE / "webapp"))
    import padb_web as W
    src = fixture(td / "w.parquet")
    data = td / "data"; data.mkdir()
    W.DATA_DIR = data
    made = ad.convert(str(src), str(data / "w_results"), str(data), force=True, log=lambda *_: None, stream="off", publish_to="")
    m = mine(made, "Meas Level")
    c = W.app.test_client()
    jobs = c.get("/api/jobs").get_json()["jobs"]
    byname = {j["name"]: j for j in jobs}
    check("SU-WEB: has_setup flag set on the padbloader plot job", byname[Path(m["job_path"]).name].get("has_setup") is True)
    r = c.get("/api/job-setup", query_string={"path": m["job_path"]}).get_json()
    check("SU-WEB: GET lists results/x/conditions", r.get("ok") and len(r["results"]) == 2 and any(x["used"] for x in r["x"]), str(r)[:200])
    bad = c.post("/api/job-setup", json={"path": m["job_path"], "setup": {"x_col": "nope"}})
    check("SU-WEB: unknown x column refused (400), nothing saved", bad.status_code == 400 and not ad.load_setup(str(data)))
    bad = c.post("/api/job-setup", json={"path": m["job_path"], "setup": {"drop_keys": ["c_zzz"]}})
    check("SU-WEB: unknown condition refused (400)", bad.status_code == 400)
    ok = c.post("/api/job-setup", json={"path": m["job_path"], "setup": {"x_col": "c_power", "drop_keys": ["c_mode"]}})
    j = json.load(open(m["job_path"]))
    check("SU-WEB: POST applies it, backup kept, job regenerated", ok.status_code == 200 and j["x_col"].startswith("Input Power")
          and list(data.glob(Path(m["job_path"]).name + ".bak_*")), ok.get_data(as_text=True)[:200])
    check("SU-WEB: remembered in padbloader_setup.json", ad.load_setup(str(data)).get("Meas Level", {}).get("x_col") == "c_power")
    W._job_is_active = lambda p: True
    busy = c.post("/api/job-setup", json={"path": m["job_path"], "setup": {}})
    check("SU-WEB: 409 while the job is queued/running", busy.status_code == 409)
    W._job_is_active = lambda p: False
    # failure restores the job byte for byte
    before = Path(m["job_path"]).read_bytes()
    orig = ad.apply_setup
    ad.apply_setup = lambda *a, **k: (_ for _ in ()).throw(RuntimeError("boom"))
    try:
        fail = c.post("/api/job-setup", json={"path": m["job_path"], "setup": {"x_col": "c_frequency_ghz"}})
    finally:
        ad.apply_setup = orig
    check("SU-WEB: a failed regeneration restores the job exactly", fail.status_code == 500 and Path(m["job_path"]).read_bytes() == before)
    # SERVE: the web app adds the button when it serves a page of a job that records its source (the file on disk is untouched)
    rd = data / json.load(open(m["job_path"]))["results_dir"]; rd.mkdir(parents=True, exist_ok=True)
    pg = rd / "x_scatter.html"; body = b"<html><body><p>page</p></body></html>"; pg.write_bytes(body)
    (rd / "index.html").write_bytes(body)
    tok = "tok" + "a" * 13; W._RESULT_DIRS[tok] = str(rd)
    r1 = c.get("/results/%s/x_scatter.html" % tok).data
    check("SU-SERVE: page gets the button, original bytes untouched as the prefix",
          r1.startswith(body) and b"Change x-axis / data setup" in r1 and Path(m["job_path"]).name.encode() in r1 and pg.read_bytes() == body)
    check("SU-SERVE: index.html is served unchanged", c.get("/results/%s/index.html" % tok).data == body)
    od = data / "plain_results"; od.mkdir(); (od / "p_scatter.html").write_bytes(body)
    W._RESULT_DIRS["tokb" + "b" * 12] = str(od)
    check("SU-SERVE: a folder with no padbloader-source job is served unchanged", c.get("/results/%s/p_scatter.html" % ("tokb" + "b" * 12)).data == body)
    # a job from before the setup existed -> a clear message, not a crash
    old = dict(json.load(open(m["job_path"]))); old.pop("padbloader_source")
    op = data / "old_v2_job.json"; op.write_text(json.dumps(old), encoding="utf-8")
    e = c.get("/api/job-setup", query_string={"path": str(op)})
    check("SU-WEB: a job without a recorded source says what to do", e.status_code == 400 and "source" in e.get_json()["error"])


def teeth(td):
    src = td / "su.parquet"
    # 1) setup ignored -> SU-X would fail
    orig = ad.load_setup
    ad.load_setup = lambda jd: {}
    try:
        d = td / "t1"
        ad.save_setup(str(d / "j"), "Meas Level", {"x_col": "c_power"})
        ad.load_setup = lambda jd: {}
        m = mine(conv(src, d, "off"), "Meas Level")
        check("TEETH: setup not read -> SU-X would fail", job(m)["x_col"].startswith("Frequency"))
    finally:
        ad.load_setup = orig
    # 2) drop_keys ignored
    d = td / "t2"
    ad.save_setup(str(d / "j"), "Meas Level", {"drop_keys": ["c_mode"]})
    t = table(mine(conv(src, d, "off"), "Meas Level"))
    check("SU-DROP: saved drop applies on a plain conversion", "Mode:" not in t["Group"].iloc[0])
    p = d / "j" / ad.SETUP_FILE
    p.write_text("{}", encoding="utf-8")
    t = table(mine(conv(src, d, "off"), "Meas Level"))
    check("TEETH: drop_keys not read -> the condition is back (SU-DROP would fail)", "Mode:" in t["Group"].iloc[0])


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as _d:
        td = Path(_d)
        run_all(td)
        teeth(td)
        web(td / "web") if (td / "web").mkdir() is None else None
    print("\nqa_loader_setup: %d passed, %d failed" % (len(_P), len(_F)))
    sys.exit(1 if _F else 0)
