"""known_good -- the Bulleit gate: do datasets that already work still come out the same after a change?

    py qa/known_good.py [--base REF] [--pages] [--parquets] [--json out.json] [--no-cache] [--only SUBSTR]

Builds each dataset in `qa/known_good.json` with the BASE code (a git ref checked out in a temporary worktree; default HEAD, so
uncommitted work is compared with the last commit) and with the code in this working tree, then compares:
  * pages      the built HTML of each plot job, byte for byte (a build run twice by the SAME code is compared first, so a
               page that is not deterministic is reported as such instead of as a false regression)
  * parquets   the padbloader conversion: the PADB-style data table and the job file (the keys the new code is allowed to add
               are listed in known_good.json and ignored)
A dataset that is missing on this machine is SKIPPED and counted, never passed. Exit 0 = all compared datasets identical.
The new code is frozen into a temporary copy first, so editing the tree during a long run cannot change what is being compared.

SPEED: the BASE side of a page job is a function of (base commit, job file, data file) only, so its two builds (page hashes + the
"not deterministic" set) are cached in qa/.kg_cache/<commit>/ and reused on the next run -- roughly half the time. The key holds the
commit hash, the job file's bytes and the data file's size + mtime, so a new commit, an edited job or new data rebuilds it; `--no-cache`
ignores the cache. Only the BASE side is cached; the working-tree build always runs.
"""
import argparse
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent.parent
CFG = json.load(open(Path(__file__).resolve().parent / "known_good.json", encoding="utf-8"))
sys.path.insert(0, str(HERE))
import padb_refdata  # noqa: E402  (the per-user reference registry; with none registered CFG is unchanged)
CFG, REGISTRY_NOTES = padb_refdata.gate_overrides(CFG)
for _n in REGISTRY_NOTES:
    print("known_good: " + _n)


def _lab(name):
    """A job may be given by absolute path (registry): file-name-safe label for caches and temp folders."""
    return Path(name).name
PY = sys.executable


CACHE = Path(__file__).resolve().parent / ".kg_cache"


def _commit(ref):
    r = _run(["git", "rev-parse", ref], HERE)
    return r.stdout.strip() if r.returncode == 0 else None


def _cache_key(job_name):
    """Everything the base build of one job depends on besides the base code itself: the job file and its data file."""
    jp = Path(CFG["data_dir"]) / job_name
    h = hashlib.sha256(jp.read_bytes())
    j = json.load(open(jp, encoding="utf-8"))
    for k in ("csv_path", "parquet_path"):
        if j.get(k):
            dp = Path(j[k]) if os.path.isabs(j[k]) else (jp.parent / j[k]).resolve()
            st = dp.stat() if dp.exists() else None
            h.update(("|%s|%s|%s" % (dp, st.st_size if st else -1, int(st.st_mtime) if st else -1)).encode())
    return h.hexdigest()[:24]


def _run(args, cwd, timeout=1800):
    return subprocess.run(args, cwd=str(cwd), capture_output=True, text=True, timeout=timeout)


def _freeze(dst):
    """Copy the product code (top level + packages) of this working tree, not the data, docs or QA outputs."""
    skip = {".git", "__pycache__", "qa", "docs", "archive", "examples", "scripts", "assets"}
    for p in HERE.iterdir():
        if p.name in skip or p.name.startswith("."):
            continue
        if p.is_dir():
            shutil.copytree(p, dst / p.name, ignore=shutil.ignore_patterns("__pycache__", "*.parquet", "*.exe"))
        elif p.suffix in (".py", ".json", ".css", ".js", ".html", ".png"):
            shutil.copy2(p, dst / p.name)
    return dst


def _worktree(ref, dst):
    r = _run(["git", "worktree", "add", "-f", str(dst), ref], HERE)
    if r.returncode:
        raise RuntimeError("git worktree add failed: " + r.stderr[-300:])
    return dst


