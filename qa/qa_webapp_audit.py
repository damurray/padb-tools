r"""qa_webapp_audit.py -- the web app audit's own rules (fast, no browser; the audit itself is on demand and slow, see qa/webapp_audit.py).

  WA-ONDEMAND  the audit is in no gate suite list, no tier, no change-map target (it must never run by itself), and it reuses the master audit's
               gate guard (refused unless a GREEN gate record matches this exact tree)
  WA-REFUSE    main() refuses (exit 2) with no GREEN gate record and builds nothing
  WA-CLASS     the audit's own route classification (padb_r / padbloader / shared) equals padb_interface.source_of for EVERY route of the app,
               and every route is classified: a new route must be a decision
  WA-INV       the derived inventory finds the routes, the request fields (including those read by a helper) and the controls it should
  WA-CLAIMS    every route and request field the app has is claimed by a server case, and no case claims something that is not there
               (so a route or field added without an audit case fails the gate, not just the audit)
  WA-TEETH     the inventory check fires on a synthetic extra route, field and control (a check that cannot fail proves nothing)
  WA-SAFE      the sandbox: the extraction worker, taskkill, the scheduler and the launchers are replaced, the config and reference-data paths
               are redirected into the throwaway folder, and PADB-R.exe is never reachable
Run: py qa/qa_webapp_audit.py
"""
from __future__ import annotations

import os
import shutil
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE / "webapp"))
sys.path.insert(0, str(Path(__file__).resolve().parent))
PASS = FAIL = 0


def check(desc, cond, detail=""):
    global PASS, FAIL
    if cond:
        PASS += 1
        print("  PASS ", desc)
    else:
        FAIL += 1
        print("  FAIL ", desc, ("-- " + str(detail))[:500] if detail else "")


