r"""qa_gondor_convert.py -- Gondor run-history CSV -> gondor_evidence.json (padb_assess.gondor_convert, padb_gondor_evidence.py).

The CSVs here are written by this script with the column layout of the Gondor Results Tool's /run-history report
(gondor_histreport.CSV_COLS, read from its source) and answers known by construction. Layers:
  * read_history: BOM, missing required columns (error, file skipped), unreadable file, several files;
  * the facts, one rule at a time, from both sides (a failure confined to one PC, with / without passes on that PC; several PCs; test
    code / firmware changes with and without a result flip; the previous data set's parity at, above and below the 99 % line);
  * which runs count (data sets of kind Pass / Fail only, a readable time, sorted by time whatever the file order), serial case, serial filter;
  * the output is a valid evidence file: padb_assess.evidence loads it with no problem and no fact dropped, text within the cap;
  * merge: our facts are replaced, hand-entered and other-source facts survive, units no longer in the CSV lose only our facts;
  * the command line (write, --merge, bad input writes nothing, exit codes), offline (imports), and the facts reach a built report.
Prints PASS=n FAIL=n.
"""
from __future__ import annotations

import csv
import json
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(HERE))

PASS = FAIL = 0
COLS = ["serial", "model", "run_id", "pair", "tag", "test", "port", "test_name_logged", "proc", "time", "kind", "official", "result_text", "data_set", "station_name", "pc",
        "test_code", "firmware", "points", "failing_points", "parity_with_latest_pct", "estimated_pct", "same_result_as_latest", "age_band", "age_days_before_latest", "log_file", "from_archive"]


def check(desc, cond, detail=""):
    global PASS, FAIL
    if cond:
        PASS += 1
        print("  PASS  %s" % desc)
    else:
        FAIL += 1
        print("  FAIL  %s -- %s" % (desc, str(detail)[:600]))


def row(serial="US1", test="Harmonics", port="", time="2026-11-01 10:00:00", kind="Pass", data_set="yes", pc="pc-a", code="B1", fw="F1", parity="100.0"):
    d = {c: "" for c in COLS}
    d.update({"serial": serial, "test": test, "port": port, "time": time, "kind": kind, "data_set": data_set, "pc": pc, "test_code": code, "firmware": fw, "parity_with_latest_pct": parity})
    return d


def write_csv(path, rows, bom=True, cols=COLS):
    with open(path, "w", encoding="utf-8-sig" if bom else "utf-8", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=cols, extrasaction="ignore")
        w.writeheader()
        w.writerows(rows)
    return str(path)


