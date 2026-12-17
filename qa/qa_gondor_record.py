r"""qa_gondor_record.py -- Gondor record-mode files -> evidence facts (padb_assess.gondor_record, hooked into gondor_convert / padb_gondor_evidence.py).

CSVs are written here in the layout of `gondor_histrecord` (record CSV + <stem>_failures.csv; column names read from real files) with answers known
by construction. Layers:
  * read_failures: BOM, missing columns (error, file skipped), unreadable;
  * failing sub-test facts, each state from both sides (first failure in the latest data set / failing in every data set / still failing /
    cleared), exact counts, worst margin + date + unit, latest-run counts, N from the record rows or "unknown", the per-family cap with the
    summary of the rest, a blank margin, families and times kept apart;
  * record-column facts: datapoint-count change, failing points rose / fell, aborts, temperature / humidity split (both sides of every rule);
  * a history CSV (no `changed_since_previous`) and no failures file: output identical to before (no gondor-record fact, same documents);
  * ranking vs the 50-fact cap, serial / test filters, merge (our two sources replaced, hand-entered kept);
  * the command line: auto-detected failures file, --failures, --no-failures, a failures file listed as a CSV, bad input, nothing written;
  * offline imports; the REAL record + failures files of two units when present (independent oracle straight from the raw CSV).
Prints PASS=n FAIL=n.
"""
from __future__ import annotations

import csv
import json
import re
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(HERE))

PASS = FAIL = 0
REC = ["serial", "model", "run_id", "test", "port", "time", "kind", "official", "data_set", "station_name", "pc", "proc", "test_code", "firmware", "temperature_c", "humidity_pct",
       "points", "failing_points", "tightest_margin", "margin_unit", "changed_since_previous", "events", "log_file", "log_url"]
FCOLS = ["serial", "run_id", "test", "port", "time", "kind", "sub_test", "point", "key", "value", "unit", "limit_low", "limit_high", "margin", "log_file", "log_url"]
HISTCOLS = ["serial", "test", "port", "time", "kind", "data_set", "pc", "test_code", "firmware", "points", "failing_points", "parity_with_latest_pct"]
REAL = Path(r"C:\Users\damurray\OneDrive - Keysight Technologies\Bulleit\Gondor-Results\reports")


def check(desc, cond, detail=""):
    global PASS, FAIL
    if cond:
        PASS += 1
        print("  PASS  %s" % desc)
    else:
        FAIL += 1
        print("  FAIL  %s -- %s" % (desc, str(detail)[:700]))


def rrow(day, kind="Fail", serial="US1", test="Phase Noise", port="RF1", **kw):
    d = {c: "" for c in REC}
    d.update({"serial": serial, "test": test, "port": port, "time": "2026-11-%02d 10:00:00" % day, "kind": kind, "data_set": "yes" if kind in ("Pass", "Fail") else "no",
              "pc": "pc-a", "changed_since_previous": ""})
    d.update(kw)
    return d


def frow(day, sub="Sub A", margin="-1.5", unit="dBc/Hz", serial="US1", test="Phase Noise", port="RF1", **kw):
    d = {c: "" for c in FCOLS}
    d.update({"serial": serial, "test": test, "port": port, "time": "2026-11-%02d 10:00:00" % day, "kind": "Fail", "sub_test": sub, "margin": margin, "unit": unit})
    d.update(kw)
    return d


def wcsv(path, rows, cols, bom=True):
    with open(path, "w", encoding="utf-8-sig" if bom else "utf-8", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=cols, extrasaction="ignore")
        w.writeheader()
        w.writerows(rows)
    return str(path)


def facts_of_unit(path, ser):
    return json.loads(Path(path).read_text(encoding="utf-8"))["units"].get(ser, {}).get("facts", [])


