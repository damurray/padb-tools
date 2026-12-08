"""qa_viewer_parity.py -- a parquet-viewer custom plot shows what the STANDARD page shows for the same slice.

  PAR-NUM    the viewer's Statistical Summary for a slice == the standard build's, field by field (n, mean, s, quartiles, whiskers,
             Shapiro W/p, tolerance intervals, spec, every unit's value), conditions matched on the keys both pages carry
  PAR-STALE  a parquet copy left beside the report by an earlier run is REPLACED when the source changed (the viewer opened old data)
  PAR-SITE   a build that recorded its settings and named no reference site gives the viewer plot no Site check; no record keeps
             the old first-site default
Run: py qa/qa_viewer_parity.py   (exit 1 on any FAIL)
"""
import base64
import copy
import io
import json
import math
import re
import sys
import tempfile
import zlib
from collections import defaultdict
from contextlib import redirect_stdout
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import qa_padb
import padb_v2
import padb_viewer as V

_P = _F = 0


def check(desc, cond, detail=""):
    global _P, _F
    ok = bool(cond)
    print(("  PASS  " if ok else "  FAIL  ") + desc + ("" if ok else "  -- " + str(detail)[:600]))
    if ok:
        _P += 1
    else:
        _F += 1


def stat_data(html):
    m = re.search(r'var STAT_DATA=PADB_unz\("([^"]+)",(\d+)\);', html)
    if m:
        raw = base64.b64decode(m.group(1))
        for wb in (-15, 15, 31):
            try:
                return json.loads(zlib.decompress(raw, wbits=wb).decode("utf-8"))
            except Exception:
                continue
    m = re.search(r"var STAT_DATA\s*=\s*", html)
    return json.JSONDecoder().raw_decode(html[m.end():])[0]


def parse_cond(c):
    out = {}
    for p in re.split(r"\s{2,}", c.strip()):
        if p:
            k, _, v = p.partition(":")
            out[k.strip()] = v.strip()
    return out


FIELDS = ("n", "mean", "s", "q1", "q2", "q3", "lo_w", "hi_w", "W", "p", "norm", "denv_up", "denv_lo", "spec_up", "spec_lo",
          "np_ti_lo", "np_ti_up")


def same(a, b):
    if isinstance(a, (int, float)) and isinstance(b, (int, float)) and not isinstance(a, bool):
        return math.isclose(a, b, rel_tol=1e-9, abs_tol=1e-9)
    return a == b


def compare(std, vw, consts=None):
    """-> (freq points compared, {field: mismatches}, viewer conditions without exactly one standard match).
    `consts`: keys a slice holds ONE value of (the viewer rightly drops them from its labels) -> that value, so the standard
    conditions are first restricted to what the slice actually contains."""
    consts = consts or {}
    std = [c for c in std if all(parse_cond(c["condition"]).get(k) in (None, v) for k, v in consts.items())]
    vkeys = set()
    for c in vw:
        vkeys |= set(parse_cond(c["condition"]))

    def norm(c):
        p = parse_cond(c["condition"])
        return (tuple(sorted((k, p[k]) for k in vkeys if k in p)), c["site"])

    S = defaultdict(list)
    for c in std:
        S[norm(c)].append(c)
    n = 0
    bad = defaultdict(int)
    unmatched = 0
    for c in vw:
        cands = S.get(norm(c)) or []
        if len(cands) != 1:
            unmatched += 1
            continue
        sf = {round(f["freq"], 6): f for f in cands[0]["freq_stats"]}
        for f in c["freq_stats"]:
            g = sf.get(round(f["freq"], 6))
            if g is None:
                bad["freq-missing"] += 1
                continue
            n += 1
            for k in FIELDS:
                if not same(f.get(k), g.get(k)):
                    bad[k] += 1
            if sorted((x["s"], round(x["v"], 6)) for x in f["dut_vals"]) != sorted((x["s"], round(x["v"], 6)) for x in g["dut_vals"]):
                bad["dut_vals"] += 1
    return n, dict(bad), unmatched