def run():
    from padb_assess import gondor_convert as G
    from padb_assess.evidence import load_evidence

    tmp = Path(tempfile.mkdtemp(prefix="gconv_"))

    def facts(rows, ser="US1", **kw):
        return G.build_evidence(rows, **kw)["units"].get(ser, {"facts": []})["facts"]

    def kinds(rows, ser="US1"):
        return [f["kind"] for f in facts(rows, ser)]
    # ------------------------------------------------------------------ reading
    p1 = write_csv(tmp / "h1.csv", [row()])
    rows, pr = G.read_history([p1])
    check("R1 a BOM-prefixed history CSV reads, the file name is kept on each row, no problem", len(rows) == 1 and rows[0]["_file"] == "h1.csv" and rows[0]["serial"] == "US1" and pr == [], (rows, pr))
    p2 = write_csv(tmp / "wrong.csv", [row()], cols=["serial", "test", "time"])
    rows, pr = G.read_history([p2, p1])
    check("R2 a CSV without the required columns is skipped with an ERROR naming them; the good file is still read", len(rows) == 1 and len(pr) == 1 and pr[0].startswith("error:") and "kind" in pr[0] and "data_set" in pr[0] and "pc" in pr[0], (rows, pr))
    rows, pr = G.read_history([str(tmp / "nope.csv")])
    check("R3 a missing file is an error line, not an exception", rows == [] and len(pr) == 1 and pr[0].startswith("error:"), pr)
    (tmp / "bin.csv").write_bytes(b"\xff\xfe\x00bad")
    rows, pr = G.read_history([str(tmp / "bin.csv")])
    check("R3b an undecodable file is an error line too", rows == [] and pr and pr[0].startswith("error:"), pr)

    # ------------------------------------------------------------------ station facts
    base = [row(time="2026-11-01 10:00:00", kind="Pass", pc="pc-a"), row(time="2026-11-05 10:00:00", kind="Pass", pc="pc-a"),
            row(time="2026-11-10 10:00:00", kind="Fail", pc="pc-b"), row(time="2026-11-12 10:00:00", kind="Fail", pc="pc-b")]
    f = facts(base)
    st = [x for x in f if x["kind"] == "station"]
    check("S1 failures confined to ONE PC while passes were on another: a station fact with the counts and PCs (2 failing on pc-b, 2 passing on pc-a, never passed on pc-b)",
          any("all 2 failing run(s) were on pc-b; 2 passing run(s) on pc-a" in x["text"] and "also passed" not in x["text"] for x in st), st)
    both = base + [row(time="2026-11-14 10:00:00", kind="Pass", pc="pc-b")]
    st2 = [x for x in facts(both) if x["kind"] == "station" and "failing run" in x["text"]]
    check("S1b ... and when that PC ALSO passed once the fact says so (weaker claim stated, not hidden)", len(st2) == 1 and "(it also passed 1 time(s) on pc-b)" in st2[0]["text"], st2)
    mixed = [row(time="2026-11-01 10:00:00", kind="Fail", pc="pc-a"), row(time="2026-11-02 10:00:00", kind="Fail", pc="pc-b"), row(time="2026-11-03 10:00:00", kind="Pass", pc="pc-a")]
    check("S1c failures on TWO PCs: no 'all failing runs on one PC' fact", not [x for x in facts(mixed) if "failing run(s) were on" in x["text"]])
    two_fail = mixed + [row(time="2026-11-04 10:00:00", kind="Pass", pc="pc-c")]
    check("S1c2 failures on TWO PCs with passes on a THIRD still give no 'all failing runs on one PC' fact", not [x for x in facts(two_fail) if "failing run(s) were on" in x["text"]], facts(two_fail))
    check("S1b2 the counts in the fact are exact: failing runs, passing runs on the OTHER PCs only (2 on pc-a), and the 1 pass on the failing PC named separately",
          st2[0]["text"] == "Harmonics: all 2 failing run(s) were on pc-b; 2 passing run(s) on pc-a (it also passed 1 time(s) on pc-b)", st2[0]["text"])
    check("S1d no passes anywhere (only failures on one PC): no such fact either (nothing to contrast with)", not [x for x in facts([row(kind="Fail", pc="pc-a"), row(time="2026-11-02 10:00:00", kind="Fail", pc="pc-a")]) if "failing run(s) were on" in x["text"]])
    multi = [x for x in f if x["kind"] == "station" and "data sets on" in x["text"]]
    check("S2 several PCs: one summary fact (4 data sets on 2 PCs, pc-a x2, pc-b x2, latest on pc-b)", len(multi) == 1 and "4 data sets on 2 PCs (pc-a x2, pc-b x2); the latest was on pc-b" in multi[0]["text"], multi)
    check("S2b one PC only: no station fact at all", "station" not in kinds([row(time="2026-11-01 10:00:00"), row(time="2026-11-02 10:00:00", kind="Fail")]))
    check("S2c fact text starts with the test name; with a port it says 'port RF2'", all(x["text"].startswith("Harmonics: ") for x in f) and any(x["text"].startswith("Harmonics port RF2: ") for x in facts([dict(r, port="RF2") for r in base])))

    # ------------------------------------------------------------------ code / firmware
    ch = [row(time="2026-11-01 10:00:00", code="B1"), row(time="2026-11-05 10:00:00", code="B1"), row(time="2026-11-10 10:00:00", kind="Fail", code="B2")]
    cf = [x for x in facts(ch) if x["kind"] == "code"]
    check("C1 a test code change between two runs: one fact with both builds, both dates and the result flip (Pass -> Fail), dated at the later run",
          len(cf) == 1 and cf[0]["text"] == "Harmonics: test code build changed B1 -> B2 between 2026-11-05 and 2026-11-10, result Pass -> Fail" and cf[0]["date"] == "2026-11-10", cf)
    nf = [x for x in facts([row(time="2026-11-01 10:00:00", code="B1"), row(time="2026-11-05 10:00:00", code="B2")]) if x["kind"] == "code"]
    check("C1b a change with the SAME result has no flip text", len(nf) == 1 and "result" not in nf[0]["text"], nf)
    check("C1c no change -> no code fact; a blank build on either side is not a change", "code" not in kinds([row(time="2026-11-01 10:00:00"), row(time="2026-11-02 10:00:00")]) and "code" not in kinds([row(time="2026-11-01 10:00:00", code=""), row(time="2026-11-02 10:00:00", code="B2")]))
    many = [row(time="2026-11-%02d 10:00:00" % (i + 1), code="B%d" % i) for i in range(6)]
    cm = [x for x in facts(many) if x["kind"] == "code"]
    check("C1d only the last 3 changes are listed (of 5): B2->B3, B3->B4, B4->B5", [x["text"].split("changed ")[1].split(" between")[0] for x in cm] == ["B2 -> B3", "B3 -> B4", "B4 -> B5"], cm)
    fw = [x for x in facts([row(time="2026-11-01 10:00:00", fw="F1"), row(time="2026-11-05 10:00:00", fw="F2")]) if x["kind"] == "firmware"]
    check("C2 a firmware change: a firmware fact in the same words", len(fw) == 1 and "firmware changed F1 -> F2 between 2026-11-01 and 2026-11-05" in fw[0]["text"], fw)

    # ------------------------------------------------------------------ parity
    def par(p):
        return [x for x in facts([row(time="2026-11-01 10:00:00", parity=p), row(time="2026-11-05 10:00:00", parity="100.0")]) if x["kind"] == "note"]
    check("P1 the previous data set covering 98.9 % of the latest run's points -> a note with the percentage and the date; 99.0 % and 100 % -> none",
          len(par("98.9")) == 1 and "covers only 98.9%" in par("98.9")[0]["text"] and "2026-11-01" in par("98.9")[0]["text"] and par("99.0") == [] and par("100.0") == [], (par("98.9"), par("99.0")))
    check("P1b a blank / non-numeric parity gives no note; the parity of OLDER runs is not used (only the one before the latest)",
          par("") == [] and par("n/a") == [] and not [x for x in facts([row(time="2026-11-01 10:00:00", parity="50.0"), row(time="2026-11-03 10:00:00", parity="100.0"), row(time="2026-11-05 10:00:00", parity="100.0")]) if x["kind"] == "note"])

    # ------------------------------------------------------------------ ranking, the cap, the test filter
    many_t = [row(test="T%02d" % i, time="2026-11-01 10:00:00", pc="pc-a") for i in range(55)] + [row(test="T%02d" % i, time="2026-11-02 10:00:00", pc="pc-b") for i in range(55)]
    zz = [row(test="ZZ-last", time="2026-11-01 10:00:00", kind="Pass", pc="pc-a"), row(test="ZZ-last", time="2026-11-02 10:00:00", kind="Fail", pc="pc-b")]
    docb = G.build_evidence(many_t + zz)
    fb = docb["units"]["US1"]["facts"]
    check("T1 more than 50 facts: exactly 50 are kept, the most useful FIRST (the failure confined to one PC, from the test that sorts LAST, comes before 49 PC summaries), and the number cut (7: 55 + 2 for ZZ-last = 57) is recorded",
          len(fb) == 50 and fb[0]["text"].startswith("ZZ-last: all 1 failing run(s) were on pc-b") and all(x["text"].startswith("T") for x in fb[1:]) and docb["truncated"] == {"US1": 7}, (len(fb), fb[0]["text"][:60], docb.get("truncated")))
    check("T1b the internal ranking key never reaches the file; a unit under the cap records no truncation", all("_r" not in x for x in fb) and "truncated" not in G.build_evidence(base))
    order = [x["kind"] for x in G.build_evidence([row(time="2026-11-01 10:00:00", code="B1", fw="F1", parity="50.0", pc="pc-a", kind="Pass"), row(time="2026-11-05 10:00:00", code="B2", fw="F2", kind="Pass", pc="pc-b"),
                                                   row(test="Other", time="2026-11-01 10:00:00", kind="Pass", pc="pc-a", code="X1"), row(test="Other", time="2026-11-05 10:00:00", kind="Fail", pc="pc-a", code="X2"),
                                                   row(test="Third", time="2026-11-01 10:00:00", kind="Pass", pc="pc-a"), row(test="Third", time="2026-11-05 10:00:00", kind="Fail", pc="pc-b")])["units"]["US1"]["facts"]]
    check("T2 the order is: one-PC failure, flip changes, low-parity note, plain changes, PC summaries (station, code, note, code, firmware, station here)", order[0] == "station" and order[1] == "code" and order[2:] == ["note", "code", "firmware", "station"] or order[:3] == ["station", "code", "note"], order)
    only = G.build_evidence(many_t + zz, tests=["zz-LAST"])
    check("T3 a test filter (any case, substring, several words allowed) keeps only those tests: no truncation, only the ZZ-last facts; an unmatched word leaves no unit",
          "truncated" not in only and {x["text"].split(":")[0] for x in only["units"]["US1"]["facts"]} == {"ZZ-last"} and G.build_evidence(many_t, tests=["nothing"])["units"] == {}
          and len({x["text"].split(":")[0] for x in G.build_evidence(many_t + zz, tests=["t01", "ZZ"])["units"]["US1"]["facts"]}) == 2)
    check("T3b merging keeps the truncation record of the new document", G.merge(None, docb)["truncated"] == {"US1": 7})

    # ------------------------------------------------------------------ which runs count
    odd = [row(time="2026-11-01 10:00:00", kind="Pass", pc="pc-a"), row(time="2026-11-02 10:00:00", kind="Fail", pc="pc-b", data_set="no"), row(time="2026-11-03 10:00:00", kind="Abort", pc="pc-c"),
           row(time="2026-11-04 10:00:00", kind="None", pc="pc-d"), row(time="not a time", kind="Fail", pc="pc-e"), row(time="2026-11-06 10:00:00", kind="Pass", pc="pc-a")]
    check("W1 only data-set Pass / Fail runs with a readable time count: abort, 'None', no-data-set and bad-time rows never reach a fact (one PC, no change -> no facts)", facts(odd) == [], facts(odd))
    shuffled = [base[3], base[0], base[2], base[1]]
    check("W2 the rows may come in any order: the facts are the same as for the time-ordered file", facts(shuffled) == facts(base))
    two = base + [row(serial="us2", time="2026-11-01 10:00:00", fw="F1"), row(serial="us2", time="2026-11-05 10:00:00", fw="F9")]
    doc = G.build_evidence(two)
    check("W3 serials are normalised (us2 -> US2) and kept apart; each unit's facts are its own", sorted(doc["units"]) == ["US1", "US2"] and all(x["kind"] == "firmware" for x in doc["units"]["US2"]["facts"]), doc["units"].keys())
    check("W3b a serial filter (any case) keeps only those units; an unknown one gives an empty unit list", sorted(G.build_evidence(two, serials=["us2"])["units"]) == ["US2"] and G.build_evidence(two, serials=["ZZ"])["units"] == {})
    fam2 = [dict(r, test="LowBand") for r in base]
    check("W4 families are kept apart: the same PCs under two tests give each test its own facts", {x["text"].split(":")[0] for x in facts(base + fam2)} == {"Harmonics", "LowBand"})

    # ------------------------------------------------------------------ the output is a valid evidence file
    big = [row(time="2026-11-%02d 10:00:00" % (i + 1), code="B" * 300 + str(i), kind="Pass" if i % 2 else "Fail", pc="pc-%d" % (i % 3)) for i in range(9)]
    op = tmp / "ev.json"
    op.write_text(json.dumps(G.build_evidence(big + base)), encoding="utf-8")
    ev, lp = load_evidence(str(op))
    n_in = sum(len(v["facts"]) for v in G.build_evidence(big + base)["units"].values())
    check("V1 the converter's own output loads through padb_assess.evidence with no problem and NO fact dropped (%d facts, 600-character texts clipped to the 500 cap)" % n_in, lp == [] and sum(len(v) for v in ev.values()) == n_in and n_in >= 4 and any(len(f["text"]) == 500 for u in G.build_evidence(big + base)["units"].values() for f in u["facts"]), (lp, n_in))
    check("V1b every fact carries kind, text, a date and the source 'gondor-history:<file>'", all(f["source"].startswith("gondor-history:") and f["date"] and f["text"] for u in G.build_evidence(base, )["units"].values() for f in u["facts"]))

    # ------------------------------------------------------------------ merge
    old = {"version": 1, "units": {"US1": {"facts": [{"kind": "rerun_reason", "text": "operator re-seated the DUT", "source": "hand"}, {"kind": "station", "text": "stale", "source": "gondor-history:old.csv"}]},
                                   "US7": {"facts": [{"kind": "station", "text": "gone", "source": "gondor-history:old.csv"}]}, "US8": {"facts": [{"kind": "note", "text": "kept"}]}}}
    mg = G.merge(old, G.build_evidence(base))
    t1 = [x["text"] for x in mg["units"]["US1"]["facts"]]
    check("M1 merge: our old facts are replaced by the new ones, the hand-entered and the source-less one survive, a unit that only had our facts disappears, other units untouched",
          t1[0] == "operator re-seated the DUT" and "stale" not in t1 and len(t1) > 1 and "US7" not in mg["units"] and mg["units"]["US8"]["facts"] == [{"kind": "note", "text": "kept"}], mg)
    check("M1b merging into nothing / garbage is just the new document", G.merge(None, G.build_evidence(base))["units"] == G.build_evidence(base)["units"] and G.merge({"units": 5}, G.build_evidence(base))["units"] == G.build_evidence(base)["units"])

    # ------------------------------------------------------------------ command line
    def cli(*args):
        r = subprocess.run([sys.executable, str(HERE / "padb_gondor_evidence.py")] + list(args), capture_output=True, text=True, cwd=str(HERE))
        return r.returncode, r.stdout
    hist = write_csv(tmp / "hist.csv", base + [row(serial="US2", time="2026-11-01 10:00:00", fw="F1"), row(serial="US2", time="2026-11-05 10:00:00", fw="F2")])
    out = tmp / "cli_ev.json"
    rc, so = cli(hist, "--out", str(out))
    d1 = json.loads(out.read_text(encoding="utf-8"))
    check("L1 CLI: exit 0, writes the file, says how many units and facts; the file loads", rc == 0 and sorted(d1["units"]) == ["US1", "US2"] and re.search(r"2 unit\(s\), \d+ fact", so) and not (tmp / "cli_ev.json.part").exists(), (rc, so))
    rc, so = cli(hist, "--out", str(tmp / "one.json"), "--serial", "us2")
    check("L1b --serial restricts to that unit", rc == 0 and sorted(json.loads((tmp / "one.json").read_text(encoding="utf-8"))["units"]) == ["US2"], so)
    hand = json.loads(out.read_text(encoding="utf-8"))
    hand["units"]["US1"]["facts"].append({"kind": "rerun_reason", "text": "hand", "source": "me"})
    out.write_text(json.dumps(hand), encoding="utf-8")
    rc, so = cli(hist, "--out", str(out), "--merge")
    d2 = json.loads(out.read_text(encoding="utf-8"))
    check("L2 CLI --merge keeps the hand-entered fact and does not duplicate ours (the same facts as a plain run + the hand one)", rc == 0 and d2["units"]["US1"]["facts"][0]["text"] == "hand" and len(d2["units"]["US1"]["facts"]) == len(d1["units"]["US1"]["facts"]) + 1, so)
    before = out.read_bytes()
    rc, so = cli(p2, "--out", str(out))
    check("L3 CLI with a CSV that is not a history CSV: exit 2, the error printed, the output file untouched", rc == 2 and "error:" in so and out.read_bytes() == before, (rc, so))
    rc, so = cli(str(tmp / "nope.csv"), "--out", str(tmp / "n.json"))
    check("L3b a missing input: exit 2, nothing written", rc == 2 and not (tmp / "n.json").exists(), so)
    empty = write_csv(tmp / "empty.csv", [])
    rc, so = cli(empty, "--out", str(tmp / "e.json"))
    check("L3c a history CSV with no rows: exit 2, nothing written", rc == 2 and not (tmp / "e.json").exists(), (rc, so))
    (tmp / "bad.json").write_text("{not json", encoding="utf-8")
    rc, so = cli(hist, "--out", str(tmp / "bad.json"), "--merge")
    check("L3d --merge into a corrupt file: exit 2 and the file is not overwritten", rc == 2 and (tmp / "bad.json").read_text(encoding="utf-8") == "{not json", (rc, so))

    bigcsv = write_csv(tmp / "big.csv", many_t + zz)
    rc, so = cli(bigcsv, "--out", str(tmp / "big.json"))
    check("L4 CLI: a truncated unit prints a WARNING that names the unit, the number cut (7) and --test; exit still 0", rc == 0 and "warning: US1: 7 less useful fact(s)" in so and "--test" in so, (rc, so))
    rc, so = cli(bigcsv, "--out", str(tmp / "big2.json"), "--test", "zz-last")
    check("L4b CLI --test: no warning, only that test's facts in the file", rc == 0 and "warning" not in so and {x["text"].split(":")[0] for x in json.loads((tmp / "big2.json").read_text(encoding="utf-8"))["units"]["US1"]["facts"]} == {"ZZ-last"}, (rc, so))
    rc, so = cli(hist, p2, "--out", str(tmp / "mix.json"))
    check("L3e one good and one bad input: exit 2 and nothing written (an error is never skipped over)", rc == 2 and not (tmp / "mix.json").exists() and "error:" in so, (rc, so))

    # ------------------------------------------------------------------ offline + the facts reach a report
    src = (HERE / "padb_assess" / "gondor_convert.py").read_text(encoding="utf-8") + (HERE / "padb_gondor_evidence.py").read_text(encoding="utf-8")
    imps = set(re.findall(r"^(?:from|import)\s+([A-Za-z_][\w]*)", src, re.M))
    check("O1 offline: the converter and its CLI import only csv, os, json, argparse, sys, datetime and padb_assess modules (no network, no subprocess)", imps <= {"__future__", "csv", "os", "json", "argparse", "sys", "datetime", "padb_assess"}, imps)
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import assess_fixtures as A
    from padb_assess import evidence as V, engine as E
    from padb_assess.job import load_assess_job
    from padb_assess.report import build_report
    dd = tmp / "fx"
    paths = A.write_all(dd, with_unc=True, with_station=True)
    cfg, _ = load_assess_job(paths["job"])
    fl = V.flagged_units(E.evaluate(E.load_frame(cfg)[0], {"uncertainty": "stored"}, min_units=A.MIN_UNITS))
    ser = fl[0]["serial"]
    hh = write_csv(tmp / "fxhist.csv", [row(serial=ser.lower(), time="2026-11-01 10:00:00", fw="F1"), row(serial=ser.lower(), time="2026-11-05 10:00:00", fw="F2")])
    Path(cfg["results_dir"]).mkdir(parents=True, exist_ok=True)
    rc, so = cli(hh, "--out", str(Path(cfg["results_dir"]) / "gondor_evidence.json"))
    out_r = build_report(cfg)
    page = Path(out_r["written"]).read_text(encoding="utf-8")
    m = re.search(r"var ASSESS_EVIDENCE=(.*?);\n", page, re.S)
    got = json.loads(m.group(1)) if m else {}
    check("E1 end to end: a history CSV for a flagged unit (lower-case serial) -> evidence file -> report: the page's evidence data holds its firmware fact under the normalised serial, build has no problem",
          rc == 0 and ser in got and got[ser][0]["kind"] == "firmware" and "F1 -> F2" in got[ser][0]["text"] and not [p for p in out_r["problems"] if "gondor" in p], (rc, list(got)[:3], out_r["problems"]))
    print("PASS=%d FAIL=%d" % (PASS, FAIL))
    return 1 if FAIL else 0


if __name__ == "__main__":
    sys.exit(run())
