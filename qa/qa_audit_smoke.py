"""qa_audit_smoke -- a small, always-on slice of the master audit (fast tier).

    py qa/qa_audit_smoke.py

The master audit (qa/master_audit.py) is slow and on demand.  This runs its STATS, CROSS and BANDS passes on ONE small synthetic
data set (syn1) in a real browser, so a regression in the statistics tables, the stat_summary/boxplot agreement or the band-edge rule is
seen by the daily gate instead of waiting for someone to run the full audit.  It uses the audit's own oracle (an independent recomputation
from the source rows), so the two cannot drift: a change to the oracle changes both.  It does NOT apply the audit's GREEN-gate guard (the gate
itself runs this), and it never calls the audit's main().  No Playwright/Chromium -> honest exit 3 (environment, not a gap).

It is not vacuous: it fails if the passes made too few checks (an audit that silently checked nothing), and the audit's own mutation
proofs (an oracle off by 0.05; a band rule that includes the upper edge) apply here too -- see QA_GUIDE "Audit smoke".
"""
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(Path(__file__).resolve().parent))

_PASS: list = []
_FAIL: list = []
MIN_CHECKS = 40          # syn1 gives 54 today; far fewer means a pass quietly stopped looking


def check(desc, cond, detail=""):
    if cond:
        _PASS.append(desc)
        print("  PASS  " + desc)
    else:
        _FAIL.append(desc)
        print("  FAIL  " + desc + (" -- " + str(detail) if detail else ""))


def main():
    import master_audit as M
    try:
        br = M.Browser()
    except Exception as exc:  # noqa: BLE001
        print("qa_audit_smoke: no Playwright/Chromium (%s) -- environment, not a gap" % exc)
        sys.exit(3)
    tmp = Path(tempfile.mkdtemp(prefix="audit_smoke_"))
    d = tmp / "syn1"
    d.mkdir()
    try:
        src = M.make_syn1(d)
        bands = d / "padb_viewer_bands.json"
        pages = M.build_pages(src, d / "pages", ["scatter", "boxplot", "stat_summary", "summary"])
        check("AS-BUILD: the four pages of the small synthetic set were built", set(pages) >= {"boxplot", "stat_summary"}, sorted(pages))
        if set(pages) >= {"boxplot", "stat_summary"}:
            df, gk = M.load_source(src)
            M.pass_stats("syn1", df, gk, br, pages)
            n_stats = M.COUNT["checks"]
            M.pass_cross("syn1", df, br, pages)
            n_cross = M.COUNT["checks"] - n_stats
            before = M.COUNT["checks"]
            M.pass_bands("syn1", df, bands if bands.exists() else None, br, pages)
            n_bands = M.COUNT["checks"] - before
            check("AS-STATS-RAN: the statistics pass made real checks (not vacuous)", n_stats >= 30, n_stats)
            check("AS-CROSS-RAN: the stat_summary vs boxplot pass made real checks", n_cross >= 10, n_cross)
            check("AS-BANDS-RAN: the band-edge pass made real checks", n_bands >= 5, n_bands)
            check("AS-ENOUGH: at least %d checks in all" % MIN_CHECKS, M.COUNT["checks"] >= MIN_CHECKS, M.COUNT["checks"])
            check("AS-CLEAN: the audit's passes found nothing on the small synthetic set", not M.FINDINGS,
                  "; ".join("%s/%s: %s" % (f["pass"], f["view"], f["check"]) for f in M.FINDINGS[:5]))
    finally:
        br.close()
    print("\nPASS=%d FAIL=%d" % (len(_PASS), len(_FAIL)))
    sys.exit(1 if _FAIL else 0)


if __name__ == "__main__":
    main()
