r"""qa_viewer_limits.py -- the viewer draws each distinct limit curve beside the data it belongs to.

Reported 2026-12-16 on a phase-noise parquet: the main plot drew ONE merged upper/lower line (the first limit in file order,
over the whole dataset) although the conditions carry 19 different limit curves, so most points sat under a line that was not
theirs. /api/limit_curves now returns, for the CURRENT filters and grouping, one curve per distinct (x, upper, lower) set with
the plotted groups it applies to, capped (the cap is reported, never silent), and says when a plotted group pools conditions
whose limits differ.

  LC-CURVES   by Site: two curves, each naming its own site, with exactly the limit values an independent pandas read gives
  LC-SHARED   two groups with the same limit share ONE curve (n_groups 2), the most-shared curve first
  LC-FILTER   filtering to one site leaves only that site's curve
  LC-CAP      more curves than the cap: `hidden` says how many, `shown` + `hidden` == `n_curves`
  LC-MIXED    grouping coarser than the limit (by nothing) reports `mixed` > 0 instead of silently drawing the first limit
  LC-PAGE     the main page's script draws from /api/limit_curves and tells the user about hidden / pooled curves

HTTP level (no browser).    py qa/qa_viewer_limits.py
"""
import json
import subprocess
import sys
import tempfile
import time
import urllib.parse
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent.parent
_PASS, _FAIL = [], []


def check(desc, cond, detail=""):
    (_PASS if cond else _FAIL).append(desc)
    print("  %s  %s%s" % ("PASS" if cond else "FAIL", desc, "" if cond else "   -> %s" % (repr(detail)[:260],)))


def make_fixture(d: Path, n_extra_sites=0, tangled=False):
    import pandas as pd
    rows = []
    # site -> {x: limit}.  A and C share a curve; B differs; plus optional extra sites each with their own curve.
    lim = {"A": {1.0: -50.0, 10.0: -50.0, 100.0: -50.0}, "C": {1.0: -50.0, 10.0: -50.0, 100.0: -50.0},
           "B": {1.0: -55.0, 10.0: -60.0, 100.0: -65.0}}
    for i in range(n_extra_sites):
        lim["X%02d" % i] = {1.0: -40.0 - i, 10.0: -41.0 - i, 100.0: -42.0 - i}
    unc = {"A": 1.0, "C": 1.0, "B": 2.0}
    if tangled:   # a curve whose conditions are (A, M1) and (B, M2): no per-dimension filter can select exactly those
        lim = {"A": {"M1": -50.0, "M2": -45.0}, "B": {"M1": -45.0, "M2": -50.0}}
        unc = {"A": 1.0, "B": 1.0}
    for site, curve in lim.items():
        for mode in ("M1", "M2"):
            for ser in ("US1", "US2"):
                pts = {1.0: curve[mode], 10.0: curve[mode], 100.0: curve[mode]} if tangled else curve
                for x, lv in pts.items():
                    for rep in range(3):
                        u = unc.get(site, 1.0)
                        rows.append({"Group": "Site: %s  Mode: %s  Serial Number: %s" % (site, mode, ser),
                                     "Frequency Offset (Hz)": x, "Phase Noise (dBc/Hz)": lv - 20 - rep,
                                     "Upper Limit": lv, "Upper Spec": lv + u, "Upper Uncertainty": u, "Test Step": "Room"})
    df = pd.DataFrame(rows)
    df.to_parquet(d / "fixture.parquet")
    return lim, df


def get(base, path):
    return json.loads(urllib.request.urlopen(base + path, timeout=60).read().decode("utf-8"))


