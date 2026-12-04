"""Gondor run-history CSV -> gondor_evidence.json (docs/V4_PLAN.md section 7, item 4; the file `padb_assess.evidence` reads).

    rows, problems = read_history(paths)             # the CSV the Gondor Results Tool's /run-history writes (UTF-8 with BOM)
    doc = build_evidence(rows)                       # {"version": 1, "units": {serial: {"facts": [...]}}}
    doc = merge(existing_doc, doc)                   # replace OUR facts, keep every other fact (hand-entered ones survive)

Offline: reads files only. Columns used (written by gondor_histreport.CSV_COLS): serial, test, port, time, kind (Pass / Fail / Abort /
None), data_set (yes = a run with a usable log), pc, test_code, firmware, parity_with_latest_pct. A "family" is one (serial, test, port);
only its data-set runs of kind Pass or Fail are compared. Facts are about the RUNS (which PC, which test code build, which firmware, how
much of the datapoint set is shared) and never name a cause. Facts this converter writes carry the source `gondor-history:<file name>`.
"""
from __future__ import annotations

import csv
import os
from datetime import datetime

from .evidence import MAX_FACTS, MAX_TEXT, VERSION, norm_serial
from .gondor_record import SRC as REC_SRC, record_facts

REQUIRED = ("serial", "test", "time", "kind", "data_set", "pc")
SRC = "gondor-history:"
PARITY_LOW = 99.0
MAX_CHANGES = 3


def read_history(paths):
    """-> (rows, problems). One dict per CSV row, with the file name under `_file`. A file that lacks a required column is skipped with an
    error line; unreadable files likewise. Never raises."""
    rows, problems = [], []
    for p in paths:
        try:
            with open(p, encoding="utf-8-sig", newline="") as fh:
                rd = csv.DictReader(fh)
                miss = [c for c in REQUIRED if c not in (rd.fieldnames or [])]
                if miss:
                    problems.append("error: %s is not a Gondor run-history CSV (missing column(s): %s)" % (p, ", ".join(miss)))
                    continue
                for r in rd:
                    r["_file"] = os.path.basename(p)
                    rows.append(r)
        except (OSError, csv.Error, UnicodeDecodeError) as exc:
            problems.append("error: cannot read %s: %s" % (p, exc))
    return rows, problems


def _t(s):
    try:
        return datetime.strptime((s or "").strip(), "%Y-%m-%d %H:%M:%S")
    except ValueError:
        return None


def _pct(s):
    try:
        return float(s)
    except (TypeError, ValueError):
        return None


def _runs(rows):
    """{(serial, test, port): [run, ...] in time order}; only data-set Pass / Fail runs with a readable time."""
    fam = {}
    for r in rows:
        t = _t(r.get("time"))
        if t is None or (r.get("data_set") or "").strip().lower() != "yes" or (r.get("kind") or "").strip() not in ("Pass", "Fail"):
            continue
        k = (norm_serial(r.get("serial", "")), (r.get("test") or "").strip(), (r.get("port") or "").strip())
        if not k[0] or not k[1]:
            continue
        fam.setdefault(k, []).append({"t": t, "kind": r["kind"].strip(), "pc": (r.get("pc") or "").strip(), "code": (r.get("test_code") or "").strip(),
                                      "fw": (r.get("firmware") or "").strip(), "parity": _pct(r.get("parity_with_latest_pct")), "file": r.get("_file", "")})
    for v in fam.values():
        v.sort(key=lambda x: x["t"])
    return fam


def _clip(s):
    return s[:MAX_TEXT]


def _counts(items):
    c = {}
    for x in items:
        c[x] = c.get(x, 0) + 1
    return c


