"""Gondor record-mode files -> extra evidence facts (docs/V4_PLAN.md section 7, worklist: the failures extension of `gondor_convert`).

    fails, problems = read_failures(paths)            # <stem>_failures.csv of `gondor_test_results --record` (one row per failing datapoint per run)
    by_unit = record_facts(rows, fails, want, words)  # {serial: [fact dict with a rank under "_r"]}; `rows` are `gondor_convert.read_history` rows

Offline and descriptive. Reads files only; never names a cause. Two inputs, both optional:
  * the record CSV's own columns (`changed_since_previous` marks a record file; also points, failing_points, temperature_c, humidity_pct,
    kind Abort) -> facts about content changes, failing-point counts, aborts, and a fail/pass split on temperature or humidity;
  * the failures CSV (serial, test, time, sub_test, margin, unit) -> one fact per failing sub-test of a (serial, test, port) family:
    in how many data sets it failed, the worst margin and when, and what the latest data set did (still failing / first failure / cleared).
Margins are the tool's own (negative = past the limit). Facts carry the source `gondor-record:<file name>` (`gondor_convert.merge` replaces them).
"""
from __future__ import annotations

import csv
import os
from datetime import datetime

from .evidence import MAX_TEXT, norm_serial

SRC = "gondor-record:"
FAIL_REQUIRED = ("serial", "test", "time", "sub_test", "margin")
MAX_SUBTESTS = 5
MAX_NAMES = 6


def read_failures(paths):
    """-> (rows, problems). A file lacking a required column is skipped with an error line; unreadable files likewise. Never raises."""
    rows, problems = [], []
    for p in paths:
        try:
            with open(p, encoding="utf-8-sig", newline="") as fh:
                rd = csv.DictReader(fh)
                miss = [c for c in FAIL_REQUIRED if c not in (rd.fieldnames or [])]
                if miss:
                    problems.append("error: %s is not a Gondor failures CSV (missing column(s): %s)" % (p, ", ".join(miss)))
                    continue
                for r in rd:
                    r["_file"] = os.path.basename(p)
                    rows.append(r)
        except (OSError, csv.Error, UnicodeDecodeError) as exc:
            problems.append("error: cannot read %s: %s" % (p, exc))
    return rows, problems


def is_record(rows):
    """True when the rows came from a record-mode CSV (it alone has `changed_since_previous`)."""
    return bool(rows) and "changed_since_previous" in rows[0]


def _t(s):
    try:
        return datetime.strptime((s or "").strip(), "%Y-%m-%d %H:%M:%S")
    except ValueError:
        return None


def _f(s):
    try:
        return float(str(s).replace(",", ""))
    except (TypeError, ValueError):
        return None


def _g(x):
    return "%.4g" % x


def _day(t):
    return t.strftime("%Y-%m-%d")


def _fam(r):
    return (norm_serial(r.get("serial", "")), (r.get("test") or "").strip(), (r.get("port") or "").strip())


def _fail_index(fails):
    """{family: {sub_test: {time: [(margin, unit)]}}} plus {family: file name}."""
    idx, files = {}, {}
    for r in fails:
        t, k, st = _t(r.get("time")), _fam(r), (r.get("sub_test") or "").strip()
        if t is None or not k[0] or not k[1] or not st:
            continue
        m = _f(r.get("margin"))
        idx.setdefault(k, {}).setdefault(st, {}).setdefault(t, []).append((m, (r.get("unit") or "").strip()))
        files.setdefault(k, r.get("_file", ""))
    return idx, files


def _runs(rows):
    """{family: [run, ...] time-ordered}: every readable run (any kind), the record columns parsed."""
    fam = {}
    for r in rows:
        t, k = _t(r.get("time")), _fam(r)
        if t is None or not k[0] or not k[1]:
            continue
        fam.setdefault(k, []).append({"t": t, "kind": (r.get("kind") or "").strip(), "ds": (r.get("data_set") or "").strip().lower() == "yes",
                                      "points": _f(r.get("points")), "fp": _f(r.get("failing_points")), "temp": _f(r.get("temperature_c")),
                                      "hum": _f(r.get("humidity_pct")), "file": r.get("_file", "")})
    for v in fam.values():
        v.sort(key=lambda x: x["t"])
    return fam


