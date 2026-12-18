"""qa_gate_tiers.py -- QA for the split gate (fast tier blocks a ship, full tier runs overnight) and the ship check.

  GT-SEL      fast_selection: runs every non-slow suite, plus a slow suite only when a changed file maps to it; an UNMAPPED changed
              file runs everything; deferred = exactly the slow suites nothing maps to
  GT-CLASS    classify / save / load round-trip; the threshold decides; a missing or corrupt tiers file means "nothing is slow"
  GT-NAMES    every suite named slow in qa/gate_tiers.json exists (a renamed suite cannot silently fall out of the overnight tier)
  GT-FP       the tree fingerprint changes on a tracked edit, a new untracked file and an untracked content edit; ignored files do not
  GT-LEDGER   record / latest round-trip, history is capped, a corrupt ledger reads as empty
  GT-SHIP     ship_check verdict matrix: no gate run, gate run on another tree, RED, overnight RED (accepted or not), stale overnight
  GT-WIRE     `qa_selfcheck --tier fast` really defers the slow suites; --only validates names; a partial run refuses --update-baseline

Run:  py qa/qa_gate_tiers.py        (exit 1 on FAIL)
"""
import contextlib
import io
import json
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

QA = Path(__file__).resolve().parent
HERE = QA.parent
sys.path.insert(0, str(QA))

import gate_ledger as L  # noqa: E402
import gate_tiers as T  # noqa: E402
import ship_check as SC  # noqa: E402

_PASS, _FAIL = [], []


def check(name, ok, detail=None):
    (_PASS if ok else _FAIL).append(name)
    print(("  PASS  " if ok else "  FAIL  ") + name + ("" if ok else "   -> %r" % (detail,)))


def _git(cwd, *a):
    return subprocess.run(["git", *a], cwd=str(cwd), capture_output=True, text=True, check=True).stdout


def _repo(tmp):
    r = Path(tmp) / "repo"
    r.mkdir()
    _git(r, "init", "-q")
    _git(r, "config", "user.email", "t@t")
    _git(r, "config", "user.name", "t")
    (r / "a.py").write_text("print(1)\n")
    (r / ".gitignore").write_text("ignored.txt\n")
    _git(r, "add", "-A")
    _git(r, "commit", "-q", "-m", "init")
    return r


