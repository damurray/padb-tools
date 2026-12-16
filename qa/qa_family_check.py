"""qa_family_check -- padb_family_check reports an analytic whose NAME disagrees with its DATA, and only then.
Run: py qa/qa_family_check.py
"""
import sys, tempfile, subprocess
from pathlib import Path
HERE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(HERE))
import padb_family_check as fc

_P, _F = [], []
def check(n, ok, d=None):
    (_P if ok else _F).append(n)
    print(("  PASS  " if ok else "  FAIL  ") + n + ("" if ok else "   -> %r" % (d,)))

def mk(path, algo, spur):
    rows = ["Analysis Type,Model(s),Algorithm -> Result,Units,Group,Frequency (MHz),V (dBc),Serial Number"]
    for i, st in enumerate(spur * 5):
        rows.append('ScatterPlot,SG6311A,%s,dBc,"AlcState: FALSE  SpurType: %s",%d,-90,US1' % (algo, st, i + 1))
    Path(path).write_text("\n".join(rows), encoding="utf-8")

def main():
    t = Path(tempfile.mkdtemp())
    LINE = "SpectralMiniMoabLineSpursPowerControl-->SpectralMiniMoabLineSpursPowerControl (dBc)"
    CLK = "SpectralMiniMoabClkSpursPowerControl-->SpectralMiniMoabClkSpursPowerControl (dBc)"
    mk(t / "Harmonics.csv", LINE, ["Line_60Hz", "Line_120Hz"])
    m = fc.mismatch(t / "Harmonics.csv")
    check("FC-MISMATCH: 'Harmonics' holding line spurs is reported, naming both families and the SpurType values",
          bool(m) and "implies harmonics" in m and "line spurs" in m and "Line_60Hz" in m, m)
    mk(t / "Line_Spurs.csv", LINE, ["Line_60Hz"])
    check("FC-OK: 'Line_Spurs' holding line spurs is silent", fc.mismatch(t / "Line_Spurs.csv") is None)
    mk(t / "Clock_Leakage.csv", CLK, ["2.4GHz", "4.8GHz"])
    check("FC-OK: 'Clock_Leakage' holding clock spurs is silent", fc.mismatch(t / "Clock_Leakage.csv") is None)
    mk(t / "Harmonics_ok.csv", "SpectralMiniMoabHarmonicsPowerControl-->X (dBc)", ["Harmonic_2", "Harmonic_3"])
    check("FC-OK: genuine harmonics under 'Harmonics' is silent", fc.mismatch(t / "Harmonics_ok.csv") is None)
    mk(t / "Amplitude_Accuracy.csv", LINE, ["Line_60Hz"])
    check("FC-OK: a name that implies no spur family is never judged", fc.mismatch(t / "Amplitude_Accuracy.csv") is None)
    check("FC-LABEL: an explicit label overrides the file name", bool(fc.mismatch(t / "Line_Spurs.csv", "Harmonics")))
    check("FC-SAFE: an unreadable file never raises", fc.mismatch(t / "nope.csv") is None)
    r = subprocess.run([sys.executable, str(HERE / "padb_family_check.py"), str(t / "Harmonics.csv")], capture_output=True, text=True)
    check("FC-CLI: exit 1 and a [WARN] line on a mismatch", r.returncode == 1 and "[WARN]" in r.stdout, r.stdout[-200:])
    src = (HERE / "padb_v2.py").read_text(encoding="utf-8")
    check("FC-HOOK: padb_v2 reports it as a build NOTE and never fails the build",
          "padb_family_check.mismatch(csv_path)" in src and "NAME vs DATA" in src)
    print("\n%s\n  PASS: %d    FAIL: %d" % ("=" * 60, len(_P), len(_F)))
    return 1 if _F else 0

if __name__ == "__main__":
    sys.exit(main())