def _sub_facts(name, runs, subs, src):
    """The failing-sub-test facts of one family. `runs` = its data-set Pass/Fail runs (may be empty)."""
    times = [r["t"] for r in runs]
    n = len(runs)
    latest = times[-1] if times else max(t for s in subs.values() for t in s)
    items = []
    for st, byrun in subs.items():
        ft = sorted(byrun)
        allm = [(m, u, t) for t, lst in byrun.items() for (m, u) in lst if m is not None]
        worst = min(allm, key=lambda x: x[0]) if allm else None
        inlatest = latest in byrun
        if inlatest and len(ft) == 1 and n >= 2:
            state, rank = "first", 0
        elif inlatest and n >= 2 and len(ft) == n:
            state, rank = "every", 0
        elif inlatest:
            state, rank = "still", 1
        else:
            state, rank = "cleared", 2
        items.append((rank, worst[0] if worst else 0.0, st, byrun, ft, worst, state))
    items.sort(key=lambda x: (x[0], x[1], x[2]))
    out = []
    for rank, _, st, byrun, ft, worst, state in items[:MAX_SUBTESTS]:
        of = ("of %d data set(s)" % n) if n else "(data set count unknown)"
        txt = "sub-test '%s' had failing points in %d %s" % (st, len(ft), of)
        if worst:
            txt += "; worst margin %s %s (%s)" % (_g(worst[0]), worst[1], _day(worst[2]))
        lst = byrun.get(latest)
        if state == "first":
            txt += "; first failure of this sub-test is in the latest data set (%s)" % _day(latest)
        elif lst:
            ms = [m for m, _u in lst if m is not None]
            txt += "; latest data set (%s): %d failing point(s)%s" % (_day(latest), len(lst), (", worst %s %s" % (_g(min(ms)), lst[0][1])) if ms else "")
        else:
            txt += "; no failing point in the latest data set (%s)" % _day(latest)
        out.append({"kind": "note", "text": ("%s: %s" % (name, txt))[:MAX_TEXT], "date": _day(ft[-1]), "source": src, "_r": rank})
    rest = items[MAX_SUBTESTS:]
    if rest:
        names = [x[2] for x in rest]
        txt = "%d more failing sub-test(s): %s%s" % (len(rest), "; ".join(names[:MAX_NAMES]), "; ..." if len(names) > MAX_NAMES else "")
        out.append({"kind": "note", "text": ("%s: %s" % (name, txt))[:MAX_TEXT], "date": _day(latest), "source": src, "_r": 3})
    return out


def _split(name, label, runs, key, unit, src, day):
    """Failing data sets all above / all below every passing one on a measured condition (>= 2 of each) -> one note, else None."""
    fv = [r[key] for r in runs if r["kind"] == "Fail" and r[key] is not None]
    pv = [r[key] for r in runs if r["kind"] == "Pass" and r[key] is not None]
    if len(fv) < 2 or len(pv) < 2:
        return None
    if min(fv) > max(pv):
        side = "higher than"
    elif max(fv) < min(pv):
        side = "lower than"
    else:
        return None
    txt = "%s of the failing data sets (%s-%s) was %s every passing one (%s-%s)" % (label, _g(min(fv)), _g(max(fv)), side, _g(min(pv)), _g(max(pv)))
    if unit:
        txt += " [%s]" % unit
    return {"kind": "note", "text": ("%s: %s" % (name, txt))[:MAX_TEXT], "date": day, "source": src, "_r": 1}


def _record_notes(name, allruns, src):
    out = []
    ds = [r for r in allruns if r["ds"] and r["kind"] in ("Pass", "Fail")]
    if not ds:
        return out
    day = _day(ds[-1]["t"])
    for a, b in list(zip(ds, ds[1:]))[-2:]:
        if a["points"] is not None and b["points"] is not None and a["points"] != b["points"]:
            out.append({"kind": "note", "text": ("%s: datapoint count changed %d -> %d between %s and %s: the test content changed, compare with caution"
                                                 % (name, a["points"], b["points"], _day(a["t"]), _day(b["t"])))[:MAX_TEXT], "date": _day(b["t"]), "source": src, "_r": 2})
    if len(ds) >= 2:
        a, b = ds[-2], ds[-1]
        if a["fp"] is not None and b["fp"] is not None and a["fp"] != b["fp"]:
            out.append({"kind": "note", "text": ("%s: failing points %s %d (%s) -> %d (%s)" % (name, "rose" if b["fp"] > a["fp"] else "fell", a["fp"], _day(a["t"]), b["fp"], _day(b["t"])))[:MAX_TEXT],
                        "date": day, "source": src, "_r": 3})
    ab = [r for r in allruns if r["kind"] == "Abort"]
    if ab:
        out.append({"kind": "note", "text": ("%s: %d aborted run(s) among %d recorded; the latest abort was %s" % (name, len(ab), len(allruns), _day(ab[-1]["t"])))[:MAX_TEXT],
                    "date": _day(ab[-1]["t"]), "source": src, "_r": 4})
    for label, key, unit in (("temperature", "temp", "C"), ("humidity", "hum", "%")):
        f = _split(name, label, ds, key, unit, src, day)
        if f:
            out.append(f)
    return out


def record_facts(rows, fails, want=None, words=None):
    """-> {serial: [fact, ...]} (each with a rank `_r`; lower = more useful). `rows` = history/record rows (may be empty), `fails` = failures rows
    (may be empty). Record-column facts need a record CSV (see is_record); failure facts need `fails`. `want` / `words` restrict like build_evidence."""
    allruns = _runs(rows) if is_record(rows) else {}
    idx, files = _fail_index(fails or [])
    out = {}
    for k in sorted(set(allruns) | set(idx)):
        ser, test, port = k
        if want is not None and ser not in want:
            continue
        if words and not any(w in test.lower() for w in words):
            continue
        name = test + ((" port " + port) if port else "")
        runs = allruns.get(k, [])
        lst = out.setdefault(ser, [])
        if runs:
            lst.extend(_record_notes(name, runs, SRC + runs[-1]["file"]))
        if k in idx:
            ds = [r for r in runs if r["ds"] and r["kind"] in ("Pass", "Fail")]
            src = SRC + (files.get(k) or (runs[-1]["file"] if runs else ""))
            lst.extend(_sub_facts(name, ds, idx[k], src))
    return {s: v for s, v in out.items() if v}
