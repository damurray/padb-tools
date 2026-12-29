"""qa_separate_results -- padb_make_v2_job.py --separate-results.

SR-DEFAULT  without the flag every plot job of a pod shares one results_dir / publish_to (unchanged).
SR-SEPARATE with the flag each plot job gets its own results_dir, publish_to subfolder and index_title.
SR-SINGLE   a one-analytic pod is unchanged by the flag.
SR-NOPUB    with --no-publish the flag adds no publish_to.
A synthetic pod is used, so the suite needs no real data.
"""
import json
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent.parent
GEN = HERE / "padb_make_v2_job.py"
POD_HEAD = "[POD]\nName=T\n\n[Extract]\nDevice_Server=x\n\n"


def analytic(i, name):
    return ("[PADBAnalytic%d]\nType=80\nAnalyticName=%s\nOutputConfig_OutputFile=%s\n"
            "OutputConfig_OutputCSV=1\nOutputConfig_MainTitle=%s\n\n" % (i, name, name.replace(" ", "_"), name))


def gen(td, names, *extra):
    pod = Path(td) / "Demo.pod"
    pod.write_text(POD_HEAD + "".join(analytic(i + 1, n) for i, n in enumerate(names)), encoding="utf-8")
    for old in Path(td).glob("*_job.json"):
        old.unlink()
    r = subprocess.run([sys.executable, str(GEN), str(pod), "--force"] + list(extra),
                       capture_output=True, text=True, timeout=120)
    jobs = {}
    for f in sorted(Path(td).glob("*_v2_job.json")):
        jobs[f.name] = json.loads(f.read_text(encoding="utf-8"))
    return r, jobs


def main():
    ok = bad = 0

    def check(name, cond, detail=""):
        nonlocal ok, bad
        if cond:
            ok += 1
            print("  PASS  " + name)
        else:
            bad += 1
            print("  FAIL  " + name + ("   -> " + str(detail)[:300] if detail else ""))

    names = ["Alpha Test", "Beta Test", "Gamma Test"]
    with tempfile.TemporaryDirectory(prefix="qa_sep_") as td:
        r, jobs = gen(td, names, "--publish-to", r"X:\pub\demo")
        check("SR-DEFAULT: generator ran and wrote one job per analytic", r.returncode == 0 and len(jobs) == 3, r.stderr[-300:])
        dirs = {j["results_dir"] for j in jobs.values()}
        pubs = {j.get("publish_to") for j in jobs.values()}
        check("SR-DEFAULT: all jobs share one results_dir and one publish_to", len(dirs) == 1 and pubs == {r"X:\pub\demo"}, (dirs, pubs))

        r, jobs = gen(td, names, "--publish-to", r"X:\pub\demo", "--separate-results")
        dirs = [j["results_dir"] for j in jobs.values()]
        pubs = [j.get("publish_to") for j in jobs.values()]
        titles = [j["index_title"] for j in jobs.values()]
        check("SR-SEPARATE: every job has its own results_dir", len(jobs) == 3 and len(set(dirs)) == 3, dirs)
        check("SR-SEPARATE: every job has its own publish subfolder under the destination",
              len(set(pubs)) == 3 and all(p.startswith("X:\\pub\\demo\\") for p in pubs), pubs)
        check("SR-SEPARATE: every job has its own index_title", len(set(titles)) == 3, titles)
        check("SR-SEPARATE: a results_dir name carries its job's analytic",
              all(any(w in d for w in ("Alpha", "Beta", "Gamma")) for d in dirs), dirs)

        r, jobs = gen(td, names, "--no-publish", "--separate-results")
        check("SR-NOPUB: separate folders, and no publish_to invented",
              len({j["results_dir"] for j in jobs.values()}) == 3 and not any(j.get("publish_to") for j in jobs.values()), r.stderr[-200:])

        r, one = gen(td, ["Only Test"], "--publish-to", r"X:\pub\demo", "--separate-results")
        r2, one2 = gen(td, ["Only Test"], "--publish-to", r"X:\pub\demo")
        check("SR-SINGLE: a one-analytic pod is identical with and without the flag", one == one2 and len(one) == 1, (one, one2))

    print("\nPASS=%d FAIL=%d" % (ok, bad))
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