def browser_tier(base):
    """Real browser: choose Segment step = Limit curves, Auto on, press Next -- the filters become the curve's conditions."""
    try:
        from playwright.sync_api import sync_playwright
    except Exception:  # noqa: BLE001
        print("  [ENV] Playwright is not installed: the browser tier (LC-UI) is skipped (environment, not a failure)")
        return
    try:
        pw = sync_playwright().start()
        b = pw.chromium.launch()
    except Exception as exc:  # noqa: BLE001
        print("  [ENV] no browser could be launched (%s): the browser tier (LC-UI) is skipped (environment, not a failure)" % str(exc)[:100])
        return
    try:
        if True:
            pg = b.new_page(viewport={"width": 1400, "height": 900})
            errs = []
            pg.on("pageerror", lambda e: errs.append(str(e)))
            pg.goto(base + "/", timeout=120000)
            pg.wait_for_selector("#plot .main-svg", timeout=120000)
            pg.evaluate("localStorage.clear()")
            pg.select_option("#segbasis", "limit")
            pg.wait_for_function("document.getElementById('seginfo').textContent.indexOf('limit curve')>=0", timeout=60000)
            sites_now = pg.evaluate("[...document.querySelectorAll('.sitechk:checked')].map(c=>c.value)")
            pg.check("#segauto")
            pg.evaluate("_segStep(1)")
            pg.wait_for_function("document.getElementById('seginfo').textContent.indexOf('exactly')>=0", timeout=60000)
            pg.wait_for_timeout(1500)
            first = pg.evaluate("({sites:[...document.querySelectorAll('.sitechk:checked')].map(c=>c.value), info:document.getElementById('seginfo').textContent})")
            pg.evaluate("_segStep(1)")
            pg.wait_for_timeout(2500)
            second = pg.evaluate("({sites:[...document.querySelectorAll('.sitechk:checked')].map(c=>c.value), info:document.getElementById('seginfo').textContent})")
            ntr = pg.evaluate("(document.getElementById('plot').data||[]).filter(t=>/limit/i.test(t.name||'')).length")
            pg.uncheck("#segauto")
            pg.evaluate("applySpecToUI({lo:META.x_min,hi:META.x_max})")
            pg.wait_for_timeout(1500)
            pg.evaluate("_segStep(1)")
            pg.wait_for_timeout(2500)
            off = pg.evaluate("({sites:[...document.querySelectorAll('.sitechk:checked')].map(c=>c.value), info:document.getElementById('seginfo').textContent})")
        check("LC-UI: before stepping all sites are on (%s)" % sites_now, sorted(sites_now) == ["A", "B", "C"], sites_now)
        sets = sorted([sorted(first["sites"]), sorted(second["sites"])])
        check("LC-UI: with Auto on, Next sets the Site filter to exactly the sites of each curve (A+C, then B)",
              sets == [["A", "C"], ["B"]], (first, second))
        check("LC-UI: the step line says the filters select exactly those conditions", "exactly" in first["info"], first["info"])
        check("LC-UI: the plot draws the curve's limit line", ntr >= 1, ntr)
        check("LC-UI: with Auto OFF stepping leaves the filters alone and says so",
              sorted(off["sites"]) == ["A", "B", "C"] and "Auto is off" in off["info"], off)
        check("LC-UI: no page errors", not errs, errs[:2])
    except Exception as exc:  # noqa: BLE001
        check("LC-UI: the browser steps ran without error", False, str(exc)[:200])
    finally:
        try:
            b.close()
            pw.stop()
        except Exception:  # noqa: BLE001
            pass


def browser_exact(base):
    """Real browser on the tangled fixture: Auto stepping shows the exact chip and the plot holds exactly that curve's rows."""
    try:
        from playwright.sync_api import sync_playwright
        pw = sync_playwright().start()
        b = pw.chromium.launch()
    except Exception as exc:  # noqa: BLE001
        print("  [ENV] no browser for the exact-filter tier (%s): skipped (environment, not a failure)" % str(exc)[:100])
        return
    try:
        pg = b.new_page(viewport={"width": 1400, "height": 900})
        errs = []
        pg.on("pageerror", lambda e: errs.append(str(e)))
        pg.goto(base + "/", timeout=120000)
        pg.wait_for_selector("#plot .main-svg", timeout=120000)
        pg.evaluate("localStorage.clear()")
        pg.select_option("#segbasis", "limit")
        pg.wait_for_function("document.getElementById('seginfo').textContent.indexOf('limit curve')>=0", timeout=60000)
        pg.check("#segauto")
        pg.evaluate("_segStep(1)")
        pg.wait_for_function("document.getElementById('seginfo').textContent.indexOf('exactly')>=0", timeout=60000)
        pg.wait_for_timeout(1500)
        on = pg.evaluate("({chip:document.getElementById('exactchip').textContent, shown:document.getElementById('exactchip').style.display,"
                         " keys:(_exactKeys||[]).length, spec:currentSpec(0,1000).keys||null})")
        n_on = pg.evaluate("fetch('/api/scatter?maxpts=50000&by=site&spec='+encodeURIComponent(JSON.stringify(currentSpec(0,1000)))).then(r=>r.json()).then(j=>j.n_total)")
        pg.evaluate("_clearExact(true)")
        pg.wait_for_timeout(1500)
        off = pg.evaluate("({shown:document.getElementById('exactchip').style.display, spec:currentSpec(0,1000).keys||null})")
        check("LC-EXACT-UI: Auto step shows the 'Exact: 2 conditions' chip and puts the keys in the one filter spec",
              on["shown"] != "none" and "Exact: 2" in on["chip"] and on["keys"] == 4 and len(on["spec"] or []) == 4, ascii(on))
        check("LC-EXACT-UI: with the chip on, the server count is exactly that curve's rows (36)", n_on == 36, n_on)
        check("LC-EXACT-UI: clicking x drops the chip and the keys", off["shown"] == "none" and off["spec"] is None, ascii(off))
        check("LC-EXACT-UI: no page errors", not errs, errs[:2])
    except Exception as exc:  # noqa: BLE001
        check("LC-EXACT-UI: the browser steps ran without error", False, str(exc)[:200])
    finally:
        try:
            b.close()
            pw.stop()
        except Exception:  # noqa: BLE001
            pass