def main():
    tmp = Path(tempfile.mkdtemp(prefix="qa_vpar_"))
    base = tmp / "synth.csv"
    qa_padb.make_synthetic_csv(base)
    df = pd.read_csv(base, dtype=str)
    parts = []
    for site in ("SR", "AMC"):
        d = df.copy()
        d["Group"] = d["Group"] + f"  Site: {site}"
        parts.append(d)
    csv = tmp / "_cmp.csv"
    pd.concat(parts, ignore_index=True).to_csv(csv, index=False)
    res = tmp / "res"
    with redirect_stdout(io.StringIO()):
        padb_v2.generate_report(csv, {"views": ["stat_summary"], "publish_to": "", "export_parquet": True,
                                      "auto_bands": False}, res)
    pq = next(res.glob("*.parquet"))     # the sidecar the build wrote, with its recorded settings beside it
    std = stat_data(next(res.glob("*_stat_summary.html")).read_text(encoding="utf-8"))

    with redirect_stdout(io.StringIO()):
        V.DS = V.DataSet(pq)
    V.DS.bands = []
    V._band_cache.clear()
    lo, hi = V.DS.x_min, V.DS.x_max
    mid = lo + (hi - lo) * 0.35
    cl = V.app.test_client()
    with redirect_stdout(io.StringIO()):
        r = cl.get("/view?view=stat_summary&flo=%r&fhi=%r&full=0" % (mid, hi))
    vw = stat_data(r.get_data(as_text=True))
    grp = V.DS.band_table(mid, hi, None).to_pandas()["Group"]
    vkeys_all = set()
    for c in vw:
        vkeys_all |= set(parse_cond(c["condition"]))
    seen_vals = defaultdict(set)
    for g in grp:
        for k, v in parse_cond(g).items():
            seen_vals[k].add(v)
    consts = {k: next(iter(v)) for k, v in seen_vals.items() if len(v) == 1 and k not in vkeys_all}
    n, bad, unmatched = compare(std, vw, consts)
    check("PAR-NUM: the viewer slice has data and every viewer condition matches exactly one standard condition",
          n >= 8 and unmatched == 0, (n, unmatched, len(vw), len(std)))
    check("PAR-NUM: every statistic and every unit value equals the standard page's", bad == {}, bad)
    vw2 = copy.deepcopy(vw)
    vw2[0]["freq_stats"][0]["mean"] += 0.01
    vw2[-1]["freq_stats"][-1]["dut_vals"][0]["v"] += 0.5
    bad2 = compare(std, vw2, consts)[1]
    check("PAR-NUM teeth: a changed mean and a changed unit value are both caught",
          bad2.get("mean") == 1 and bad2.get("dut_vals") == 1, bad2)

    # PAR-STALE
    src = tmp / "src.parquet"
    src.write_bytes(b"A" * 1000)
    dest = tmp / "dest"
    dest.mkdir()
    d1 = dest / "src.parquet"
    d1.write_bytes(b"old stale copy")
    how = padb_v2._place_parquet(src, d1)
    check("PAR-STALE: a different file already there is replaced by the source",
          d1.read_bytes() == src.read_bytes() and "refreshed" in how, how)
    check("PAR-STALE: an identical copy is left alone ('already there')", padb_v2._place_parquet(src, d1) == "already there")
    check("PAR-STALE: the source itself is never touched",
          padb_v2._place_parquet(src, src) == "already there" and src.read_bytes() == b"A" * 1000)
    out = tmp / "out"
    out.mkdir()
    (out / pq.name).write_bytes(b"stale")
    padb_v2._maybe_export_parquet({}, pq, out, df=pd.DataFrame({"a": [1, 2]}))
    check("PAR-STALE: _maybe_export_parquet refreshes a stale copy even for small data",
          (out / pq.name).read_bytes() == pq.read_bytes())
    padb_v2._maybe_export_parquet({"export_parquet": False}, pq, out, df=pd.DataFrame({"a": [1]}))
    check("PAR-STALE: export_parquet:false removes the copy (no stale viewer link); the source stays",
          not (out / pq.name).exists() and pq.exists())
    out2 = tmp / "out2"
    out2.mkdir()
    padb_v2._maybe_export_parquet({}, pq, out2, df=pd.DataFrame({"a": [1]}))
    check("PAR-STALE: small data with no copy and no setting still gets none (unchanged behaviour)",
          not list(out2.glob("*.parquet")))

    out3 = tmp / "out3"
    out3.mkdir()
    (out3 / pq.name).write_bytes(b"stale")
    with redirect_stdout(io.StringIO()):
        padb_v2._viewer_only(pq, {}, out3, "too big", "p")
    check("PAR-STALE: the viewer-only (too big) path refreshes a stale copy too", (out3 / pq.name).read_bytes() == pq.read_bytes())

    # PAR-SITE
    sidecar = pq.parent / padb_v2.VIEWER_JOB_FILE
    seen = {}
    real = padb_v2.generate_report

    def spy(c, cfg, o):
        seen["primary_site"] = cfg.get("primary_site", "<none>")
        return real(c, cfg, o)

    padb_v2.generate_report = spy
    try:
        sidecar.write_text(json.dumps({"version": 1, "settings": {}}), encoding="utf-8")
        V._band_cache.clear()
        with redirect_stdout(io.StringIO()):
            V._render_view_band("stat_summary", mid, hi)
        check("PAR-SITE: a recorded build that named no reference site gives the plot none", seen["primary_site"] == "<none>", seen)
        sidecar.write_text(json.dumps({"version": 1, "settings": {"primary_site": "AMC"}}), encoding="utf-8")
        V._band_cache.clear()
        with redirect_stdout(io.StringIO()):
            V._render_view_band("stat_summary", mid, hi)
        check("PAR-SITE: a recorded reference site is used", seen["primary_site"] == "AMC", seen)
        sidecar.unlink()
        V._band_cache.clear()
        with redirect_stdout(io.StringIO()):
            V._render_view_band("stat_summary", mid, hi)
        check("PAR-SITE: no record at all keeps the old first-site default", seen["primary_site"] == V.DS.sites[0], seen)
    finally:
        padb_v2.generate_report = real

    print("\n%d passed, %d failed" % (_P, _F))
    sys.exit(1 if _F else 0)


if __name__ == "__main__":
    main()