def _normalise(raw, out):
    """The only run-specific text in a page is the results folder, which the page embeds (storage key, band file path) in
    raw, JSON-escaped (doubled / quadrupled backslashes) and forward-slash forms. Replace each with a placeholder so two builds
    in different folders compare equal -- everything else stays byte for byte."""
    o = str(out)
    for form in {o, o.replace("\\", "\\\\"), o.replace("\\", "\\\\\\\\"), o.replace("\\", "/"), o.replace("\\", "\\/")}:
        raw = raw.replace(form.encode("utf-8"), b"<RESULTS_DIR>")
    return raw


def _build_page_set(tree, job_name, out):
    """Build one plot job with `tree`'s code into `out`; return {page file name: sha256}."""
    jp = Path(CFG["data_dir"]) / job_name
    j = json.load(open(jp, encoding="utf-8"))
    for k in ("csv_path", "parquet_path"):
        if j.get(k) and not os.path.isabs(j[k]):
            j[k] = str((jp.parent / j[k]).resolve())
    j["results_dir"] = str(out); j["publish_to"] = ""; j["export_parquet"] = False
    j.pop("build_pdf_report", None)
    work = out.parent / (out.name + "_job.json")
    work.write_text(json.dumps(j), encoding="utf-8")
    r = _run([PY, str(Path(tree) / "padb_v2.py"), str(work), "--no-publish"], tree)
    if r.returncode:
        return None, r.stderr[-300:] + r.stdout[-300:]
    res = {}
    for f in sorted(Path(out).glob("*.html")):
        res[f.name] = hashlib.sha256(_normalise(f.read_bytes(), out)).hexdigest()
    return res, ""


def pages(old_tree, new_tree, tmp, commit=None, use_cache=True, only=None):
    rows = []
    for name in CFG["jobs"]:
        if only and only not in name:
            continue
        if not (Path(CFG["data_dir"]) / name).exists():
            rows.append((name, "SKIP", "job file not on this machine")); continue
        t0 = time.time()
        cf = None
        if use_cache and commit:
            cf = CACHE / commit / (_lab(name)[:60] + "_" + _cache_key(name) + ".json")
        cached = json.load(open(cf, encoding="utf-8")) if (cf and cf.exists()) else None
        if cached:
            a1, a2, e1 = cached["a1"], cached["a2"], ""
        else:
            a1, e1 = _build_page_set(old_tree, name, tmp / ("o1_" + _lab(name)[:30]))
            a2, e2 = _build_page_set(old_tree, name, tmp / ("o2_" + _lab(name)[:30]))
            if cf and a1 is not None:
                cf.parent.mkdir(parents=True, exist_ok=True)
                json.dump({"a1": a1, "a2": a2}, open(cf, "w", encoding="utf-8"))
        b, e3 = _build_page_set(new_tree, name, tmp / ("n_" + _lab(name)[:30]))
        if a1 is None or b is None:
            rows.append((name, "ERROR", (e1 or e3)[-160:])); continue
        nondet = [k for k in a1 if a2 is None or a1.get(k) != a2.get(k)]
        diff = [k for k in set(a1) | set(b) if a1.get(k) != b.get(k) and k not in nondet]
        if diff:
            rows.append((name, "DIFFERENT", "pages differ: " + ", ".join(sorted(diff))[:160]))
        else:
            rows.append((name, "SAME", "%d page(s)%s, %.0fs%s" % (len(a1), (" (%d not deterministic, ignored)" % len(nondet)) if nondet else "", time.time() - t0, " (base from cache)" if cached else "")))
    return rows


_CONV = r'''
import sys, json
sys.path.insert(0, sys.argv[1])
import padb_loader_adapter as ad
made = ad.convert(sys.argv[2], sys.argv[3] + "/r", sys.argv[3] + "/j", force=True, log=lambda *a: None, publish_to="", stream="auto")
json.dump([m["job_path"] for m in made], open(sys.argv[3] + "/made.json", "w"))
'''


