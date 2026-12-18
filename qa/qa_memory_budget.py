"""qa_memory_budget.py -- QA for the memory-budget setting (padb_sizeguard.budget_gb / set_budget, padb_config.json `max_load_gb`).

A fixed budget in GB replaces "what is free" for the size guard, the streaming conversion and the viewer's DuckDB engine.
Order of precedence: environment variable PADB_MAX_LOAD_GB, then padb_config.json, else Auto.  Every test points the config at a
throw-away file (PADB_CONFIG_PATH / padb_config.CONFIG_PATH): the user's real padb_config.json is never touched.

  MB-PREC     env beats config beats Auto; an explicit env mapping (what the tests of the guard pass) ignores the config file
  MB-SET      set_budget saves, Auto clears, and numbers that cannot work (0.2, 'abc', nan, more than the machine's RAM) are refused
              with nothing written
  MB-GUARD    the size guard refuses a build that fits under Auto once a small budget is saved (config) or set (env), and the
              refusal names the budget, not the machine's free memory
  MB-ENGINE   the viewer's DuckDB engine really gets half the budget as its memory_limit, and changing the budget applies at once
  MB-STREAM   the streaming conversion's engine is sized from the budget
  MB-ROUTES   web app GET/POST /api/memory-budget (save, read back, refuse junk, env precedence noted, Auto clears)
  MB-VIEWER   the viewer's /api/memory-budget and its header link (real browser tier)
  MB-PAGE     the web page has the Memory budget panel and its script

Run:  py qa/qa_memory_budget.py        (exit 1 on FAIL)
"""
import json
import os
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(Path(__file__).resolve().parent))

_PASS: list = []
_FAIL: list = []


def check(desc, cond, detail=""):
    if cond:
        _PASS.append(desc)
        print("  PASS  " + desc)
    else:
        _FAIL.append(desc)
        print("  FAIL  " + desc + (" -- " + str(detail) if detail else ""))


def _cfg_cap(path: Path):
    try:
        return json.load(open(path, encoding="utf-8")).get("max_load_gb")
    except (OSError, ValueError):
        return "unreadable"


