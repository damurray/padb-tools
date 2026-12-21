"""First-contact report for the padbloader adapter, and the centre-plus-offset axis rule.

When the adapter meets a test it has never seen it has to GUESS (which column is the swept x, which condition is the outer loop,
which result is the main one, what to do with rows it cannot place).  This module keeps those guesses honest:

  * `detect_centre_offset` finds the inner-loop / outer-loop structure `total = centre + offset` by ARITHMETIC on the rows, never by
    column name: an IF-flatness sweep visits a set of centre frequencies and, at each, the same set of offsets, and the file stores the
    sum too.  The swept x is then the OFFSET (inner loop) and the centre is the outer loop.
  * `record` / `build` / `write` / `render_text` collect every decision (what was chosen, why, what was passed over, whether a RULE or a
    GUESS made it) and write them as a sidecar JSON beside the job file.  The job file and the pages are not touched, so output that
    does not use this report is byte-identical.

Imported lazily by padb_loader_adapter / padb_loader_stream; it imports nothing of the extraction side.
"""
import json
import os

SIDECAR_SUFFIX = "_first_contact.json"
CO_MAX_COLS = 10          # numeric varying columns considered for the sum test (the cost is cubic in this)
CO_MIN_ROWS = 10          # fewer rows than this prove nothing
CO_MIN_OFFSETS = 3        # an offset axis has at least this many values
HOW_RULE, HOW_GUESS, HOW_USER, HOW_DEFAULT = "rule", "guess", "user", "default"


def detect_centre_offset(cand, match, same=None):
    """Find (total, centre, offset) among the numeric varying columns such that total == centre + offset on EVERY row that has all
    three.  `cand` = {column: distinct values}.  `match(t, c, o)` -> (n rows with all three, n rows where t == c + o within float
    noise, min_c, max_c, min_o, max_o) for ordered (c, o) -- the sum is symmetric so the caller tests the pair once and this function
    decides which of the two is the offset: the one whose values straddle zero (a symmetric offset set).  `same(a, b)` -> True when
    two columns are equal on every row (a reference-frequency copy of the centre).

    Returns None, or {"total", "centre", "offset", "n", "n_centre", "n_offset", "offset_range", "redundant": [columns equal to the
    centre or the offset]}.  Conservative on purpose: the offset needs >= CO_MIN_OFFSETS values and negative AND positive ones, the
    centre varies, the total has at least as many distinct values as either part, and all three are present on >= CO_MIN_ROWS rows.
    Phase-noise offsets (one-sided, a constant carrier) and harmonics (a multiple, not a sum) never qualify."""
    cols = sorted(((c, int(d)) for c, d in (cand or {}).items() if int(d) > 1), key=lambda t: (-t[1], t[0]))[:CO_MAX_COLS]
    names = [c for c, _d in cols]
    dist = dict(cols)
    best = None
    for t in names:
        rest = [c for c in names if c != t and dist[c] <= dist[t]]
        for i, a in enumerate(rest):
            for b in rest[i + 1:]:
                n, nm, amin, amax, bmin, bmax = match(t, a, b)
                if n < CO_MIN_ROWS or nm != n:
                    continue
                a_straddles, b_straddles = amin < 0 < amax, bmin < 0 < bmax
                if a_straddles == b_straddles:
                    continue                                  # both or neither: which is the offset is not decidable
                off, cen = (a, b) if a_straddles else (b, a)
                if dist[off] < CO_MIN_OFFSETS or dist[cen] < 2:
                    continue
                key = (dist[t], t)
                if best is None or key > best[0]:
                    orng = (amin, amax) if off == a else (bmin, bmax)
                    best = (key, {"total": t, "centre": cen, "offset": off, "n": int(n), "n_centre": dist[cen],
                                  "n_offset": dist[off], "offset_range": [float(orng[0]), float(orng[1])]})
    if best is None:
        return None
    co = best[1]
    co["redundant"] = []
    if same is not None:
        for c in names:
            if c in (co["total"], co["centre"], co["offset"]) or dist[c] not in (co["n_centre"], co["n_offset"]):
                continue
            for part in (co["centre"], co["offset"]):
                if dist[c] == dist[part] and same(c, part):
                    co["redundant"].append(c)
                    break
    return co


# ---------------------------------------------------------------------------------------------------------------------
# the decision record
# ---------------------------------------------------------------------------------------------------------------------
def record(F, topic, chosen, how, evidence="", alternatives=None, flag=False):
    """Append one decision to F["decisions"].  `how` is HOW_RULE / HOW_GUESS / HOW_USER / HOW_DEFAULT; `flag` marks it for the reader's
    attention (a guess between close alternatives, data the adapter could not place)."""
    F.setdefault("decisions", []).append({
        "topic": topic, "chosen": chosen, "how": how, "evidence": evidence,
        "alternatives": [str(a) for a in (alternatives or [])], "flag": bool(flag)})


def build(F, algo, job_path=None, views=None):
    """The report dict for one converted algorithm (JSON-safe)."""
    dec = list(F.get("decisions") or [])
    return {"algorithm": algo, "device": F.get("device0"), "rows": F.get("n_rows"), "serials": F.get("n_serials"),
            "views": list(views) if views else None, "job": os.path.basename(job_path) if job_path else None,
            "decisions": dec, "flagged": [d["topic"] for d in dec if d.get("flag")],
            "warnings": list(F.get("warnings") or [])}


def sidecar_path(job_path):
    stem = os.path.basename(job_path)
    for tail in ("_v2_job.json", "_job.json", ".json"):
        if stem.endswith(tail):
            stem = stem[:-len(tail)]
            break
    return os.path.join(os.path.dirname(job_path), stem + SIDECAR_SUFFIX)


def write(F, algo, job_path, views=None):
    """Write the sidecar beside the job.  Never raises (a report must not fail a build); returns its path or None."""
    try:
        rep = build(F, algo, job_path, views)
        p = sidecar_path(job_path)
        tmp = p + ".tmp"
        with open(tmp, "w", encoding="utf-8", newline="\n") as fh:
            json.dump(rep, fh, indent=2)
        os.replace(tmp, p)
        return p
    except Exception:
        return None


def render_text(rep):
    """A plain-text rendering of a report (ASCII only: the console is cp1252)."""
    out = ["First-contact report: %s (%s rows, %s serial(s))" % (rep.get("algorithm"), rep.get("rows"), rep.get("serials"))]
    if rep.get("device"):
        out.append("  device: %s" % rep["device"])
    for d in rep.get("decisions") or []:
        out.append("  %s %s: %s  [%s]" % ("!!" if d.get("flag") else "- ", d["topic"], d["chosen"], d["how"]))
        if d.get("evidence"):
            out.append("       evidence: %s" % d["evidence"])
        if d.get("alternatives"):
            out.append("       passed over: %s" % "; ".join(d["alternatives"]))
    for w in rep.get("warnings") or []:
        out.append("  WARNING: %s" % w)
    return "\n".join(out)


def main(argv=None):
    import sys
    a = list(sys.argv[1:] if argv is None else argv)
    if not a:
        print("usage: py padb_first_contact.py <report%s | folder of them>" % SIDECAR_SUFFIX)
        return 2
    paths = []
    for p in a:
        if os.path.isdir(p):
            paths += [os.path.join(p, f) for f in sorted(os.listdir(p)) if f.endswith(SIDECAR_SUFFIX)]
        else:
            paths.append(p)
    for p in paths:
        with open(p, encoding="utf-8") as fh:
            print(render_text(json.load(fh)))
    return 0 if paths else 1


if __name__ == "__main__":
    raise SystemExit(main())
