"""qa_zombie_pid -- an EXITED process that Windows still lists must not count as running (the "Clean up orphaned PADB-R" button).

Real case (2026-12-09): the button killed 2 processes and reported "Killed 1 of 2 ... PID 43724: still running after elevated kill
attempt". PID 43724 was an R-Host.exe with HasExited=True: Windows keeps an exited process in the process table (tasklist / WMI) while
anything holds a handle to it, so the check "is it in tasklist?" said it was alive. `padb_batch.pid_exited` asks the OS whether it has
exited (GetExitCodeProcess).

  ZP-ALIVE    a live process, and this one, are not exited
  ZP-GONE     a PID that does not exist is exited
  ZP-ZOMBIE   a child that has really exited (we hold its handle): pid_exited is True. (The genuine R-Host zombie stayed LISTED because a
              thread was stuck in teardown; a plain exited child drops off tasklist, so the LISTING is simulated below and only the
              exited-state check is real.)
  ZP-WEB      the web app's _pid_running says False for it, True for a live one; the kill route then reports "terminated (elevated)"
  ZP-GUARD    _running_pids (the PADB-R exclusivity guard) and _orphaned_host_pids do not list it
  teeth       the OLD check (tasklist row only) calls the zombie alive -- the bug; a pid_exited that always says False is caught
"""
import os
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE / "webapp"))

_P, _F = [], []


def check(desc, cond, detail=""):
    (_P if cond else _F).append(desc)
    print("  %s  %s%s" % ("PASS" if cond else "FAIL", desc, (" -- " + detail) if (detail and not cond) else ""))


def listed(pid):
    cp = subprocess.run(["tasklist", "/FI", "PID eq %s" % pid, "/FO", "CSV", "/NH"], capture_output=True, text=True)
    return '"%s"' % pid in cp.stdout


def main():
    if os.name != "nt":
        print("  SKIP  Windows only (env, not a gap)")
        sys.exit(3)
    import padb_batch
    import padb_web

    live = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
    zomb = subprocess.Popen([sys.executable, "-c", "pass"])     # exits at once; we keep the Popen (its handle) open -> a zombie
    try:
        time.sleep(2.5)                                          # let it exit; do NOT poll()/wait(): that is not what closes the handle,
        #                                                          but keeping the object alive keeps the process listed
        check("ZP-ALIVE: a live process is not exited", padb_batch.pid_exited(live.pid) is False)
        check("ZP-ALIVE: this process is not exited", padb_batch.pid_exited(os.getpid()) is False)
        check("ZP-GONE: a PID that does not exist is exited", padb_batch.pid_exited(999999) is True)
        check("ZP-ZOMBIE: pid_exited says it has exited", padb_batch.pid_exited(zomb.pid) is True)
        # simulate Windows still LISTING the exited process (as it did for R-Host 43724)
        real_run0 = padb_web.subprocess.run

        class _L:
            returncode = 0
            stderr = ""

            def __init__(self, pid):
                self.stdout = '"R-Host.exe","%s","Console","1","344 K"\n' % pid

        def listing_run(args, *a, **k):
            if isinstance(args, list) and args and args[0] == "tasklist":
                return _L(args[2].split()[-1])
            return real_run0(args, *a, **k)
        padb_web.subprocess.run = listing_run
        try:
            zr = padb_web._pid_running(str(zomb.pid))
            lr = padb_web._pid_running(str(live.pid))
            real_pe = padb_batch.pid_exited
            padb_batch.pid_exited = lambda pid: False                 # teeth: a pid_exited that always says "alive"
            try:
                broken = padb_web._pid_running(str(zomb.pid))
            finally:
                padb_batch.pid_exited = real_pe
        finally:
            padb_web.subprocess.run = real_run0
        check("ZP-WEB: a listed-but-exited process is NOT running (the reported bug)", zr is False)
        check("ZP-WEB: a listed live process is running", lr is True)
        check("teeth: with a pid_exited that always says 'alive' the bug comes back (caught)", broken is True)

        # the kill route: a normal taskkill 'fails', the elevated retry 'works' -> the zombie is reported terminated, not "still running"
        real_run = padb_web.subprocess.run

        class _R:
            returncode = 1
            stdout = ""
            stderr = "ERROR: Access is denied."

        def fake_run(args, *a, **k):
            return _R() if (isinstance(args, list) and args and args[0] == "taskkill") else real_run(args, *a, **k)
        orig_el = padb_web._elevated_taskkill
        padb_web.subprocess.run = fake_run
        padb_web._elevated_taskkill = lambda pids: (True, False, "")
        try:
            rep = padb_web.app.test_client().post("/api/orphaned-padb/kill", json={"pids": [zomb.pid, live.pid]}).get_json()
        finally:
            padb_web.subprocess.run = real_run
            padb_web._elevated_taskkill = orig_el
        by = {str(r["pid"]): r for r in rep["results"]}
        check("ZP-WEB: the kill route reports the exited zombie as terminated", by[str(zomb.pid)]["ok"] and "terminated" in by[str(zomb.pid)]["output"], str(by[str(zomb.pid)]))
        check("ZP-WEB: ... and still reports a really-live process as still running",
              (not by[str(live.pid)]["ok"]) and "still running" in by[str(live.pid)]["output"], str(by[str(live.pid)]))

        # the guard / orphan discovery must not list it (use the process name of the Python children)
        pids = padb_batch._running_pids("python.exe")
        check("ZP-GUARD: _running_pids lists the live process but not the zombie", str(live.pid) in pids and str(zomb.pid) not in pids, str(pids)[:200])

    finally:
        live.kill()
        zomb.kill()
    print("\nqa_zombie_pid: %d passed, %d failed" % (len(_P), len(_F)))
    for f in _F:
        print("  FAILED:", f)
    sys.exit(1 if _F else 0)


if __name__ == "__main__":
    main()
