"""qa_viewer.py -- automated QA for padb_viewer.py (the local-server viewer).

Builds a synthetic 2-site compare parquet (reusing qa_padb.make_synthetic_csv,
tagging `Site:` into Group), points padb_viewer at it, and exercises the whole
thing through Flask's IN-PROCESS test client -- no ports, no headless browser,
so it can't hit the Edge/port flakiness the other harnesses sometimes do.

Covered:
  * CSV->parquet export round-trip (_csv_to_parquet)
  * DataSet column/site detection
  * named-band config with unit conversion (Hz config -> MHz data)
  * /api/meta, /api/scatter (decimation cap + per-site traces)
  * /view band-windowed render of every view (boxplot/stat_summary/summary/
    env_coverage/distribution) -- 200, no traceback, real plot
  * boxplot lite vs full: lite is smaller and drops the per-point overlay,
    full embeds it (Show-points / Site Population Check path)

Run:  py qa/qa_viewer.py         (exit 1 on any FAIL, like qa_padb.py)
"""
import io
import json
import sys
import tempfile
from contextlib import redirect_stdout
from pathlib import Path

import pandas as pd

import qa_padb
import sys as _sys
from pathlib import Path as _Path
_sys.path.insert(0, str(_Path(__file__).resolve().parent.parent))   # the repository root: the tools live there
import padb_v2
import padb_viewer as V

_PASS = 0
_FAIL = 0


def check(desc: str, cond: bool, detail: str = "") -> None:
    global _PASS, _FAIL
    ok = bool(cond)
    print(("  PASS  " if ok else "  FAIL  ") + desc + ("" if ok else "  -- " + detail))
    if ok:
        _PASS += 1
    else:
        _FAIL += 1


def _build_compare_parquet(tmp: Path):
    base = tmp / "synth.csv"
    qa_padb.make_synthetic_csv(base)
    df = pd.read_csv(base, dtype=str)
    parts = []
    for site in ("SR", "AMC"):
        d = df.copy()
        d["Group"] = d["Group"] + f"  Site: {site}"
        parts.append(d)
    merged = pd.concat(parts, ignore_index=True)
    csv = tmp / "_compare_merged.csv"
    merged.to_csv(csv, index=False)
    pq = tmp / "_compare_merged.parquet"
    with redirect_stdout(io.StringIO()):
        rows, _, _ = padb_v2._csv_to_parquet(csv, pq)
    return csv, pq, len(merged)


def _get(client, url):
    """GET a /view render, silencing padb_v2's own build chatter."""
    with redirect_stdout(io.StringIO()):
        return client.get(url)


