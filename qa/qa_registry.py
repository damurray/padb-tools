"""qa_registry -- the QA suites cannot be silently left out.

A new qa/qa_*.py used to run only if someone remembered to register it in three places (qa_selfcheck.py's suite list, qa_baseline.json,
qa_changed.py's map). Forget one and the suite simply never ran. This meta-suite fails when:
  R1  a qa/qa_*.py is neither a registered suite nor on NOT_SUITES (a tool / browser tier, each with its reason);
  R2  a registered suite has no baseline entry, or the baseline names a suite that is not registered;
  R3  a registered suite is unreachable from qa_changed's source-file map (unless on NOT_MAPPED);
  R4  an allow-list entry is stale (file gone, or it has since been registered) -- the lists cannot rot.
Each rule is first run on a deliberately broken synthetic input to prove it fires.

Run: py qa/qa_registry.py
"""
import json
import re
import sys
from pathlib import Path

QA = Path(__file__).resolve().parent

# qa files that are tools or interactive/browser tiers, not suites the self-check runs (reason each)
NOT_SUITES = {
    "qa_selfcheck.py": "the gate itself",
    "qa_changed.py": "the fast-loop planner",
    "qa_crossview.py": "browser tier, run on affected pages",
    "qa_filters.py": "browser tier, run on affected pages",
    "qa_gf_crossview.py": "browser tier, run on affected pages",
    "qa_view_sweep.py": "browser tier, run on affected pages",
    "qa_csv_sweep.py": "sweep over real CSVs, run by hand",
    "qa_filter_equiv.py": "browser tier, run on affected pages",
    "qa_jsrules.py": "helper rules imported by other suites",
}
# registered suites that qa_changed's source-file map does not name (they run in the full self-check only)
NOT_MAPPED = {"qa_separation": "runs in the full self-check only"}

_PASS, _FAIL = [], []


def check(name, ok, detail=None):
    (_PASS if ok else _FAIL).append(name)
    print(("  PASS  " if ok else "  FAIL  ") + name + ("" if ok else "   -> %r" % (detail,)))


def registered(selfcheck_src):
    """{suite name: script} for every _suite("name", ["script.py"], ...) call."""
    return dict(re.findall(r'_suite\("([^"]+)",\s*\["([^"]+\.py)"', selfcheck_src))


def problems(files, selfcheck_src, baseline, changed_src, not_suites=NOT_SUITES, not_mapped=NOT_MAPPED):
    reg = registered(selfcheck_src)
    scripts = set(reg.values())
    out = []
    for f in files:
        if f not in scripts and f not in not_suites:
            out.append("R1 %s is neither a registered suite nor on NOT_SUITES" % f)
    for n in reg:
        if n not in baseline:
            out.append("R2 suite %s has no baseline entry" % n)
    for n in baseline:
        if n != "compile" and n not in reg:
            out.append("R2 baseline names %s, which is not a registered suite" % n)
    for n in reg:
        if n not in not_mapped and ('"%s"' % n) not in changed_src:
            out.append("R3 suite %s is not reachable from qa_changed's map" % n)
    for f in not_suites:
        if f not in files:
            out.append("R4 NOT_SUITES lists %s, which does not exist" % f)
        elif f in scripts:
            out.append("R4 NOT_SUITES lists %s, which is now a registered suite" % f)
    for n in not_mapped:
        if n not in reg:
            out.append("R4 NOT_MAPPED lists %s, which is not a registered suite" % n)
        elif ('"%s"' % n) in changed_src:
            out.append("R4 NOT_MAPPED lists %s, which qa_changed now maps" % n)
    return out


def main():
    files = sorted(p.name for p in QA.glob("qa_*.py"))
    sc = (QA / "qa_selfcheck.py").read_text(encoding="utf-8")
    ch = (QA / "qa_changed.py").read_text(encoding="utf-8")
    bl = json.load(open(QA / "qa_baseline.json", encoding="utf-8"))["suites"]

    # ---- teeth: each rule fires on a deliberately broken input -----------------------------------------------------------
    s_sc = '_suite("qa_a", ["qa_a.py"], r"x")\n_suite("qa_b", ["qa_b.py"], r"x")'
    s_ch = '["qa_a", "qa_b"]'
    s_bl = {"compile": {}, "qa_a": {}, "qa_b": {}}
    ok = lambda **k: problems(["qa_a.py", "qa_b.py"], s_sc, s_bl, s_ch, not_suites={}, not_mapped={}, **k)
    check("RG-TEETH control: a consistent synthetic registry has no problems", ok() == [], ok())
    p = problems(["qa_a.py", "qa_b.py", "qa_new.py"], s_sc, s_bl, s_ch, {}, {})
    check("RG-TEETH R1: a new, unregistered qa_*.py is reported", any(x.startswith("R1 qa_new.py") for x in p), p)
    p = problems(["qa_a.py", "qa_b.py"], s_sc, {"compile": {}, "qa_a": {}}, s_ch, {}, {})
    check("RG-TEETH R2: a suite with no baseline entry is reported", any("R2 suite qa_b" in x for x in p), p)
    p = problems(["qa_a.py", "qa_b.py"], s_sc, dict(s_bl, qa_gone={}), s_ch, {}, {})
    check("RG-TEETH R2: a baseline entry with no suite is reported", any("qa_gone" in x for x in p), p)
    p = problems(["qa_a.py", "qa_b.py"], s_sc, s_bl, '["qa_a"]', {}, {})
    check("RG-TEETH R3: a suite missing from qa_changed's map is reported", any("R3 suite qa_b" in x for x in p), p)
    p = problems(["qa_a.py", "qa_b.py"], s_sc, s_bl, s_ch, {"qa_a.py": "x", "qa_old.py": "y"}, {})
    check("RG-TEETH R4: a stale or now-registered allow-list entry is reported",
          any("qa_old.py" in x for x in p) and any("qa_a.py" in x for x in p), p)

    # ---- the real repository ----------------------------------------------------------------------------------------------
    real = problems(files, sc, bl, ch)
    check("RG-REAL: every qa_*.py is registered or allow-listed; baseline, self-check and qa_changed agree (%d suites, %d files)"
          % (len(registered(sc)), len(files)), real == [], real)
    print("\n%s\n  PASS: %d    FAIL: %d" % ("=" * 60, len(_PASS), len(_FAIL)))
    return 1 if _FAIL else 0


if __name__ == "__main__":
    sys.exit(main())