def family_facts(test, port, runs):
    """The facts for one (test, port) family of a unit, newest last. -> [fact dict]"""
    name = test + ((" port " + port) if port else "")
    last = runs[-1]
    day = last["t"].strftime("%Y-%m-%d")
    src = SRC + last["file"]
    out = []

    def add(kind, text, when=day, rank=4):
        out.append({"kind": kind, "text": _clip("%s: %s" % (name, text)), "date": when, "source": src, "_r": rank})
    fails = [r for r in runs if r["kind"] == "Fail"]
    passes = [r for r in runs if r["kind"] == "Pass"]
    fpc, ppc = {r["pc"] for r in fails if r["pc"]}, {r["pc"] for r in passes if r["pc"]}
    if fails and len(fpc) == 1 and (ppc - fpc) and all(r["pc"] for r in fails):
        p = next(iter(fpc))
        same = sum(1 for r in passes if r["pc"] == p)
        add("station", "all %d failing run(s) were on %s; %d passing run(s) on %s%s" % (len(fails), p, len(passes) - same, ", ".join(sorted(ppc - fpc)),
                                                                                     (" (it also passed %d time(s) on %s)" % (same, p)) if same else ""), rank=0)
    pcs = _counts([r["pc"] for r in runs if r["pc"]])
    if len(pcs) > 1:
        add("station", "%d data sets on %d PCs (%s); the latest was on %s" % (len(runs), len(pcs), ", ".join("%s x%d" % (k, pcs[k]) for k in sorted(pcs)), last["pc"] or "an unrecorded PC"))
    for kind, key, label in (("code", "code", "test code build"), ("firmware", "fw", "firmware")):
        ch = [(a, b) for a, b in zip(runs, runs[1:]) if a[key] and b[key] and a[key] != b[key]]
        for a, b in ch[-MAX_CHANGES:]:
            flip = (", result %s -> %s" % (a["kind"], b["kind"])) if a["kind"] != b["kind"] else ""
            add(kind, "%s changed %s -> %s between %s and %s%s" % (label, a[key], b[key], a["t"].strftime("%Y-%m-%d"), b["t"].strftime("%Y-%m-%d"), flip), b["t"].strftime("%Y-%m-%d"), rank=1 if flip else 3)
    if len(runs) >= 2:
        prev = runs[-2]
        if prev["parity"] is not None and prev["parity"] < PARITY_LOW:
            add("note", "the previous data set (%s) covers only %.1f%% of the latest run's datapoints: the test content changed, compare with caution" % (prev["t"].strftime("%Y-%m-%d"), prev["parity"]), rank=2)
    return out


def build_evidence(rows, serials=None, tests=None, failures=None):
    """-> an evidence document (version 1). `serials` restricts to those units (case-insensitive); `tests` to the tests whose name contains any
    of those words (case-insensitive); None = no restriction. A unit has one fact list: when it would exceed MAX_FACTS the most useful facts are
    kept (a failure confined to one PC, then a code / firmware change with a result flip, then a low-parity note, then the other changes, then the
    PC summaries; ties in test order) and the number cut is recorded under `truncated`."""
    want = None if serials is None else {norm_serial(s) for s in serials}
    words = None if tests is None else [str(t).strip().lower() for t in tests if str(t).strip()]
    units, cut = {}, {}
    for (ser, test, port), runs in sorted(_runs(rows).items()):
        if want is not None and ser not in want:
            continue
        if words and not any(w in test.lower() for w in words):
            continue
        for f in family_facts(test, port, runs):
            units.setdefault(ser, {"facts": []})["facts"].append(f)
    for ser, fl in record_facts(rows, failures, want, words).items():     # record-mode columns / failures CSV (nothing for a history CSV with no failures)
        units.setdefault(ser, {"facts": []})["facts"].extend(fl)
    for ser, u in units.items():
        fl = sorted(u["facts"], key=lambda f: f["_r"])        # stable: test order within a rank
        if len(fl) > MAX_FACTS:
            cut[ser] = len(fl) - MAX_FACTS
        u["facts"] = [{k: v for k, v in f.items() if k != "_r"} for f in fl[:MAX_FACTS]]
    doc = {"version": VERSION, "source": "gondor run-history CSV", "generated": datetime.now().strftime("%Y-%m-%d"), "units": units}
    if cut:
        doc["truncated"] = cut
    return doc


def merge(existing, new):
    """New evidence over an existing document: every fact whose source starts with `gondor-history:` or `gondor-record:` is replaced (for the units in `new`
    and for units no longer present); every other fact (hand-entered, another tool) is kept. -> a document."""
    out = {"version": VERSION, "source": new.get("source"), "generated": new.get("generated"), "units": {}}
    if new.get("truncated"):
        out["truncated"] = new["truncated"]
    old = existing.get("units", {}) if isinstance(existing, dict) and isinstance(existing.get("units"), dict) else {}
    for ser, ent in old.items():
        keep = [f for f in (ent.get("facts") if isinstance(ent, dict) and isinstance(ent.get("facts"), list) else [])
                if isinstance(f, dict) and not str(f.get("source", "")).startswith((SRC, REC_SRC))]
        if keep:
            out["units"][ser] = {"facts": keep}
    for ser, ent in new["units"].items():
        out["units"].setdefault(ser, {"facts": []})["facts"].extend(ent["facts"])
        out["units"][ser]["facts"] = out["units"][ser]["facts"][:MAX_FACTS]
    return out
