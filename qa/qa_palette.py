"""qa_palette.py -- QA for the shared series palette (padb_palette).

  PL-LISTS    the three lists hold exactly the colours the eight old copies held (frozen here as literals)
  PL-JS       js_array reproduces, character for character, the JavaScript text each page and the viewer carried before the change
  PL-ONE      no product file spells a classic series colour any more (padb_palette is the only place), so a copy cannot drift again
  PL-PAGES    the placeholders are all resolved in the page JS (no '@@PAL' reaches a page), and each page constant carries its palette
  PL-HIST     the histogram view uses the shared classic palette (it was the one view with its own set)
  PL-VIEWER   the viewer page carries the same ten colours as the pages

Run:  py qa/qa_palette.py        (exit 1 on FAIL)
"""
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(HERE))
import padb_palette as P  # noqa: E402

_PASS, _FAIL = [], []


def check(name, ok, detail=None):
    (_PASS if ok else _FAIL).append(name)
    print(("  PASS  " if ok else "  FAIL  ") + name + ("" if ok else "   -> %r" % (detail,)))


# frozen copies of what the eight sites held before 2026-12-18
OLD_CLASSIC = ["#1f77b4", "#ff7f0e", "#2ca02c", "#d62728", "#9467bd", "#8c564b", "#e377c2", "#7f7f7f", "#bcbd22", "#17becf"]
OLD_EXT = OLD_CLASSIC + ["#aec7e8", "#ffbb78", "#98df8a", "#ff9896", "#c5b0d5"]
OLD_BOX = OLD_CLASSIC + ["#393b79", "#637939"]
OLD_JS_STAT_SUMMARY = "['#1f77b4','#ff7f0e','#2ca02c','#d62728','#9467bd',\n             '#8c564b','#e377c2','#7f7f7f','#bcbd22','#17becf']"
OLD_JS_SUMPLOT = ("['#1f77b4','#ff7f0e','#2ca02c','#d62728','#9467bd',\n             '#8c564b','#e377c2','#7f7f7f','#bcbd22','#17becf',\n"
                  "             '#aec7e8','#ffbb78','#98df8a','#ff9896','#c5b0d5']")
OLD_JS_BOXDIST = "['#1f77b4','#ff7f0e','#2ca02c','#d62728','#9467bd','#8c564b','#e377c2','#7f7f7f','#bcbd22','#17becf','#393b79','#637939']"
OLD_JS_VIEWER = "['#1f77b4','#ff7f0e','#2ca02c','#d62728','#9467bd','#8c564b','#e377c2','#7f7f7f','#bcbd22','#17becf']"