def run():
    from padb_assess import gondor_convert as G
    from padb_assess import gondor_record as R
    from padb_assess.evidence import load_evidence

    tmp = Path(tempfile.mkdtemp(prefix="grec_"))

    def sread(rows):
        return [dict(r, _file="rec.csv") for r in rows]

    def fread(rows):
        return [dict(r, _file="rec_failures.csv") for r in rows]

    def ev(rows, fails=(), ser="US1", **kw):
        return R.record_facts(sread(rows), fread(fails), **kw).get(ser, [])

    def txt(rows, fails=(), **kw):
        return [f["text"] for f in ev(rows, fails, **kw)]
    # ------------------------------------------------------------------ reading
    p = wcsv(tmp / "f.csv", [frow(1)], FCOLS)
    rows, pr = R.read_failures([p])
    check("R1 a BOM-prefixed failures CSV reads, file name kept, no problem", len(rows) == 1 and rows[0]["_file"] == "f.csv" and pr == [], (rows, pr))
    bad = wcsv(tmp / "b.csv", [frow(1)], ["serial", "test", "time"])
    rows, pr = R.read_failures([bad, p])
    check("R2 a file lacking required columns -> an ERROR naming them (sub_test, margin), the good file still read", len(rows) == 1 and len(pr) == 1 and pr[0].startswith("error:") and "sub_test" in pr[0] and "margin" in pr[0], (rows, pr))
    rows, pr = R.read_failures([str(tmp / "nope.csv")])
    check("R3 a missing file is an error line, not an exception", rows == [] and len(pr) == 1 and pr[0].startswith("error:"), pr)
    (tmp / "bin.csv").write_bytes(b"\xff\xfe\x00bad")
    rows, pr = R.read_failures([str(tmp / "bin.csv")])
    check("R3b an undecodable file is an error line", rows == [] and pr and pr[0].startswith("error:"), pr)

    # ------------------------------------------------------------------ failing sub-test facts
    five = [rrow(d, kind="Fail" if d != 4 else "Pass") for d in (1, 2, 3, 4, 5)]       # 5 data sets; latest = day 5
    fa = [frow(1, margin="-1.0"), frow(2, margin="-2.5"), frow(2, margin="-0.5"), frow(5, margin="-0.7"), frow(5, margin="-0.9")]
    t = txt(five, fa)
    check("F1 still failing (3 of 5 data sets): exact text -- counts, worst margin -2.5 on 11-02 with its unit, latest data set 2 points worst -0.9",
          t == ["Phase Noise port RF1: sub-test 'Sub A' had failing points in 3 of 5 data set(s); worst margin -2.5 dBc/Hz (2026-11-02); latest data set (2026-11-05): 2 failing point(s), worst -0.9 dBc/Hz"], t)
    first = txt(five, [frow(5, margin="-0.7")])
    check("F2 a sub-test failing ONLY in the latest data set (of 5): 'first failure ... in the latest data set', rank 0",
          len(first) == 1 and "had failing points in 1 of 5 data set(s)" in first[0] and first[0].endswith("first failure of this sub-test is in the latest data set (2026-11-05)") and ev(five, [frow(5)])[0]["_r"] == 0, first)
    one_run = [rrow(5)]
    check("F2b ... but with ONE data set only, 'first failure' is NOT claimed (nothing earlier to compare): the latest-run wording instead",
          "first failure" not in txt(one_run, [frow(5)])[0] and "latest data set (2026-11-05): 1 failing point(s)" in txt(one_run, [frow(5)])[0], txt(one_run, [frow(5)]))
    cleared = txt(five, [frow(1, margin="-1.0"), frow(2, margin="-1.0")])
    check("F3 failed earlier, nothing in the latest data set: 'no failing point in the latest data set', rank 2",
          len(cleared) == 1 and "had failing points in 2 of 5" in cleared[0] and cleared[0].endswith("no failing point in the latest data set (2026-11-05)") and ev(five, [frow(1), frow(2)])[0]["_r"] == 2, cleared)
    check("F2c with ONE data set a failing sub-test is 'still failing' (rank 1), not 'every data set' (rank 0): a single run proves no recurrence", ev(one_run, [frow(5)])[0]["_r"] == 1)
    check("F2d a 600-character sub-test name: the fact text is clipped to the 500 cap", len(ev(five, [frow(5, sub="x" * 600)])[0]["text"]) == 500)
    every = [rrow(d) for d in (1, 2, 3)]
    ee = ev(every, [frow(1), frow(2), frow(3)])
    check("F4 failing in EVERY data set (3 of 3): rank 0; failing in the latest and some earlier (2 of 3) rank 1; so a recurring sub-test outranks a one-off",
          ee[0]["_r"] == 0 and "in 3 of 3 data set(s)" in ee[0]["text"] and ev(every, [frow(2), frow(3)])[0]["_r"] == 1, [(f["_r"], f["text"][:60]) for f in ee])
    check("F4b the fact's date is the LAST failing data set (day 2 here, not the latest data set day 5)", ev(five, [frow(1), frow(2)])[0]["date"] == "2026-11-02" and ev(five, fa)[0]["date"] == "2026-11-05")
    two_sub = ev(five, [frow(5, sub="Mild", margin="-0.1"), frow(5, sub="Bad", margin="-9"), frow(1, sub="Old", margin="-5")])
    check("F5 several sub-tests of one family: one fact each, ordered by rank then the WORST margin first (Bad -9 before Mild -0.1 before the cleared one)",
          [f["text"].split("'")[1] for f in two_sub] == ["Bad", "Mild", "Old"], [f["text"][:50] for f in two_sub])
    seven = [frow(5, sub="S%d" % i, margin="-%d" % (i + 1)) for i in range(7)]
    s7 = ev(five, seven)
    check("F6 more than 5 failing sub-tests in a family: the 5 worst get a fact, ONE summary names the other 2 (S1 = -2 and S0 = -1), rank 3 -- nothing silently lost",
          len(s7) == 6 and [f["text"].split("'")[1] for f in s7[:5]] == ["S6", "S5", "S4", "S3", "S2"] and "2 more failing sub-test(s): S1; S0" in s7[5]["text"] and s7[5]["_r"] == 3, [f["text"][:70] for f in s7])
    nm = ev(five, [frow(5, sub="S%d" % i, margin="-%d" % (i + 1)) for i in range(14)])
    check("F6b the summary lists at most 6 names then '...'", "9 more failing sub-test(s):" in nm[5]["text"] and nm[5]["text"].endswith("; ...") and nm[5]["text"].count(";") == 6, nm[5]["text"])
    blank = txt(five, [frow(5, margin=""), frow(2, margin="n/a")])
    check("F7 blank / non-numeric margins: still counted as failing points, no worst-margin clause, no crash", len(blank) == 1 and "had failing points in 2 of 5" in blank[0] and "worst margin" not in blank[0] and "1 failing point(s)" in blank[0], blank)
    ports = ev([rrow(5, port="RF1"), rrow(5, port="RF2")], [frow(5, port="RF2")])
    check("F8 families are kept apart: a failure on RF2 never appears on RF1's facts (name says 'port RF2'; no RF1 fact)", len(ports) == 1 and ports[0]["text"].startswith("Phase Noise port RF2: "), [f["text"][:40] for f in ports])
    tests2 = R.record_facts(sread([rrow(5, test="T1", run_id="01.01"), rrow(5, test="T2", run_id="01.01")]), fread([frow(5, test="T2", run_id="01.01")]))
    check("F8b the SAME run_id under two tests is not mixed: only T2 gets the fact", len(tests2["US1"]) == 1 and tests2["US1"][0]["text"].startswith("T2 port RF1: "), tests2)
    nrec = R.record_facts([], fread([frow(1), frow(3)]))["US1"]
    check("F9 failures with NO record rows: facts still made, with '(data set count unknown)' instead of a made-up N; latest = newest failing time",
          len(nrec) == 1 and "in 2 (data set count unknown)" in nrec[0]["text"] and "latest data set (2026-11-03)" in nrec[0]["text"], nrec)
    check("F9b the source names the failures file", nrec[0]["source"] == "gondor-record:rec_failures.csv" and ev(five, fa)[0]["source"] == "gondor-record:rec_failures.csv")
    check("F10 a failures row with no readable time / serial / sub_test is ignored", R.record_facts([], fread([frow(1, sub=""), dict(frow(1), time="x"), frow(1, serial="")])) == {})
    check("F10b serials are normalised (us1 -> US1)", "US1" in R.record_facts(sread([rrow(5, serial="us1")]), fread([frow(5, serial="us1")])))

    # ------------------------------------------------------------------ record-column facts
    pts = [rrow(1, kind="Pass", points="1000"), rrow(2, kind="Pass", points="1000"), rrow(3, kind="Pass", points="50"), rrow(4, kind="Pass", points="1000")]
    pt = [x for x in txt(pts) if "datapoint count" in x]
    check("N1 datapoint count changes: one note per change (the last two), numbers and dates exact, with the compare-with-caution wording",
          pt == ["Phase Noise port RF1: datapoint count changed 1000 -> 50 between 2026-11-02 and 2026-11-03: the test content changed, compare with caution",
                 "Phase Noise port RF1: datapoint count changed 50 -> 1000 between 2026-11-03 and 2026-11-04: the test content changed, compare with caution"], pt)
    check("N1b equal / blank point counts: no note", not [x for x in txt([rrow(1, kind="Pass", points="5"), rrow(2, kind="Pass", points="5"), rrow(3, kind="Pass")]) if "datapoint" in x])
    many_pts = [rrow(d, kind="Pass", points=str(100 + d)) for d in range(1, 6)]
    check("N1c only the LAST two changes of four are listed", len([x for x in txt(many_pts) if "datapoint" in x]) == 2)
    fp = [x for x in txt([rrow(1, failing_points="2"), rrow(2, failing_points="9")]) if "failing points" in x]
    fq = [x for x in txt([rrow(1, failing_points="9"), rrow(2, failing_points="2")]) if "failing points" in x]
    check("N2 failing points between the last two data sets: 'rose 2 (11-01) -> 9 (11-02)' / 'fell 9 -> 2'; unchanged -> none",
          fp == ["Phase Noise port RF1: failing points rose 2 (2026-11-01) -> 9 (2026-11-02)"] and len(fq) == 1 and "fell 9 (2026-11-01) -> 2 (2026-11-02)" in fq[0]
          and not [x for x in txt([rrow(1, failing_points="3"), rrow(2, failing_points="3")]) if "failing points" in x], (fp, fq))
    ab = [x for x in txt([rrow(1), rrow(2, kind="Abort"), rrow(3, kind="Abort"), rrow(4)]) if "aborted" in x]
    check("N3 aborted runs: count, of how many recorded, the latest abort date; none when no aborts", ab == ["Phase Noise port RF1: 2 aborted run(s) among 4 recorded; the latest abort was 2026-11-03"] and not [x for x in txt([rrow(1), rrow(2)]) if "aborted" in x], ab)
    hot = [rrow(1, kind="Pass", temperature_c="20"), rrow(2, kind="Pass", temperature_c="21"), rrow(3, kind="Fail", temperature_c="24"), rrow(4, kind="Fail", temperature_c="25")]
    tp = [x for x in txt(hot) if "temperature" in x]
    check("N4 failing data sets ALL above every passing one on temperature (>= 2 of each): a note with both ranges", tp == ["Phase Noise port RF1: temperature of the failing data sets (24-25) was higher than every passing one (20-21) [C]"], tp)
    ed = [rrow(1, kind="Pass", temperature_c="20"), rrow(2, kind="Pass", temperature_c="21"), rrow(3, kind="Fail", temperature_c="21"), rrow(4, kind="Fail", temperature_c="22")]
    check("N4g failing and passing ranges TOUCHING at one value (21 and 21) are not 'higher than every passing one': no note", not [x for x in txt(ed) if "temperature" in x], txt(ed))
    ed2 = [rrow(1, kind="Pass", temperature_c="21"), rrow(2, kind="Pass", temperature_c="22"), rrow(3, kind="Fail", temperature_c="20"), rrow(4, kind="Fail", temperature_c="21")]
    check("N4h ... and the same touching case on the lower side gives no note either", not [x for x in txt(ed2) if "temperature" in x], txt(ed2))
    swap = {"20": "25", "21": "24", "24": "21", "25": "20"}
    cold = [dict(r, temperature_c=swap[r["temperature_c"]]) for r in hot]
    check("N4b ... all BELOW -> 'lower than'", len([x for x in txt(cold) if "temperature" in x and "lower than" in x]) == 1, txt(cold))
    check("N4c overlapping ranges -> no note", not [x for x in txt([hot[0], hot[1], hot[2], dict(hot[3], temperature_c="20.5")]) if "temperature" in x])
    check("N4d only ONE failing data set -> no note (needs >= 2 of each side)", not [x for x in txt(hot[:3]) if "temperature" in x])
    check("N4e a missing reading on a failing run leaves too few failing readings -> no note", not [x for x in txt([hot[0], hot[1], hot[2], dict(hot[3], temperature_c="")]) if "temperature" in x])
    hum = [dict(r, humidity_pct=r["temperature_c"], temperature_c="") for r in hot]
    check("N4f humidity gets the same rule (own wording and unit)", [x for x in txt(hum) if "humidity" in x] == ["Phase Noise port RF1: humidity of the failing data sets (24-25) was higher than every passing one (20-21) [%]"], txt(hum))
    check("N5 an aborted run never counts toward the point count", not [x for x in txt([rrow(1, kind="Pass", points="5"), rrow(2, kind="Abort", points="9")]) if "datapoint" in x])

    # ------------------------------------------------------------------ history CSVs unchanged
    hrows = [dict({c: "" for c in HISTCOLS}, serial="US1", test="Harmonics", time="2026-11-0%d 10:00:00" % d, kind=k, data_set="yes", pc=pc, test_code="B%d" % (d // 3), points=str(10 * d), failing_points=str(d))
             for d, k, pc in ((1, "Pass", "pc-a"), (2, "Pass", "pc-a"), (4, "Fail", "pc-b"), (5, "Fail", "pc-b"))]
    hr = [dict(r, _file="h.csv") for r in hrows]
    base = G.build_evidence(hr)
    check("H1 a history CSV (no changed_since_previous) with no failures: NO gondor-record fact, and failures=[] / None change nothing",
          not [f for u in base["units"].values() for f in u["facts"] if f["source"].startswith("gondor-record:")] and G.build_evidence(hr, failures=[]) == base and G.build_evidence(hr, failures=None) == base
          and R.record_facts(hr, []) == {}, base)
    hf = R.record_facts(hr, fread([frow(5, test="Harmonics", port="")]))["US1"]
    check("H1b a history CSV with failures given gets the failure facts only (points / failing points are not read from a history file)",
          len(hf) == 1 and "sub-test" in hf[0]["text"], hf)

    # ------------------------------------------------------------------ through build_evidence: ranking, cap, filters, merge
    rec_rows = sread(five)
    doc = G.build_evidence(rec_rows, failures=fread(fa))
    srcs = {f["source"].split(":")[0] for f in doc["units"]["US1"]["facts"]}
    check("B1 build_evidence adds the record facts; each fact has exactly kind/text/date/source (no internal key leaks)",
          "gondor-record" in srcs and all(set(f) == {"kind", "text", "date", "source"} for f in doc["units"]["US1"]["facts"]), srcs)
    op = tmp / "ev.json"
    op.write_text(json.dumps(doc), encoding="utf-8")
    evd, lp = load_evidence(str(op))
    check("B1b evidence.load_evidence accepts the document with no problem and NO fact dropped", lp == [] and sum(len(v) for v in evd.values()) == len(doc["units"]["US1"]["facts"]), lp)
    pcs = [rrow(1, test="T%02d" % i, pc="pc-a", kind="Pass") for i in range(55)] + [rrow(2, test="T%02d" % i, pc="pc-b", kind="Pass") for i in range(55)]
    many = G.build_evidence(sread(pcs + [rrow(1, test="ZZ", kind="Pass"), rrow(2, test="ZZ")]), failures=fread([frow(2, test="ZZ", sub="Recurring")]))
    fl = many["units"]["US1"]["facts"]
    check("B2 the cap: a one-off failing sub-test from the test that sorts LAST is kept (rank 0 sorts first among 57+ facts); the cut count is recorded",
          len(fl) == 50 and any(f["text"].startswith("ZZ port RF1: sub-test 'Recurring'") for f in fl[:3]) and many["truncated"]["US1"] >= 1, (len(fl), [f["text"][:40] for f in fl[:3]], many.get("truncated")))
    only = G.build_evidence(sread(five + [rrow(5, test="Other")]), tests=["other"], failures=fread(fa + [frow(5, test="Other", sub="O")]))
    check("B3 the test filter applies to the failure facts", {f["text"].split(":")[0] for f in only["units"]["US1"]["facts"]} == {"Other port RF1"}, only)
    check("B3b the serial filter too (unknown -> no unit; any case matches)", G.build_evidence(rec_rows, serials=["zz"], failures=fread(fa))["units"] == {} and "US1" in G.build_evidence(rec_rows, serials=["us1"], failures=fread(fa))["units"])
    old = {"version": 1, "units": {"US1": {"facts": [{"kind": "note", "text": "hand", "source": "me"}, {"kind": "note", "text": "old rec", "source": "gondor-record:x.csv"},
                                                     {"kind": "station", "text": "old hist", "source": "gondor-history:x.csv"}]}, "US9": {"facts": [{"kind": "note", "text": "gone", "source": "gondor-record:x.csv"}]}}}
    mg = G.merge(old, doc)
    tt = [f["text"] for f in mg["units"]["US1"]["facts"]]
    check("M1 merge replaces BOTH our sources, keeps the hand-entered fact first, drops a unit that only had ours", tt[0] == "hand" and "old rec" not in tt and "old hist" not in tt and len(tt) > 1 and "US9" not in mg["units"], tt)

    # ------------------------------------------------------------------ command line
    def cli(*args):
        r = subprocess.run([sys.executable, str(HERE / "padb_gondor_evidence.py")] + list(args), capture_output=True, text=True, cwd=str(HERE))
        return r.returncode, r.stdout
    rec_csv = wcsv(tmp / "Gondor_US1_record_1.csv", five, REC)
    wcsv(tmp / "Gondor_US1_record_1_failures.csv", fa, FCOLS)
    o1 = tmp / "c1.json"
    rc, so = cli(rec_csv, "--out", str(o1))
    check("L1 CLI: a record CSV with its <stem>_failures.csv beside it -> the failure facts are included automatically", rc == 0 and any("sub-test 'Sub A'" in f["text"] for f in facts_of_unit(o1, "US1")), (rc, so))
    o2 = tmp / "c2.json"
    rc, so = cli(rec_csv, "--out", str(o2), "--no-failures")
    check("L2 --no-failures leaves them out", rc == 0 and not any("sub-test" in f["text"] for f in facts_of_unit(o2, "US1")), so)
    mv = tmp / "elsewhere"
    mv.mkdir()
    ff = wcsv(mv / "other_name.csv", fa, FCOLS)
    ro = wcsv(mv / "r.csv", five, REC)
    o3 = tmp / "c3.json"
    rc, so = cli(ro, "--out", str(o3))
    check("L3 no failures file beside the record CSV and none named: no failure facts, no error, exit 0", rc == 0 and not any("sub-test" in f["text"] for f in facts_of_unit(o3, "US1")), (rc, so))
    rc, so = cli(ro, "--out", str(o3), "--failures", ff)
    check("L3b --failures names a file anywhere", rc == 0 and any("sub-test 'Sub A'" in f["text"] for f in facts_of_unit(o3, "US1")), (rc, so))
    o4 = tmp / "c4.json"
    rc, so = cli(ro, ff, "--out", str(o4))
    check("L3c a failures file listed among the CSVs is recognised by its sub_test column (not rejected as a bad history CSV)", rc == 0 and any("sub-test 'Sub A'" in f["text"] for f in facts_of_unit(o4, "US1")), (rc, so))
    o5 = tmp / "c5.json"
    rc, so = cli(ff, "--out", str(o5))
    check("L3d a failures file ONLY (no record CSV): exit 0, facts with '(data set count unknown)'", rc == 0 and any("data set count unknown" in f["text"] for f in facts_of_unit(o5, "US1")), (rc, so))
    o6 = tmp / "c6.json"
    rc, so = cli(ro, "--out", str(o6), "--failures", bad)
    check("L4 a bad failures file: exit 2, the error printed, nothing written", rc == 2 and "error:" in so and not o6.exists(), (rc, so))
    o7 = tmp / "c7.json"
    cli(rec_csv, "--out", str(o7), "--merge")
    h = json.loads(o7.read_text(encoding="utf-8"))
    h["units"]["US1"]["facts"].append({"kind": "rerun_reason", "text": "hand", "source": "me"})
    o7.write_text(json.dumps(h), encoding="utf-8")
    n_before = len(facts_of_unit(o7, "US1"))
    rc, so = cli(rec_csv, "--out", str(o7), "--merge")
    check("L5 --merge twice: our facts replaced not duplicated (count unchanged), the hand fact kept", rc == 0 and len(facts_of_unit(o7, "US1")) == n_before and any(f["text"] == "hand" for f in facts_of_unit(o7, "US1")), (rc, so))
    o8 = tmp / "c8.json"
    rc, so = cli(wcsv(mv / "e_failures.csv", [], FCOLS), "--out", str(o8))
    check("L6 an EMPTY failures file alone: exit 2 'no usable rows', nothing written", rc == 2 and not o8.exists(), (rc, so))
    ro2 = wcsv(mv / "r2.csv", [rrow(1, points="9"), rrow(2, points="3")], REC)
    wcsv(mv / "r2_failures.csv", [], FCOLS)
    o9 = tmp / "c9.json"
    rc, so = cli(ro2, "--out", str(o9))
    check("L7 a record CSV beside an EMPTY failures file (a unit with no failures): exit 0, record-column facts only", rc == 0 and any("datapoint count changed 9 -> 3" in f["text"] for f in facts_of_unit(o9, "US1")) and not any("sub-test" in f["text"] for f in facts_of_unit(o9, "US1")), (rc, so))

    # ------------------------------------------------------------------ offline / annotate only
    src = (HERE / "padb_assess" / "gondor_record.py").read_text(encoding="utf-8")
    imps = set(re.findall(r"^(?:from|import)\s+([A-Za-z_][\w]*)", src, re.M))
    check("O1 offline: gondor_record imports only csv, os, datetime (and a padb_assess sibling): no network, no subprocess", imps <= {"__future__", "csv", "os", "datetime"}, imps)
    check("O1b it is never imported by the decision / statistics modules (annotate only)",
          not [n for n in ("engine", "classify", "recommend", "apply", "stats", "sanity", "samplesize", "capability", "drift", "suggest") if "gondor_record" in (HERE / "padb_assess" / (n + ".py")).read_text(encoding="utf-8")])

    # ------------------------------------------------------------------ the real files (independent oracle: the raw CSV)
    # Every real record file that is present is checked (sorted, at most REAL_CAP, the list printed), so a newly saved report adds checks
    # and a missing one removes them; with none present the real-file checks are skipped as an ENVIRONMENT gap, never a failure.
    REAL_CAP = 6
    real = []
    if REAL.exists():
        real = [p for p in sorted(REAL.glob("Gondor_*_record_*.csv")) if not p.stem.endswith("_failures")][:REAL_CAP]
    if not real:
        print("  [ENV] no real Gondor record files in %s: the real-file checks are skipped (environment, not a failure)" % REAL)
    else:
        print("  real files checked (%d): %s" % (len(real), ", ".join(p.name for p in real)))
    for rc_path in real:
        unit = rc_path.name.split("_")[1]
        tag = "REAL %s %s" % (unit, rc_path.stem[-13:])
        fl_path = Path(str(rc_path)[:-4] + "_failures.csv")
        rr = list(csv.DictReader(open(rc_path, encoding="utf-8-sig")))
        ff2 = list(csv.DictReader(open(fl_path, encoding="utf-8-sig"))) if fl_path.exists() else []
        out = tmp / ("real_%s.json" % rc_path.stem)
        rcd, so = cli(str(rc_path), "--out", str(out))
        facts = facts_of_unit(out, unit) if rcd == 0 else []
        if ff2:
            got = [f for f in facts if "sub-test" in f["text"]]
            want = {}
            for r in ff2:
                want.setdefault((r["test"], r["port"], r["sub_test"]), set()).add(r["time"])
            nds = {}
            for r in rr:
                if r["data_set"] == "yes" and r["kind"] in ("Pass", "Fail"):
                    nds.setdefault((r["test"], r["port"]), set()).add(r["time"])
            # the converter lists at most MAX_SUBTESTS sub-tests per (test, port) and folds the rest into one "N more failing" fact
            import padb_assess.gondor_record as _gr
            per_port = {}
            for (test, port, sub) in want:
                per_port.setdefault((test, port), []).append(sub)
            n_listed = sum(min(len(v), _gr.MAX_SUBTESTS) for v in per_port.values())
            more = [f["text"] for f in facts if " more failing sub-test(s)" in f["text"]]
            n_more_expected = sum(1 for v in per_port.values() if len(v) > _gr.MAX_SUBTESTS)
            listed = [f for f in got if " more failing sub-test(s)" not in f["text"]]
            ok = rcd == 0 and len(listed) == n_listed and len(more) == n_more_expected and len(want) >= 1
            for f in listed:
                m = re.match(r"^(.*) port (.*?): sub-test '(.*)' had failing points in (\d+) of (\d+) data set\(s\)", f["text"])
                key = (m.group(1), m.group(2), m.group(3)) if m else None
                ok = ok and key in want and (key[0], key[1]) in nds and int(m.group(4)) == len(want[key]) and int(m.group(5)) == len(nds[(key[0], key[1])])
            for (test, port), subs in per_port.items():
                if len(subs) > _gr.MAX_SUBTESTS:
                    ok = ok and any(t.startswith("%s port %s: %d more failing sub-test(s)" % (test, port, len(subs) - _gr.MAX_SUBTESTS)) for t in more)
            check("Z1 %s record+failures: one fact per (test, port, sub-test) -- %d here -- each with failing-data-sets-of-N equal to an independent count from the raw CSVs" % (tag, len(want)), ok, (rcd, so[-200:]))
            worst = {}
            for r in ff2:
                k = (r["test"], r["port"], r["sub_test"])
                try:
                    worst[k] = min(worst.get(k, 1e9), float(r["margin"]))
                except ValueError:
                    pass   # a failing row with no margin value cannot set a minimum
            shown = {(m.group(1), m.group(2), m.group(3)): f["text"] for f in listed for m in [re.match(r"^(.*) port (.*?): sub-test '(.*)' had", f["text"])] if m}
            ok2 = bool(shown) and all(("worst margin %s " % ("%.4g" % worst[k])) in t for k, t in shown.items() if k in worst)
            check("Z2 %s: every fact's worst margin equals the raw minimum margin of that sub-test" % tag, ok2)
        else:
            nab = sum(1 for r in rr if r["kind"] == "Abort")
            ab2 = [f for f in facts if "aborted" in f["text"]]
            if nab:
                check("Z3 %s (no failing sub-tests): exit 0, no sub-test fact, the abort fact counts the %d aborts in the raw CSV" % (tag, nab),
                      rcd == 0 and not any("sub-test" in f["text"] for f in facts) and len(ab2) == 1 and ("%d aborted run(s)" % nab) in ab2[0]["text"], (rcd, so[-200:], ab2))
            else:
                check("Z4 %s (nothing failed, nothing aborted): exit 0 and no sub-test or abort fact" % tag,
                      rcd == 0 and not any(("sub-test" in f["text"] or "aborted" in f["text"]) for f in facts), (rcd, so[-200:]))
    print("PASS=%d FAIL=%d" % (PASS, FAIL))
    return 1 if FAIL else 0


if __name__ == "__main__":
    sys.exit(run())