def parquets(old_tree, new_tree, tmp):
    import pandas as pd
    allowed = set(CFG.get("allowed_new_job_keys", []))
    rows = []
    for f in CFG["parquets"]:
        if not os.path.exists(f):
            rows.append((Path(f).name, "SKIP", "file not on this machine")); continue
        outs = {}
        for tag, tree in (("old", old_tree), ("new", new_tree)):
            d = tmp / ("c_%s_%s" % (tag, Path(f).stem)); d.mkdir(parents=True, exist_ok=True)
            r = _run([PY, "-c", _CONV, str(tree), f, str(d)], tree)
            if r.returncode:
                outs[tag] = None; rows.append((Path(f).name, "ERROR", "%s: %s" % (tag, r.stderr[-160:]))); break
            outs[tag] = d
        if not outs.get("old") or not outs.get("new"):
            continue
        jo = sorted(json.load(open(outs["old"] / "made.json"))); jn = sorted(json.load(open(outs["new"] / "made.json")))
        same = len(jo) == len(jn); why = []
        for a, b in zip(jo, jn):
            ja, jb = json.load(open(a)), json.load(open(b))
            for k in allowed:
                jb.pop(k, None); ja.pop(k, None)
            for j in (ja, jb):
                for k in ("parquet_path", "csv_path", "publish_to", "results_dir"):
                    j.pop(k, None)
            ta = pd.read_parquet(json.load(open(a))["parquet_path"]); tb = pd.read_parquet(json.load(open(b))["parquet_path"])
            if ja != jb:
                same = False; why.append("job file " + os.path.basename(a)[-40:] + " keys " + ",".join(sorted(set(ja) ^ set(jb)) or ["(values)"]))
            if not ta.equals(tb):
                same = False; why.append("data " + os.path.basename(a)[-40:])
        rows.append((Path(f).name, "SAME" if same else "DIFFERENT", ("%d job(s)" % len(jo)) if same else "; ".join(why)[:200]))
    return rows


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", default="HEAD")
    ap.add_argument("--pages", action="store_true")
    ap.add_argument("--parquets", action="store_true")
    ap.add_argument("--json")
    ap.add_argument("--no-cache", action="store_true", help="rebuild the base side instead of reusing qa/.kg_cache")
    ap.add_argument("--only", help="only page jobs whose file name contains this text")
    ap.add_argument("--record", action="store_true", help="write the result to the gate ledger (qa/.gate_ledger.json) for ship_check")
    a = ap.parse_args(argv)
    both = not (a.pages or a.parquets)
    tmp = Path(tempfile.mkdtemp(prefix="known_good_"))
    old = tmp / "old"; new = tmp / "new"
    try:
        _worktree(a.base, old)
        _freeze(new.mkdir() or new)
        rows = []
        if a.pages or both:
            rows += [("pages: " + n, s, d) for n, s, d in pages(old, new, tmp, _commit(a.base), not a.no_cache, a.only)]
        if a.parquets or both:
            rows += [("convert: " + n, s, d) for n, s, d in parquets(old, new, tmp)]
    finally:
        _run(["git", "worktree", "remove", "--force", str(old)], HERE)
        _run(["git", "worktree", "prune"], HERE)
        shutil.rmtree(tmp, ignore_errors=True)
    width = max(len(r[0]) for r in rows)
    for n, s, d in rows:
        print("  %-9s %-*s  %s" % (s, width, n, d))
    cnt = {k: sum(1 for r in rows if r[1] == k) for k in ("SAME", "DIFFERENT", "ERROR", "SKIP")}
    print("\nknown_good vs %s: %d same, %d different, %d error, %d skipped" % (a.base, cnt["SAME"], cnt["DIFFERENT"], cnt["ERROR"], cnt["SKIP"]))
    if a.json:
        json.dump({"base": a.base, "counts": cnt, "rows": rows}, open(a.json, "w"), indent=1)
    if a.record and a.base == "HEAD" and not a.only:
        try:
            import gate_ledger      # GREEN needs nothing different, errored OR skipped (a skipped job was not compared)
            gate_ledger.record("known_good", "GREEN" if not (cnt["DIFFERENT"] or cnt["ERROR"] or cnt["SKIP"]) else "RED", {"counts": cnt, "summary": "%d same, %d different, %d error, %d skipped" % (cnt["SAME"], cnt["DIFFERENT"], cnt["ERROR"], cnt["SKIP"])})
        except Exception as e:
            print("(could not record to the gate ledger: %s)" % e)
    sys.exit(1 if (cnt["DIFFERENT"] or cnt["ERROR"]) else 0)


if __name__ == "__main__":
    main()