def main():
    check("PL-LISTS: CLASSIC, EXTENDED and BOX_DIST are the colours the old copies held",
          P.CLASSIC == OLD_CLASSIC and P.EXTENDED == OLD_EXT and P.BOX_DIST == OLD_BOX, (P.CLASSIC, P.EXTENDED, P.BOX_DIST))
    check("PL-JS: the statistical-summary page's wrapped array is character-identical to before",
          P.js_array(P.CLASSIC, per_line=5, indent=13) == OLD_JS_STAT_SUMMARY, P.js_array(P.CLASSIC, per_line=5, indent=13))
    check("PL-JS: the summary-plot page's wrapped 15-colour array is character-identical to before",
          P.js_array(P.EXTENDED, per_line=5, indent=13) == OLD_JS_SUMPLOT)
    check("PL-JS: the box-plot distribution panel's single-line 12-colour array is character-identical to before",
          P.js_array(P.BOX_DIST) == OLD_JS_BOXDIST)
    check("PL-JS: the viewer's single-line 10-colour array is character-identical to before", P.js_array(P.CLASSIC) == OLD_JS_VIEWER)

    # a copy of the palette = two palette colours written next to each other as list items (single colours such as the pass-green or
    # fail-red appear elsewhere on purpose, with their own meaning)
    pairs = [re.compile(re.escape(x) + r"['\"]\s*,\s*['\"]" + re.escape(y), re.I) for x, y in zip(P.EXTENDED, P.EXTENDED[1:])]
    leaks = []
    for f in ("padb_plots.py", "padb_v2.py", "padb_viewer.py", "padb_core/engine.py", "webapp/padb_web.py", "padb_bands.py", "padb_brand.py"):
        t = (HERE / f).read_text(encoding="utf-8")
        leaks += [(f, i) for i, rx in enumerate(pairs) if rx.search(t)]
    check("PL-ONE: no product file writes the palette as a list again (the shared module is the only definition)", not leaks, leaks[:4])

    import padb_plots as pp
    consts = {n: getattr(pp, n) for n in ("_STAT_SUMMARY_JS", "_STAT_BOXPLOT_INTERACTIVE_JS", "_SUMPLOT_JS", "_HISTOGRAM_JS")}
    check("PL-PAGES: every page JS constant has its placeholders resolved", all("@@PAL" not in v for v in consts.values()),
          [n for n, v in consts.items() if "@@PAL" in v])
    check("PL-PAGES: the statistical-summary, summary-plot and box-distribution constants carry exactly the old text",
          ("var PALETTE=" + OLD_JS_STAT_SUMMARY + ";") in consts["_STAT_SUMMARY_JS"]
          and ("var PALETTE=" + OLD_JS_SUMPLOT + ";") in consts["_SUMPLOT_JS"]
          and ("var _BOX_DIST_PAL=" + OLD_JS_BOXDIST + ";") in consts["_STAT_BOXPLOT_INTERACTIVE_JS"])
    check("PL-HIST: the histogram view draws with the shared classic palette (not its former private set)",
          ("var _HCOLORS=" + OLD_JS_VIEWER + ";") in consts["_HISTOGRAM_JS"] and "#4a78c0" not in consts["_HISTOGRAM_JS"])

    import padb_viewer as pv
    page = pv.app.test_client().get("/").get_data(as_text=True) if hasattr(pv, "app") else ""
    check("PL-VIEWER: the viewer page carries the same ten colours and no unresolved placeholder",
          ("var PAL=" + OLD_JS_VIEWER) in page and "@@PAL" not in page, page[:80] if page else "no app/page")
    import json as _json
    m = re.search(r"var LOOK=(\{.*?\});var PAL=", page)
    look = _json.loads(m.group(1)) if m else {}
    check("PL-LOOK: the viewer page carries the shared legend box and margins, no placeholder",
          look == {"legend": P.LEGEND_BOX, "margin": P.MARGIN} and "@@LOOK" not in page, look)
    src = open(HERE / "padb_viewer.py", encoding="utf-8").read()
    check("PL-LOOK-USE: the overview plot takes its legend box and margins from LOOK (no private literal)",
          "bgcolor:LOOK.legend.bgcolor" in src and "LOOK.margin.l" in src and "r:_showLeg?250:10" not in src)
    plots = open(HERE / "padb_plots.py", encoding="utf-8").read()
    leg = re.findall(r"legend\s*[:=]\s*(?:dict\(|\{)?\s*bgcolor\s*[:=]\s*[\"']([^\"']+)[\"']", plots)
    check("PL-LOOK-PAGES: every boxed legend the HTML pages draw uses the shared box colour (%s), none a different white" % P.LEGEND_BOX["bgcolor"],
          len(leg) >= 5 and all(c == P.LEGEND_BOX["bgcolor"] for c in leg), [c for c in leg if c != P.LEGEND_BOX["bgcolor"]] or len(leg))
    css_m = re.search(r"Same look as the custom \(padb_v2\) pages.*?body\{([^}]*)\}", src, re.S)
    body_css = css_m.group(1) if css_m else ""
    check("PL-CHROME: the viewer page uses the same page background and text colour as the HTML pages (white, black) -- no private tint",
          "background:#fff" in body_css and "color:#000" in body_css and "#fafafa" not in body_css, body_css)
    print("\nPASS=%d FAIL=%d" % (len(_PASS), len(_FAIL)))
    sys.exit(1 if _FAIL else 0)


if __name__ == "__main__":
    main()
