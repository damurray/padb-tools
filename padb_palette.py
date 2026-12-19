"""padb_palette -- the ONE definition of the series colours every view, page and the viewer use.

Before 2026-12-18 the same ten colours (Plotly's classic set) were typed in eight places (padb_v2, padb_plots x6, the viewer), and the
histogram view alone used a different, hand-picked set.  A series therefore did not always get the same colour on the page and in the
viewer, and a change had to be made eight times.  Now:

    CLASSIC   the ten base colours (series 1..10)
    BOX_DIST  CLASSIC plus two more (the box-plot distribution panel draws up to twelve curves)
    EXTENDED  CLASSIC plus five light shades (pages that can carry more than ten conditions)

`js_array` writes a colour list as a JavaScript array literal.  The wrapping arguments exist only so the page text stays exactly what
it was (the Bulleit gate compares pages byte for byte); they do not change a colour.
"""
from __future__ import annotations

CLASSIC = ["#1f77b4", "#ff7f0e", "#2ca02c", "#d62728", "#9467bd",
           "#8c564b", "#e377c2", "#7f7f7f", "#bcbd22", "#17becf"]
BOX_DIST = CLASSIC + ["#393b79", "#637939"]
EXTENDED = CLASSIC + ["#aec7e8", "#ffbb78", "#98df8a", "#ff9896", "#c5b0d5"]


def js_array(colors, per_line: int = 0, indent: int = 0) -> str:
    """['#1f77b4','#ff7f0e',...] with single quotes and no spaces; per_line > 0 wraps after that many colours, continuation lines
    indented by `indent` spaces."""
    q = ["'%s'" % c for c in colors]
    if not per_line:
        return "[" + ",".join(q) + "]"
    rows = [",".join(q[i:i + per_line]) for i in range(0, len(q), per_line)]
    return "[" + (",\n" + " " * indent).join(rows) + "]"


# --- Plot look shared with the viewer (the HTML pages keep their own literals; they already agree with these) ---
# The boxed legend and the plot margins every page uses; the viewer's overview plot adopts them so a plot there looks
# like the same plot on an HTML page. Right-hand room for a right-placed legend is the viewer's own business.
LEGEND_BOX = {"bgcolor": "rgba(255,255,255,0.85)", "bordercolor": "#ccc", "borderwidth": 1}
MARGIN = {"l": 60, "b": 60, "t": 60, "r": 30}
