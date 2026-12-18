"""qa_convert_site.py -- QA for padb_convert_site.convert_pod (Santa Rosa <-> AMC2 pod conversion).

  CS-WRITE   the converted pod is written next to the source with the target site's server / database, analytic names retagged,
             SaoFile pointing at the new pod's name; every other line is unchanged; the source pod is untouched
  CS-SAO     the conversion does NOT tell the person to "supply" a .sao (PADB writes its own when it extracts; a third of real pods
             have none), prints no WARNING, and states plainly that none is needed -- it read like a failure and was wrong
  CS-BACK    converting back strips the suffix again (round trip)
  CS-GUARD   an existing target is kept without force; converting to the site a pod is already on is refused

Run:  py qa/qa_convert_site.py        (exit 1 on FAIL)
"""
import contextlib
import io
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(HERE))
import padb_convert_site as cs  # noqa: E402

_PASS: list = []
_FAIL: list = []


def check(desc, cond, detail=""):
    if cond:
        _PASS.append(desc)
        print("  PASS  " + desc)
    else:
        _FAIL.append(desc)
        print("  FAIL  " + desc + (" -- " + str(detail) if detail else ""))


POD = """[PADB]
SaoFile=Demo_Pod.sao
Other=keep me
Device_Server=PADB ORACLE SR
Device_Database=V2_GALLEON
AnalyticName=Harmonics_All_Runs
OutputConfig_OutputFile=Harmonics_All_Runs
LastUpdated=01/01/2026 01:00:00 AM
Limits_YLimit=None
"""


def run(src, site, force=False):
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        dest = cs.convert_pod(src, site, cs.load_sites(), force=force)
    return dest, buf.getvalue()


def main() -> int:
    tmp = Path(tempfile.mkdtemp(prefix="qa_convsite_"))
    src = tmp / "Demo_Pod.pod"
    src.write_text(POD, encoding="utf-8")
    dest, out = run(src, "AMC2")
    new = dest.read_text(encoding="utf-8").splitlines()
    check("CS-WRITE: written beside the source as Demo_Pod-AMC2.pod", dest.name == "Demo_Pod-AMC2.pod" and dest.parent == tmp, dest)
    check("CS-WRITE: server and database are the target site's", "Device_Server=PADB ORACLE AMC2" in new and "Device_Database=GALLEON_1" in new, new)
    check("CS-WRITE: analytic name and output file are retagged for the site",
          "AnalyticName=Harmonics_All_Runs AMC2" in new and "OutputConfig_OutputFile=Harmonics_All_Runs_AMC2" in new, new)
    check("CS-WRITE: SaoFile points at the new pod's name", "SaoFile=Demo_Pod-AMC2.sao" in new, new)
    same = [l for l in POD.splitlines() if l.split("=")[0] in ("[PADB]", "Other", "Limits_YLimit")]
    check("CS-WRITE: every other line is unchanged, and the source pod is untouched",
          all(l in new for l in same) and src.read_text(encoding="utf-8") == POD)
    check("CS-SAO: no WARNING and no request to 'supply' a .sao", "WARNING" not in out and "Supply" not in out and "supply a real" not in out.lower(), out)
    check("CS-SAO: the log says plainly that a .sao is not needed", "do not need" in out and ".sao" in out, out)
    back, _o = run(dest, "SantaRosa", force=True)
    bl = back.read_text(encoding="utf-8").splitlines()
    check("CS-BACK: converting back strips the suffix again (round trip)",
          "AnalyticName=Harmonics_All_Runs" in bl and "OutputConfig_OutputFile=Harmonics_All_Runs" in bl and "Device_Server=PADB ORACLE SR" in bl, bl)
    out2 = run(src, "AMC2")[1]
    check("CS-GUARD: an existing target is kept without force (says so, writes nothing new)", "SKIP" in out2, out2)
    try:
        run(dest, "AMC2", force=True)
        refused = False
    except SystemExit:
        refused = True
    check("CS-GUARD: converting to the site the pod is already on is refused", refused)
    print("\n%s\n  PASS: %d    FAIL: %d" % ("=" * 60, len(_PASS), len(_FAIL)))
    return 1 if _FAIL else 0


if __name__ == "__main__":
    sys.exit(main())