def main() -> int:
    import padb_interface as pi
    import webapp_audit as W
    import master_audit as M
    sb = W.Sandbox()
    try:
        # ---- WA-ONDEMAND
        sc = (Path(__file__).resolve().parent / "qa_selfcheck.py").read_text(encoding="utf-8")
        ch = (Path(__file__).resolve().parent / "qa_changed.py").read_text(encoding="utf-8")
        gt = (Path(__file__).resolve().parent / "gate_tiers.json").read_text(encoding="utf-8")
        check("WA-ONDEMAND the audit is no gate suite and in no tier or change-map target (its own rules, qa_webapp_audit, are)",
              '_suite("webapp_audit"' not in sc and '"webapp_audit"' not in ch and '"webapp_audit"' not in gt)
        check("WA-ONDEMAND it uses the master audit's guard (one definition of 'a GREEN gate on this exact tree')", W.master_audit is M)
        # ---- WA-REFUSE
        orig = M.guard
        M.guard = lambda: (False, "no GREEN gate (test)")
        made = []
        orig_init = W.Sandbox.__init__
        W.Sandbox.__init__ = lambda self: made.append(1)
        try:
            rc = W.main(["--passes", "inventory"])
        finally:
            M.guard = orig
            W.Sandbox.__init__ = orig_init
        check("WA-REFUSE without a GREEN gate main() exits 2 and builds no sandbox", rc == 2 and not made, (rc, made))
        # ---- WA-CLASS
        rules = sorted({r.rule for r in sb.web.app.url_map.iter_rules() if r.endpoint != "static"})
        wrong = [(r, W.classify(r), pi.source_of(re_path(r))) for r in rules
                 if W.classify(r) == "?" or {"padb_r": "padb_r", "padbloader": "padbloader", "shared": None}.get(W.classify(r)) != pi.source_of(re_path(r))]
        check("WA-CLASS every route is classified and the audit's classification equals padb_interface.source_of (%d routes)" % len(rules), not wrong, wrong)
        # ---- WA-INV
        inv = W.inventory(sb.web)
        need_routes = ["route:/api/execute-job POST", "route:/api/job-lists POST", "route:/api/refdata/<name> DELETE", "route:/api/watcher GET"]
        need_fields = ["field:/api/generate-job:module", "field:/api/assess-tool:alpha", "field:/api/assess-tool:pdf", "field:/api/generate-parquet-jobs:run_from",
                       "field:/api/assess-create:purpose", "field:/api/padbloader-files:limit", "field:/api/job-lists:new"]
        need_ctl = ["control:memSave", "control:runSelectedBtn", "control:toolRollBtn", "control:jobSetupApply", "control:interfaceMode"]
        check("WA-INV the routes are found", all(k in inv["routes"] for k in need_routes), [k for k in need_routes if k not in inv["routes"]])
        check("WA-INV the request fields are found, including those a helper reads", all(k in inv["fields"] for k in need_fields), [k for k in need_fields if k not in inv["fields"]])
        check("WA-INV the controls are found", all(k in inv["controls"] for k in need_ctl), [k for k in need_ctl if k not in inv["controls"]])
        check("WA-INV a response field that merely shares a name is not taken for a request field",
              "field:/api/padbloader-files:data_dir" not in inv["fields"] and "field:/api/memory-budget:source" not in inv["fields"] and "field:/api/watcher:entries" not in inv["fields"])
        # ---- WA-CLAIMS
        import webapp_audit_cases  # noqa: F401
        import webapp_audit_cases_intake  # noqa: F401
        missing = W.unclaimed(inv, set(), kinds=("routes", "fields"))
        check("WA-CLAIMS every route and request field of the app is claimed by a server case (%d routes, %d fields)" % (len(inv["routes"]), len(inv["fields"])), not missing, missing[:12])
        stale = [k for k in W.COVER if k not in inv["routes"] and k not in inv["fields"] and k not in inv["controls"]]
        check("WA-CLAIMS no case claims something that is not in the app", not stale, stale)
        # ---- WA-TEETH
        fake = {"routes": {**inv["routes"], "route:/api/brand-new GET": "x"}, "fields": {**inv["fields"], "field:/api/jobs:brand_new": "x"},
                "controls": {**inv["controls"], "control:brandNewBtn": "button"}}
        got = W.unclaimed(fake, set())
        check("WA-TEETH a route, a field and a control added without a case are all reported",
              {"route:/api/brand-new GET", "field:/api/jobs:brand_new", "control:brandNewBtn"} <= set(got), got[-6:])
        check("WA-TEETH a control the browser pass drove is claimed; one it did not is reported",
              "control:brandNewBtn" not in W.unclaimed(fake, {"brandNewBtn"}) and "control:brandNewBtn" in W.unclaimed(fake, set()))
        check("WA-TEETH a waiver silences exactly the item it names", "control:brandNewBtn" not in (lambda: (W.WAIVED.update({"control:brandNewBtn": "t"}), W.unclaimed(fake, set()))[1])()
              and "route:/api/brand-new GET" in W.unclaimed(fake, set()))
        W.WAIVED.pop("control:brandNewBtn", None)
        # ---- WA-SAFE
        import padb_web
        import padb_config
        check("WA-SAFE the extraction worker is replaced (PADB-R.exe cannot start)", padb_web._stream.__name__ == "fake_stream")
        check("WA-SAFE the process runner, scheduler and launchers are replaced",
              padb_web.subprocess.run.__name__ == "fake_run" and padb_web.create_task.__name__ == "<lambda>" and padb_web._launch_detached.__name__ == "<lambda>")
        check("WA-SAFE the config and reference-data files are redirected into the sandbox",
              Path(os.environ["PADB_CONFIG_PATH"]).parent == sb.root and Path(os.environ["PADB_REFDATA_PATH"]).parent == sb.root and padb_web.DATA_DIR == sb.data)
        check("WA-SAFE saving the config writes nothing real (save_config is stubbed)", padb_config.save_config({"x": 1}) is not None and sb.saved_config[-1] == {"x": 1})
    finally:
        shutil.rmtree(sb.root, ignore_errors=True)
    print("PASS=%d FAIL=%d" % (PASS, FAIL))
    return 1 if FAIL else 0


def re_path(rule: str) -> str:
    import re
    return re.sub(r"<[^>]+>", "x", rule)


if __name__ == "__main__":
    sys.exit(main())
