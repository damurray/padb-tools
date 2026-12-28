"""qa_label_entities -- a button label written with textContent must not contain an HTML entity (2026-12-28).

`btn.textContent='&#9658; Statistics Table'` prints the characters "&#9658;" (textContent does not decode entities), so the boxplot and
stat_summary Statistics Table button showed literal code after its first click.  Labels with entities must use innerHTML (or the literal
character).  This scans every JS source the tool ships for a textContent / innerText assignment whose string holds an entity.
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent.parent
RX = re.compile(r"""\.(?:textContent|innerText)\s*=\s*[^;\n]*?['"][^'"\n]*&(?:#\d+|#x[0-9a-fA-F]+|[a-zA-Z]{2,8});""")
FILES = ["padb_plots.py", "padb_viewer.py", "padb_pdf_report.py", "padb_assess/report_js.py", "padb_assess/report.py"] + \
        [str(p.relative_to(HERE)) for p in (HERE / "webapp" / "static").glob("*.js")]


def scan(text):
    return [(i + 1, ln.strip()[:120]) for i, ln in enumerate(text.splitlines()) if RX.search(ln)]


def main() -> int:
    bad = 0
    n_ok = 0
    for f in FILES:
        p = HERE / f
        if not p.exists():
            continue
        hits = scan(p.read_text(encoding="utf-8", errors="replace"))
        if hits:
            bad += 1
            print("  FAIL  %s: %d label(s) set with textContent hold an HTML entity, e.g. line %d: %s" % (f, len(hits), hits[0][0], hits[0][1]))
        else:
            n_ok += 1
            print("  PASS  %s: no textContent label holds an HTML entity" % f)
    # teeth: the scanner must flag the exact bug it exists for, and accept the fixed form
    broken = "btn.textContent='&#9658; Statistics Table';"
    fixed = "btn.innerHTML='&#9658; Statistics Table';"
    t1, t2 = bool(scan(broken)), not scan(fixed)
    print("  %s  scanner flags the textContent+entity form" % ("PASS" if t1 else "FAIL"))
    print("  %s  scanner accepts innerHTML with the entity" % ("PASS" if t2 else "FAIL"))
    bad += (0 if t1 else 1) + (0 if t2 else 1)
    n_ok += 2
    print("\nPASS=%d FAIL=%d" % (n_ok, bad))
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