def main() -> int:
    results = []
    for extra, tangled, port in ((0, False, 8797), (24, False, 8798), (0, True, 8794)):
        tmp = Path(tempfile.mkdtemp(prefix="qa_limits_"))
        lim, df = make_fixture(tmp, extra, tangled)
        srv = subprocess.Popen([sys.executable, str(HERE / "padb_viewer.py"), str(tmp), "--port", str(port), "--no-open"],
                               stdout=open(str(tmp / "server.log"), "w"), stderr=subprocess.STDOUT, cwd=str(HERE))
        base = "http://127.0.0.1:%d" % port
        try:
            for _ in range(120):
                try:
                    urllib.request.urlopen(base + "/api/meta", timeout=10).read()
                    break
                except Exception:  # noqa: BLE001
                    time.sleep(0.5)
            else:
                print("qa_viewer_limits: viewer did not start"); return 1
            if tangled:
                st = get(base, "/api/curve_steps?kind=limit")
                c50 = [c for c in st["curves"] if c["hi"] and c["hi"][0] == -50.0]
                check("LC-EXTRA: a curve on (A,M1)+(B,M2) cannot be selected exactly by per-dimension filters -> extra == 2, never claimed exact",
                      st["n_curves"] == 2 and bool(c50) and c50[0]["extra"] == 2 and c50[0]["n_conditions"] == 2, st)
                ks = c50[0].get("keys") if c50 else None
                check("LC-EXACT: the curve carries its exact list (2 conditions x 2 serials = 4 group keys, complete)",
                      bool(ks) and len(ks) == 4 and c50[0].get("keys_total") == 4, c50[0] if c50 else None)
                n_pd = int((df["Upper Limit"] == -50.0).sum())
                sc = get(base, "/api/scatter?maxpts=50000&by=site&spec=" + urllib.parse.quote(json.dumps({"lo": 0, "hi": 1000, "keys": ks})))
                check("LC-EXACT: filtering on keys selects exactly the rows of that curve (n equals an independent pandas count)",
                      sc["n_total"] == n_pd and n_pd > 0, (sc["n_total"], n_pd))
                sc0 = get(base, "/api/scatter?maxpts=50000&by=site&spec=" + urllib.parse.quote(json.dumps({"lo": 0, "hi": 1000})))
                check("LC-EXACT control: without keys the same window holds every row (keys are what narrow it)",
                      sc0["n_total"] == len(df) and sc0["n_total"] > sc["n_total"], (sc0["n_total"], len(df)))
                browser_exact(base)
            elif extra == 0:
                meta = get(base, "/api/meta")
                lc = get(base, "/api/limit_curves?by=site")
                sites = {}
                for cv in lc["curves"]:
                    sites[tuple(cv["groups"])] = cv
                check("LC-CURVES: by Site there are 2 curves (A+C share one, B has its own)", lc["n_curves"] == 2 and lc["hidden"] == 0, lc)
                cb = [cv for cv in lc["curves"] if cv["groups"] == ["B"]]
                ok = bool(cb) and cb[0]["x"] == [1.0, 10.0, 100.0] and cb[0]["hi"] == [-55.0, -60.0, -65.0]
                check("LC-CURVES: site B's curve carries exactly B's limits (independent of the code under test)", ok, cb)
                cs = [cv for cv in lc["curves"] if cv["n_groups"] == 2]
                check("LC-SHARED: A and C (same limit) are ONE curve naming both, listed first",
                      bool(cs) and sorted(cs[0]["groups"]) == ["A", "C"] and lc["curves"][0]["n_groups"] == 2, lc["curves"])
                # filter to one site -> only its curve.  Site ids come from meta.
                f1 = get(base, "/api/limit_curves?by=site&sites=B")
                check("LC-FILTER: filtering to site B leaves only B's curve", f1["n_curves"] == 1 and f1["curves"][0]["groups"] == ["B"], f1)
                mixed = get(base, "/api/limit_curves?by=serial")
                check("LC-MIXED: grouping by serial pools sites with different limits -> mixed > 0, never silent",
                      mixed["mixed"] > 0, mixed)
                fine = get(base, "/api/limit_curves?by=site")
                check("LC-MIXED control: grouping by site (finer than the limit) reports mixed == 0", fine["mixed"] == 0, fine)
                check("LC-KINDS: the data offers limit, spec and uncertainty curves", meta.get("curve_kinds") == ["limit", "spec", "unc"], meta.get("curve_kinds"))
                sp = get(base, "/api/limit_curves?by=site&kind=spec")
                spb = [cv for cv in sp["curves"] if cv["groups"] == ["B"]]
                spa = [cv for cv in sp["curves"] if cv["n_groups"] == 2]
                check("LC-SPEC: spec curves come from the Upper Spec column (B = limit + 2, A and C = limit + 1), not from the limit",
                      bool(spb) and spb[0]["hi"] == [-53.0, -58.0, -63.0] and bool(spa) and spa[0]["hi"] == [-49.0, -49.0, -49.0], sp)
                un = get(base, "/api/limit_curves?by=site&kind=unc")
                unb = [cv for cv in un["curves"] if cv["groups"] == ["B"]]
                check("LC-UNC: uncertainty curves come from the Upper Uncertainty column (B 2.0, A and C 1.0)",
                      bool(unb) and unb[0]["hi"] == [2.0, 2.0, 2.0] and any(cv["hi"] == [1.0, 1.0, 1.0] and cv["n_groups"] == 2 for cv in un["curves"]), un)
                st = get(base, "/api/curve_steps?kind=limit")
                two = [c for c in st["curves"] if c["filter"].get("sites") == ["A", "C"]]
                one = [c for c in st["curves"] if c["filter"].get("sites") == ["B"]]
                check("LC-STEPS: two steps (A+C, B), ordered by where they start; each filter names exactly its sites and includes no other condition",
                      st["n_curves"] == 2 and bool(two) and bool(one) and two[0]["extra"] == 0 and one[0]["extra"] == 0
                      and [c["lo_x"] for c in st["curves"]] == sorted(c["lo_x"] for c in st["curves"]), st)
                n_pd = int((df["Upper Limit"] == -55.0).sum() and ((df["Group"].str.contains("Site: B ")) ).sum())
                f_b = json.dumps({"lo": 0, "hi": 1000, "sites": one[0]["filter"]["sites"]}) if one else "{}"
                sc = get(base, "/api/scatter?maxpts=50000&by=site&spec=" + urllib.parse.quote(f_b))
                check("LC-STEPS: the step's filter selects exactly the rows that carry that curve (n equals an independent pandas count)",
                      sc["n_total"] == n_pd, (sc["n_total"], n_pd))
                ss = get(base, "/api/curve_steps?kind=spec")
                check("LC-STEPS: spec steps use the spec curves (B's spec starts at -53, not B's limit -55)",
                      any(c["hi"] and c["hi"][0] == -53.0 for c in ss["curves"]), ss)
                pg = urllib.request.urlopen(base + "/", timeout=60).read().decode("utf-8")
                browser_tier(base)
                check("LC-PAGE: the main page draws from /api/limit_curves and reports hidden and pooled curves",
                      "/api/limit_curves" in pg and "curves (" in pg and "pool different" in pg and "curve_steps" in pg, None)
            else:
                lc = get(base, "/api/limit_curves?by=site")
                check("LC-CAP: with 27 distinct curves only the cap are returned and the rest is counted as hidden",
                      lc["n_curves"] == 26 and lc["shown"] == lc["cap"] == 20 and lc["hidden"] == 6 and lc["shown"] + lc["hidden"] == lc["n_curves"], lc)
        finally:
            srv.terminate()
    print("\n%s\n  PASS: %d    FAIL: %d" % ("=" * 60, len(_PASS), len(_FAIL)))
    return 1 if _FAIL else 0


if __name__ == "__main__":
    sys.exit(main())