def main():
    # ---- GT-SEL ----------------------------------------------------------------------------------------------
    names = ["s_fast1", "s_fast2", "s_slow1", "s_slow2"]
    tiers = {"threshold_s": 90, "slow": ["s_slow1", "s_slow2"], "measured": {}}

    def plan_for(mapping, unmapped=()):
        return lambda changed, extra: ([n for n in names if any(n in mapping.get(f, []) for f in changed)], [f for f in changed if f in unmapped], [])

    run, deferred, why = T.fast_selection(["x.py"], names, plan_for({"x.py": ["s_fast1"]}), tiers)
    check("GT-SEL: a change mapping to a fast suite runs both fast suites and defers both slow ones",
          run == ["s_fast1", "s_fast2"] and deferred == ["s_slow1", "s_slow2"], (run, deferred))
    run, deferred, why = T.fast_selection(["y.py"], names, plan_for({"y.py": ["s_slow2"]}), tiers)
    check("GT-SEL: a change mapping to a slow suite runs that slow suite (and only it)",
          run == ["s_fast1", "s_fast2", "s_slow2"] and deferred == ["s_slow1"], (run, deferred))
    run, deferred, why = T.fast_selection(["z.py"], names, plan_for({}, unmapped=["z.py"]), tiers)
    check("GT-SEL: an UNMAPPED changed file runs everything and says why",
          run == names and deferred == [] and "z.py" in why, (run, deferred, why))
    run, deferred, why = T.fast_selection([], names, plan_for({}), tiers)
    check("GT-SEL: no change = the fast suites only", run == ["s_fast1", "s_fast2"] and deferred == ["s_slow1", "s_slow2"], (run, deferred))
    run, deferred, why = T.fast_selection(["x.py"], names, plan_for({"x.py": ["s_fast1"]}), {"threshold_s": 90, "slow": [], "measured": {}})
    check("GT-SEL: nothing classed slow = nothing deferred", run == names and deferred == [], (run, deferred))

    # ---- GT-CLASS --------------------------------------------------------------------------------------------
    check("GT-CLASS: only suites above the threshold are slow",
          T.classify({"a": 10, "b": 90, "c": 90.1, "d": None, "e": 300}, 90) == ["c", "e"])
    with tempfile.TemporaryDirectory() as tmp:
        p = Path(tmp) / "tiers.json"
        saved = T.save({"a": 5.04, "b": 200.0}, 60, p)
        os.environ["PADB_GATE_TIERS"] = str(p)
        try:
            got = T.load()
            check("GT-CLASS: save then load round-trips (slow, threshold, rounded measurements)",
                  got["slow"] == ["b"] and got["threshold_s"] == 60 and got["measured"] == {"a": 5.0, "b": 200.0}, got)
            p.write_text("{not json")
            check("GT-CLASS: a corrupt tiers file means nothing is slow (the full set runs, never less)", T.load()["slow"] == [])
            p.unlink()
            check("GT-CLASS: a missing tiers file means nothing is slow", T.load()["slow"] == [])
        finally:
            os.environ.pop("PADB_GATE_TIERS", None)

    # ---- GT-NAMES --------------------------------------------------------------------------------------------
    import qa_changed
    real = {s["name"] for s in qa_changed._all_specs()}
    slow = T.load()["slow"]
    check("GT-NAMES: every slow suite in qa/gate_tiers.json is a real suite", all(n in real for n in slow), [n for n in slow if n not in real])

    with tempfile.TemporaryDirectory() as tmp:
        repo = _repo(tmp)
        fp0 = L.fingerprint(repo)
        check("GT-FP: a clean tree is not dirty", fp0["dirty"] is False and len(fp0["head"]) == 40, fp0)
        check("GT-FP: the fingerprint is stable when nothing changes", L.fingerprint(repo)["tree"] == fp0["tree"])
        (repo / "a.py").write_text("print(2)\n")
        fp1 = L.fingerprint(repo)
        check("GT-FP: a tracked edit changes the fingerprint", fp1["tree"] != fp0["tree"] and fp1["dirty"], fp1)
        (repo / "b.py").write_text("x=1\n")
        fp2 = L.fingerprint(repo)
        check("GT-FP: a new untracked file changes it", fp2["tree"] != fp1["tree"], fp2)
        (repo / "b.py").write_text("x=2\n")
        fp3 = L.fingerprint(repo)
        check("GT-FP: editing an untracked file changes it", fp3["tree"] != fp2["tree"], fp3)
        (repo / "ignored.txt").write_text("noise\n")
        check("GT-FP: an ignored file does not change it", L.fingerprint(repo)["tree"] == fp3["tree"])
        (repo / "a.py").write_text("print(1)\n")
        (repo / "b.py").unlink()
        (repo / "ignored.txt").unlink()
        check("GT-FP: undoing every edit returns to the clean fingerprint", L.fingerprint(repo)["tree"] == fp0["tree"])

        # ---- GT-LEDGER ---------------------------------------------------------------------------------------
        os.environ["PADB_GATE_LEDGER"] = str(Path(tmp) / "ledger.json")
        try:
            check("GT-LEDGER: no ledger = nothing recorded", L.latest("selfcheck-fast") is None)
            e = L.record("selfcheck-fast", "GREEN", {"run": 3}, cwd=repo)
            got = L.latest("selfcheck-fast")
            check("GT-LEDGER: record then latest round-trips", got and got["verdict"] == "GREEN" and got["tree"] == fp0["tree"] and got["detail"] == {"run": 3}, got)
            check("GT-LEDGER: kinds are kept apart", L.latest("known_good") is None)
            for i in range(L.HISTORY_MAX + 5):
                L.record("selfcheck-full", "GREEN", {"i": i}, cwd=repo)
            hist = json.loads(Path(os.environ["PADB_GATE_LEDGER"]).read_text())["history"]
            check("GT-LEDGER: the history is capped", len(hist) == L.HISTORY_MAX, len(hist))
            Path(os.environ["PADB_GATE_LEDGER"]).write_text("{broken")
            check("GT-LEDGER: a corrupt ledger reads as empty (and the next record repairs it)",
                  L.latest("selfcheck-full") is None and L.record("known_good", "GREEN", {}, cwd=repo) and L.latest("known_good") is not None)

            # ---- GT-SHIP -------------------------------------------------------------------------------------
            Path(os.environ["PADB_GATE_LEDGER"]).unlink()

            def ship(**kw):
                ok, lines = SC.check(cwd=repo, **kw)
                return ok, "\n".join(lines)

            ok, txt = ship()
            check("GT-SHIP: nothing recorded = not ready", not ok and "FAST        NOT READY" in txt and "KNOWN_GOOD  NOT READY" in txt, txt)
            L.record("selfcheck-fast", "GREEN", {"run": 70, "deferred": 5}, cwd=repo)
            L.record("known_good", "GREEN", {"summary": "10 same"}, cwd=repo)
            ok, txt = ship()
            check("GT-SHIP: fast + known_good green on this tree, no overnight ever = ship, with a WARNING about the slow suites",
                  ok and "OVERNIGHT   WARNING" in txt and "SHIP: YES" in txt, txt)
            L.record("selfcheck-full", "GREEN", {}, cwd=repo)
            ok, txt = ship()
            check("GT-SHIP: a green overnight at this commit shows ok", ok and "OVERNIGHT   ok" in txt and "at the current commit" in txt, txt)
            (repo / "a.py").write_text("print(3)\n")
            ok, txt = ship()
            check("GT-SHIP: an edit AFTER the gate ran = not ready (stale green)", not ok and "DIFFERENT tree" in txt, txt)
            L.record("selfcheck-fast", "RED", {}, cwd=repo)
            L.record("known_good", "GREEN", {"summary": "ok"}, cwd=repo)
            ok, txt = ship()
            check("GT-SHIP: a RED fast gate on this tree = not ready", not ok and "RED on this tree" in txt, txt)
            L.record("selfcheck-fast", "GREEN", {}, cwd=repo)
            L.record("known_good", "RED", {"summary": "2 different"}, cwd=repo)
            ok, txt = ship()
            check("GT-SHIP: a RED known_good = not ready", not ok and "KNOWN_GOOD  NOT READY" in txt, txt)
            L.record("known_good", "GREEN", {"summary": "ok"}, cwd=repo)
            L.record("selfcheck-full", "RED", {"regressed": ["qa_x"]}, cwd=repo)
            d = json.loads(Path(os.environ["PADB_GATE_LEDGER"]).read_text())
            d["latest"]["selfcheck-full"]["tree"] = "an-earlier-tree"     # the overnight run was on last night's tree, not this one
            Path(os.environ["PADB_GATE_LEDGER"]).write_text(json.dumps(d))
            ok, txt = ship()
            check("GT-SHIP: a RED overnight = not ready and names the suite", not ok and "qa_x" in txt and "NOT READY -- the last full run" in txt, txt)
            ok, txt = ship(accept_overnight_red=True)
            check("GT-SHIP: --accept-overnight-red lets it ship and says 'accepted'", ok and "accepted" in txt, txt)
            # a stale overnight is a warning, not a failure
            d = json.loads(Path(os.environ["PADB_GATE_LEDGER"]).read_text())
            d["latest"]["selfcheck-full"]["verdict"] = "GREEN"
            d["latest"]["selfcheck-full"]["at"] = time.time() - 5 * 86400
            Path(os.environ["PADB_GATE_LEDGER"]).write_text(json.dumps(d))
            ok, txt = ship()
            check("GT-SHIP: an overnight older than the limit is a WARNING and still ships", ok and "OVERNIGHT   WARNING" in txt, txt)
        finally:
            os.environ.pop("PADB_GATE_LEDGER", None)

    # ---- GT-WIRE ---------------------------------------------------------------------------------------------
    import qa_selfcheck as S
    with tempfile.TemporaryDirectory() as tmp:
        tj = Path(tmp) / "tiers.json"
        tj.write_text(json.dumps({"threshold_s": 1, "slow": ["qa_regressions", "qa_bigdata"], "measured": {}}))
        os.environ["PADB_GATE_TIERS"] = str(tj)
        real_cf = qa_changed.changed_files
        qa_changed.changed_files = lambda since: ["padb_sentinel.py"]
        try:
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf), contextlib.suppress(SystemExit):
                S.main(["--tier", "fast", "--plan"])
            out = buf.getvalue()
            check("GT-WIRE: --tier fast --plan defers the slow suites no changed file maps to",
                  "deferred (2): qa_regressions, qa_bigdata" in out.replace("qa_bigdata, qa_regressions", "qa_regressions, qa_bigdata") or
                  ("deferred (2)" in out and "qa_regressions" in out.split("deferred")[1] and "qa_bigdata" in out.split("deferred")[1]), out[-400:])
            check("GT-WIRE: the run list excludes the deferred suites", "qa_regressions" not in out.split("runs (")[1].split("deferred")[0], out[-300:])
            qa_changed.changed_files = lambda since: ["a_file_no_rule_knows.xyz"]
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf), contextlib.suppress(SystemExit):
                S.main(["--tier", "fast", "--plan"])
            check("GT-WIRE: an unmapped changed file defers nothing", "deferred (0)" in buf.getvalue(), buf.getvalue()[-300:])
        finally:
            qa_changed.changed_files = real_cf
            os.environ.pop("PADB_GATE_TIERS", None)
            S._SELECT = None
    rc_only = subprocess.run([sys.executable, str(QA / "qa_selfcheck.py"), "--only", "qa_no_such_suite"], cwd=str(HERE), capture_output=True, text=True).returncode
    check("GT-WIRE: --only with an unknown suite name exits 2", rc_only == 2, rc_only)
    r = subprocess.run([sys.executable, str(QA / "qa_selfcheck.py"), "--tier", "fast", "--update-baseline"], cwd=str(HERE), capture_output=True, text=True)
    check("GT-WIRE: a partial run refuses --update-baseline (exit 2, nothing written)", r.returncode == 2 and "refusing" in r.stdout, (r.returncode, r.stdout[-200:]))

    print("\nPASS=%d FAIL=%d" % (len(_PASS), len(_FAIL)))
    sys.exit(1 if _FAIL else 0)


if __name__ == "__main__":
    main()