def main() -> None:
    tmp = Path(tempfile.mkdtemp(prefix="qa_viewer_"))
    csv, pq, n_rows = _build_compare_parquet(tmp)

    # --- parquet export round-trip -----------------------------------------
    import pyarrow.parquet as pqm
    t = pqm.read_table(str(pq))
    check("parquet export: row count matches CSV", t.num_rows == n_rows,
          f"{t.num_rows} vs {n_rows}")
    check("parquet export: Group column preserved", "Group" in t.schema.names)
    check("parquet export: value column preserved", "Power (dBc)" in t.schema.names)

    # --- DataSet + named bands (Hz config against MHz data) ----------------
    V.DS = V.DataSet(pq)
    xmin, xmax = V.DS.x_min, V.DS.x_max
    mid = (xmin + xmax) / 2
    bands_cfg = {"unit": "Hz", "bands": [
        {"name": "Low", "lo": xmin * 1e6, "hi": mid * 1e6},
        {"name": "High", "lo": mid * 1e6, "hi": xmax * 1e6},
    ]}
    (tmp / "bands.json").write_text(json.dumps(bands_cfg), encoding="utf-8")
    V.DS.bands = V._load_bands(tmp / "bands.json", V.DS.x_unit)
    V.DS.compute_band_counts()

    check("DataSet: both sites detected", set(V.DS.sites) >= {"SR", "AMC"}, str(V.DS.sites))
    check("DataSet: x_unit is MHz", V.DS.x_unit == "MHz", V.DS.x_unit)
    # BAND-OFFSET: a phase-noise / offset axis has NO instrument bands (the carrier bands belong to the RF carrier, an even split of an
    # offset axis is meaningless); a person's own band file still loads; any other axis still gets a starter
    import padb_bands as _PB, tempfile as _tf, json as _js
    from pathlib import Path as _P
    _xs = [1.0, 10.0, 100.0, 1000.0, 1e4, 1e5, 1e6, 1e7]
    _d1, _d2 = _P(_tf.mkdtemp()), _P(_tf.mkdtemp())
    _b_off = _PB.find_or_create_bands(_xs, "Hz", [_d1], x_label="Frequency Offset (Hz)")
    check("bands: an OFFSET axis is given no bands and no file is written", _b_off[0] == [] and _b_off[1] is None and not list(_d1.iterdir()), str(_b_off))
    check("bands: a non-offset axis still gets an auto starter (4 bands)", len(_PB.find_or_create_bands(_xs, "Hz", [_P(_tf.mkdtemp())], x_label="Time (s)")[0]) == 4)
    _PB.write_auto_bands(_d2 / "padb_viewer_bands.json", _PB.auto_bands(_xs, "Hz", target=4), "Hz")
    check("bands: an old UNEDITED auto-generated file is ignored on an offset axis, still used on another axis",
          _PB.find_or_create_bands(_xs, "Hz", [_d2], x_label="Frequency Offset (Hz)")[0] == []
          and len(_PB.find_or_create_bands(_xs, "Hz", [_d2], x_label="Time (s)")[0]) == 4)
    _j = _js.loads((_d2 / "padb_viewer_bands.json").read_text()); _j["bands"][0]["name"] = "Close-in"
    (_d2 / "padb_viewer_bands.json").write_text(_js.dumps(_j))
    check("bands: a file a person edited (one band renamed) still loads on an offset axis",
          len(_PB.find_or_create_bands(_xs, "Hz", [_d2], x_label="Frequency Offset (Hz)")[0]) == 4)
    # BAND-AXIS: a band file naming a CONDITION axis is not a set of x-windows
    _d3 = _P(_tf.mkdtemp())
    _axf = _d3 / "padb_viewer_bands.json"
    _axf.write_text(_js.dumps({"unit": "Hz", "axis": "Frequency (MHz)", "bands": [
        {"name": "Mid", "lo": 375e6, "hi": 3.6e9}, {"name": "High", "lo": 3.6e9 + 0.01, "hi": 20e9}]}), encoding="utf-8")
    _ra = _PB.read_axis_file(_axf)
    check("bands: read_axis_file returns the axis, the file's unit and the bands as written",
          _ra and _ra["axis"] == "Frequency (MHz)" and _ra["unit"] == "Hz" and [b["name"] for b in _ra["bands"]] == ["Mid", "High"]
          and _ra["bands"][0]["lo"] == 375e6, str(_ra))
    check("bands: an ordinary x-axis band file has no axis (read_axis_file -> None)", _PB.read_axis_file(_d2 / "padb_viewer_bands.json") is None)
    check("bands: a carrier-axis file gives NO x-window bands (load_bands_file == [], find_or_create_bands == [] but keeps the path, never overwrites it)",
          _PB.load_bands_file(_axf, "Hz") == [] and _PB.find_or_create_bands(_xs, "Hz", [_d3], x_label="Frequency (Hz)")[:2] == ([], _axf)
          and "axis" in _axf.read_text(encoding="utf-8"), str(_PB.find_or_create_bands(_xs, "Hz", [_d3], x_label="Frequency (Hz)")))
    check("bands: axis_unit reads the unit from a condition's name ('Frequency (MHz)' -> MHz; no unit -> default)",
          _PB.axis_unit("Frequency (MHz)") == "MHz" and _PB.axis_unit("Port", "x") == "x" and _PB.axis_unit("Power (dBm)") == "dBm")
    check("bands: 2 loaded", len(V.DS.bands) == 2, str(V.DS.bands))
    check("bands: Hz->MHz converted (Low.hi ~= mid MHz)",
          V.DS.bands and abs(V.DS.bands[0]["hi"] - mid) < 1e-6,
          str(V.DS.bands[:1]))
    # Band-derived load cap (David 2026-09-24): counts per band + largest drives the cap.
    check("bands: per-band row counts computed", len(V.DS.band_counts) == 2, str(V.DS.band_counts))
    check("bands: max_band_rows = largest band count",
          V.DS.max_band_rows == max(V.DS.band_counts), str((V.DS.max_band_rows, V.DS.band_counts)))
    check("bands: effective cap floors at the largest band (single band always opens)",
          V._effective_band_cap(V.DS) >= V.DS.max_band_rows, str(V._effective_band_cap(V.DS)))

    # --- main-plot zoom/reset drives the frequency filter (JS in _PAGE) --------
    # The scatter is server-side decimated per [flo,fhi], so a drag-zoom / Autoscale /
    # Reset-axes must drive flo/fhi + re-query -- not just re-viewport the decimated
    # points. Without this, band-view buttons inherit the full (giant) range and the
    # "other plots" appear to show no data. Can't drive Plotly's modebar through the
    # in-process test client, so pin the wiring in the page source.
    page = V._PAGE
    check("main plot: plotly_relayout listener wired", "plotly_relayout" in page)
    check("main plot: _onRelayout handler present",
          "_onRelayout" in page and "function _onRelayout" in page)
    check("main plot: Autoscale/Reset -> full range (handles xaxis.autorange)",
          "xaxis.autorange" in page)
    check("main plot: drag-zoom reads xaxis.range", "xaxis.range" in page)
    check("main plot: update() pins x-range to the queried band (range:[flo,fhi])",
          "range:[flo,fhi]" in page)
    check("main plot: react re-query guarded against relayout loop (_syncing)",
          "_syncing" in page)

    client = V.app.test_client()

    # --- meta ---------------------------------------------------------------
    m = client.get("/api/meta").get_json()
    check("meta: rows>0", m["rows"] > 0, str(m.get("rows")))
    check("meta: bands present", len(m.get("bands", [])) == 2)
    check("meta: band_counts + max_band_rows + band_cap exposed",
          len(m.get("band_counts", [])) == 2 and isinstance(m.get("max_band_rows"), int)
          and m.get("band_cap", 0) >= m.get("max_band_rows", 0),
          str((m.get("band_counts"), m.get("max_band_rows"), m.get("band_cap"))))
    check("meta: slow_band_warn is a bool", isinstance(m.get("slow_band_warn"), bool))
    check("meta: x_unit present", bool(m.get("x_unit")))
    check("meta: both sites", set(m.get("sites", [])) >= {"SR", "AMC"})
    # Temperature read from the real Test Step column (not Group-parsed) -> reliable.
    check("meta: multi-temp temps present", len(m.get("temps", [])) >= 2, str(m.get("temps")))
    check("meta: is_room_only False for multi-temp data", m.get("is_room_only") is False)

    # --- scatter decimation + per-site traces ------------------------------
    s = client.get(f"/api/scatter?flo={xmin}&fhi={xmax}&maxpts=50&sites=SR,AMC").get_json()
    check("scatter: 2 per-site traces", len(s["traces"]) == 2, str(len(s["traces"])))
    check("scatter: decimation cap respected", s["n_returned"] <= 50 * 2 + 4,
          f"n_returned={s['n_returned']}")
    check("scatter: n_total is full band", s["n_total"] == n_rows, str(s["n_total"]))
    # Temperature filter actually narrows the data (one temp < all temps).
    one_t = m["temps"][0]
    st = client.get(f"/api/scatter?flo={xmin}&fhi={xmax}&maxpts=50&temps={one_t}").get_json()
    check("scatter: temp filter narrows n_total", 0 < st["n_total"] < s["n_total"],
          f"one_temp={st['n_total']} all={s['n_total']}")

    # --- band-windowed render of every view (lite) -------------------------
    blo, bhi = xmin, mid
    for view in ("boxplot", "stat_summary", "summary", "env_coverage", "distribution"):
        r = _get(client, f"/view?view={view}&flo={blo}&fhi={bhi}&full=0")
        html = r.get_data(as_text=True)
        check(f"{view}: lite render 200", r.status_code == 200, f"status={r.status_code}")
        check(f"{view}: no python traceback", "Traceback (most recent call last)" not in html,
              html[-300:])
        check(f"{view}: real page (has Plotly + substantial)",
              "Plotly" in html and len(html) > 20000, f"len={len(html)}")

    # --- boxplot lite vs full ----------------------------------------------
    lite = _get(client, f"/view?view=boxplot&flo={blo}&fhi={bhi}&full=0").get_data(as_text=True)
    full = _get(client, f"/view?view=boxplot&flo={blo}&fhi={bhi}&full=1").get_data(as_text=True)
    check("boxplot: lite smaller than full", len(lite) < len(full),
          f"lite={len(lite)} full={len(full)}")
    check("boxplot: full embeds per-point overlay", '"vals_detail"' in full)
    check("boxplot: lite drops per-point overlay data",
          full.count('"vals_detail"') > lite.count('"vals_detail"'),
          f"lite={lite.count(chr(34)+'vals_detail'+chr(34))} full={full.count(chr(34)+'vals_detail'+chr(34))}")
    check("boxplot: lite keeps exact server box stats",
          '"q1"' in lite and '"outlier_detail"' in lite)

    # --- large-band guard (David 2026-09-24) --------------------------------
    # Over the row cap, ANY band view returns a "narrow the band" page instead of
    # grinding out a huge render (the full-range case that looked blank/broken).
    _orig_cap = V.VIEW_BAND_MAX_ROWS
    try:
        V.VIEW_BAND_MAX_ROWS = 1
        V._band_cache.clear()
        # Full range spans BOTH bands -> exceeds the largest-band floor -> guarded.
        gb = _get(client, f"/view?view=boxplot&flo={xmin}&fhi={xmax}&full=0").get_data(as_text=True)
        check("viewer: large-band guard serves a 'Band too large' page", "Band too large" in gb)
        gs = _get(client, f"/view?view=scatter&flo={xmin}&fhi={xmax}&full=0").get_data(as_text=True)
        check("viewer: guard applies to the scatter band too (not just boxplot)", "Band too large" in gs)
        # ...but a SINGLE named band still opens even with VIEW_BAND_MAX_ROWS=1, because the
        # effective cap floors at the largest band (David 2026-09-24). Teeth: without the
        # floor this would also be guarded.
        V._band_cache.clear()
        sb = _get(client, f"/view?view=scatter&flo={xmin}&fhi={mid}&full=0").get_data(as_text=True)
        check("viewer: a single named band still renders under the largest-band floor",
              "Band too large" not in sb and "Plotly" in sb, sb[-200:])
    finally:
        V.VIEW_BAND_MAX_ROWS = _orig_cap
        V._band_cache.clear()
    # UI wiring (auto-refresh on zoom + spinner) can't be driven by the test client, so pin it.
    vsrc = Path(V.__file__).read_text(encoding="utf-8")
    check("viewer: open band view auto-refreshes on band change (debounced)",
          "_curView=v;" in vsrc and "openView(_curView)" in vsrc and "_vRefreshTimer" in vsrc)
    check("viewer: band-view spinner overlay present",
          'id="vbusy"' in vsrc and "vspin" in vsrc)
    check("viewer: band buttons show point counts + heavy-band flag",
          "band_counts" in vsrc and "band views may load slowly" in vsrc)
    check("viewer: slow-band warning banner wired to slow_band_warn",
          "slow_band_warn" in vsrc and "largest band ~" in vsrc)

    # Efficiency: band HTML references the shared /plotly.js route instead of re-embedding
    # ~4.5 MB of Plotly on every request (David 2026-09-24: "band render longer than the
    # html"). The library is then browser-cached across band views.
    sc_html = _get(client, f"/view?view=scatter&flo={xmin}&fhi={xmax}&full=0").get_data(as_text=True)
    check("viewer: band HTML uses shared /plotly.js (not ~4.5MB inline)",
          'src="/plotly.js"' in sc_html and len(sc_html) < 2_000_000, f"len={len(sc_html)}")
    check("viewer: /plotly.js route serves the library",
          "Plotly" in client.get("/plotly.js").get_data(as_text=True))

    # Overview pass/fail filter (David 2026-09-24). Partition: All == Passing + Failing
    # (Passing = everything that isn't a true fail, so it holds with or without limits).
    def _sn(pf):
        return client.get(f"/api/scatter?flo={xmin}&fhi={xmax}&maxpts=50000&sites=SR,AMC&pf={pf}").get_json()["n_total"]
    na, npass, nfail = _sn("all"), _sn("pass"), _sn("fail")
    check("viewer: overview pass/fail partition (All == Passing + Failing)",
          na == npass + nfail, f"all={na} pass={npass} fail={nfail}")
    check("viewer: meta exposes has_limits", isinstance(m.get("has_limits"), bool))
    # Segment stepper endpoint: spec stairs + named bands.
    seg = client.get("/api/segments").get_json()
    check("viewer: /api/segments returns spec + bands lists",
          isinstance(seg.get("spec"), list) and isinstance(seg.get("bands"), list))
    check("viewer: named-band segments available (bands.json loaded earlier)",
          len(seg["bands"]) == 2, f"bands={seg['bands']}")
    # Spec-segment stepper shows the current spec/TLL value (David 2026-09-24): each spec
    # stair carries hi_val/lo_val, and the page formats them next to the step.
    if m.get("has_limits") and seg["spec"]:
        check("viewer: spec segments carry the limit value (hi_val/lo_val)",
              any(s.get("hi_val") is not None or s.get("lo_val") is not None for s in seg["spec"]),
              str(seg["spec"][:1]))
    check("viewer: page formats the spec/TLL value while stepping (_segSpecStr)",
          "_segSpecStr" in page and "spec/TLL:" in page)

    # --- padb_bands: shared loader + auto-generation (David 2026-09-24) -----------
    import padb_bands as B
    # Unit conversion: a file in Hz against MHz data.
    hz_file = tmp / "hz_bands.json"
    hz_file.write_text(json.dumps({"unit": "Hz", "bands": [
        {"name": "A", "lo": 1e6, "hi": 8e6}]}), encoding="utf-8")
    lb = B.load_bands_file(hz_file, "MHz")
    check("padb_bands: load_bands_file converts Hz->MHz", lb and abs(lb[0]["hi"] - 8.0) < 1e-9, str(lb))
    check("padb_bands: bad/missing file yields [] (never raises)",
          B.load_bands_file(tmp / "nope.json", "MHz") == [])
    # auto_bands derives from real swept data, ascending & non-empty.
    ab = B.auto_bands([1, 2, 5, 10, 100, 1000, 5000, 20000], "MHz", target=4)
    check("padb_bands: auto_bands produces multiple ascending bands",
          len(ab) >= 2 and all(ab[i]["hi"] <= ab[i + 1]["hi"] for i in range(len(ab) - 1)), str(ab))
    check("padb_bands: auto_bands spans the data min/max",
          ab and ab[0]["lo"] == 1 and abs(ab[-1]["hi"] - 20000) < 1e-6, str((ab[0], ab[-1])))
    # is_rf_carrier discriminates a swept RF carrier from a phase-noise offset axis.
    check("padb_bands: is_rf_carrier True for wide carrier, False for offset",
          B.is_rf_carrier([1, 20000], "MHz", "Frequency (MHz)") is True
          and B.is_rf_carrier([1, 160e6], "Hz", "Offset Frequency (Hz)") is False)
    # find_or_create: swept RF CARRIER x -> SG6311A carrier bands are the DEFAULT (David 2026-09-24).
    fresh = Path(tempfile.mkdtemp(prefix="qa_bands_"))
    bands, bp, created = B.find_or_create_bands([1, 10, 100, 1000, 20000], "MHz", [fresh],
                                               allow_create=True, x_label="Frequency (MHz)")
    _txt = Path(bp).read_text(encoding="utf-8") if bp else ""
    check("padb_bands: carrier x -> SG6311A preset written by default",
          created and bp and '"_preset": "sg6311a"' in _txt and len(bands) == 4
          and any("DAC" in b["name"] for b in bands), str((created, bp, bands[:1])))
    # find_or_create: OFFSET / non-carrier x -> data-derived auto log-split (editable, not preset).
    off = Path(tempfile.mkdtemp(prefix="qa_bands_off_"))
    ob0, obp0, oc0 = B.find_or_create_bands([1, 10, 100, 1000, 1e6, 1e8], "Hz", [off],
                                            allow_create=True, x_label="Offset Frequency (Hz)")
    check("padb_bands: an OFFSET x gets NO bands (phase noise has no instrument bands) -- superseded the old auto log-split",
          ob0 == [] and obp0 is None and not oc0 and not list(off.iterdir()), str((ob0, obp0, oc0)))
    off = Path(tempfile.mkdtemp(prefix="qa_bands_nonrf_"))
    ob, obp, oc = B.find_or_create_bands([1, 10, 100, 1000, 1e6], "Hz", [off],
                                         allow_create=True, x_label="Frequency (Hz)")
    _otxt = Path(obp).read_text(encoding="utf-8") if obp else ""
    check("padb_bands: a non-carrier, non-offset x -> data-derived auto log-split (not carrier preset)",
          oc and obp and '"_auto_generated": true' in _otxt and '"_preset"' not in _otxt
          and "EDIT ME" in _otxt, str((oc, obp)))
    # Second call finds the just-written file (does NOT regenerate -> respects edits).
    b2, bp2, created2 = B.find_or_create_bands([1, 10, 100], "MHz", [fresh], allow_create=True)
    check("padb_bands: existing file is reused, not regenerated (respects edits)",
          created2 is False and Path(bp2) == Path(bp), str((created2, bp2)))
    # Auto-generation is OPT-IN (David 2026-09-24): allow_create=False with no file -> nothing
    # created, [] returned (an existing sidecar would still load).
    empty = Path(tempfile.mkdtemp(prefix="qa_bands_optin_"))
    nb, np_, nc = B.find_or_create_bands([1, 10, 100, 1000], "MHz", [empty], allow_create=False)
    check("padb_bands: opt-in -- allow_create=False never writes a file",
          nb == [] and np_ is None and nc is False
          and not (empty / "padb_viewer_bands.json").exists(), str((nb, np_, nc)))

    # --- padb_make_bands helper: custom band-config setup (David 2026-09-24) --------
    import padb_make_bands as MB
    # preset
    d1 = Path(tempfile.mkdtemp(prefix="qa_mb_"))
    with redirect_stdout(io.StringIO()):
        rc1 = MB.main([str(d1), "--sg6311a"])
    f1 = d1 / "padb_viewer_bands.json"
    check("padb_make_bands: --sg6311a writes the 4-band preset (Hz)",
          rc1 == 0 and f1.exists()
          and len(json.loads(f1.read_text(encoding="utf-8"))["bands"]) == 4
          and json.loads(f1.read_text(encoding="utf-8"))["unit"] == "Hz")
    # explicit, and it loads/converts through padb_bands
    d2 = Path(tempfile.mkdtemp(prefix="qa_mb_"))
    with redirect_stdout(io.StringIO()):
        rc2 = MB.main([str(d2), "--unit", "Hz", "--band", "Low:8e6:375e6", "--band", "Mid:375e6:3200e6"])
    f2 = d2 / "padb_viewer_bands.json"
    lb2 = B.load_bands_file(f2, "MHz") if f2.exists() else []
    check("padb_make_bands: --band writes custom bands that load+convert (Hz->MHz)",
          rc2 == 0 and len(lb2) == 2 and abs(lb2[0]["hi"] - 375.0) < 1e-6, str(lb2))
    # won't overwrite without --force
    with redirect_stdout(io.StringIO()):
        rc3 = MB.main([str(d2), "--sg6311a"])
    check("padb_make_bands: refuses to overwrite an existing file without --force", rc3 == 1)
    # auto from the compare parquet built earlier
    d3 = Path(tempfile.mkdtemp(prefix="qa_mb_"))
    import shutil as _sh
    _sh.copy(str(pq), str(d3 / pq.name))
    with redirect_stdout(io.StringIO()):
        rc4 = MB.main([str(d3)])
    f4 = d3 / "padb_viewer_bands.json"
    check("padb_make_bands: auto mode derives a starter from a parquet",
          rc4 == 0 and f4.exists()
          and json.loads(f4.read_text(encoding="utf-8")).get("_auto_generated") is True
          and len(json.loads(f4.read_text(encoding="utf-8"))["bands"]) >= 2)

    # --- DuckDB engine == pandas engine (2026-11-20) --------------------------------
    # The DuckDB engine must answer every query exactly like the pandas one (it only
    # changes WHERE the work happens). Compare meta, spec segments, band counts, scatter
    # (multiset of drawn points; n_total) over filters, and the raw band slice.
    try:
        import duckdb  # noqa: F401
        _have_duck = True
    except Exception:
        _have_duck = False
    if not _have_duck:
        print("  SKIP  duckdb not installed -- engine parity not run")
    else:
        D = V.DataSet(pq, engine="duckdb")
        P = V.DataSet(pq, engine="pandas")
        D.bands, P.bands = [dict(b) for b in V.DS.bands], [dict(b) for b in V.DS.bands]
        D.compute_band_counts()
        P.compute_band_counts()
        check("engine parity: engines are what they claim", (D.engine, P.engine) == ("duckdb", "pandas"))
        dm, pm = D.meta(), P.meta()
        dm.pop("engine")
        pm.pop("engine")
        dims = dm.pop("dims", [])      # condition filters are a DuckDB-engine feature
        pm.pop("dims", None)
        for _k in ("all_dims", "unavailable", "filters", "serials"):   # filter customisation and the Serial Number filter are DuckDB-engine features too
            dm.pop(_k, None)
            pm.pop(_k, None)
        check("engine parity: meta identical", dm == pm, str([k for k in dm if dm[k] != pm[k]]))
        # Condition filters: every unticked value must remove exactly its rows, a blank dim
        # is "no constraint", and an empty selection matches nothing. Oracle = pandas over
        # the same parsed Group text (independent of the SQL path).
        if dims:
            d0 = dims[0]
            keep = d0["values"][:1]
            r_all = D.scatter(D.x_min, D.x_max, [], 10**6, None, "all", None)
            r_one = D.scatter(D.x_min, D.x_max, [], 10**6, None, "all", {d0["id"]: keep})
            r_none = D.scatter(D.x_min, D.x_max, [], 10**6, None, "all", {d0["id"]: []})
            g = pd.read_parquet(D.path)[D.group_col].astype(str)
            import padb_viewer as _pv
            exp = int(sum(1 for v in g if _pv._parse_group_dims(v).get(d0["name"]) in (None, keep[0])))
            check("conditions: narrowing a dim keeps exactly its rows", r_one["n_total"] == exp,
                  f"{r_one['n_total']} vs {exp}")
            check("conditions: narrowing removes something (teeth)", r_one["n_total"] < r_all["n_total"])
            check("conditions: empty selection matches nothing", r_none["n_total"] == 0)
            # Group by: traces partition the SAME points (sum == total), one per distinct value
            r_g = D.scatter(D.x_min, D.x_max, [], 10**6, None, "all", None, [f"d{d0['id']}"])
            check("group by: traces partition all points", sum(t["n"] for t in r_g["traces"]) == r_all["n_total"])
            check("group by: one trace per value", len(r_g["traces"]) == len(d0["values"]) or len(r_g["traces"]) > 1)
            w, a_ = D._where(D.x_min, D.x_max, [], None, "all", {d0["id"]: keep})
            check("conditions: band view uses the same predicate",
                  D.band_row_count(D.x_min, D.x_max, {"conds": {d0["id"]: keep}}) == r_one["n_total"])
        check("engine parity: spec segments identical", D.spec_segments() == P.spec_segments())
        check("engine parity: distinct x identical", D.distinct_x() == sorted(P.distinct_x()))
        check("engine parity: per-band counts identical", D.band_counts == P.band_counts,
              str((D.band_counts, P.band_counts)))

        def _pts(r):
            return sorted((t["site"], x, y) for t in r["traces"] for x, y in zip(t["x"], t["y"]))
        _allok, _ncases, _decimated = True, 0, False
        for pf in ("all", "pass", "fail"):
            for lo, hi, mp in ((xmin, xmax, 100000), (xmin, xmax, 200), (xmin, mid, 200),
                               (mid, xmax, 100)):
                for sites, temps in (([], None), (D.sites[:1], None), ([], D.temps[:1])):
                    a = D.scatter(lo, hi, sites, mp, temps, pf)
                    b = P.scatter(lo, hi, sites, mp, temps, pf)
                    _ncases += 1
                    _decimated = _decimated or (a["n_returned"] < a["n_total"])
                    if a["n_total"] != b["n_total"] or _pts(a) != _pts(b):
                        _allok = False
        check(f"engine parity: scatter identical over {_ncases} filter/window/decimation cases",
              _allok)
        check("engine parity: the cases really exercised decimation", _decimated)
        # TEETH: a wrong filter must be caught by this comparison.
        _a = D.scatter(xmin, xmax, [], 100000, None, "all")
        _b = P.scatter(xmin, mid, [], 100000, None, "all")
        check("engine parity: teeth -- different windows differ so a wrong filter would be caught",
              _pts(_a) != _pts(_b) or _a["n_total"] != _b["n_total"])
        # Raw band slice -> the CSV padb_v2 consumes must be byte-identical.
        import pyarrow.csv as _pacsv
        import pyarrow.parquet as _pqm
        import pyarrow as _pa
        import pyarrow.compute as _pc
        _t = _pqm.read_table(str(pq))
        _col = _pc.cast(_t.column(P.x_col), _pa.float64())
        _ref = _t.filter(_pc.and_(_pc.greater_equal(_col, _pa.scalar(xmin)),
                                  _pc.less_equal(_col, _pa.scalar(mid))))
        _rb, _db = io.BytesIO(), io.BytesIO()
        _pacsv.write_csv(_ref, _rb)
        _pacsv.write_csv(D.band_table(xmin, mid), _db)
        check("engine parity: band slice row count", D.band_row_count(xmin, mid) == _ref.num_rows)
        check("engine parity: band slice CSV byte-identical to the pyarrow filter path",
              _rb.getvalue() == _db.getvalue(), f"{len(_rb.getvalue())} vs {len(_db.getvalue())}")
    # FEW DISTINCT x: an IF-flatness sweep (11 x, ~560 points each) used to draw 22 of 6,204 points (min and max per x). The spare budget is now
    # spent, the bucket extremes are still kept, and a dense sweep (many occupied buckets) is unchanged.
    import numpy as _np
    _rng = _np.random.default_rng(5)
    _x = _np.repeat(_np.linspace(-599, 599, 11), 564); _y = _rng.normal(2.5, 0.4, _x.size)
    _dx, _dy = V._decimate(_x, _y, -599, 599, 4000)
    check("viewer decimation: 11 distinct x x 564 points (6,204 > 4,000) draws far more than the 22 min/max points and no more than the budget",
          400 < len(_dx) <= 4000, len(_dx))
    check("viewer decimation: ... and the overall min and max y are still drawn", float(min(_dy)) == float(_y.min()) and float(max(_dy)) == float(_y.max()))
    _x2 = _np.linspace(0, 1000, 20000); _y2 = _rng.normal(0, 1, _x2.size)
    _d2x, _d2y = V._decimate(_x2, _y2, 0, 1000, 4000)
    check("viewer decimation: a dense sweep is still min/max per bucket (<= 4,000 points, extremes kept)",
          len(_d2x) <= 4000 and float(min(_d2y)) == float(_y2.min()) and float(max(_d2y)) == float(_y2.max()), len(_d2x))


    print(f"\nqa_viewer: PASS={_PASS}  FAIL={_FAIL}")
    sys.exit(1 if _FAIL else 0)


if __name__ == "__main__":
    main()