def main() -> int:
    tmp = Path(tempfile.mkdtemp(prefix="qa_membudget_"))
    cfg = tmp / "padb_config.json"
    os.environ.pop("PADB_MAX_LOAD_GB", None)
    os.environ.pop("PADB_STREAM_MEM_GB", None)
    os.environ["PADB_CONFIG_PATH"] = str(cfg)
    import padb_config
    padb_config.CONFIG_PATH = cfg                      # in case padb_config was imported before the env var was set
    import padb_settings
    padb_settings.CONFIG_PATH = cfg                    # the analysis layer's own reader (padb_sizeguard imports this, never padb_config)
    import padb_sizeguard as sg

    total_gb = (sg.memory_status()[0] or 32e9) / 1e9

    # ---- MB-PREC
    check("MB-PREC: no setting anywhere = Auto (None)", sg.budget_gb() is None and sg.budget_info()["source"] == "auto")
    sg.set_budget(8)
    check("MB-PREC: a saved budget is read back from the config (8 GB, source 'config')",
          sg.budget_gb() == 8.0 and sg.budget_info()["source"] == "config" and _cfg_cap(cfg) == 8.0, (sg.budget_gb(), _cfg_cap(cfg)))
    os.environ["PADB_MAX_LOAD_GB"] = "3"
    check("MB-PREC: the environment variable beats the config (3 GB, source 'env')",
          sg.budget_gb() == 3.0 and sg.budget_info()["source"] == "env", (sg.budget_gb(), sg.budget_info()))
    os.environ.pop("PADB_MAX_LOAD_GB")
    check("MB-PREC: an explicit env mapping ignores the config file (what the guard's own tests rely on)",
          sg.budget_gb({}) is None and sg.budget_gb({"PADB_MAX_LOAD_GB": "5"}) == 5.0)
    cfg.write_text("{ this is not json", encoding="utf-8")
    check("MB-PREC: a corrupt config file is Auto, never an exception", sg.budget_gb() is None)
    cfg.write_text(json.dumps({"max_load_gb": "junk"}), encoding="utf-8")
    check("MB-PREC: a junk value in the config is Auto", sg.budget_gb() is None)

    # ---- MB-SET
    cfg.write_text("{}", encoding="utf-8")
    sg.set_budget(12)
    sg.set_budget("auto")
    check("MB-SET: Auto clears the saved budget", sg.budget_gb() is None and _cfg_cap(cfg) is None, _cfg_cap(cfg))
    cfg.write_text(json.dumps({"publish_root": "X:\\keep"}), encoding="utf-8")
    sg.set_budget(6)
    d = json.load(open(cfg, encoding="utf-8"))
    check("MB-SET: saving the budget keeps the other settings in the file", d.get("publish_root") == "X:\\keep" and d.get("max_load_gb") == 6.0, d)
    before = cfg.read_text(encoding="utf-8")
    refused = []
    for bad in (0.2, 0, -4, "abc", float("nan"), total_gb + 50):
        try:
            sg.set_budget(bad)
            refused.append((bad, "accepted"))
        except ValueError:
            pass
    check("MB-SET: 0.2, 0, -4, 'abc', nan and more than the machine's RAM are all refused", not refused, refused)
    check("MB-SET: a refusal writes nothing", cfg.read_text(encoding="utf-8") == before)

    # ---- MB-GUARD
    import numpy as np
    import pandas as pd
    big = tmp / "rows.parquet"
    pd.DataFrame({"x": np.arange(100_000, dtype="float64"), "y": np.arange(100_000, dtype="float64")}).to_parquet(big)
    mem = (32e9, 30e9)
    auto = sg.assess(big, "analyze", mem=mem, env={})
    check("MB-GUARD: control -- under Auto (30 GB free) a 100,000-row build is fine", auto["ok"], auto["message"])
    sg.set_budget(1)
    cfgd = sg.assess(big, "analyze", mem=mem)
    check("MB-GUARD: with a saved 1 GB budget the same build is refused, and says the budget is what it was judged against",
          not cfgd["ok"] and cfgd["avail_gb"] == 1.0, (cfgd["level"], cfgd["avail_gb"]))
    sg.set_budget(None)
    envd = sg.assess(big, "analyze", mem=mem, env={"PADB_MAX_LOAD_GB": "1"})
    check("MB-GUARD: the environment variable does the same", not envd["ok"] and envd["avail_gb"] == 1.0, envd["level"])
    sg.set_budget(2)
    check("MB-GUARD: max_rows follows the budget (a smaller budget fits fewer rows)",
          sg.max_rows("analyze", mem=mem) < sg.max_rows("analyze", mem=mem, env={}), (sg.max_rows("analyze", mem=mem), sg.max_rows("analyze", mem=mem, env={})))
    sg.set_budget(None)

    # ---- MB-ENGINE
    check("MB-ENGINE: half the budget (never above a caller's own default)",
          sg.engine_limit_gb(None, {}) is None and sg.engine_limit_gb(None, {"PADB_MAX_LOAD_GB": "8"}) == 4.0
          and sg.engine_limit_gb(2.0, {"PADB_MAX_LOAD_GB": "8"}) == 2.0 and sg.engine_limit_gb(9.0, {"PADB_MAX_LOAD_GB": "8"}) == 4.0)
    from qa_viewer_limits import make_fixture
    fx = tmp / "fx"
    fx.mkdir()
    make_fixture(fx)
    from padb_core import Dataset

    def limit_of(ds):
        v = ds.con.execute("SELECT current_setting('memory_limit')").fetchone()[0]
        n, unit = str(v).split()
        return float(n) * {"B": 1, "KB": 1e3, "KiB": 1024, "MB": 1e6, "MiB": 2 ** 20, "GB": 1e9, "GiB": 2 ** 30, "TB": 1e12, "TiB": 2 ** 40}[unit]
    sg.set_budget(8)
    ds = Dataset(str(fx / "fixture.parquet"))
    lim8 = limit_of(ds)
    check("MB-ENGINE: the viewer's engine opens with half the 8 GB budget as its DuckDB memory limit (about 4 GB)",
          3.5e9 < lim8 < 4.6e9, lim8)
    sg.set_budget(4)
    ds.set_memory_budget()
    lim4 = limit_of(ds)
    check("MB-ENGINE: changing the budget applies to the open engine at once (about 2 GB)", 1.7e9 < lim4 < 2.3e9, lim4)
    sg.set_budget(None)
    ds.set_memory_budget()
    limauto = limit_of(ds)
    check("MB-ENGINE: Auto puts the engine back to DuckDB's own default (larger than either budget)", limauto > lim8, (limauto, lim8))

    # ---- MB-STREAM
    import padb_loader_stream as st
    from qa_loader_adapter import make_padbloader_parquet
    plp = make_padbloader_parquet(tmp / "padbloader_x.parquet")
    sg.set_budget(20)
    s20 = st._Src(str(plp))
    sg.set_budget(2)
    s2 = st._Src(str(plp))
    sg.set_budget(None)
    check("MB-STREAM: the streaming engine is sized from the budget (20 GB budget -> 6.0 GB cap, 2 GB budget -> 1.5 GB floor)",
          s20.mem_gb == 6.0 and s2.mem_gb == 1.5, (s20.mem_gb, s2.mem_gb))
    for s in (s20, s2):
        s.close()

    # ---- MB-ROUTES (web app)
    sys.path.insert(0, str(HERE / "webapp"))
    import padb_web
    c = padb_web.app.test_client()
    r = c.get("/api/memory-budget")
    j = r.get_json()
    check("MB-ROUTES: GET reports Auto, the machine's memory and the limits", r.status_code == 200 and j["source"] == "auto"
          and j["gb"] is None and j["total_gb"] and j["min_gb"] == 1.0, j)
    r = c.post("/api/memory-budget", json={"gb": 7})
    j = r.get_json()
    check("MB-ROUTES: POST saves it (config file holds 7.0) and reads back", r.status_code == 200 and j["gb"] == 7.0 and j["source"] == "config"
          and _cfg_cap(cfg) == 7.0 and c.get("/api/memory-budget").get_json()["gb"] == 7.0, (r.status_code, j))
    r = c.post("/api/memory-budget", json={"gb": 0.2})
    check("MB-ROUTES: a budget that cannot work is a 400 with the reason, and the saved one is untouched",
          r.status_code == 400 and "at least" in r.get_json()["error"] and _cfg_cap(cfg) == 7.0, (r.status_code, r.get_json()))
    os.environ["PADB_MAX_LOAD_GB"] = "3"
    r = c.post("/api/memory-budget", json={"gb": 9})
    j = r.get_json()
    check("MB-ROUTES: with the environment variable set, the answer says it takes precedence", "PADB_MAX_LOAD_GB" in (j.get("note") or "")
          and j["source"] == "env" and j["gb"] == 3.0, j)
    os.environ.pop("PADB_MAX_LOAD_GB")
    r = c.post("/api/memory-budget", json={"gb": None})
    check("MB-ROUTES: POST null returns to Auto", r.status_code == 200 and r.get_json()["source"] == "auto" and _cfg_cap(cfg) is None, r.get_json())

    # ---- MB-PAGE
    html = (HERE / "webapp" / "templates" / "index.html").read_text(encoding="utf-8")
    js = (HERE / "webapp" / "static" / "app.js").read_text(encoding="utf-8")
    check("MB-PAGE: the web page has the Memory budget panel and its script",
          'id="memoryPanel"' in html and 'id="memGb"' in html and "/api/memory-budget" in js and "loadMemoryBudget()" in js)

    # ---- MB-VIEWER (a real viewer process; its config is the throw-away one through PADB_CONFIG_PATH)
    port = 8793
    env = dict(os.environ)
    env["PADB_CONFIG_PATH"] = str(cfg)
    srv = subprocess.Popen([sys.executable, str(HERE / "padb_viewer.py"), str(fx), "--port", str(port), "--no-open"],
                           stdout=open(str(tmp / "viewer.log"), "w"), stderr=subprocess.STDOUT, cwd=str(HERE), env=env)
    base = "http://127.0.0.1:%d" % port
    try:
        for _ in range(240):
            try:
                urllib.request.urlopen(base + "/api/meta", timeout=10).read()
                break
            except Exception:  # noqa: BLE001
                time.sleep(0.5)
        else:
            check("MB-VIEWER: the viewer started", False, "no answer")
            raise SystemExit
        def post(gb):
            rq = urllib.request.Request(base + "/api/memory-budget", data=json.dumps({"gb": gb}).encode(), headers={"Content-Type": "application/json"})
            try:
                return json.loads(urllib.request.urlopen(rq, timeout=30).read())
            except urllib.error.HTTPError as exc:
                return json.loads(exc.read())
        got = post(6)
        check("MB-VIEWER: POST saves the budget and applies half of it to the running engine (3 GB)",
              got.get("ok") and got["gb"] == 6.0 and got.get("engine_limit_gb") == 3.0 and _cfg_cap(cfg) == 6.0, got)
        bad = post(0.2)
        check("MB-VIEWER: a budget that cannot work is refused with the reason", bad.get("ok") is False and "at least" in bad.get("error", ""), bad)
        try:
            from playwright.sync_api import sync_playwright
            pw = sync_playwright().start()
            b = pw.chromium.launch()
        except Exception as exc:  # noqa: BLE001
            print("  [ENV] no browser for the viewer link check (%s): skipped (environment, not a failure)" % str(exc)[:90])
        else:
            try:
                pg = b.new_page(viewport={"width": 1400, "height": 900})
                errs = []
                pg.on("pageerror", lambda e: errs.append(str(e)))
                pg.on("dialog", lambda d: d.accept("5"))
                pg.goto(base + "/", timeout=120000)
                pg.wait_for_function("document.getElementById('memlink').textContent.indexOf('Memory:')===0", timeout=60000)
                shown0 = pg.evaluate("document.getElementById('memlink').textContent")
                pg.click("#memlink")
                pg.wait_for_function("document.getElementById('memlink').textContent.indexOf('Memory: 5 GB')===0", timeout=60000)
                check("MB-VIEWER: the header link shows the saved budget (6 GB), and clicking it sets a new one (5 GB, saved)",
                      "6 GB" in shown0 and _cfg_cap(cfg) == 5.0 and not errs, (shown0, _cfg_cap(cfg), errs[:2]))
            except Exception as exc:  # noqa: BLE001
                check("MB-VIEWER: the header link works in a real browser", False, str(exc)[:200])
            finally:
                b.close()
                pw.stop()
    except SystemExit:
        pass
    finally:
        srv.terminate()

    print("\n%s\n  PASS: %d    FAIL: %d" % ("=" * 60, len(_PASS), len(_FAIL)))
    return 1 if _FAIL else 0


if __name__ == "__main__":
    sys.exit(main())
