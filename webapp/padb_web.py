"""
padb_web.py -- local web UI for padb-tools, Phase 1.

Covers four of the seven features requested for the web app: (1) drop a
.pod file to auto-generate its job.json, (2) schedule/unschedule jobs in
Windows Task Scheduler, (3) convert a pod/job between database sites, and
(7) execute one or more job files. Every route shells out to the
already-verified CLI scripts (padb_make_job.py, padb_make_v2_job.py,
padb_run.py, padb_v2.py) via subprocess, or imports pure functions directly
from padb_scheduler.py (discover_all_padb_tasks, create_task, delete_task,
query_task, format_schedule_summary) and padb_convert_site.py (load_sites,
convert_pod, convert_job) -- this is a pure orchestration layer, not a
reimplementation of any of that logic.

    py webapp\\padb_web.py

Opens http://127.0.0.1:5000 in the default browser. Local use only: the
Flask dev server here is not meant to be reachable beyond 127.0.0.1.

PADB-R.exe is a WinForms app that must run in a real desktop session and
two instances running concurrently interfere with each other. The single
background worker thread + queue.Queue below is the actual serialization
point -- it guarantees jobs run one at a time regardless of how many HTTP
requests Flask is handling at once.
"""
from __future__ import annotations

import contextlib
import hashlib
import io
import json
import math
import os
import queue
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import webbrowser
from urllib.parse import urlsplit
from datetime import datetime, timedelta
from pathlib import Path

import pandas as pd
from flask import Flask, Response, abort, jsonify, render_template, request, send_from_directory
from werkzeug.utils import secure_filename

TOOLS_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(TOOLS_DIR))

import padb_batch  # noqa: E402
import padb_config  # noqa: E402
import padb_convert_site  # noqa: E402
import padb_interface  # noqa: E402
import padb_loader_adapter  # noqa: E402
import padb_make_v2_job  # noqa: E402
import padb_plots as _pp  # noqa: E402
from padb_run import parse_pod_analytics  # noqa: E402
from padb_scheduler import (  # noqa: E402
    TASK_PREFIX, create_task, delete_task, discover_all_padb_tasks,
    format_schedule_summary, query_task,
)

DEFAULTS = padb_config.load_defaults()
DATA_DIR = Path(DEFAULTS["data_dir"])
DATA_DIR.mkdir(parents=True, exist_ok=True)

app = Flask(__name__)

# ----------------------------------------------------------------------------------------------------------------
# Loopback guard. The app has no login and ~20 state-changing POST routes (run / delete / schedule a job, open
# Explorer or the viewer, kill processes, change the default share). Binding to 127.0.0.1 does NOT keep a web page
# in the user's own browser out: (1) CSRF -- a cross-site <form enctype=text/plain> or fetch(mode:'no-cors') is a
# "simple request" (no preflight) and these routes read the body with get_json(force=True), so the action runs;
# (2) DNS rebinding -- a page whose name is re-pointed at 127.0.0.1 gets an answer to a request whose Host header
# is its own name, same-origin to the browser, so it can READ everything. Both were reproduced in a real browser
# (qa/qa_websecurity.py) before this guard existed.
#   * the Host header must be a loopback name (any port);
#   * a state-changing request must come from this app's own origin: an Origin header equal to the request's own
#     scheme+host (so `null`, another site, another local app on another port and https are all refused), or --
#     with no Origin -- a Sec-Fetch-Site of same-origin / none. Clients that send neither (curl, the Flask test
#     client, scripts) are not browsers and are not the threat, so they are unaffected.
# ----------------------------------------------------------------------------------------------------------------
_LOOPBACK_HOSTS = ("127.0.0.1", "localhost", "[::1]")
_SAFE_METHODS = ("GET", "HEAD", "OPTIONS")


def _host_name(netloc: str) -> str:
    """'localhost:5000' -> 'localhost'; '[::1]:5000' -> '[::1]'; '127.0.0.1@evil.example' stays as is (refused)."""
    v = (netloc or "").strip().lower()
    if v.startswith("["):
        end = v.find("]")
        return v[: end + 1] if end != -1 else v
    return v.rsplit(":", 1)[0] if v.count(":") == 1 else v


def _is_loopback_netloc(netloc: str) -> bool:
    return _host_name(netloc) in _LOOPBACK_HOSTS and "@" not in (netloc or "")


def _guard_refusal(why: str):
    app.logger.warning("refused request from %s %s: %s", request.method, request.path, why)
    return jsonify(error="Refused: this local app only accepts requests from its own page on this machine (%s)." % why), 403


@app.before_request
def _loopback_guard():
    if not _is_loopback_netloc(request.headers.get("Host", "")):
        return _guard_refusal("Host header is not loopback")
    if request.method in _SAFE_METHODS:
        return None
    origin = request.headers.get("Origin")
    if origin is not None:
        o = urlsplit(origin)
        if (o.scheme != "http" or not _is_loopback_netloc(o.netloc)
                or o.netloc.lower() != request.headers.get("Host", "").strip().lower()):
            return _guard_refusal("cross-origin request")
    else:
        site = request.headers.get("Sec-Fetch-Site")
        if site is not None and site.strip().lower() not in ("same-origin", "none"):
            return _guard_refusal("cross-site request")
    return None


@app.before_request
def _interface_mode_guard():
    """An operation of a data source the interface mode switches off (padb_interface) is refused here, not just hidden on the page:
    a hidden button is not a guard.  Mode "both" (the default) refuses nothing."""
    why = padb_interface.refused(request.path, padb_interface.get_mode())
    if why:
        return jsonify(error=why, interface_mode=padb_interface.get_mode()), 403
    return None

# ---------------------------------------------------------------------------
# Result file serving -- browsers block navigating a rendered http:// page to
# a file:// link (silently, with no console error), so result HTML is served
# through the app itself instead. Each result directory we've ever pointed at
# gets a short token; /results/<token>/<filename> serves any file within that
# one directory (send_from_directory blocks path traversal outside it), and
# because the URL path itself mirrors the directory structure, the generated
# gallery's own relative links between sibling plot HTML files resolve
# correctly in the browser without any rewriting.
# ---------------------------------------------------------------------------
_RESULT_DIRS: dict[str, str] = {}
_result_dirs_lock = threading.Lock()


def _result_url(index_path: str | None) -> str | None:
    if not index_path:
        return None
    idx = Path(index_path)
    token = hashlib.sha1(str(idx.parent).encode("utf-8")).hexdigest()[:16]
    with _result_dirs_lock:
        _RESULT_DIRS[token] = str(idx.parent)
    return f"/results/{token}/{idx.name}"

# ---------------------------------------------------------------------------
# Execution queue
# ---------------------------------------------------------------------------
_job_queue: "queue.Queue[str]" = queue.Queue()
_jobs: dict[str, dict] = {}
_jobs_lock = threading.Lock()
_next_id = 0
_id_lock = threading.Lock()
# The job_id the single worker thread is currently executing (None when idle).
# Used to report an accurate "N ahead" queue position -- derived from the real
# _job_queue FIFO plus this, NOT from _jobs insertion order (which diverges from
# execution order: e.g. startup auto-resume jobs live in _jobs but run on their
# own threads, never entering _job_queue).
_worker_current_id: "str | None" = None


def _new_job_id() -> str:
    global _next_id
    with _id_lock:
        _next_id += 1
        return str(_next_id)


def _queue_ahead(job_id: str, qlist: "list[str]", current_id: "str | None") -> int:
    """Jobs ahead of a queued job = its index in the worker-queue FIFO snapshot
    `qlist`, plus 1 if the single worker is actively running some other job
    (`current_id`). Pure/deterministic so it can be unit-tested independently of
    the live worker thread. Guarantees a sequential, monotonic count that tracks
    the real _job_queue, not _jobs insertion order."""
    ahead = qlist.index(job_id) if job_id in qlist else 0
    if current_id is not None and current_id != job_id:
        ahead += 1
    return ahead


def _append_log(job_id: str, line: str) -> None:
    with _jobs_lock:
        _jobs[job_id]["log"].append(line)


def _persist_console_log(job_id: str, job_path: Path, cfg: dict) -> None:
    """Write the job's full captured console (the extraction step AND any
    chained V2 plot jobs) into its results_dir as webapp_console.log, and
    record the path on the job so job_status can hand back a link. Motivation:
    the in-memory tail is truncated (200 lines) and lost on page reload, and
    padb_run_*.log only covers the extraction -- so a run job marked "failed"
    because a *chained plot job* errored (extraction itself succeeded and wrote
    data) had its actual failure reason nowhere linkable. Best-effort; never
    fails a job over a logging problem."""
    try:
        rel = (cfg or {}).get("results_dir")
        if not rel:
            return
        rdir = Path(rel) if Path(rel).is_absolute() else (job_path.parent / rel)
        if not rdir.exists():
            return
        with _jobs_lock:
            lines = list(_jobs.get(job_id, {}).get("log", []))
        log_file = rdir / "webapp_console.log"
        log_file.write_text("\n".join(lines) + "\n", encoding="utf-8", errors="replace")
        with _jobs_lock:
            if job_id in _jobs:
                _jobs[job_id]["log_file"] = str(log_file)
    except Exception:
        pass


def _assess_report_path(job_path: Path, cfg: dict) -> Path | None:
    """The `<stem>_assess.html` an assessment job writes (None until it has been built). Same naming as
    padb_assess.report.build_report; the folder comes from padb_assess.job.load_assess_job so `from_job`
    inheritance and the default `<stem>_results` folder resolve exactly as the build does."""
    try:
        from padb_assess.job import load_assess_job
        acfg, _ = load_assess_job(job_path)
    except Exception:
        return None
    if not acfg or not acfg.get("results_dir"):
        return None
    name = job_path.stem.replace("_assess_job", "").replace("_job", "") + "_assess.html"
    p = Path(acfg["results_dir"]) / name
    return p if p.is_file() else None


def _job_index_path(job_dir: Path, cfg: dict) -> Path | None:
    """Path to that job's results_dir/index.html, if it exists on disk."""
    results_dir = cfg.get("results_dir")
    if not results_dir:
        return None
    idx = job_dir / results_dir / "index.html"
    return idx if idx.is_file() else None


def _remove_results_dir_except_sao(results_dir: Path) -> list[str]:
    """Delete results_dir, preserving any .sao file(s) found inside it in
    place. A .sao is PADB's saved analysis object for that extraction --
    binary, site-specific DUT serial data (see padb_convert_site.py), not
    cheap derived output like the CSVs/HTML/PNGs a job.json's own plotting
    step produces. Losing it means a full re-extraction against the real
    Oracle DB to get it back, so "delete this job's local data" should not
    silently take it with everything else. Returns the relative paths of any
    .sao file(s) kept -- empty if none were found, in which case results_dir
    is removed exactly as before this existed."""
    sao_paths = set(results_dir.rglob("*.sao"))
    if not sao_paths:
        shutil.rmtree(results_dir)
        return []
    for p in sorted(results_dir.rglob("*"), key=lambda x: len(x.parts), reverse=True):
        if p in sao_paths:
            continue
        if p.is_file():
            p.unlink()
        elif p.is_dir():
            try:
                p.rmdir()  # only succeeds once empty -- leaves ancestors of a kept .sao in place
            except OSError:
                pass
    return sorted(str(p.relative_to(results_dir)) for p in sao_paths)


def _resolve_results_dir(job_path: Path, cfg: dict) -> Path | None:
    """Absolute, resolved results_dir for a job.json, or None if it has none.
    Used by delete_jobs() to decide whether a results_dir is safe to remove --
    padb_make_v2_job.py deliberately has every plot job for one pod share a
    single results_dir, so deleting one plot job.json must not destroy
    output that a surviving sibling job.json still points at."""
    results_dir = cfg.get("results_dir")
    if not results_dir:
        return None
    return (job_path.parent / results_dir).resolve()


def _find_v2_siblings(job_path: Path, run_cfg: dict) -> list[Path]:
    """Sibling *_v2_job.json plot jobs for a V2 run job (*_run_job.json). A
    naive glob on "{stem}_*v2_job.json" isn't enough: one job's stem can be a
    literal prefix of a different, unrelated pod's longer stem -- a real
    case, "maxpower3" vs "MaxPower3_v2" -- which would otherwise make
    maxpower3_run_job.json's sibling search also match MaxPower3_v2's own
    plot jobs. Filtered by checking each candidate's own csv_path actually
    points into *this* run job's results_dir, not just name-matches -- but
    only when csv_path is actually set: older plot jobs use an "analytic"
    key instead (padb_v2.py's own CSV-guessing fallback), and those have no
    csv_path to check at all, so they're passed through unfiltered rather
    than incorrectly excluded."""
    name = job_path.name
    if not name.endswith("_run_job.json"):
        return []
    stem = name[: -len("_run_job.json")]
    run_results_dir = (run_cfg.get("results_dir") or "").lower()
    siblings = []
    for candidate in sorted(job_path.parent.glob(f"{stem}_*v2_job.json")):
        try:
            plot_cfg = json.loads(candidate.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError):
            continue
        csv_path = plot_cfg.get("csv_path") or plot_cfg.get("parquet_path")
        if csv_path and run_results_dir and run_results_dir not in csv_path.lower():
            continue
        siblings.append(candidate)
    return siblings


def _job_result_index_path(job_path: Path, cfg: dict) -> Path | None:
    """The results index a user actually cares about for this job. For a V2
    run job (*_run_job.json, mode=interactive), that's the merged gallery in
    the sibling plot jobs' shared results_dir, NOT the run job's own
    extraction-summary page -- the two are different results_dir values by
    design (padb_make_v2_job.py: "All plot jobs for one pod share one
    results_dir"). Falls back to the job's own index if no sibling has one
    yet (e.g. extraction ran but plots haven't been built). An assessment
    job's result is its interactive report, `<stem>_assess.html`."""
    if cfg.get("analysis") == "spec_assessment":
        return _assess_report_path(job_path, cfg)
    if cfg.get("mode") == "interactive" and job_path.name.endswith("_run_job.json"):
        for plot_job in _find_v2_siblings(job_path, cfg):
            try:
                plot_cfg = json.loads(plot_job.read_text(encoding="utf-8"))
            except (json.JSONDecodeError, OSError):
                continue
            idx = _job_index_path(plot_job.parent, plot_cfg)
            if idx:
                return idx
    return _job_index_path(job_path.parent, cfg)


def _tail_new_lines(path: Path, pos: int, job_id: str) -> int:
    """Append any log lines written to `path` since byte offset `pos`,
    returning the new offset."""
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as f:
            f.seek(pos)
            chunk = f.read()
            new_pos = f.tell()
    except OSError:
        return pos
    if chunk:
        for line in chunk.splitlines():
            _append_log(job_id, line)
    return new_pos


def _stream(cmd: list[str], job_id: str) -> int:
    _append_log(job_id, f"$ {' '.join(cmd)}")
    # Without this, Python defaults to block-buffered (not line-buffered)
    # stdout when writing to a pipe rather than a real terminal -- status
    # lines padb_run.py/padb_batch.py print (e.g. "Waiting for existing
    # PADB-R.exe (PID X) to exit...") could sit unflushed for the entire
    # wait, making a job that's correctly queued behind another PADB-R.exe
    # instance look indistinguishable from a real hang in the live status
    # panel. Confirmed root cause 2026-08-13 (project_webapp_stdout_buffering
    # memory); final log content was always complete once a job finished
    # (process exit flushes everything) -- this only affects live visibility.
    env = os.environ.copy()
    env["PYTHONUNBUFFERED"] = "1"
    # Real incident 2026-08-21: redirecting the child's stdout to a live PIPE
    # this process reads (the old code here) means the pipe's read end is
    # only ever referenced by THIS process. Restarting the webapp (e.g. to
    # pick up a code change) force-kills it -- Windows then closes that pipe,
    # and the still-running child's very next print() raises an unhandled
    # OSError ("the pipe is being closed"), killing an otherwise-independent,
    # possibly minutes-into-a-real-extraction OS process for no reason a user
    # would expect. Confirmed via direct repro: a Popen(..., stdout=PIPE)
    # child died within one print cycle of a force-killed parent (even a
    # fully detached one, and even with CREATE_BREAKAWAY_FROM_JOB, ruling out
    # job-object cascade as the cause); an otherwise-identical child with
    # stdout redirected to a real file survived and kept running indefinitely.
    # Fix: redirect to a real temp file instead -- the child's own inherited
    # handle to it stays valid even after the parent's is torn down -- and
    # tail that file for the live status panel instead of reading a pipe.
    log_path = Path(tempfile.gettempdir()) / f"padb_web_job_{job_id}.log"
    with open(log_path, "w", encoding="utf-8", errors="replace") as logf:
        proc = subprocess.Popen(
            cmd, stdout=logf, stderr=subprocess.STDOUT,
            text=True, cwd=str(TOOLS_DIR), env=env,
        )
    with _jobs_lock:
        _jobs[job_id]["proc"] = proc
    try:
        pos = 0
        while proc.poll() is None:
            pos = _tail_new_lines(log_path, pos, job_id)
            time.sleep(0.5)
        _tail_new_lines(log_path, pos, job_id)  # final flush past the last poll
        return proc.returncode
    finally:
        with _jobs_lock:
            _jobs[job_id]["proc"] = None
        with contextlib.suppress(OSError):
            log_path.unlink()


def _v2_chain_state_path(job_path: Path, siblings: list[Path]) -> Path | None:
    """Where per-sibling auto-chain progress is persisted for this run job --
    the FIRST sibling's own results_dir, since "all plot jobs for one pod
    share one results_dir" by design (padb_make_v2_job.py). None if there
    are no siblings or the first one's config can't be read."""
    if not siblings:
        return None
    try:
        plot_cfg = json.loads(siblings[0].read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        return None
    results_dir = plot_cfg.get("results_dir")
    if not results_dir:
        return None
    return job_path.parent / results_dir / ".v2_chain_state.json"


def _load_v2_chain_state(state_path: Path | None) -> set[str]:
    if state_path is None or not state_path.exists():
        return set()
    try:
        return set(json.loads(state_path.read_text(encoding="utf-8")).get("done", []))
    except (json.JSONDecodeError, OSError):
        return set()


def _load_v2_chain_failed(state_path: Path | None) -> set[str]:
    """Sibling plot-job stems that FAILED to build on a prior attempt. Used
    to stop auto-resume from re-attempting a permanently-broken sibling (a bad
    x_col, a missing/never-produced CSV, etc.) on every single webapp startup
    -- the real "resume job stuck in limbo" report. A sibling in here is
    retried only by an explicit run or a fresh extraction, never by
    auto-resume."""
    if state_path is None or not state_path.exists():
        return set()
    try:
        return set(json.loads(state_path.read_text(encoding="utf-8")).get("failed", []))
    except (json.JSONDecodeError, OSError):
        return set()


def _save_v2_chain_state(state_path: Path | None, done: set[str],
                         failed: set[str] | None = None) -> None:
    if state_path is None:
        return
    try:
        state_path.parent.mkdir(parents=True, exist_ok=True)
        payload: dict = {"done": sorted(done)}
        if failed:
            payload["failed"] = sorted(failed)
        state_path.write_text(json.dumps(payload), encoding="utf-8")
    except OSError:
        pass


def _run_v2_siblings(job_path: Path, job_id: str, run_cfg: dict, fresh: bool = True,
                     publish: bool = False, pdf_report: bool = False) -> tuple[bool, str | None]:
    """After a V2 extraction job (*_run_job.json) succeeds, auto-run every
    sibling *_v2_job.json plot job -- completes the full V2 flow instead of
    leaving the plot-build step to be run by hand. Returns (ok, index_path)
    where index_path is the merged V2 results gallery, if one was written.

    Real incident (2026-08-28): this loop runs directly in the webapp's own
    process/thread -- unlike each individual sibling's own _stream() call,
    which survives a webapp restart via the temp-file redirect fix, the LOOP
    itself has no such protection. A webapp restart mid-chain (here, for
    unrelated reasons -- picking up a code change) killed it after only the
    first of 8 siblings per pod had been built, silently leaving the other 7
    per pod never even attempted; nothing noticed or resumed this on its
    own, and it looked indistinguishable from "the run job itself failed"
    even though the extraction had genuinely succeeded. Fixed with a small
    per-sibling progress file (results_dir/.v2_chain_state.json, updated
    after each sibling succeeds, not just at the end) so: (1) skipping
    already-done siblings makes this function itself safely re-callable
    without redoing expensive work, and (2) _resume_incomplete_v2_chains()
    (called once at webapp startup) can detect an interrupted chain and
    finish it automatically, without a user having to notice and finish it
    by hand as happened here.

    Second real bug (2026-08-30): the state file above has no expiry, so
    the very fix meant to make a webapp-restart-interrupted chain resumable
    also made every *deliberate* re-run of the same run job (fresh
    extraction, genuinely new CSVs) silently skip rebuilding every plot job
    -- "Skipping (already built)" against data that's now stale, working
    correctly only the first time a pod's chain ever completed. `fresh`
    distinguishes the two callers: the normal worker path (a real, just-
    succeeded extraction) always starts the chain over from scratch and
    ignores/overwrites whatever a previous chain left behind; only
    _resume_incomplete_v2_chains() (no new extraction, genuinely picking up
    an interrupted chain) passes fresh=False to honor the persisted state."""
    siblings = _find_v2_siblings(job_path, run_cfg)
    if not siblings:
        _append_log(job_id, "(no sibling *_v2_job.json plot jobs found to auto-run)")
        return True, None
    state_path = _v2_chain_state_path(job_path, siblings)
    # `failed` (like `done`) starts empty on a fresh extraction -- new data,
    # retry everything -- and is loaded from disk only on a resume, so a
    # permanently-broken sibling recorded on a prior attempt isn't re-tried
    # forever (see _load_v2_chain_failed / _resume_incomplete_v2_chains).
    done_stems: set[str] = set() if fresh else _load_v2_chain_state(state_path)
    failed_stems: set[str] = set() if fresh else _load_v2_chain_failed(state_path)
    ok = True
    result_index = None
    for plot_job in siblings:
        if plot_job.stem in done_stems:
            _append_log(job_id, f"\n--- Skipping (already built): {plot_job.name} ---")
        else:
            _append_log(job_id, f"\n--- Building plots: {plot_job.name} ---")
            sib_cmd = [sys.executable, str(TOOLS_DIR / "padb_v2.py"), str(plot_job)]
            sib_cmd.append("--publish" if publish else "--no-publish")
            if pdf_report:
                sib_cmd.append("--pdf-report")
            rc = _stream(sib_cmd, job_id)
            if rc != 0:
                ok = False
                failed_stems.add(plot_job.stem)
                _save_v2_chain_state(state_path, done_stems, failed_stems)
                continue
            done_stems.add(plot_job.stem)
            failed_stems.discard(plot_job.stem)  # a retry that finally succeeded
            _save_v2_chain_state(state_path, done_stems, failed_stems)
        try:
            plot_cfg = json.loads(plot_job.read_text(encoding="utf-8"))
            idx = _job_index_path(plot_job.parent, plot_cfg)
            if idx:
                result_index = str(idx)
        except (json.JSONDecodeError, OSError):
            pass
    return ok, result_index


def _resume_incomplete_v2_chains() -> None:
    """Called once at webapp startup: finds any *_run_job.json (mode
    "interactive") whose extraction already succeeded but whose sibling
    plot jobs weren't all built -- e.g. a previous webapp process was
    restarted mid-chain (see _run_v2_siblings' own docstring for the real
    incident this was built from) -- and finishes the chain automatically
    instead of leaving it for a user to notice and complete by hand.

    "Extraction already succeeded" is checked the same way the rest of this
    file already does: the run job's own results_dir/index.html exists
    (padb_run.py only ever writes it on success). Deliberately does NOT
    re-run the extraction itself here -- only the (idempotent, individually
    already-fast) plot-building step -- so this can't accidentally kick off
    a real, possibly hours-long PADB-R.exe run just because the webapp
    restarted."""
    for job_path in sorted(DATA_DIR.glob("*_run_job.json")):
        try:
            cfg = json.loads(job_path.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError):
            continue
        if cfg.get("mode") != "interactive":
            continue
        run_results_dir = cfg.get("results_dir")
        if not run_results_dir or not (job_path.parent / run_results_dir / "index.html").exists():
            continue  # extraction itself never completed -- nothing to resume
        siblings = _find_v2_siblings(job_path, cfg)
        if not siblings:
            continue
        state_path = _v2_chain_state_path(job_path, siblings)
        done_stems = _load_v2_chain_state(state_path)
        failed_stems = _load_v2_chain_failed(state_path)
        # Require POSITIVE evidence of an interrupted chain -- some but not
        # all siblings marked done -- not just "no state file at all". A
        # completely absent state file is the NORMAL case for every pod
        # built before this tracking existed (an entire day's worth of
        # rebuilds, real production pods, etc.) -- treating that as
        # "incomplete" would resume-rebuild all of them on the very next
        # webapp startup, a much worse regression than the narrow gap this
        # leaves open (a chain killed before its very first sibling ever
        # finished looks identical to "never started" and won't auto-resume
        # -- acceptable, since that case is already obvious from an empty
        # results_dir rather than silently looking like a real failure).
        #
        # A sibling that FAILED on a prior attempt (failed_stems) counts as
        # "attempted" -- so a permanently-broken sibling (bad x_col, a CSV the
        # extraction never produced, etc.) is retried by auto-resume at most
        # once and then left alone, instead of re-spawning a doomed resume job
        # on every single startup (the "resume job stuck in limbo" report).
        # Fix it (or re-run it explicitly) to clear it from failed.
        attempted = done_stems | failed_stems
        if not done_stems or len(attempted) >= len(siblings):
            continue
        remaining = [s for s in siblings if s.stem not in attempted]
        job_id = _new_job_id()
        with _jobs_lock:
            _jobs[job_id] = {
                "status": "queued", "path": str(job_path),
                "name": f"{job_path.name} (resuming {len(remaining)} interrupted plot job(s))",
                "log": [], "started": None, "elapsed_s": 0, "dry_run": False,
                "result_index": None, "proc": None, "cancel_requested": False,
            }
        _append_log(job_id, f"Resuming interrupted V2 plot chain: {len(remaining)} of "
                    f"{len(siblings)} sibling job(s) still needed.")

        def _do_resume(job_path=job_path, job_id=job_id, cfg=cfg):
            with _jobs_lock:
                job = _jobs[job_id]
                if job.get("cancel_requested"):
                    job["status"] = "cancelled"
                    return
                job["status"] = "running"
                job["started"] = time.monotonic()
            ok, result_index = _run_v2_siblings(job_path, job_id, cfg, fresh=False)
            if result_index is None:
                idx = _job_result_index_path(job_path, cfg)
                result_index = str(idx) if idx else None
            with _jobs_lock:
                job = _jobs[job_id]
                job["status"] = "cancelled" if job.get("cancel_requested") else ("done" if ok else "failed")
                job["elapsed_s"] = round(time.monotonic() - job["started"], 1)
                job["result_index"] = result_index
            _persist_console_log(job_id, job_path, cfg)

        threading.Thread(target=_do_resume, daemon=True).start()


def _pdf_targets(job_path: Path, cfg: dict) -> list[tuple[Path, Path]]:
    """Resolve [(view-prefix path, out .pdf path)] for on-demand PDF generation.
    A plot job -> its own analytic; a run job -> each sibling plot analytic (their
    views live in the shared v2 results dir, one prefix each)."""
    targets: list[tuple[Path, Path]] = []

    def _one(jp: Path, c: dict):
        rd = _resolve_results_dir(jp, c)
        if not rd or not rd.exists():
            return None
        san = re.sub(r"[^\w]+", "_", c.get("title_prefix") or jp.stem)
        return (rd / san, rd / (san + "_report.pdf"))

    if "pod" in cfg:  # run job -> its interactive plot siblings
        for sib in _find_v2_siblings(job_path, cfg):
            try:
                sc = json.loads(sib.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                continue
            t = _one(sib, sc)
            if t:
                targets.append(t)
    else:
        t = _one(job_path, cfg)
        if t:
            targets.append(t)
    return targets


def _generate_pdf_task(job_path: Path, cfg: dict, job_id: str,
                       apply_filter: bool, filter_site: str = "primary") -> tuple[bool, str | None]:
    """Run padb_pdf_report.py on already-built results (no plot rebuild)."""
    targets = _pdf_targets(job_path, cfg)
    if not targets:
        _append_log(job_id, "No built results found to generate a PDF from "
                            "(build the plots first).")
        return False, None
    ok_all = True
    for prefix_path, out_pdf in targets:
        _append_log(job_id, f"\n--- PDF report: {prefix_path.name} "
                            f"{'(filter-aware' + (', site=' + filter_site if filter_site != 'primary' else '') + ')' if apply_filter else ''} ---")
        cmd = [sys.executable, str(TOOLS_DIR / "padb_pdf_report.py"),
               str(prefix_path), "--out", str(out_pdf)]
        if apply_filter:
            cmd.append("--apply-filter")
            if filter_site and filter_site != "primary":
                cmd += ["--filter-site", filter_site]
        rc = _stream(cmd, job_id)
        ok_all = ok_all and rc == 0
    idx = _job_result_index_path(job_path, cfg)
    return ok_all, (str(idx) if idx else None)


def _reduce_targets(job_path: Path, cfg: dict) -> list[Path]:
    """Extracted CSV(s) to analyse for a job. A run job -> every CSV in its
    results_dir/padb; a plot job -> its own csv_path; a compare job -> the merged
    CSV. Skips the reducer's own output CSVs so re-runs don't recurse."""
    csvs: list[Path] = []
    if "pod" in cfg:
        rd = cfg.get("results_dir")
        if rd:
            pd_dir = job_path.parent / rd / "padb"
            if pd_dir.exists():
                csvs = sorted(pd_dir.glob("*.csv"))
    else:
        cp = cfg.get("csv_path") or cfg.get("parquet_path")
        if cp:
            p = Path(cp)
            if not p.is_absolute():
                p = job_path.parent / cp
            if p.exists():
                csvs = [p]
        if not csvs:
            rd = _resolve_results_dir(job_path, cfg)
            if rd and (rd / "_compare_merged.csv").exists():
                csvs = [rd / "_compare_merged.csv"]
    return [c for c in csvs if not c.name.endswith("_testpoint_reduction.csv")]


def _generate_reduce_task(job_path: Path, cfg: dict, job_id: str,
                          target_pct: float, mode: str = "target") -> tuple[bool, str | None]:
    """PROTOTYPE. Run padb_testpoint_reduce.py on the job's extracted CSV(s). The
    full report streams into the job log; per-CSV .txt/.csv are written beside each
    CSV. Report only -- never modifies data/pod/plots.

    mode: 'target' drops least-important-first until ~target_pct of points are gone
    (the % is the input); 'adaptive' lets the data choose -- the eps tolerance
    self-calibrates to each condition's own noise and the % is an OUTCOME, not a
    knob (target_pct is ignored)."""
    targets = _reduce_targets(job_path, cfg)
    if not targets:
        _append_log(job_id, "No extracted CSV found for this job -- run/extract it "
                            "first (a run job needs its results_dir/padb CSVs; a plot "
                            "job needs its csv_path).")
        return False, None
    adaptive = (mode == "adaptive")
    ok_all = True
    reports: list[Path] = []
    for csv in targets:
        if adaptive:
            _append_log(job_id, f"\n--- Test-point reduce: {csv.name}  "
                                f"mode=adaptive (data-driven -- the % is an outcome) ---")
            cmd = [sys.executable, str(TOOLS_DIR / "padb_testpoint_reduce.py"), str(csv),
                   "--mode", "adaptive", "--out", str(csv.parent)]
        else:
            _append_log(job_id, f"\n--- Test-point reduce: {csv.name}  "
                                f"target ~{target_pct:.0f}% ---")
            cmd = [sys.executable, str(TOOLS_DIR / "padb_testpoint_reduce.py"), str(csv),
                   "--mode", "target", "--target-pct", str(target_pct), "--out", str(csv.parent)]
        rc = _stream(cmd, job_id)
        ok_all = ok_all and rc == 0
        # The reducer writes <csv_stem>_testpoint_reduction.txt/.csv next to the CSV.
        for ext in (".txt", ".csv"):
            rep = csv.parent / f"{csv.stem}_testpoint_reduction{ext}"
            if rep.exists():
                reports.append(rep)
    # Make the report accessible from the results folder: link it into the results
    # index.html (idempotent) so it's a click away, not just a path in the log.
    results_dir = _resolve_results_dir(job_path, cfg)
    if results_dir:
        _link_reduce_reports_in_index(results_dir, reports, job_id)
    return ok_all, None


def _link_reduce_reports_in_index(results_dir: Path, reports: list[Path],
                                  job_id: str | None = None) -> None:
    """Inject a 'Test-point reduction report' section (links to the advisory
    .txt/.csv the reducer wrote) into the results index.html, so the report is
    reachable from the results folder. Idempotent -- a marked block is replaced,
    not duplicated, on a re-run."""
    idx = results_dir / "index.html"
    reports = [r for r in reports if r.exists()]
    if not idx.exists() or not reports:
        return
    MARK_A, MARK_B = "<!--padb-reduce-report-start-->", "<!--padb-reduce-report-end-->"
    try:
        html = idx.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return
    if MARK_A in html and MARK_B in html:  # strip any prior block first
        html = html[:html.index(MARK_A)] + html[html.index(MARK_B) + len(MARK_B):]
    lis = "".join(
        '<li><a href="{href}">&#128203; {name}</a></li>'.format(
            href=os.path.relpath(r, results_dir).replace(os.sep, "/"), name=r.name)
        for r in reports)
    block = (MARK_A
             + '<h3 style="color:#c04000">Test-point reduction report</h3>'
             + '<p style="font-size:.9em;color:#555">Advisory recommendation of redundant '
               'swept test points on this data. Report only -- nothing was modified.</p>'
             + f"<ul>{lis}</ul>" + MARK_B)
    html = html.replace("</body>", block + "</body>", 1) if "</body>" in html else html + block
    try:
        idx.write_text(html, encoding="utf-8")
        if job_id is not None:
            _append_log(job_id, f"Linked the reduction report from the results index: {idx}")
    except OSError:
        pass


def _worker() -> None:
    global _worker_current_id
    while True:
        job_id = _job_queue.get()
        with _jobs_lock:
            job = _jobs[job_id]
            if job.get("cancel_requested"):
                # Aborted while still queued -- never actually launched, so
                # there's no process to kill, just skip straight to the
                # terminal state.
                job["status"] = "cancelled"
                _job_queue.task_done()
                continue
            job["status"] = "running"
            job["started"] = time.monotonic()
            _worker_current_id = job_id
        job_path = Path(job["path"])
        ok = False
        result_index = None
        cfg = {}
        try:
            cfg = json.loads(job_path.read_text(encoding="utf-8"))
            # On-demand PDF report generation (no plot rebuild) -- lets a user
            # defer the (minutes-long) PDF cost and generate it later, optionally
            # filter-aware, from already-built results.
            if job.get("action") == "pdf":
                ok, result_index = _generate_pdf_task(
                    job_path, cfg, job_id, bool(job.get("pdf_apply_filter")),
                    job.get("pdf_filter_site", "primary"))
                with _jobs_lock:
                    job["status"] = "done" if ok else "failed"
                    job["elapsed_s"] = round(time.monotonic() - job["started"], 1)
                    job["result_index"] = result_index
                _persist_console_log(job_id, job_path, cfg)
                _worker_current_id = None
                _job_queue.task_done()
                continue
            # v4.0 assessment tools (sign-off bundle, verify, reduce on cleaned data, cross-site
            # yield, normality): one validated command built by /api/assess-tool, run here so the
            # single worker keeps everything serialised and the log shows live. Never publishes.
            if job.get("action") == "assess_tool":
                rc = _stream(job["cmd"], job_id)
                ok = rc == 0
                ri = job.get("result_html")
                with _jobs_lock:
                    job["status"] = "cancelled" if job.get("cancel_requested") else ("done" if ok else "failed")
                    job["elapsed_s"] = round(time.monotonic() - job["started"], 1)
                    job["result_index"] = ri if (ok and ri and Path(ri).is_file()) else None
                _worker_current_id = None
                _job_queue.task_done()
                continue
            # Test-point reduce (PROTOTYPE) -- advisory report on an already-
            # extracted CSV; no PADB-R.exe, no plot rebuild, nothing modified.
            if job.get("action") == "reduce":
                ok, result_index = _generate_reduce_task(
                    job_path, cfg, job_id, float(job.get("reduce_pct", 25.0)),
                    job.get("reduce_mode", "target"))
                with _jobs_lock:
                    job["status"] = "done" if ok else "failed"
                    job["elapsed_s"] = round(time.monotonic() - job["started"], 1)
                    job["result_index"] = result_index
                _persist_console_log(job_id, job_path, cfg)
                _worker_current_id = None
                _job_queue.task_done()
                continue
            # Publishing is opt-in per run (default off) -- a runtime override
            # only, so the job file's own publish_to is left untouched on disk
            # ("let existing objects keep their settings"). When off, we force
            # --no-publish. When on, we force --publish for padb_v2.py plot
            # jobs so a local-only compare job (publish_to:"") still reaches
            # the standard PADB-Compare/PADB-Interactive share; a real
            # publish_to still wins. (padb_run.py has no --publish flag, so a
            # pod run job's own extraction page still honors its publish_to;
            # its interactive plot siblings go through _run_v2_siblings below,
            # which does force --publish.)
            publish = bool(job.get("publish"))
            # Comprehensive multi-view PDF report is opt-in per run (default off),
            # a runtime override like publish -- the job file is left untouched.
            # padb_v2.py builds it (padb_run.py has no --pdf-report), so it rides
            # the plot-job command and the interactive sibling chain.
            pdf_report = bool(job.get("pdf_report"))
            if cfg.get("analysis") == "spec_assessment":
                # v4.0 spec assessment: classify + build the interactive report from the data the
                # job (or its from_job) names. No PADB-R.exe, no publish; --dry-run is ignored.
                rc = _stream([sys.executable, str(TOOLS_DIR / "padb_assess.py"), str(job_path)], job_id)
                ok = rc == 0
            elif "pod" in cfg:
                cmd = [sys.executable, str(TOOLS_DIR / "padb_run.py"), str(job_path)]
                if job.get("dry_run"):
                    cmd.append("--dry-run")
                if not publish:
                    cmd.append("--no-publish")
                rc = _stream(cmd, job_id)
                ok = rc == 0
                if ok and cfg.get("mode") == "interactive" and not job.get("dry_run"):
                    ok, result_index = _run_v2_siblings(
                        job_path, job_id, cfg, publish=publish, pdf_report=pdf_report)
            else:
                # V2 plot job (csv_path/analytic key, no pod) -- rebuilds HTML from an
                # already-extracted CSV via padb_v2.py directly. No PADB-R.exe involved,
                # so --dry-run has no equivalent here and is simply ignored.
                plot_cmd = [sys.executable, str(TOOLS_DIR / "padb_v2.py"), str(job_path)]
                plot_cmd.append("--publish" if publish else "--no-publish")
                if pdf_report:
                    plot_cmd.append("--pdf-report")
                rc = _stream(plot_cmd, job_id)
                ok = rc == 0
                # PROTOTYPE: a compare job may request test-point reduction on the
                # merged (both-sites-combined) data. Chain it after a successful
                # build -- _reduce_targets() resolves _compare_merged.csv, which
                # padb_v2 has just written. Report-only; a reducer failure marks
                # the job failed but never touches the already-built compare output.
                if ok and cfg.get("reduce_on_merged") and cfg.get("compare_csv"):
                    _append_log(job_id, "\n=== Compare built -- running test-point "
                                        "reduction on the merged (combined) data ===")
                    rok, _ = _generate_reduce_task(
                        job_path, cfg, job_id, float(cfg.get("reduce_pct", 25.0)),
                        cfg.get("reduce_mode", "target"))
                    ok = ok and rok
            if result_index is None:
                idx = _job_result_index_path(job_path, cfg)
                result_index = str(idx) if idx else None
        except Exception as exc:  # keep the worker alive regardless of what a job does
            _append_log(job_id, f"ERROR: {exc}")
            ok = False
        with _jobs_lock:
            job["status"] = "cancelled" if job.get("cancel_requested") else ("done" if ok else "failed")
            job["elapsed_s"] = round(time.monotonic() - job["started"], 1)
            job["result_index"] = result_index
            tb = [l for l in job["log"] if "[VIEWER ONLY]" in l]
            if tb and ok:
                job["too_big"] = tb[-1].strip()
        _persist_console_log(job_id, job_path, cfg)
        _worker_current_id = None
        _job_queue.task_done()


# The worker thread starts at import (the hermetic test client in qa_webapp drives
# jobs through it without calling main()). It idles on an empty queue, so it is
# harmless in a process that never becomes the real server. The resume scan and
# app.run(), by contrast, are gated in main() behind a port-ownership check -- a
# SECOND instance that can't bind :5000 must NOT run resume (which would re-queue
# and execute jobs IN PARALLEL with the real instance) or linger; it exits. This
# closes the recurring "multiple webapp generations" parallelism/staleness hole.
threading.Thread(target=_worker, daemon=True).start()


def _port_in_use(host: str = "127.0.0.1", port: int = 5000) -> bool:
    """True if something is already listening on host:port (a live PADB web app)."""
    import socket
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.settimeout(1.0)
        return s.connect_ex((host, port)) == 0


# ---------------------------------------------------------------------------
# Routes
# ---------------------------------------------------------------------------

@app.route("/")
def index():
    return render_template("index.html", interface_mode=padb_interface.get_mode())


@app.route("/api/interface-mode")
def get_interface_mode():
    """Which data sources the page offers: {mode, modes, labels, from_env}.  from_env = the environment override is in force."""
    return jsonify(mode=padb_interface.get_mode(), modes=list(padb_interface.MODES), labels=padb_interface.LABELS,
                   from_env=bool(padb_interface.normalise(os.environ.get(padb_interface.ENV))))


@app.route("/api/interface-mode", methods=["POST"])
def set_interface_mode():
    """Save the interface mode ("both" | "padb_r" | "padbloader") in padb_config.json.  The page reloads to apply it."""
    body = request.get_json(force=True) or {}
    try:
        mode = padb_interface.set_mode(body.get("mode"))
    except ValueError as exc:
        return jsonify(error=str(exc)), 400
    except OSError as exc:
        return jsonify(error=f"could not write config: {exc}"), 500
    note = ("The environment variable %s is set on this machine and takes precedence over what you saved." % padb_interface.ENV
            if padb_interface.normalise(os.environ.get(padb_interface.ENV)) else "")
    return jsonify(ok=True, mode=mode, note=note, config_path=str(padb_interface.padb_settings_path()))


# A page of a padbloader job gets a small "Change x-axis / data setup" button when it is served by the web app. It is added
# AFTER the file's own bytes at serve time (the file on disk, and so every page's content, is untouched), and only for a results
# folder that belongs to a job that records its padbloader source. The button opens the web app on that job's Data setup.
_SETUP_BTN_SNIPPET = (
    "\n<script>(function(){try{if(window.top!==window)return;var b=document.createElement('button');"
    "b.textContent='Change x-axis / data setup';"
    "b.title='Opens the web app on this job\\'s Data setup: pick the swept x-axis and which conditions are filters, then rebuild all the views';"
    "b.style.cssText='position:fixed;right:8px;bottom:8px;z-index:9999;font:12px sans-serif;padding:4px 10px;opacity:.85;cursor:pointer';"
    "b.onclick=function(){window.open('/?setup='+encodeURIComponent(%s),'_blank');};document.body.appendChild(b);}catch(e){}})();</script>\n"
)
SETUP_INJECT_MAX_BYTES = 150 * 1024 * 1024


def _setup_job_for_dir(dir_path: str) -> str | None:
    """Name of the plot job (in the Data folder) whose results folder is dir_path and that records its padbloader source."""
    try:
        want = Path(dir_path).resolve()
        for q in sorted(DATA_DIR.glob("*_job.json")):
            try:
                c = json.loads(q.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                continue
            if (isinstance(c, dict) and isinstance(c.get("padbloader_source"), dict) and c.get("results_dir")
                    and (q.parent / c["results_dir"]).resolve() == want):
                return q.name
    except OSError:
        return None
    return None


@app.route("/results/<token>/<path:filename>")
def serve_result(token, filename):
    dir_path = _RESULT_DIRS.get(token)
    if not dir_path:
        abort(404)
    if filename.lower().endswith(".html") and filename.lower() != "index.html":
        full = (Path(dir_path) / filename)
        try:
            ok = full.is_file() and full.resolve().is_relative_to(Path(dir_path).resolve()) and full.stat().st_size <= SETUP_INJECT_MAX_BYTES
        except OSError:
            ok = False
        job = _setup_job_for_dir(dir_path) if ok else None
        if job:
            snippet = (_SETUP_BTN_SNIPPET % json.dumps(job)).encode("utf-8")

            def _gen():
                with open(full, "rb") as fh:
                    while True:
                        chunk = fh.read(1 << 20)
                        if not chunk:
                            break
                        yield chunk
                yield snippet
            return Response(_gen(), mimetype="text/html", headers={"Cache-Control": "no-cache"})
    return send_from_directory(dir_path, filename)


@app.route("/api/open-folder", methods=["POST"])
def open_folder():
    """Open the results folder in Windows Explorer, server-side. A browser can't open a
    local folder from a link; the web app runs locally so it can. Folder resolved from
    the results token (only already-served dirs)."""
    body = request.get_json(force=True) or {}
    token = (body.get("token") or "").strip()
    dir_path = _RESULT_DIRS.get(token)
    if not dir_path or not Path(dir_path).is_dir():
        return jsonify(error="unknown results token -- open this page through the web app"), 400
    try:
        _open_in_explorer(dir_path)
    except Exception as exc:  # noqa: BLE001
        return jsonify(error=f"failed to open folder: {exc}"), 500
    return jsonify(ok=True, msg="Opened the results folder in Explorer.")


def _open_in_explorer(path: str) -> None:
    """Open a folder in Windows Explorer. Isolated helper so tests mock it without
    touching the global subprocess.Popen. explorer.exe returns exit 1 even on success,
    so we don't check the result."""
    subprocess.Popen(["explorer", os.path.normpath(path)])


def _launch_detached(cmd: list[str], cwd: str) -> None:
    """Launch a process in its own console, detached from our stdout so it survives a
    web-app restart (same lesson as the _stream pipe fix). Isolated in a helper so tests
    can mock the launch without touching the global subprocess.Popen (asyncio subclasses
    that, so it must stay a class)."""
    subprocess.Popen(cmd, cwd=cwd, stdin=subprocess.DEVNULL,
                     creationflags=getattr(subprocess, "CREATE_NEW_CONSOLE", 0))


@app.route("/api/open-viewer", methods=["POST"])
def open_viewer():
    """Launch the large-dataset parquet viewer on a results folder, server-side. A
    browser can't execute the Open_in_viewer.bat from a link (it just shows/downloads
    it), but the web app runs locally, so it can start the viewer for the user. The
    folder is resolved from the results token (only already-served results dirs), and
    only launched if it actually has a parquet sidecar. Prefers a co-located
    PADB_Viewer.exe, else runs padb_viewer.py; the viewer opens its own browser tab."""
    body = request.get_json(force=True) or {}
    token = (body.get("token") or "").strip()
    dir_path = _RESULT_DIRS.get(token)
    if not dir_path:
        return jsonify(error="unknown results token -- open this page through the web app"), 400
    d = Path(dir_path)
    if not any(d.glob("*.parquet")):
        return jsonify(error="no parquet sidecar in this results folder"), 400
    exe = d / "PADB_Viewer.exe"
    if exe.exists():
        cmd = [str(exe)]
    else:
        vpy = TOOLS_DIR / "padb_viewer.py"
        if not vpy.exists():
            return jsonify(error="PADB_Viewer.exe not present and padb_viewer.py not found"), 400
        cmd = [sys.executable, str(vpy), str(d)]
    try:
        _launch_detached(cmd, str(d))
    except Exception as exc:  # noqa: BLE001
        return jsonify(error=f"failed to launch viewer: {exc}"), 500
    return jsonify(ok=True, msg="Viewer launching in a new window -- it opens the data in your browser.")


@app.route("/api/upload-pod", methods=["POST"])
def upload_pod():
    f = request.files.get("pod")
    if not f or not f.filename:
        return jsonify(error="No file provided"), 400
    filename = secure_filename(f.filename)
    if not filename.lower().endswith(".pod"):
        return jsonify(error="Not a .pod file"), 400
    dest = DATA_DIR / filename
    # Overwriting an existing pod of the same name is fine -- this route only
    # stages the pod for job generation, it doesn't create anything durable.
    # padb_make_job.py/padb_make_v2_job.py already guard the thing that
    # actually matters (not clobbering an existing job.json) behind --force.
    f.save(str(dest))
    try:
        analytics = parse_pod_analytics(dest)
    except Exception as exc:
        return jsonify(error=f"Saved but could not parse: {exc}"), 500
    return jsonify(
        pod_path=str(dest),
        pod_name=dest.name,
        analytics=[
            {"index": a["index"], "type": a["type"], "name": a["name"],
             "output_file": a["output_file"]}
            for a in analytics
        ],
    )


PARQUET_STAGE_DIRNAME = "padbloader_parquet"   # uploads land in DATA_DIR/<this>, not beside the job files


def _padbloader_analytics(parquet_path: Path, kind: str = "padbloader") -> list[dict]:
    """The dropped parquet's analytics, shaped like the pod analytics table.  kind is
    'padbloader' (algorithms/results of a padbloader extract) or 'padb' (padb-tools' own
    parquet: one entry, the value column)."""
    if kind == "padb":
        algos = padb_loader_adapter.describe_padb_parquet(str(parquet_path))
    else:
        algos = padb_loader_adapter.list_algorithms(str(parquet_path))
    return [{"algorithm": a["algorithm"], "rows": a["rows"], "units": a["units"],
             "has_limits": a["has_limits"], "x_col": a["x_col"], "n_x": a["n_x"],
             "wide": a["wide"], "n_steps": a["n_steps"],
             "kind": a.get("kind", "measurement"), "note": a.get("note", "")} for a in algos]


WATCH_OUT_DIRNAME = "padbloader_watch"      # default watcher output folder: <Data folder>/padbloader_watch


def _watch_out_dir(raw) -> Path:
    raw = (raw or "").strip().strip('"')
    return Path(raw) if raw else DATA_DIR / WATCH_OUT_DIRNAME


def _watcher_lock_holder(out: Path):
    """{pid, started} of a live watcher holding this output folder, else None."""
    import padb_watch
    try:
        held = json.loads((out / padb_watch.LOCK).read_text(encoding="utf-8"))
        if padb_watch._pid_alive(int(held.get("pid", 0))):
            return {"pid": int(held["pid"]), "started": held.get("started")}
    except (OSError, ValueError, KeyError, TypeError):
        pass
    return None


def _assess_summary(a):
    """The watcher ledger's `assess` record for one analysis, cut down to what the page shows (status, report link, problems)."""
    if not isinstance(a, dict):
        return None
    rep = a.get("report")
    return {"status": a.get("status"), "url": _result_url(rep) if (rep and Path(rep).is_file()) else None,
            "problems": [str(x)[:200] for x in (a.get("problems") or [])][:3]}


@app.route("/api/watcher")
def api_watcher():
    """Status of a PadbLoader watcher (padb_watch) from its output folder: is one running, what has it analysed, and a
    link to each result. Read-only -- it reads the watcher's ledger and never starts or changes anything."""
    import padb_watch
    out = _watch_out_dir(request.args.get("out"))
    info = padb_watch.discover_padbloader()
    res = dict(out=str(out), exists=out.is_dir(), scheduled_dir=info["scheduled_dir"],
               scheduled_exists=Path(info["scheduled_dir"]).is_dir(), running=_watcher_lock_holder(out) if out.is_dir() else None,
               counts={}, runs=[], updated=None, command=None)
    res["command"] = 'py padb_watch.py --padbloader --out "%s"' % out
    led = out / padb_watch.LEDGER
    if not led.is_file():
        return jsonify(res)
    try:
        data = json.loads(led.read_text(encoding="utf-8"))
        entries = data.get("entries", data) if isinstance(data, dict) else {}
    except (OSError, ValueError):
        res["error"] = "the watcher's ledger could not be read"
        return jsonify(res)
    try:
        res["updated"] = json.loads((out / padb_watch.STATUS).read_text(encoding="utf-8")).get("updated")
    except (OSError, ValueError):
        pass
    runs = []
    for e in entries.values():
        if not isinstance(e, dict):
            continue
        results = []
        assess_list = [x for x in (e.get("assess") or []) if isinstance(x, dict)]
        assess_by_name = {x.get("name"): x for x in assess_list if x.get("name")}
        for a in e.get("analyses") or []:
            idx = a.get("index")
            results.append({"name": a.get("name"), "status": a.get("status"),
                            "url": _result_url(idx) if (idx and Path(idx).is_file() and not e.get("results_pruned")) else None,
                            "viewer": a.get("viewer"), "error": a.get("error"),
                            "assess": _assess_summary(assess_by_name.get(a.get("name")))})
        runs.append({"stream": e.get("stream"), "stem": e.get("stem"), "status": e.get("status"), "attempts": e.get("attempts"),
                     "finished": e.get("finished"), "seconds": e.get("seconds"), "error": e.get("error"),
                     "pruned": bool(e.get("results_pruned")), "opts": e.get("opts") or {}, "results": results,
                     "assess_problems": [str(pr)[:200] for x in assess_list if not x.get("name") for pr in (x.get("problems") or [])][:3]})
    runs.sort(key=lambda r: r["finished"] or "", reverse=True)
    for r in runs:
        res["counts"][r["status"]] = res["counts"].get(r["status"], 0) + 1
    res["runs"] = runs[:100]
    res["total"] = len(runs)
    return jsonify(res)


@app.route("/api/watcher/run-once", methods=["POST"])
def api_watcher_run_once():
    """Check PadbLoader's scheduled output once, now (padb_watch --once), in its own window-less process. A second
    watcher on the same output folder is refused by the watcher's own lock; this also says so up front."""
    body = request.get_json(silent=True) or {}
    out = _watch_out_dir(body.get("out"))
    if not out.is_absolute():
        return jsonify(error="the output folder must be a full path"), 400
    held = _watcher_lock_holder(out)
    if held:
        return jsonify(error="a watcher (pid %s, started %s) is already running on that folder -- it will pick up new files by itself"
                       % (held["pid"], held["started"])), 409
    cmd = [sys.executable, str(TOOLS_DIR / "padb_watch.py"), "--padbloader", "--once", "--out", str(out)]
    if body.get("include_manual"):
        cmd.append("--padbloader-manual")
    sf = (body.get("streams_file") or "").strip().strip('"')
    if sf:
        if not Path(sf).is_file():
            return jsonify(error="streams file not found: %s" % sf), 400
        cmd += ["--streams-file", sf]
    if body.get("assess"):
        cmd.append("--assess")
        ap_, e_ = _plain_arg(body.get("assess_purpose"), "purpose")
        if e_:
            return jsonify(error=e_), 400
        if ap_:
            cmd += ["--assess-purpose", ap_]
    _launch_detached(cmd, str(TOOLS_DIR))
    return jsonify(ok=True, msg="Checking PadbLoader's output once -- new finished files are analysed into %s. Refresh in a minute." % out)


@app.route("/api/padbloader-files")
def api_padbloader_files():
    """The parquet files in PadbLoader's export folder, newest first -- the picker behind "Browse PadbLoader files".
    The folder is found the way PadbLoader finds it (padb_watch.discover_padbloader); nothing outside it is listed, and
    nothing is read beyond each file's footer (rows) and magic bytes (finished or still being written)."""
    import padb_watch
    try:
        limit = max(1, min(200, int(request.args.get("limit", 60))))
    except ValueError:
        limit = 60
    info = padb_watch.discover_padbloader()
    data_dir = Path(info["data_dir"])
    out = dict(data_dir=str(data_dir), source=info["source"], notes=info["notes"], exists=data_dir.is_dir(), files=[], total=0)
    if not out["exists"]:
        return jsonify(out)
    found = padb_watch.scan(data_dir, depth=2)          # files in the data folder and in Scheduled/<name> - <owner>/
    out["total"] = len(found)
    for c in list(reversed(found))[:limit]:             # newest first
        ok, why = padb_watch.is_complete(c["path"], settle_s=10.0, recheck_s=0)
        rows = None
        if ok:
            try:
                import pyarrow.parquet as pq
                rows = int(pq.ParquetFile(c["path"]).metadata.num_rows)
            except Exception:  # noqa: BLE001 -- the row count is a convenience
                rows = None
        out["files"].append({"path": c["path"], "name": os.path.basename(c["path"]),
                             "stream": (c["stream"].split("/", 1)[1] if c["stream"].lower().startswith("scheduled/") else c["stream"])
                             or "(manual export)", "scheduled": bool(c["stream"]),
                             "size_mb": round(c["size"] / 1e6, 1), "rows": rows, "complete": ok,
                             "note": "" if ok else why,
                             "modified": time.strftime("%Y-%m-%d %H:%M", time.localtime(c["mtime_ns"] / 1e9))})
    return jsonify(out)


@app.route("/api/upload-parquet", methods=["POST"])
def upload_parquet():
    """Stage a padbloader parquet and list its algorithms.  Either a multipart
    upload (field "parquet": saved to DATA_DIR/padbloader_parquet/) or a JSON
    {"path": "<existing .parquet>"} used IN PLACE (no copy of a file that may be
    hundreds of MB)."""
    f = request.files.get("parquet")
    if f and f.filename:
        filename = secure_filename(f.filename)
        if not filename.lower().endswith(".parquet"):
            return jsonify(error="Not a .parquet file"), 400
        stage = DATA_DIR / PARQUET_STAGE_DIRNAME
        stage.mkdir(parents=True, exist_ok=True)
        dest = stage / filename
        f.save(str(dest))
    else:
        body = request.get_json(silent=True) or {}
        raw = (body.get("path") or "").strip().strip('"')
        dest = Path(raw) if raw else None
        if dest is None or dest.suffix.lower() != ".parquet" or not dest.is_file():
            return jsonify(error="No file provided (or path is not an existing .parquet)"), 400
    try:
        kind = padb_loader_adapter.sniff_parquet(str(dest))
        if kind is None:
            return jsonify(error="Not a recognised parquet: it is neither a padbloader extract "
                                 "nor a padb-tools table (a Group column plus a Frequency / X value "
                                 "column)"), 400
        analytics = _padbloader_analytics(dest, kind)
    except Exception as exc:
        return jsonify(error=f"Could not read this parquet: {exc}"), 400
    if not analytics:
        return jsonify(error="No measurements found in this parquet"), 400
    sites = padb_loader_adapter.detect_sites(str(dest)) if kind == "padbloader" else []
    run_range = padb_loader_adapter.run_date_range(str(dest)) if kind == "padbloader" else None
    return jsonify(parquet_path=str(dest), parquet_name=dest.name, kind=kind, analytics=analytics, sites=sites, run_range=run_range)


_gen_tasks: dict[str, dict] = {}
_gen_lock = threading.Lock()


@app.route("/api/generate-parquet-jobs", methods=["POST"])
def generate_parquet_jobs():
    """Run the padbloader adapter for the chosen algorithms: writes one PADB-style
    parquet + one *_v2_job.json per algorithm into DATA_DIR (the jobs table picks
    them up).  Publish rules mirror Generate Job: explicit Share path wins, else
    <Interactive root>/<Folder name>/<name>, else a local-only job.

    With {"async": true} the work runs in a background thread and this returns {task: id} at once; the page polls
    /api/generate-task/<id> (a multi-million-row file converts for minutes -- a request that long left the page silent)."""
    body = request.get_json(force=True) or {}
    if body.get("async"):
        pq = Path((body.get("parquet_path") or "").strip())
        if not pq.is_file() or pq.suffix.lower() != ".parquet":
            return jsonify(error="parquet_path missing or not an existing .parquet"), 400
        tid = _new_job_id()
        task = {"id": tid, "state": "running", "started": time.time(), "finished": None, "log": [],
                "result": None, "http_status": None, "file": pq.name, "algorithms": len(body.get("algorithms") or [])}
        with _gen_lock:
            _gen_tasks[tid] = task
            for k in sorted(_gen_tasks, key=lambda k: _gen_tasks[k]["started"])[:-20]:   # keep the newest 20
                _gen_tasks.pop(k, None)

        def _run():
            with app.app_context():
                try:
                    resp = _generate_parquet_jobs_impl(body, lambda line: task["log"].append(str(line)))
                    code = 200
                    if isinstance(resp, tuple):
                        resp, code = resp[0], resp[1]
                    task["result"], task["http_status"] = resp.get_json(), code
                    task["state"] = "done" if code < 400 else "error"
                except BaseException as exc:   # noqa: BLE001 -- includes SystemExit and MemoryError: the page must hear about it
                    import traceback
                    traceback.print_exc()
                    task["result"] = {"error": "%s: %s" % (type(exc).__name__, exc)}
                    task["http_status"], task["state"] = 500, "error"
                finally:
                    task["finished"] = time.time()

        threading.Thread(target=_run, daemon=True, name="generate-" + tid).start()
        return jsonify(task=tid)
    return _generate_parquet_jobs_impl(body)


@app.route("/api/generate-task/<tid>")
def generate_task(tid):
    with _gen_lock:
        t = _gen_tasks.get(tid)
    if not t:
        return jsonify(error="unknown task (the server was restarted, or it is more than 20 tasks old)"), 404
    end = t["finished"] or time.time()
    return jsonify(state=t["state"], elapsed_s=round(end - t["started"], 1), file=t["file"], algorithms=t["algorithms"],
                   log=t["log"][-40:], log_lines=len(t["log"]), result=t["result"], http_status=t["http_status"])


def _generate_parquet_jobs_impl(body, progress=None):
    pq_path = Path((body.get("parquet_path") or "").strip())
    if not pq_path.is_file() or pq_path.suffix.lower() != ".parquet":
        return jsonify(error="parquet_path missing or not an existing .parquet"), 400
    algos = [a for a in (body.get("algorithms") or []) if isinstance(a, str) and a]
    if not algos:
        return jsonify(error="Select at least one algorithm"), 400
    module = (body.get("module") or "").strip()
    share = (body.get("publish_to") or "").strip()
    force = bool(body.get("force"))
    combine = bool(body.get("combine_results", True))
    primary_site = (body.get("primary_site") or "").strip()
    views = body.get("views")
    if views is not None:
        if (not isinstance(views, list) or not views
                or any(v not in padb_loader_adapter.ALL_VIEWS for v in views)):
            return jsonify(error="views must be a non-empty list of: "
                           + ", ".join(padb_loader_adapter.ALL_VIEWS)), 400
    try:
        run_from, run_to = padb_loader_adapter._run_dates(body.get("run_from"), body.get("run_to"))
    except ValueError as exc:
        return jsonify(error=f"Run dates: {exc}"), 400
    slice_ = {"run_from": run_from, "run_to": run_to} if (run_from or run_to) else None
    stem = padb_loader_adapter._slug(pq_path.stem)
    if share:
        publish_to = share if len(algos) == 1 else share.rstrip("\\") + "\\{algo}"
    elif module:
        root = padb_config.load_defaults()["publish_root"].replace("PADB-Simple", "PADB-Interactive")
        publish_to = f"{root}\\{module}\\{stem}_{{algo}}"
    else:
        publish_to = ""      # local-only
    out_dir = DATA_DIR / f"{stem}_results"
    buf = io.StringIO()
    if primary_site:
        # validate BEFORE converting, so a wrong site name writes no job at all
        _sites = padb_loader_adapter.detect_sites(str(pq_path))
        if padb_loader_adapter.sniff_parquet(str(pq_path)) != "padbloader" or len(_sites) < 2 or primary_site not in _sites:
            return jsonify(error="Cross-site compare not applied: primary site %r must be one of the sites of a padbloader file "
                                 "that carries at least 2 (sites here: %s). Nothing was converted."
                                 % (primary_site, ", ".join(_sites) or "none")), 400

    def _log(*a, **k):
        line = " ".join(str(x) for x in a)
        print(line)
        if progress:
            progress(line)
    try:
        with contextlib.redirect_stdout(buf):
            if padb_loader_adapter.sniff_parquet(str(pq_path)) == "padb":
                # padb-tools' own parquet: no conversion -- the job points at it in place
                made = padb_loader_adapter.convert_padb_parquet(
                    str(pq_path), str(DATA_DIR), publish_to=publish_to, views=views, force=force)   # padb-tools' own table: no run dates
            else:
                made = padb_loader_adapter.convert(
                    str(pq_path), str(out_dir), str(DATA_DIR), algorithms=algos,
                    publish_to=publish_to, force=force, combine_results=combine, views=views, log=_log, slice_=slice_)
    except (Exception, SystemExit) as exc:
        return jsonify(error=f"Adapter failed: {type(exc).__name__}: {exc}", stdout=buf.getvalue()), 500
    site_note = ""
    if primary_site:
        # opt-in cross-site compare: the file's sites are already in the data; this only names the reference site
        try:
            if padb_loader_adapter.sniff_parquet(str(pq_path)) != "padbloader":
                raise ValueError("a cross-site compare is only offered for a padbloader file")
            n_changed = len(padb_loader_adapter.set_primary_site(str(pq_path), made, primary_site))
            site_note = (f"cross-site compare: primary site {primary_site} written to {n_changed} job(s); "
                         f"the Site Population Check is on in their pages\n")
        except ValueError as exc:
            return jsonify(error=f"Cross-site compare not applied: {exc}", stdout=buf.getvalue()), 400
    lines = []
    jobs = []
    for r in made:
        if r["status"] == "exists":
            lines.append(f"{r['algorithm']}: skipped -- {r['note']}")
        else:
            lines.append(f"{r['algorithm']}: {r['rows']:,} rows"
                         + (f", {r['serials']} serials" if r["serials"] is not None else "")
                         + f", limits={r['limits']}" + (f"  [{r['note'].strip()}]" if r["note"] else ""))
        p = Path(r["job_path"])
        if p.exists():
            entry = {"path": str(p), "name": p.name, "status": r["status"],
                     "content": p.read_text(encoding="utf-8")}
            # a dataset too big to build into self-contained pages: say so now, and do not queue a build that is
            # certain to be refused (the data is converted; the parquet viewer reads it out of core)
            try:
                import padb_sizeguard
                dp = r.get("data_path")
                a = padb_sizeguard.assess(dp, "analyze", views=json.loads(entry["content"]).get("views")) \
                    if (dp and str(dp).lower().endswith(".parquet") and r["status"] == "ok") else None
                if a and not a["ok"]:
                    entry["giant"] = {"message": a["message"], "viewer": 'py padb_viewer.py "%s"' % os.path.dirname(os.path.abspath(dp)),
                                      "max_rows": a["max_rows"]}
                    lines.append(f"  [TOO BIG FOR HTML PAGES HERE] {a['message']}")
                    lines.append(f"  open it in the viewer instead: {entry['giant']['viewer']}  "
                                 f"(or analyse a slice -- one algorithm / site / serials / x band -- with padb_analyze --x-range / --bands auto)")
            except Exception:  # noqa: BLE001 -- advice only
                pass
            jobs.append(entry)
        lines.append(f"  job: {r['job_path']}")
    return jsonify(stdout=buf.getvalue() + "\n".join(lines) + "\n" + site_note, stderr="", returncode=0, jobs=jobs)


@app.route("/api/sites")
def list_sites():
    sites = padb_convert_site.load_sites()
    return jsonify(sites={name: cfg.get("suffix", "") for name, cfg in sites.items()})


@app.route("/api/convert-pod", methods=["POST"])
def convert_pod_route():
    body = request.get_json(force=True) or {}
    pod_path = body.get("pod_path")
    target_site = body.get("target_site")
    force = bool(body.get("force"))

    if not pod_path or not Path(pod_path).exists():
        return jsonify(error="pod_path missing or does not exist"), 400
    sites = padb_convert_site.load_sites()
    if target_site not in sites:
        return jsonify(error=f"unknown site: {target_site}"), 400

    buf = io.StringIO()
    try:
        with contextlib.redirect_stdout(buf):
            dest = padb_convert_site.convert_pod(Path(pod_path).resolve(), target_site, sites, force=force)
    except SystemExit as exc:
        return jsonify(error=str(exc), log=buf.getvalue()), 400
    return jsonify(dest_path=str(dest), dest_name=dest.name, log=buf.getvalue())


@app.route("/api/convert-job", methods=["POST"])
def convert_job_route():
    body = request.get_json(force=True) or {}
    paths = body.get("paths") or []
    target_site = body.get("target_site")
    force = bool(body.get("force"))

    if not paths:
        return jsonify(error="paths must be a non-empty list"), 400
    sites = padb_convert_site.load_sites()
    if target_site not in sites:
        return jsonify(error=f"unknown site: {target_site}"), 400

    results = []
    for p in paths:
        job_path = Path(p).resolve()
        buf = io.StringIO()
        try:
            with contextlib.redirect_stdout(buf):
                dest = padb_convert_site.convert_job(job_path, target_site, sites, force=force)
            results.append({"path": p, "ok": True, "dest_name": dest.name, "log": buf.getvalue()})
        except SystemExit as exc:
            results.append({"path": p, "ok": False, "error": str(exc), "log": buf.getvalue()})
        except Exception as exc:
            results.append({"path": p, "ok": False, "error": str(exc), "log": buf.getvalue()})
    return jsonify(results=results)


@app.route("/api/generate-job", methods=["POST"])
def generate_job():
    body = request.get_json(force=True) or {}
    pod_path = body.get("pod_path")
    mode = body.get("mode", "simple")
    module = (body.get("module") or "").strip()
    min_date = (body.get("min_date") or "").strip()
    max_date = (body.get("max_date") or "").strip()
    publish_to = (body.get("publish_to") or "").strip()
    force = bool(body.get("force"))

    if not pod_path or not Path(pod_path).exists():
        return jsonify(error="pod_path missing or does not exist"), 400
    if mode == "legacy":
        mode = "interactive"                       # retired: the same pipeline
    if mode not in ("simple", "interactive"):
        return jsonify(error=f"invalid mode: {mode}"), 400

    script = "padb_make_v2_job.py" if mode == "interactive" else "padb_make_job.py"
    cmd = [sys.executable, str(TOOLS_DIR / script), pod_path]
    if mode != "interactive":
        cmd += ["--mode", mode]
    # Publish destination precedence: an explicit Share-path override wins;
    # else the Folder name subfolder under the standard share root; else a
    # local-only job (--no-publish). The Folder name is still passed alongside
    # an override (harmless -- the generator's --publish-to takes precedence).
    if publish_to:
        cmd += ["--publish-to", publish_to]
        if module:
            cmd += ["--module", module]
    elif module:
        cmd += ["--module", module]
    else:
        cmd += ["--no-publish"]
    if min_date:
        cmd += ["--min-date", min_date]
    if max_date:
        cmd += ["--max-date", max_date]
    if force:
        cmd += ["--force"]

    proc = subprocess.run(cmd, capture_output=True, text=True, cwd=str(TOOLS_DIR))

    stem = Path(pod_path).stem
    pod_dir = Path(pod_path).parent
    if mode == "interactive":
        candidates = [pod_dir / f"{stem}_run_job.json"] + sorted(pod_dir.glob(f"{stem}_*v2_job.json"))
    else:
        candidates = [pod_dir / f"{stem}_job.json"]

    jobs = []
    for p in candidates:
        if p.exists():
            jobs.append({"path": str(p), "name": p.name, "content": p.read_text(encoding="utf-8")})

    return jsonify(stdout=proc.stdout, stderr=proc.stderr, returncode=proc.returncode, jobs=jobs)


def _derive_interactive_root(root: str) -> str:
    """The Interactive-tier root is the Simple root with the tier segment
    swapped -- the same derivation padb_make_v2_job.py uses. Kept here only
    so the UI can *show* the derived path; the generators still compute it
    themselves from padb_config at run time."""
    return root.replace("PADB-Simple", "PADB-Interactive")


def _padb_available() -> bool:
    """True when PADB-R.exe is installed where the config says. Read live (not from the import-time DEFAULTS) so installing PADB or fixing
    padb_exe in padb_config.json shows up on the next page load without restarting the web app. Plot and assessment jobs never need it;
    only extraction (Run) jobs do."""
    try:
        return Path(padb_config.load_defaults().get("padb_exe") or "").is_file()
    except OSError:
        return False


@app.route("/api/config")
def get_config():
    """Current per-user publish default (padb_config.json's publish_root),
    plus the derived Interactive-tier root and the config file path, so the
    Generate Job UI can show what a blank Share-path override will resolve to."""
    d = padb_config.load_defaults()
    root = d.get("publish_root", "")
    return jsonify(
        publish_root=root,
        publish_root_interactive=_derive_interactive_root(root),
        config_path=str(padb_config.CONFIG_PATH),
        padb_available=_padb_available(),
        padb_exe=str(padb_config.load_defaults().get("padb_exe") or ""),
    )


@app.route("/api/memory-budget")
def get_memory_budget():
    """The memory budget (padb_sizeguard): {gb, source env|config|auto, total_gb, avail_gb, min_gb, max_gb}."""
    import padb_sizeguard
    return jsonify(padb_sizeguard.budget_info())


@app.route("/api/memory-budget", methods=["POST"])
def set_memory_budget():
    """Save the memory budget to padb_config.json ({"gb": 12} or {"gb": null} for Auto). Read fresh by every load, so no restart.
    An environment variable PADB_MAX_LOAD_GB still wins over it; the answer says so."""
    import padb_sizeguard
    body = request.get_json(force=True) or {}
    try:
        info = padb_sizeguard.set_budget(body.get("gb"))
    except ValueError as exc:
        return jsonify(error=str(exc)), 400
    except OSError as exc:
        return jsonify(error=f"could not write config: {exc}"), 500
    note = ("The environment variable PADB_MAX_LOAD_GB is set on this machine and takes precedence over what you saved."
            if info["source"] == "env" else "")
    return jsonify(ok=True, note=note, config_path=str(padb_config.CONFIG_PATH), **info)


@app.route("/api/config", methods=["POST"])
def set_config():
    """Persist a new default publish_root to padb_config.json. Per-user (the
    file lives under this user's home), so 'other users on other products'
    each set their own root once. The generators read it fresh on their next
    run, so no restart is needed."""
    body = request.get_json(force=True) or {}
    root = (body.get("publish_root") or "").strip().rstrip("\\")
    if not root:
        return jsonify(error="publish_root must be non-empty"), 400
    # Convention (chosen 2026-09-02): the root ends in 'PADB-Simple'; the
    # Interactive tier is derived by swapping in 'PADB-Interactive'. If it
    # doesn't, Simple and Interactive jobs would share one tree -- warn, but
    # still save (the user may have a deliberate reason).
    warning = None
    if not root.endswith("PADB-Simple"):
        warning = ("By convention the root ends in 'PADB-Simple' (Interactive is "
                   "derived by swapping in 'PADB-Interactive'). This one doesn't, so "
                   "Simple and Interactive jobs will publish to the same tree. Saved anyway.")
    try:
        path = padb_config.save_config({"publish_root": root})
    except OSError as exc:
        return jsonify(error=f"could not write config: {exc}"), 500
    return jsonify(ok=True, publish_root=root,
                   publish_root_interactive=_derive_interactive_root(root),
                   config_path=str(path), warning=warning)


# ---------------------------------------------------------------------------
# Reference data -- the per-user registry of REAL datasets the gate (qa/known_good.py) and the audits compare against
# (padb_refdata).  Config-only: nothing here reads or writes job results.  GET is cheap (no file is opened); facts and discovery open files,
# so they are separate calls.  A file must exist to be registered (a typo is caught now, not at the next gate run).
# ---------------------------------------------------------------------------

def _refdata_dirs() -> list:
    return [DATA_DIR, Path.home() / "Downloads"]


@app.route("/api/refdata")
def refdata_list():
    import padb_refdata
    ents, problem = padb_refdata.load()
    return jsonify(entries=ents, registry_path=str(padb_refdata.registry_path()), problem=problem,
                   roles=list(padb_refdata.ROLES), kinds=list(padb_refdata.KINDS))


@app.route("/api/refdata/facts")
def refdata_facts():
    import padb_refdata
    name = request.args.get("name", "")
    for e in padb_refdata.load()[0]:
        if e.get("name") == name:
            f = padb_refdata.facts(e)
            sc, why = padb_refdata.score(f)
            return jsonify(name=name, facts=f, score=sc, reasons=why)
    return jsonify(error="no registered dataset named %r" % name), 404


@app.route("/api/refdata/discover")
def refdata_discover():
    """Candidates on disk that are not registered, best first: plot jobs in the Data folder and parquets in the Data and Downloads folders."""
    import padb_refdata
    return jsonify(candidates=padb_refdata.discover(_refdata_dirs()))


@app.route("/api/refdata", methods=["POST"])
def refdata_add():
    import padb_refdata
    body = request.get_json(silent=True) or {}
    e = {"name": str(body.get("name", "")).strip(), "kind": body.get("kind"), "path": str(body.get("path", "")).strip(),
         "family": str(body.get("family", "") or "").strip(), "roles": body.get("roles") or [], "note": str(body.get("note", "") or "")}
    why = padb_refdata.check_entry(e)
    if why:
        return jsonify(error=why), 400
    if not padb_refdata.resolve_path(e).exists():
        return jsonify(error="file not found: %s" % padb_refdata.resolve_path(e)), 400
    ok, why = padb_refdata.add(e)
    if not ok:
        return jsonify(error=why), 409
    f = padb_refdata.facts(e)
    sc, reasons = padb_refdata.score(f)
    return jsonify(ok=True, entry=e, facts=f, score=sc, reasons=reasons)


@app.route("/api/refdata/<name>", methods=["DELETE"])
def refdata_remove(name):
    import padb_refdata
    if not padb_refdata.remove(name):
        return jsonify(error="no registered dataset named %r" % name), 404
    return jsonify(ok=True)


# ---------------------------------------------------------------------------
# Compare mode -- pair two already-extracted CSVs (e.g. two sites' own runs
# of conceptually the same test) into a compare_csv V2 job (see padb_v2.py /
# CLAUDE.md "Cross-site comparison"). Every CSV a user could pick from was
# already produced by padb_run.py landing in a "padb" subfolder under some
# job's own results_dir -- the same layout every job in this tool already
# uses -- so discovery is a plain recursive glob, no new bookkeeping needed.
# ---------------------------------------------------------------------------

def _discover_extracted_csvs() -> list[dict]:
    out = []
    for p in sorted(DATA_DIR.glob("**/padb/*.csv")):
        try:
            rel = p.relative_to(DATA_DIR)
        except ValueError:
            rel = p
        out.append({"path": str(p), "label": str(rel).replace("\\", "/")})
    return out


def _read_units(csv_path: Path) -> set[str]:
    """Values of the CSV's own "Units" column (e.g. "dBc", "dBm") -- the
    most direct available signal for whether two datasets even measure the
    same kind of thing. Returns an empty set (never blocks on its own) if
    the column is missing or unreadable -- absence of information isn't
    proof of a mismatch."""
    try:
        header = _pp._read_table(csv_path, nrows=0, dtype=str)
        header.columns = header.columns.str.strip()
        if "Units" not in header.columns:
            return set()
        col = _pp._read_table(csv_path, usecols=["Units"], dtype=str)["Units"]
    except Exception:
        return set()
    return set(col.dropna().str.strip().unique()) - {""}


_COMPARE_SERIAL_RE = re.compile(r'(?:Serial Number|Serial No|Serial Num|Unit ID|DUT ID)\s*:\s*(\S+)', re.IGNORECASE)


def _detect_x_axis_col(csv_path: Path) -> str | None:
    """The real CSV column _load_scatter_for_stats() would auto-pick as this
    CSV's x-axis -- same "frequency"/"x value" substring rule (padb_plots.py)
    -- read straight from the header, no pod involved. Returns None if no
    matching column exists at all."""
    try:
        header = _pp._read_table(csv_path, nrows=0, dtype=str)
    except Exception:
        return None
    for col in header.columns:
        cl = col.strip().lower()
        if "frequency" in cl or "x value" in cl:
            return col.strip()
    return None


def _x_axis_cfg_for_csv(csv_path: Path) -> dict | None:
    """A selected CSV's real x-axis often isn't frequency (e.g. an AM flatness
    analytic swept over "Rate (kHz)"). The sibling plot job.json that
    padb_make_v2_job.py generated for that same CSV already records the right
    x_col/x_label/x_unit (auto-detected from the pod's own XData label). Reuse
    it so Compare loads the CSV exactly the way the individual plot does,
    instead of falling back to frequency-only header detection and dropping
    every row. Returns None if no plot job references this CSV, or none set
    x_col (i.e. a normal frequency axis needs no override)."""
    try:
        target = os.path.normcase(str(csv_path.resolve()))
    except OSError:
        target = os.path.normcase(str(csv_path))
    for jp in DATA_DIR.glob("*_v2_job.json"):
        try:
            cfg = json.loads(jp.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError):
            continue
        cp = cfg.get("csv_path")
        if not cp or not cfg.get("x_col"):
            continue
        try:
            if os.path.normcase(str(Path(cp).resolve())) == target:
                return {
                    "x_col": cfg["x_col"],
                    "x_label": cfg.get("x_label", cfg["x_col"]),
                    "x_unit": cfg.get("x_unit", "MHz"),
                }
        except OSError:
            continue
    return None


def _compare_side_stats(csv_path: Path, x_col: str | None = None) -> dict:
    df = _pp._load_scatter_for_stats(csv_path, x_col=x_col)
    if not len(df):
        return {"rows": 0, "freq_min": None, "freq_max": None, "temps": [], "n_dut": None}
    # A dedicated CSV "Serial" column is rare in this codebase's real pods --
    # Serial Number is usually embedded in the Group text instead (see
    # docs/PADB_Analytic_Requirements.md's Group-string convention), which
    # _load_scatter_for_stats doesn't parse on its own. Try the dedicated
    # column first, fall back to a lightweight Group-text regex; if neither
    # finds anything, report None (unknown) rather than a misleading 0.
    n_dut = df["Serial"].astype(str).str.strip().replace("", pd.NA).dropna().nunique()
    if not n_dut and "Group" in df.columns and df["Group"].notna().any():
        def _extract_serial(g):
            m = _COMPARE_SERIAL_RE.search(g) if isinstance(g, str) else None
            return m.group(1) if m else None
        n_dut = df["Group"].dropna().map(_extract_serial).dropna().nunique()
    return {
        "rows": int(len(df)),
        "freq_min": float(df["Frequency_MHz"].min()),
        "freq_max": float(df["Frequency_MHz"].max()),
        "temps": sorted(df["Temperature"].dropna().unique().tolist()),
        "n_dut": int(n_dut) if n_dut else None,
    }


def _compare_check(csv_a: Path, csv_b: Path) -> dict:
    """Soft warnings never block; a units mismatch does, by David's explicit
    design (2026-08-19) -- everything else about cross-site data is expected
    to be imperfect (missing temps/ports, spec formatting differences,
    near-miss frequency grids -- see the boxplot coverage-gap banner), but
    comparing two genuinely different kinds of measurement (e.g. dBc vs
    dBm) isn't a coverage gap, it's a different question entirely."""
    warnings: list[str] = []
    blocked = False
    block_reason = None

    units_a, units_b = _read_units(csv_a), _read_units(csv_b)
    if units_a and units_b and not (units_a & units_b):
        blocked = True
        block_reason = (
            f"Site A measures {', '.join(sorted(units_a))} but Site B measures "
            f"{', '.join(sorted(units_b))} -- these are different kinds of measurement, "
            f"comparing them directly would not be meaningful."
        )

    # X-axis (usually frequency/offset) cross-check -- checks the QUANTITY
    # and its unit/scale together (the raw column name, e.g. "Frequency
    # Offset (Hz)" vs "Frequency (MHz)"), not just whether both sides happen
    # to load a column at all. Real incident this was added for (2026-08-28):
    # a compare job's generated job.json silently defaulted to "Frequency
    # (MHz)"/"MHz" while the real underlying data was "Frequency Offset
    # (Hz)" -- a display-only mislabeling in that specific case since both
    # sides used the identical real column, but the same root cause could
    # just as easily merge two sides that use genuinely different x-axis
    # scales (e.g. Hz vs kHz) with no conversion applied at all -- this
    # blocks on that combination specifically, since _build_compare_csv()
    # just concatenates raw values with no unit-aware scaling.
    # Prefer the x-axis the sibling plot job.json already records
    # (authoritative for a non-frequency axis like "Rate (kHz)", which the
    # header-only frequency/x-value rule can't recognize); fall back to that
    # rule when no plot job references this CSV. Without this, a non-frequency
    # analytic loads 0 usable rows here even though its own plot builds fine.
    sib_a, sib_b = _x_axis_cfg_for_csv(csv_a), _x_axis_cfg_for_csv(csv_b)
    x_col_a = sib_a["x_col"] if sib_a else _detect_x_axis_col(csv_a)
    x_col_b = sib_b["x_col"] if sib_b else _detect_x_axis_col(csv_b)
    if x_col_a and x_col_b and x_col_a.lower() != x_col_b.lower():
        blocked = True
        block_reason = (
            f"Site A's x-axis column is \"{x_col_a}\" but Site B's is \"{x_col_b}\" -- "
            f"these may be different quantities or scales (e.g. Hz vs kHz), and this tool "
            f"does not convert between them -- merging them directly would silently "
            f"compare non-equivalent values."
        )

    stats_a = _compare_side_stats(csv_a, x_col_a)
    stats_b = _compare_side_stats(csv_b, x_col_b)
    # (x_col, x_label, x_unit) to bake into the created job.json, or None if
    # Site A's x-axis is the tool's own default (carrier frequency in MHz,
    # no override needed) -- reused below for the warning text's unit suffix
    # too, so the compatibility check and the generated job.json can never
    # disagree about what unit this data is actually in. The sibling job's
    # own recorded values win when present (pod-derived, authoritative).
    if sib_a:
        x_override = (sib_a["x_col"], sib_a["x_label"], sib_a["x_unit"])
    else:
        x_override = padb_make_v2_job._x_col_override(x_col_a) if x_col_a else None
    x_unit = x_override[2] if x_override else "MHz"

    if stats_a["rows"] == 0 or stats_b["rows"] == 0:
        warnings.append("One side loaded 0 usable rows -- check the CSV's x-axis/value column detection (see padb_csv_check.py).")
    elif stats_a["freq_max"] is not None and stats_b["freq_max"] is not None:
        if stats_a["freq_max"] < stats_b["freq_min"] or stats_b["freq_max"] < stats_a["freq_min"]:
            warnings.append(
                f"Frequency ranges don't overlap at all (A: {stats_a['freq_min']:g}-{stats_a['freq_max']:g} {x_unit}, "
                f"B: {stats_b['freq_min']:g}-{stats_b['freq_max']:g} {x_unit})."
            )

    temps_a, temps_b = set(stats_a["temps"]), set(stats_b["temps"])
    if temps_a and temps_b and temps_a != temps_b:
        only_a = temps_a - temps_b
        only_b = temps_b - temps_a
        if only_a:
            warnings.append(f"Temperature(s) only in Site A: {', '.join(sorted(only_a))}")
        if only_b:
            warnings.append(f"Temperature(s) only in Site B: {', '.join(sorted(only_b))}")

    return {
        "blocked": blocked,
        "block_reason": block_reason,
        "warnings": warnings,
        "stats": {"a": stats_a, "b": stats_b},
        "units": {"a": sorted(units_a), "b": sorted(units_b)},
        # None when Site A's x-axis is the tool's own default (carrier
        # frequency in MHz) -- compare_create() only bakes x_col/x_label/
        # x_unit into the generated job.json when this is set, so a normal
        # frequency-swept compare job's output is unchanged.
        "x_override": {"x_col": x_override[0], "x_label": x_override[1], "x_unit": x_override[2]} if x_override else None,
    }


@app.route("/api/assess-create", methods=["POST"])
def assess_create():
    """Create (never run) a `<stem>_assess_job.json` from a plot job in the Data folder. An existing one is kept
    unless `force`; the response says which happened. Run it from the jobs table (Kind = Assessment)."""
    import padb_make_assess_job as mk
    body = request.get_json(force=True) or {}
    src = _editable_plot_source(body.get("from_job", ""))
    if src is None:
        return jsonify(error="from_job must be a *_job.json plot job in the Data folder"), 400

    def num(k):
        v = body.get(k)
        return None if v in (None, "") else float(v)
    pu, pf, perr = _purpose_args(body)
    if perr:
        return jsonify(error=perr), 400
    try:
        mu = body.get("min_units")
        r = mk.make_assess_job(
            src, out_dir=DATA_DIR, name=(body.get("name") or None) and str(body["name"]),
            slice_by=[s.strip() for s in str(body.get("slice_by") or "").split(",") if s.strip()] or None,
            min_units=None if mu in (None, "") else int(mu), confidence=num("confidence"), reliability=num("reliability"),
            target_yield=num("target_yield"), description=(body.get("description") or "").strip() or None,
            force=bool(body.get("force")), purpose=pu, purpose_file=pf)
    except (TypeError, ValueError) as exc:
        return jsonify(error="bad number: %s" % exc), 400
    if r["path"] is None:
        return jsonify(error="; ".join(r["problems"])), 400
    return jsonify(path=r["path"], created=r["created"], problems=r["problems"])


def _purpose_args(body):
    """(purpose, purpose_file, error) from a request body. purpose_file must be a plain file name in the Data folder."""
    pu = str(body.get("purpose") or "").strip() or None
    pf = str(body.get("purpose_file") or "").strip() or None
    if pf and (Path(pf).name != pf or not pf.lower().endswith(".json")):
        return None, None, "purpose_file must be a .json file name in the Data folder"
    return pu, pf, None


@app.route("/api/purposes")
def purposes():
    """The purpose profiles a report can show (built-in ones, plus the valid ones of `file` in the Data folder)."""
    from padb_assess import purpose as P
    pf = (request.args.get("file") or "").strip()
    _pu, pf, err = _purpose_args({"purpose_file": pf})
    if err:
        return jsonify(error=err), 400
    profiles, problems = P.load_profiles(str(DATA_DIR / pf) if pf else None)
    return jsonify(profiles=profiles, problems=problems)



def _replace_file(tmp, dst, tries: int = 8, delay: float = 0.06) -> None:
    """os.replace(tmp, dst), retried briefly when Windows refuses it (PermissionError: a virus scanner, the search indexer or OneDrive
    holds the freshly written file for a moment). The last failure is raised, never swallowed: a save that really cannot happen says so."""
    for i in range(tries):
        try:
            os.replace(tmp, dst)
            return
        except PermissionError:
            if i == tries - 1:
                raise
            time.sleep(delay * (i + 1))


@app.route("/api/assess-purpose", methods=["POST"])
def assess_purpose():
    """Set (or, with an empty purpose, remove) `purpose` / `purpose_file` on an existing *_assess_job.json in the Data
    folder. Same safeguards as the job editor: refused while the job is queued/running, a timestamped .bak first, an
    atomic write, the file's own line endings. Only those two keys change."""
    body = request.get_json(force=True) or {}
    p = _editable_job_path(body.get("path", ""))
    if p is None:
        return jsonify(error="not an editable job file"), 400
    pu, pf, err = _purpose_args(body)
    if err:
        return jsonify(error=err), 400
    with open(p, encoding="utf-8-sig", newline="") as f:
        old_raw = f.read()
    try:
        cfg = json.loads(old_raw)
    except json.JSONDecodeError as e:
        return jsonify(error=f"Invalid JSON in the job file: {e.msg}"), 400
    if not isinstance(cfg, dict) or cfg.get("analysis") != "spec_assessment":
        return jsonify(error="not an assessment job"), 400
    if _job_is_active(p):
        return jsonify(error="This job is queued or running -- wait for it to finish before saving."), 409
    for k, v in (("purpose", pu), ("purpose_file", pf)):
        if v:
            cfg[k] = v
        else:
            cfg.pop(k, None)
    eol = chr(13) + chr(10) if chr(13) + chr(10) in old_raw else chr(10)
    text = json.dumps(cfg, indent=2).replace(chr(10), eol) + eol
    if text == old_raw:
        return jsonify(ok=True, changed=False, backup=None)
    stamp_dt = datetime.now()
    backup = p.with_name(p.name + ".bak_" + stamp_dt.strftime("%Y%m%d_%H%M%S"))
    while backup.exists():
        stamp_dt = stamp_dt + timedelta(seconds=1)
        backup = p.with_name(p.name + ".bak_" + stamp_dt.strftime("%Y%m%d_%H%M%S"))
    shutil.copy2(p, backup)
    _prune_job_backups(p)
    tmp = p.with_name(p.name + ".tmp")
    with open(tmp, "w", encoding="utf-8", newline="") as f:
        f.write(text)
    _replace_file(tmp, p)
    return jsonify(ok=True, changed=True, backup=str(backup))


def _editable_plot_source(raw: str) -> Path | None:
    """A *_job.json directly in DATA_DIR whose kind is `plot` -- the only thing an assessment is made from."""
    p = _editable_job_path(raw)
    if p is None:
        return None
    try:
        return p if _job_kind(json.loads(p.read_text(encoding="utf-8-sig"))) == "plot" else None
    except (OSError, ValueError):
        return None


@app.route("/api/compare-csvs")
def compare_csvs():
    return jsonify(csvs=_discover_extracted_csvs())


@app.route("/api/compare-preview", methods=["POST"])
def compare_preview():
    body = request.get_json(force=True) or {}
    csv_a, csv_b = body.get("csv_a"), body.get("csv_b")
    if not csv_a or not csv_b:
        return jsonify(error="csv_a and csv_b are required"), 400
    pa, pb = Path(csv_a), Path(csv_b)
    if not pa.exists() or not pb.exists():
        return jsonify(error="one or both CSVs not found"), 400
    return jsonify(**_compare_check(pa, pb))


@app.route("/api/compare-create", methods=["POST"])
def compare_create():
    body = request.get_json(force=True) or {}
    csv_a, site_a = body.get("csv_a"), (body.get("site_a") or "").strip()
    csv_b, site_b = body.get("csv_b"), (body.get("site_b") or "").strip()
    primary_site = (body.get("primary_site") or "").strip()
    override = bool(body.get("override"))
    description = (body.get("description") or "").strip()
    # PROTOTYPE: optionally run the test-point reduction recommender on the merged
    # (both-sites-combined) data after the compare is built. The reducer runs on
    # _compare_merged.csv, which _reduce_targets() already resolves for a compare
    # job -- so this just persists the intent; the worker chains it post-build.
    reduce_on_merged = bool(body.get("reduce_on_merged"))
    reduce_pct = float(body.get("reduce_pct") or 25.0)
    reduce_mode = "adaptive" if body.get("reduce_mode") == "adaptive" else "target"

    if not (csv_a and csv_b and site_a and site_b):
        return jsonify(error="csv_a, csv_b, site_a, and site_b are all required"), 400
    if site_a == site_b:
        return jsonify(error="Site A and Site B must have different names"), 400
    if primary_site not in (site_a, site_b):
        return jsonify(error="primary_site must match one of the two site names"), 400
    pa, pb = Path(csv_a), Path(csv_b)
    if not pa.exists() or not pb.exists():
        return jsonify(error="one or both CSVs not found"), 400

    # Re-check server-side regardless of what the preview call already showed
    # the browser -- never trust a block decision made only in JS.
    check = _compare_check(pa, pb)
    if check["blocked"] and not override:
        return jsonify(error=check["block_reason"], blocked=True), 400

    stem = re.sub(r"[^\w-]+", "_", f"compare_{site_a}_vs_{site_b}_{pa.stem}")
    new_compare_csv = {site_a: str(pa), site_b: str(pb)}
    job_path = DATA_DIR / f"{stem}_v2_job.json"
    reused_cfg: dict = {}
    n = 2
    while job_path.exists():
        # Real reported bug: re-creating the *same* comparison (same CSV
        # pair + primary site) through this panel -- the natural way to
        # "re-run" a compare job, since there's no other UI for it -- forked
        # a brand new job_2/job_3/... file every single time instead of
        # reusing the existing one. The Jobs table then shows the original
        # job's "Last Run" as permanently stale, since it's never the file
        # that's actually re-executed -- a different, identically-described
        # job silently takes its place. Only fork when the existing file at
        # this exact path is a genuinely different comparison (matches
        # padb_make_job.py's own "freely overwrite the same thing, never
        # silently fork" convention for re-onboarding a pod).
        try:
            existing_cfg = json.loads(job_path.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError):
            existing_cfg = {}
        if (existing_cfg.get("compare_csv") == new_compare_csv
                and existing_cfg.get("primary_site") == primary_site):
            reused_cfg = existing_cfg
            break
        job_path = DATA_DIR / f"{stem}_v2_job_{n}.json"
        n += 1

    cfg = {
        **reused_cfg,
        "description": description or reused_cfg.get("description") or f"{site_a} vs {site_b} compare",
        "title_prefix": description or reused_cfg.get("title_prefix") or f"{site_a} vs {site_b} Compare",
        "compare_csv": new_compare_csv,
        "primary_site": primary_site,
        "results_dir": job_path.stem.replace("_v2_job", "") + "_results",
        # Ad-hoc UI-created compare jobs default to local-only -- publishing
        # to the shared network location needs an explicit, deliberate
        # choice, not a side effect of trying this feature out. Reusing an
        # existing job (reused_cfg above) keeps whatever publish_to it
        # already had -- e.g. a user who hand-edited in a real destination
        # after confirming the comparison looked right shouldn't have that
        # silently reset back to local-only on the next re-run.
        "publish_to": reused_cfg.get("publish_to", ""),
        # Panel is authoritative for this per-create choice (explicit True/False so
        # unchecking on a re-run clears a previously-set flag, unlike publish_to).
        "reduce_on_merged": reduce_on_merged,
        "reduce_pct": reduce_pct,
        "reduce_mode": reduce_mode,
    }
    if check.get("x_override"):
        # Real incident (2026-08-28): a hand-authored compare job.json for a
        # phase-noise pod silently defaulted to "Frequency (MHz)"/"MHz"
        # while the real data was "Frequency Offset (Hz)" -- off by a
        # factor of 1e6 in what the axis label implied. Auto-setting this
        # here (mirroring padb_make_v2_job.py's own pod-based auto-detection,
        # just fed from the CSV's own header instead of a pod file, since a
        # compare job has no pod at all) means every future compare job
        # created through this panel gets it right without anyone having to
        # remember to copy it over from a sibling job by hand. Only applied
        # when not already reused from an existing job.json, so a
        # deliberately hand-tuned override survives a re-run untouched.
        for k in ("x_col", "x_label", "x_unit"):
            cfg.setdefault(k, check["x_override"][k])
    job_path.write_text(json.dumps(cfg, indent=2), encoding="utf-8")
    return jsonify(path=str(job_path), warnings=check["warnings"])


def _job_kind(cfg: dict) -> str:
    if cfg.get("analysis") == "spec_assessment":
        return "assess"
    if "pod" in cfg:
        return "run"
    if "csv_path" in cfg or "parquet_path" in cfg or "analytic" in cfg or "compare_csv" in cfg:
        return "plot"
    return "unknown"


def _job_family(cfg: dict, name: str) -> str:
    """The test a job belongs to -- what the jobs table groups by. A run job and the plot jobs made from its extraction
    share a results folder, so that folder's name (minus the _results / _run_results / _v2_results tail and a padbloader
    timestamp prefix) is the family; else the pod's name; else the job file's name."""
    import re
    rd = str(cfg.get("results_dir") or "").replace("\\", "/").rstrip("/")
    base = rd.rsplit("/", 1)[-1] if rd else ""
    if not base and cfg.get("pod"):
        base = Path(str(cfg["pod"]).replace("\\", "/")).stem
    if not base:
        base = re.sub(r"_job\.json$", "", name)
    base = re.sub(r"(_(v2|run|simple|interactive))*_results$", "", base, flags=re.I)
    base = re.sub(r"^padbloader_\d{8}_\d{6}_", "", base)
    base = re.sub(r"_v2$", "", base, flags=re.I)
    return base or name


def _job_last_status(path: str) -> str | None:
    """done / failed / cancelled for the newest run of this job in THIS server session (in-memory; a restart forgets it)."""
    with _jobs_lock:
        runs = [j for j in _jobs.values() if j.get("path") == path and j.get("status") in ("done", "failed", "cancelled")]
    if not runs:
        return None
    return max(runs, key=lambda j: j.get("finished") or j.get("started") or 0).get("status")


@app.route("/api/jobs")
def list_jobs():
    scheduled_tasks = {t.upper() for t in discover_all_padb_tasks()}
    jobs = []
    for p in sorted(DATA_DIR.glob("*_job.json")):
        try:
            cfg = json.loads(p.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError):
            cfg = {}
        idx = _job_result_index_path(p, cfg)
        index_path = str(idx) if idx else None
        last_run = datetime.fromtimestamp(idx.stat().st_mtime).strftime("%Y-%m-%d %H:%M") if idx else None
        task_name = TASK_PREFIX + p.stem
        is_scheduled = task_name.upper() in scheduled_tasks
        schedule_summary = ""
        if is_scheduled:
            info = query_task(task_name)
            if info:
                schedule_summary = format_schedule_summary(info)
        kind = _job_kind(cfg)
        jobs.append({
            "path": str(p),
            "name": p.name,
            "description": cfg.get("description", ""),
            "mode": "interactive" if cfg.get("mode", "interactive") == "legacy" else cfg.get("mode", "interactive"),
            "pod": cfg.get("pod", ""),
            "kind": kind,
            "is_compare": bool(cfg.get("compare_csv")),
            "has_setup": isinstance(cfg.get("padbloader_source"), dict),
            "index_path": index_path,
            "index_url": _result_url(index_path),
            "last_run": last_run,
            "scheduled": is_scheduled,
            "schedule_summary": schedule_summary,
            "family": _job_family(cfg, p.name),
            "last_status": _job_last_status(str(p)),
        })
    return jsonify(jobs=jobs)


def _editable_job_path(raw: str) -> Path | None:
    """Resolve a client-supplied path to a job file we may edit: must be a
    *_job.json directly inside DATA_DIR (no traversal, no other files)."""
    try:
        p = Path(raw).resolve()
    except (OSError, ValueError):
        return None
    if p.parent != DATA_DIR.resolve() or not p.name.endswith("_job.json") or not p.is_file():
        return None
    return p


def _job_is_active(path: Path) -> bool:
    with _jobs_lock:
        return any(j["path"] == str(path) and j["status"] in ("queued", "running")
                   for j in _jobs.values())


CHAIN_STAGES = ("source", "dataset", "plots", "assess", "derived", "publish")
_DERIVED_GLOBS = ("*_cleaned.parquet", "*_normality.csv", "*_sites.csv", "*_pretest.csv", "*_sensitivity.csv",
                  "*_earlywarn.csv", "*_rollup.csv", "*_testpoint_reduction.csv")


def _chain_state(job_path: Path, cfg: dict) -> dict:
    """Where one job stands along Source -> Dataset -> Plots -> Assessment -> Derived -> Publish, read from disk only (no
    network access: Publish says whether a location is configured, never whether it is reachable). Each stage is
    {state, detail}; state = built | stale | missing | na | configured | off. READ-ONLY: nothing here changes a job."""
    base = job_path.parent
    kind = _job_kind(cfg)
    st = {k: {"state": "na", "detail": ""} for k in CHAIN_STAGES}

    def put(k, state, detail=""):
        st[k] = {"state": state, "detail": detail}

    def rp(v):
        p = Path(str(v))
        return p if p.is_absolute() else base / p

    def mt(p):
        try:
            return p.stat().st_mtime
        except OSError:
            return 0.0

    def data_files(c):
        out = []
        for key in ("parquet_path", "csv_path"):
            if c.get(key):
                out.append(rp(c[key]))
        for v in (c.get("compare_csv") or {}).values():
            out.append(rp(v))
        return out

    ds_time = 0.0
    if kind == "run":
        pod = cfg.get("pod")
        if pod:
            ok = rp(pod).is_file()
            put("source", "built" if ok else "missing", "pod file" if ok else "pod file not found")
        rd = cfg.get("results_dir")
        files = []
        if rd:
            d = rp(rd) / "padb"
            if d.is_dir():
                files = [f for f in d.iterdir() if f.suffix.lower() in (".csv", ".parquet")]
        put("dataset", "built" if files else "missing", ("%d file(s) extracted" % len(files)) if files else "not extracted yet")
        ds_time = max((mt(f) for f in files), default=0.0)
        plot_jobs = []
        for sj in _find_v2_siblings(job_path, cfg):
            try:
                plot_jobs.append((sj, json.loads(sj.read_text(encoding="utf-8"))))
            except (json.JSONDecodeError, OSError):
                continue
    elif kind == "plot":
        files = data_files(cfg)
        have = [f for f in files if f.is_file()]
        if files:
            put("dataset", "built" if len(have) == len(files) else "missing",
                "source file present" if len(have) == len(files) else "source file not found")
        ds_time = max((mt(f) for f in have), default=0.0)
        plot_jobs = [(job_path, cfg)]
    else:
        plot_jobs = []
    if kind in ("run", "plot"):
        idx = [i for i in (_job_index_path(pj.parent, pc) for pj, pc in plot_jobs) if i]
        if idx:
            newest = max(mt(i) for i in idx)
            put("plots", "stale" if ds_time and newest < ds_time else "built",
                "older than its data" if ds_time and newest < ds_time else "%d results page(s)" % len(idx))
        else:
            put("plots", "missing", "not built yet")
    # assessments of this job's data (or the assessment itself)
    assess_jobs = []
    if kind == "assess":
        assess_jobs = [job_path]
    elif kind in ("run", "plot"):
        names = {pj.name for pj, _ in plot_jobs} | {job_path.name}
        for aj in sorted(base.glob("*_assess_job.json")):
            try:
                ac = json.loads(aj.read_text(encoding="utf-8"))
            except (json.JSONDecodeError, OSError):
                continue
            if Path(str(ac.get("from_job") or "")).name in names:
                assess_jobs.append(aj)
    if kind == "assess":
        try:
            from padb_assess.job import load_assess_job
            acfg, _ = load_assess_job(job_path)
        except Exception:
            acfg = None
        if acfg:
            files = data_files(acfg)
            have = [f for f in files if f.is_file()]
            put("dataset", "built" if files and len(have) == len(files) else "missing",
                "source file present" if files and len(have) == len(files) else "source file not found")
            ds_time = max((mt(f) for f in have), default=0.0)
    if kind in ("run", "plot", "assess"):
        reports, derived, newest_report = [], [], 0.0
        for aj in assess_jobs:
            try:
                from padb_assess.job import load_assess_job
                acfg, _ = load_assess_job(aj)
            except Exception:
                continue
            rep = _assess_report_path(aj, {"analysis": "spec_assessment"})
            if rep:
                reports.append(rep)
                newest_report = max(newest_report, mt(rep))
            d = Path(acfg["results_dir"]) if acfg and acfg.get("results_dir") else None
            if d and d.is_dir():
                for g in _DERIVED_GLOBS:
                    derived += list(d.glob(g))
                derived += [x for x in d.iterdir() if x.is_dir() and "_signoff_" in x.name and not x.name.endswith(".part")]
        if reports:
            put("assess", "stale" if ds_time and newest_report < ds_time else "built",
                "older than its data" if ds_time and newest_report < ds_time else "%d report(s)" % len(reports))
        else:
            put("assess", "missing", "no assessment built" if assess_jobs else "no assessment job yet")
        if derived:
            put("derived", "stale" if newest_report and max(mt(x) for x in derived) < newest_report else "built",
                "%d output(s)" % len(derived))
        else:
            put("derived", "missing", "none written yet")
    if kind in ("run", "plot"):
        pub = cfg.get("publish_to", None)
        off = ("publish_to" in cfg) and (pub in ("", False, None))
        put("publish", "off" if off else "configured", "publish_to is empty" if off else "a publish location is set (default or explicit)")
    return {"kind": kind, "stages": st}


@app.route("/api/chain")
def api_chain():
    """Stage states for the chain strip (read-only). `path` = a job file directly in the Data folder."""
    p = _editable_job_path(request.args.get("path", ""))
    if p is None:
        return jsonify(error="not a job file in the Data folder"), 400
    try:
        cfg = json.loads(p.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        return jsonify(error="job file unreadable"), 400
    return jsonify(name=p.name, **_chain_state(p, cfg))


@app.route("/api/job-file")
def get_job_file():
    p = _editable_job_path(request.args.get("path", ""))
    if p is None:
        return jsonify(error="not an editable job file"), 400
    scheduled = (TASK_PREFIX + p.stem).upper() in {t.upper() for t in discover_all_padb_tasks()}
    with open(p, encoding="utf-8", newline="") as f:
        text = f.read()
    return jsonify(path=str(p), name=p.name, text=text, scheduled=scheduled,
                   active=_job_is_active(p))


@app.route("/api/job-schema")
def job_schema():
    """The job schema as JSON (every key: type, kind, group, description, constraints) -- what an editor is built from."""
    import padb_jobschema
    return jsonify(padb_jobschema.describe())


@app.route("/api/job-validate", methods=["POST"])
def job_validate():
    """Validate a job object (JSON body {job: {...}}) against the schema -> {issues: [...]}. Advisory; writes nothing."""
    import padb_jobschema
    body = request.get_json(force=True) or {}
    return jsonify(issues=padb_jobschema.validate(body.get("job")))


@app.route("/api/job-file", methods=["POST"])
def save_job_file():
    """Edit a job.json. preview=true -> validate + return a unified diff only
    (nothing written). Otherwise: refuse while the job is queued/running,
    write a timestamped .bak copy, then atomically replace (temp + os.replace)
    so a concurrent reader (scheduler/CLI) never sees a half-written file."""
    import difflib
    body = request.get_json(force=True) or {}
    p = _editable_job_path(body.get("path", ""))
    if p is None:
        return jsonify(error="not an editable job file"), 400
    text = body.get("text")
    if not isinstance(text, str):
        return jsonify(error="text must be a string"), 400
    try:
        cfg = json.loads(text)
    except json.JSONDecodeError as e:
        return jsonify(error=f"Invalid JSON: {e.msg} (line {e.lineno}, col {e.colno})"), 400
    if not isinstance(cfg, dict):
        return jsonify(error="Job file must be a JSON object"), 400
    with open(p, encoding="utf-8", newline="") as f:
        old_raw = f.read()
    # The browser textarea normalises CRLF -> LF, so compare on LF and write the
    # file back with ITS original line endings (else every line looks changed
    # and a save would silently convert the file's line endings).
    eol = "\r\n" if "\r\n" in old_raw else "\n"
    old = old_raw.replace("\r\n", "\n")
    text = text.replace("\r\n", "\n")
    if body.get("preview"):
        diff = "".join(difflib.unified_diff(
            old.splitlines(True), text.splitlines(True),
            fromfile="current", tofile="edited", n=2))
        try:
            import padb_jobschema
            issues = padb_jobschema.validate(cfg)
        except Exception:  # noqa: BLE001 -- the schema check is advisory
            issues = []
        return jsonify(ok=True, changed=(old != text), diff=diff, issues=issues)
    if _job_is_active(p):
        return jsonify(error="This job is queued or running -- wait for it to finish before saving."), 409
    if old == text:
        return jsonify(ok=True, changed=False, backup=None)
    # Second-resolution names: if two saves land in the same second, step forward
    # rather than overwrite (and so lose) the earlier backup.
    stamp_dt = datetime.now()
    backup = p.with_name(p.name + ".bak_" + stamp_dt.strftime("%Y%m%d_%H%M%S"))
    while backup.exists():
        stamp_dt = stamp_dt + timedelta(seconds=1)
        backup = p.with_name(p.name + ".bak_" + stamp_dt.strftime("%Y%m%d_%H%M%S"))
    shutil.copy2(p, backup)
    _prune_job_backups(p)
    tmp = p.with_name(p.name + ".tmp")
    with open(tmp, "w", encoding="utf-8", newline="") as f:
        f.write(text.replace("\n", eol))
    _replace_file(tmp, p)
    return jsonify(ok=True, changed=True, backup=str(backup))


# --- Named bands of a plot job (the band file in its results folder) ---------------------------------------------
# The HTML pages read the band file when they are BUILT, so an edit here takes effect on the next build (the page offers
# "Rebuild plots now"); the parquet viewer reads the same file live.  Same validation as the viewer's editor.
def _job_band_ctx(raw: str):
    """-> (job path, cfg, results dir, band file or None, error).  Only a plot job in the Data folder whose results folder is
    inside the Data folder."""
    p = _editable_job_path(raw)
    if p is None:
        return None, None, None, None, "not an editable job file"
    try:
        cfg = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None, None, None, None, "the job file could not be read"
    if not isinstance(cfg, dict) or _job_kind(cfg) != "plot":
        return None, None, None, None, "named bands belong to plot jobs (the ones that draw the HTML pages)"
    rd = cfg.get("results_dir")
    if not rd:
        return None, None, None, None, "this job has no results_dir"
    d = (p.parent / rd).resolve()
    try:
        d.relative_to(DATA_DIR.resolve())
    except ValueError:
        return None, None, None, None, "its results folder is outside the Data folder -- edit the band file there by hand"
    import padb_bands
    bf = next((d / fn for fn in padb_bands.BAND_FILENAMES if (d / fn).exists()), None)
    return p, cfg, d, bf, None


def _jobs_sharing_results(p: Path, d: Path) -> list[str]:
    out = []
    for q in sorted(DATA_DIR.glob("*_job.json")):
        if q.resolve() == p.resolve():
            continue
        try:
            c = json.loads(q.read_text(encoding="utf-8"))
            if isinstance(c, dict) and c.get("results_dir") and (q.parent / c["results_dir"]).resolve() == d:
                out.append(q.name)
        except (OSError, json.JSONDecodeError):
            continue
    return out


@app.route("/api/job-bands")
def get_job_bands():
    p, cfg, d, bf, err = _job_band_ctx(request.args.get("path", ""))
    if err:
        return jsonify(error=err), 400
    doc, bands, unit, axis = {}, [], cfg.get("x_unit") or "", ""
    if bf is not None:
        try:
            doc = json.loads(bf.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return jsonify(error="the band file %s is not valid JSON" % bf.name), 400
        if isinstance(doc, dict):
            unit = str(doc.get("unit") or unit)
            axis = str(doc.get("axis") or "").strip()
            bands = [b for b in (doc.get("bands") or []) if isinstance(b, dict)]
        elif isinstance(doc, list):
            bands = [b for b in doc if isinstance(b, dict)]
    return jsonify(ok=True, path=str(p), file=str(bf or (d / "padb_viewer_bands.json")), exists=bf is not None,
                   unit=unit, axis=axis, bands=bands, x_label=cfg.get("x_label") or "", shared_with=_jobs_sharing_results(p, d),
                   active=_job_is_active(p), note=str(doc.get("_comment") or "") if isinstance(doc, dict) else "")


@app.route("/api/job-bands", methods=["POST"])
def save_job_bands():
    import padb_bands
    body = request.get_json(force=True) or {}
    p, cfg, d, bf, err = _job_band_ctx(body.get("path", ""))
    if err:
        return jsonify(error=err), 400
    clean, verr = padb_bands.validate_bands(body.get("bands"))
    if verr:
        return jsonify(error=verr), 400
    if _job_is_active(p):
        return jsonify(error="This job is queued or running -- wait for it to finish before saving."), 409
    doc = {}
    if bf is not None:
        try:
            doc = json.loads(bf.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            doc = {}
    if not isinstance(doc, dict):
        doc = {}
    if str(doc.get("axis") or "").strip():
        return jsonify(error="this band file selects values of a condition ('%s'), not ranges of the swept axis; edit it by hand" % doc["axis"]), 400
    unit = str(body.get("unit") or doc.get("unit") or cfg.get("x_unit") or "").strip()
    doc.pop("_auto_generated", None)           # an edited file is the person's, never an unedited starter
    doc["unit"] = unit
    doc["bands"] = clean
    target = bf or (d / "padb_viewer_bands.json")
    d.mkdir(parents=True, exist_ok=True)
    backup = None
    if target.exists():
        stamp_dt = datetime.now()
        backup = target.with_name(target.name + ".bak_" + stamp_dt.strftime("%Y%m%d_%H%M%S"))
        while backup.exists():
            stamp_dt = stamp_dt + timedelta(seconds=1)
            backup = target.with_name(target.name + ".bak_" + stamp_dt.strftime("%Y%m%d_%H%M%S"))
        shutil.copy2(target, backup)
        pat = re.compile(re.escape(target.name) + r"\.bak_\d{8}_\d{6}$")
        for old in sorted((x for x in target.parent.iterdir() if pat.match(x.name)), key=lambda x: x.name, reverse=True)[MAX_JOB_BACKUPS:]:
            with contextlib.suppress(OSError):
                old.unlink()
    tmp = target.with_name(target.name + ".part")
    tmp.write_text(json.dumps(doc, indent=2), encoding="utf-8")
    _replace_file(tmp, target)
    return jsonify(ok=True, file=str(target), backup=str(backup) if backup else None, bands=clean,
                   shared_with=_jobs_sharing_results(p, d))


# ---- Data setup: choose the result (datum), the swept x column and which conditions are in the Group for a padbloader job,
# then regenerate that ONE job from its source parquet.  The choice is remembered (padbloader_setup.json in the Data folder)
# and applied on every later conversion of that algorithm; "Back to detected" forgets it.  Nothing is saved/changed unless
# the person presses Apply, so the detected defaults keep working untouched.
def _job_setup_ctx(raw: str):
    p = _editable_job_path(raw)
    if p is None:
        return None, None, None, "not an editable job file"
    try:
        cfg = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None, None, None, "the job file could not be read"
    src = cfg.get("padbloader_source") if isinstance(cfg, dict) else None
    if _job_kind(cfg) != "plot" or not isinstance(src, dict) or not src.get("path") or not src.get("algorithm"):
        return None, None, None, ("this job does not record its padbloader source (it was made before the Data setup existed): "
                                  "drop the parquet on the web app and Generate Plot Jobs once, then Setup is available")
    if not Path(src["path"]).is_file():
        return None, None, None, "the source parquet is no longer there: " + str(src["path"])
    return p, cfg, src, None


@app.route("/api/job-setup")
def get_job_setup():
    p, cfg, src, err = _job_setup_ctx(request.args.get("path", ""))
    if err:
        return jsonify(error=err), 400
    try:
        opts = padb_loader_adapter.setup_options(src["path"], src["algorithm"], str(DATA_DIR))
    except Exception as e:  # noqa: BLE001 -- shown to the person
        return jsonify(error=str(e)), 400
    shared = _jobs_sharing_results(p, (p.parent / cfg["results_dir"]).resolve()) if cfg.get("results_dir") else []
    return jsonify(ok=True, path=str(p), source=src["path"], active=_job_is_active(p), shared_with=shared, **opts)


@app.route("/api/job-setup", methods=["POST"])
def save_job_setup():
    body = request.get_json(force=True) or {}
    p, cfg, src, err = _job_setup_ctx(body.get("path", ""))
    if err:
        return jsonify(error=err), 400
    if _job_is_active(p):
        return jsonify(error="This job is queued or running -- wait for it to finish before applying."), 409
    st = body.get("setup")
    if st is not None and not isinstance(st, dict):
        return jsonify(error="setup must be an object"), 400
    st = st or {}
    try:
        opts = padb_loader_adapter.setup_options(src["path"], src["algorithm"], str(DATA_DIR))
    except Exception as e:  # noqa: BLE001
        return jsonify(error=str(e)), 400
    xs = {x["col"] for x in opts["x"]}
    rs = {r["label"] for r in opts["results"]} | {r["name"] for r in opts["results"]}
    cs = {c["col"] for c in opts["conditions"]}
    if st.get("x_col") and st["x_col"] not in xs:
        return jsonify(error="x_col %r is not a swept-x candidate of this algorithm" % st["x_col"]), 400
    if st.get("result_default") and st["result_default"] not in rs:
        return jsonify(error="unknown result %r" % st["result_default"]), 400
    bad = [k for k in (st.get("drop_keys") or []) if k not in cs]
    if bad:
        return jsonify(error="unknown condition(s): " + ", ".join(map(str, bad))), 400
    if st.get("result_default"):                       # the setup stores the datum name; the label is only for display
        st["result_default"] = next((r["name"] for r in opts["results"] if st["result_default"] in (r["label"], r["name"])),
                                    st["result_default"])
    # a timestamped copy of the job first, then regenerate only this algorithm (exact name) in place
    stamp = datetime.now()
    backup = p.with_name(p.name + ".bak_" + stamp.strftime("%Y%m%d_%H%M%S"))
    while backup.exists():
        stamp = stamp + timedelta(seconds=1)
        backup = p.with_name(p.name + ".bak_" + stamp.strftime("%Y%m%d_%H%M%S"))
    shutil.copy2(p, backup)
    _prune_job_backups(p)
    data_path = cfg.get("parquet_path") or cfg.get("csv_path") or ""
    out_dir = str(Path(data_path).parent.parent) if data_path else str(DATA_DIR / (Path(src["path"]).stem + "_results"))
    views = cfg.get("views")
    if not views or views == ["histogram"]:
        views = None                                   # let the new x decide (swept -> the usual views, none -> histogram)
    lines: list[str] = []
    try:
        made = padb_loader_adapter.apply_setup(str(DATA_DIR), src["path"], src["algorithm"], st, out_dir,
                                               publish_to=cfg.get("publish_to"), views=views, log=lines.append,
                                               run_from=src.get("run_from"), run_to=src.get("run_to"))
    except Exception as e:  # noqa: BLE001
        shutil.copy2(backup, p)                       # put the job back exactly as it was
        return jsonify(error="regeneration failed (the job was restored): %s" % e), 500
    mine = [m for m in made if m.get("job_path") and Path(m["job_path"]).resolve() == p.resolve()]
    if not mine:
        shutil.copy2(backup, p)
        return jsonify(error="regeneration did not produce this job (restored); log: " + " | ".join(map(str, lines))[-400:]), 500
    return jsonify(ok=True, backup=str(backup), setup=st, log=[str(x) for x in lines][-12:])


MAX_JOB_BACKUPS = 20  # per job; oldest are deleted after each save


def _job_backups(p: Path) -> list[Path]:
    """Backups of job file p, newest first (timestamp is in the name)."""
    pat = re.compile(re.escape(p.name) + r"\.bak_\d{8}_\d{6}$")
    return sorted((x for x in p.parent.iterdir() if pat.match(x.name)),
                  key=lambda x: x.name, reverse=True)


def _prune_job_backups(p: Path) -> None:
    for old in _job_backups(p)[MAX_JOB_BACKUPS:]:
        with contextlib.suppress(OSError):
            old.unlink()


@app.route("/api/job-backups")
def list_job_backups():
    import difflib
    p = _editable_job_path(request.args.get("path", ""))
    if p is None:
        return jsonify(error="not an editable job file"), 400
    with open(p, encoding="utf-8", newline="") as f:
        cur = f.read().replace("\r\n", "\n").splitlines()
    out = []
    for b in _job_backups(p):
        stamp = b.name.rsplit(".bak_", 1)[1]
        when = datetime.strptime(stamp, "%Y%m%d_%H%M%S").strftime("%Y-%m-%d %H:%M:%S")
        try:
            with open(b, encoding="utf-8", newline="") as f:
                old = f.read().replace("\r\n", "\n").splitlines()
        except OSError:
            continue
        n = sum(1 for ln in difflib.unified_diff(cur, old, n=0, lineterm="")
                if ln[:1] in "+-" and ln[:3] not in ("+++", "---"))
        out.append({"name": b.name, "when": when, "diff_lines": n})
    return jsonify(backups=out, max=MAX_JOB_BACKUPS)


@app.route("/api/job-backup")
def get_job_backup():
    p = _editable_job_path(request.args.get("path", ""))
    if p is None:
        return jsonify(error="not an editable job file"), 400
    name = request.args.get("name", "")
    match = next((b for b in _job_backups(p) if b.name == name), None)
    if match is None:
        return jsonify(error="backup not found"), 404
    with open(match, encoding="utf-8", newline="") as f:
        return jsonify(name=name, text=f.read())


LISTS_FILENAME = "job_lists.json"
_lists_lock = threading.Lock()


def _lists_path() -> Path:
    return DATA_DIR / LISTS_FILENAME


def _read_lists() -> dict[str, list[str]]:
    """{list name: [job filenames]} from job_lists.json (missing/corrupt -> {})."""
    try:
        with open(_lists_path(), encoding="utf-8") as f:
            raw = json.load(f).get("lists", {})
    except (OSError, json.JSONDecodeError, AttributeError):
        return {}
    return {str(k): [str(x) for x in v] for k, v in raw.items() if isinstance(v, list)}


def _write_lists(lists: dict[str, list[str]]) -> None:
    p = _lists_path()
    tmp = p.with_name(p.name + ".tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump({"lists": lists}, f, indent=2)
    _replace_file(tmp, p)


@app.route("/api/job-lists")
def get_job_lists():
    """Named job lists. Names of job files that no longer exist are hidden from
    the response (and pruned from the file on the next write)."""
    present = {p.name for p in DATA_DIR.glob("*_job.json")}
    with _lists_lock:
        lists = _read_lists()
    return jsonify(lists={k: [n for n in v if n in present] for k, v in lists.items()})


@app.route("/api/job-lists", methods=["POST"])
def update_job_lists():
    """op = add (create list if new, add names) | remove (names out of a list)
    | delete (whole list) | rename (list -> new). Only the lists file changes;
    job files are never touched."""
    body = request.get_json(force=True) or {}
    op = body.get("op")
    name = str(body.get("list", "")).strip()
    if not name or len(name) > 60 or name.lower() == "all" or any(c in name for c in "/" + chr(92)):
        return jsonify(error="List name must be 1-60 characters, not 'All', and contain no slashes."), 400
    present = {p.name for p in DATA_DIR.glob("*_job.json")}
    names = [str(n) for n in (body.get("names") or [])]
    bad = [n for n in names if n not in present]
    if op in ("add", "remove") and (not names or bad):
        return jsonify(error="Unknown or missing job file(s): " + ", ".join(bad or ["(none given)"])), 400
    with _lists_lock:
        lists = _read_lists()
        # drop entries whose job file is gone, so the file doesn't accrete stale names
        lists = {k: [n for n in v if n in present] for k, v in lists.items()}
        if op == "add":
            cur = lists.setdefault(name, [])
            cur.extend(n for n in names if n not in cur)
        elif op == "remove":
            if name not in lists:
                return jsonify(error="No such list"), 404
            lists[name] = [n for n in lists[name] if n not in names]
        elif op == "delete":
            if lists.pop(name, None) is None:
                return jsonify(error="No such list"), 404
        elif op == "rename":
            new = str(body.get("new", "")).strip()
            if (not new or len(new) > 60 or new.lower() == "all" or any(c in new for c in "/" + chr(92))
                    or new in lists):
                return jsonify(error="Invalid or already-used new name."), 400
            if name not in lists:
                return jsonify(error="No such list"), 404
            lists[new] = lists.pop(name)
        else:
            return jsonify(error="op must be add, remove, delete or rename"), 400
        _write_lists(lists)
    return jsonify(ok=True, lists=lists)


@app.route("/api/schedule", methods=["POST"])
def schedule_jobs():
    body = request.get_json(force=True) or {}
    paths = body.get("paths") or []
    schedule_type = (body.get("schedule_type") or "").upper()
    days = body.get("days") or []
    start_time = (body.get("start_time") or "").strip()

    if not paths:
        return jsonify(error="paths must be a non-empty list"), 400
    if schedule_type not in ("DAILY", "WEEKLY"):
        return jsonify(error="schedule_type must be DAILY or WEEKLY"), 400
    if not start_time:
        return jsonify(error="start_time (HH:MM) is required"), 400

    results = []
    for p in paths:
        job_path = Path(p)
        task_name = TASK_PREFIX + job_path.stem
        ok, err = create_task(task_name, str(job_path), schedule_type, days, start_time)
        results.append({"path": p, "task_name": task_name, "ok": ok, "error": err})
    return jsonify(results=results)


@app.route("/api/unschedule", methods=["POST"])
def unschedule_jobs():
    body = request.get_json(force=True) or {}
    paths = body.get("paths") or []
    if not paths:
        return jsonify(error="paths must be a non-empty list"), 400

    results = []
    for p in paths:
        job_path = Path(p)
        task_name = TASK_PREFIX + job_path.stem
        ok, err = delete_task(task_name)
        results.append({"path": p, "task_name": task_name, "ok": ok, "error": err})
    return jsonify(results=results)


@app.route("/api/delete-job", methods=["POST"])
def delete_jobs():
    """Delete one or more job.json files, optionally along with their local
    results_dir. Deliberately never touches the source .pod file (shared
    across jobs, not job-specific output), any .sao file(s) found inside
    results_dir (see _remove_results_dir_except_sao), or any already-
    published copy on the network share (a shared location other people may
    rely on -- out of scope for a local delete button, same reasoning as
    _publish() never being invoked from a delete path)."""
    body = request.get_json(force=True) or {}
    paths = body.get("paths") or []
    delete_data = bool(body.get("delete_data"))
    if not paths:
        return jsonify(error="paths must be a non-empty list"), 400

    targets = [Path(p).resolve() for p in paths]
    target_set = {str(p) for p in targets}

    # Results_dir values used by every *other* job.json NOT in this deletion
    # batch -- computed up front, before any deletion happens, so a shared
    # results_dir (see padb_make_v2_job.py: "all plot jobs for one pod share
    # one results_dir") already referenced by a surviving job.json is never
    # rmtree'd out from under it, even if this batch includes some (but not
    # all) of that pod's other job.json files.
    surviving_results_dirs: set[str] = set()
    for p in DATA_DIR.glob("*_job.json"):
        rp = p.resolve()
        if str(rp) in target_set:
            continue
        try:
            other_cfg = json.loads(p.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError):
            continue
        rd = _resolve_results_dir(rp, other_cfg)
        if rd:
            surviving_results_dirs.add(str(rd).lower())

    scheduled_tasks = {t.upper() for t in discover_all_padb_tasks()}
    results = []
    for job_path in targets:
        entry = {"path": str(job_path), "ok": False, "deleted_results": False, "note": ""}
        # Only a *_job.json directly in the Data folder may be deleted here (the same rule as the job editor): a request naming any other
        # file is refused for that entry and nothing is removed.
        if job_path.parent != DATA_DIR.resolve() or not job_path.name.endswith("_job.json"):
            entry["error"] = "not a job file in the Data folder -- refused"
            results.append(entry)
            continue
        if not job_path.exists():
            entry["error"] = "not found"
            results.append(entry)
            continue
        try:
            cfg = json.loads(job_path.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError):
            cfg = {}

        # Unschedule first -- a deleted job.json left behind in a scheduled
        # task would otherwise fire later against a file that no longer
        # exists, and just fail confusingly (same orphan-task concern
        # padb_scheduler.py's own orphan detection exists for).
        task_name = TASK_PREFIX + job_path.stem
        if task_name.upper() in scheduled_tasks:
            delete_task(task_name)

        if delete_data:
            results_dir = _resolve_results_dir(job_path, cfg)
            if results_dir and results_dir.is_dir():
                if str(results_dir).lower() in surviving_results_dirs:
                    entry["note"] = f"results_dir kept -- still used by another job.json ({results_dir})"
                else:
                    try:
                        preserved = _remove_results_dir_except_sao(results_dir)
                        entry["deleted_results"] = True
                        if preserved:
                            entry["note"] = f"kept .sao file(s): {', '.join(preserved)}"
                    except OSError as exc:
                        entry["note"] = f"could not remove results_dir: {exc}"

        try:
            job_path.unlink()
            entry["ok"] = True
        except OSError as exc:
            entry["error"] = str(exc)
        results.append(entry)
    return jsonify(results=results)


@app.route("/api/execute-job", methods=["POST"])
def execute_job():
    body = request.get_json(force=True) or {}
    paths = body.get("paths") or []
    dry_run = bool(body.get("dry_run"))
    # Publishing is opt-in per run and defaults off -- see the worker for why
    # (runtime-only override, job files are never rewritten).
    publish = bool(body.get("publish"))
    # Comprehensive multi-view PDF report -- opt-in per run, default off, same
    # runtime-only-override semantics as publish (never rewrites the job file).
    pdf_report = bool(body.get("pdf_report"))
    if not paths:
        return jsonify(error="paths must be a non-empty list"), 400

    # Run/extraction jobs must execute before plot jobs regardless of
    # selection order -- a plot job reads the CSV a run job just produced
    # (or refreshed), so queuing a stale-relative-to-selection plot job
    # ahead of its own run job would build from an old or missing CSV.
    # Table order in the UI is alphabetical (see list_jobs()'s sorted glob),
    # which does NOT guarantee "<stem>_run_job.json" sorts before that same
    # pod's "<stem>_<analytic>_v2_job.json" siblings -- e.g. an analytic
    # name starting before "run" alphabetically. Stable sort so relative
    # order within each group (run vs. plot) is otherwise preserved.
    def _kind_rank(p: str) -> int:
        try:
            cfg = json.loads(Path(p).read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError):
            cfg = {}
        return {"run": 0, "assess": 2}.get(_job_kind(cfg), 1)   # extraction first, assessments after the plots
    paths = sorted(paths, key=_kind_rank)

    # padbloader-only mode: extraction (Run) jobs are off, the same refusal as the other PADB-R operations.
    if not dry_run and padb_interface.run_jobs_off(padb_interface.get_mode()):
        runs = [Path(q).name for q in paths if _kind_rank(q) == 0]
        if runs:
            return jsonify(error="%s Extraction jobs cannot be run: %s" % (padb_interface.refused("/api/generate-job", "padbloader"), ", ".join(runs)),
                           interface_mode="padbloader"), 403

    # No PADB-R.exe on this machine (R&D users often have none): extraction (Run) jobs cannot work, so say so now instead of queuing a job
    # that fails later. A dry run only prints the command and never starts PADB, so it stays allowed. Plot and assessment jobs never need it.
    if not dry_run and not _padb_available():
        needs = [Path(q).name for q in paths if _kind_rank(q) == 0]
        if needs:
            return jsonify(error="PADB-R.exe was not found (%s), so extraction jobs cannot run: %s. Plot and assessment jobs are unaffected."
                           % (padb_config.load_defaults().get("padb_exe"), ", ".join(needs))), 409

    job_ids = []
    for p in paths:
        job_path = Path(p)
        if not job_path.exists():
            return jsonify(error=f"job not found: {p}"), 400
        # Real reported bug: nothing stopped the same job.json from being
        # queued twice -- a double-click on "Run Selected", or the user
        # clicking it again later while the first run is still going (the
        # checkboxes stay checked and the button stays enabled the whole
        # time), silently launched a second, fully redundant run of the same
        # job, showing up as an apparent duplicate in the Running Jobs panel.
        # If a queued/running entry already exists for this exact path,
        # re-attach to it instead of creating a new one.
        existing_id = None
        with _jobs_lock:
            for jid, j in _jobs.items():
                if j["path"] == str(job_path) and j["status"] in ("queued", "running"):
                    existing_id = jid
                    break
        if existing_id is not None:
            job_ids.append(existing_id)
            continue
        job_id = _new_job_id()
        with _jobs_lock:
            _jobs[job_id] = {
                "status": "queued", "path": str(job_path), "name": job_path.name,
                "log": [], "started": None, "elapsed_s": 0, "dry_run": dry_run,
                "publish": publish, "pdf_report": pdf_report,
                "result_index": None, "proc": None, "cancel_requested": False,
            }
        _job_queue.put(job_id)
        job_ids.append(job_id)
    return jsonify(job_ids=job_ids)


ASSESS_TOOLS = {
    "bundle": ("Sign-off bundle", "padb_assess_bundle.py"),
    "verify": ("Verify bundle", "padb_assess_bundle.py"),
    "reduce": ("Reduce test points on cleaned data", "padb_assess_reduce.py"),
    "sites": ("Cross-site yield", "padb_assess_sites.py"),
    "normality": ("Normality check", "padb_assess_normality.py"),
    "pretest": ("Pre-test point set", "padb_assess_pretest.py"),
    "rollup": ("Rolled-up yield", "padb_assess_rollup.py"),
    "sensitivity": ("Yield sensitivity", "padb_assess_sensitivity.py"),
    "earlywarn": ("Early-warning margin", "padb_assess_earlywarn.py"),
}


def _plain_arg(v, what):
    """-> (text or None, error). A free-text option goes to the command line as ONE argument, so it must not look like a flag."""
    s = str(v if v is not None else "").strip()
    if not s:
        return None, None
    if s.startswith("-") or "\n" in s or "\r" in s or len(s) > 200:
        return None, "%s must be plain text (no leading '-', one line)" % what
    return s, None


def _num_arg(v, what, lo, hi, integer=False, open_lo=False, open_hi=False):
    """-> (value or None when blank, error). A numeric option, range-checked here so a bad value is refused before queuing."""
    if v is None or (isinstance(v, str) and not v.strip()) or isinstance(v, bool):
        return None, ("%s must be a number" % what) if isinstance(v, bool) else None
    try:
        x = int(str(v).strip()) if integer else float(v)
    except (TypeError, ValueError):
        return None, "%s must be %s" % (what, "a whole number" if integer else "a number")
    if not math.isfinite(x) or (x < lo or (open_lo and x == lo)) or (x > hi or (open_hi and x == hi)):
        return None, "%s must be %s%s and %s%s" % (what, "above " if open_lo else "at least ", lo, "below " if open_hi else "at most ", hi)
    return x, None


def _assess_ctx(raw):
    """-> (job path, assessment config, error) for a *_assess_job.json in the Data folder."""
    p = _editable_job_path(raw)
    if p is None:
        return None, None, "not an assessment job file in the Data folder"
    from padb_assess.job import is_error, load_assess_job
    cfg, problems = load_assess_job(p)
    if cfg is None or is_error(problems) or cfg.get("analysis") != "spec_assessment":
        return None, None, "not a valid assessment job: " + "; ".join(problems)[:300]
    return p, cfg, None


def _assess_tool_plan(job_path, cfg, tool, o):
    """-> (command, result html path or None, error) for one tool and its options. Pure: builds, never runs."""
    if tool not in ASSESS_TOOLS:
        return None, None, "unknown tool %r" % tool
    py = [sys.executable, str(TOOLS_DIR / ASSESS_TOOLS[tool][1])]
    results = Path(cfg["results_dir"])
    src = cfg.get("parquet_path") or cfg.get("csv_path")
    stem = Path(src).stem if src else job_path.stem

    def flag(k):
        return bool(o.get(k))
    if tool == "bundle":
        cmd = py + [str(job_path)] + [f for k, f in (("pdf", "--pdf"), ("strict", "--strict"), ("force", "--force")) if flag(k)]
        return cmd, None, None
    if tool == "verify":
        name = str(o.get("bundle") or "").strip()
        if not name or Path(name).name != name or "_signoff_" not in name or name.endswith(".part"):
            return None, None, "choose one of the sign-off bundle folders"
        d = results / name
        if not d.is_dir():
            return None, None, "bundle folder not found: %s" % name
        return py + ["--verify", str(d), "--job", str(job_path)], None, None
    if tool == "reduce":
        return py + [str(job_path)] + (["--allow-stale"] if flag("allow_stale") else []), None, None
    scen, e1 = _plain_arg(o.get("scenario"), "scenario")
    if e1:
        return None, None, e1
    cmd = py + [str(job_path)] + (["--scenario", scen] if scen else []) + (["--force"] if flag("force") else [])
    if tool == "sites":
        prim, e2 = _plain_arg(o.get("primary"), "primary site")
        if e2:
            return None, None, e2
        return cmd + (["--primary", prim] if prim else []), str(results / (stem + "_sites.html")), None
    if tool == "pretest":
        mf, e2 = _num_arg(o.get("min_fail"), "min fail", 1, 1000000, integer=True)
        sp, e3 = _num_arg(o.get("seconds_per_point"), "seconds per point", 0, 1e9, open_lo=True)
        if e2 or e3:
            return None, None, e2 or e3
        return (cmd + (["--min-fail", str(mf)] if mf is not None else []) + (["--seconds-per-point", repr(sp)] if sp is not None else []),
                str(results / (stem + "_pretest.html")), None)
    if tool == "sensitivity":
        ty, e2 = _num_arg(o.get("target_yield"), "target yield", 0, 1, open_lo=True, open_hi=True)
        if e2:
            return None, None, e2
        return cmd + (["--target-yield", repr(ty)] if ty is not None else []), str(results / (stem + "_sensitivity.html")), None
    if tool == "earlywarn":
        ev, e2 = _num_arg(o.get("every"), "every", 1, 1000000, integer=True)
        mf, e3 = _num_arg(o.get("min_fail"), "min fail", 1, 1000000, integer=True)
        if e2 or e3:
            return None, None, e2 or e3
        pts = str(o.get("points") or "").strip()
        pargs = []
        if pts:
            try:
                vals = [float(x) for x in pts.split(",") if x.strip() != ""]
            except ValueError:
                return None, None, "points must be a comma-separated list of numbers"
            if not vals or not all(math.isfinite(x) for x in vals):
                return None, None, "points must be a comma-separated list of numbers"
            pargs = ["--points=" + ",".join(repr(x) for x in vals)]
        return (cmd + pargs + (["--every", str(ev)] if ev is not None else []) + (["--min-fail", str(mf)] if mf is not None else []),
                str(results / (stem + "_earlywarn.html")), None)
    if tool == "rollup":
        by = str(o.get("by") or "slice")
        mode = str(o.get("mode") or "all")
        if by not in ("slice", "job") or mode not in ("all", "any"):
            return None, None, "by must be slice or job; mode must be all or any"
        cf, e2 = _num_arg(o.get("confidence"), "confidence", 0.5, 1.0, open_hi=True)
        if e2:
            return None, None, e2
        extras = o.get("jobs") or []
        if not isinstance(extras, list):
            return None, None, "jobs must be a list of assessment jobs"
        seen = {str(job_path)}
        more = []
        for raw_j in extras:
            ep, _cfg, e4 = _assess_ctx(raw_j)
            if e4:
                return None, None, "%s: %s" % (raw_j, e4)
            if str(ep) in seen:
                return None, None, "assessment job listed twice: %s" % ep.name
            seen.add(str(ep))
            more.append(str(ep))
        cmd = (py + [str(job_path)] + more + (["--scenario", scen] if scen else []) + ["--by", by, "--mode", mode]
               + (["--collected"] if flag("collected") else []) + (["--confidence", repr(cf)] if cf is not None else [])
               + (["--force"] if flag("force") else []))
        return cmd, str(results / (stem + "_rollup.html")), None
    raw = o.get("alpha")
    try:
        alpha = 0.05 if raw in (None, "") else float(raw)
    except (TypeError, ValueError):
        return None, None, "alpha must be a number"
    if not 0.0 < alpha < 1.0:
        return None, None, "alpha must be between 0 and 1"
    return cmd + ["--alpha", repr(alpha)], str(results / (stem + "_normality.html")), None


@app.route("/api/assess-bundles")
def assess_bundles():
    """The sign-off bundle folders (`*_signoff_*`) in an assessment job's results folder, newest first -- the Verify list."""
    p, cfg, err = _assess_ctx(request.args.get("path", ""))
    if err:
        return jsonify(error=err), 400
    d = Path(cfg["results_dir"])
    names = sorted((x.name for x in d.iterdir() if x.is_dir() and "_signoff_" in x.name and not x.name.endswith(".part")), reverse=True) if d.is_dir() else []
    return jsonify(bundles=names)


@app.route("/api/assess-tool", methods=["POST"])
def assess_tool():
    """Queue one assessment tool (sign-off bundle / verify / reduce on cleaned data / cross-site yield / normality / pre-test point set / rolled-up yield /
    yield sensitivity / early-warning margin) for an
    assessment job. Runs on the single worker like every other job; refused while that job is queued or running (a tool reads
    the files the assessment writes). A tool with the same command already queued is re-attached to, not doubled."""
    body = request.get_json(force=True) or {}
    p, cfg, err = _assess_ctx(body.get("path", ""))
    if err:
        return jsonify(error=err), 400
    tool = str(body.get("tool") or "")
    opts = body.get("options") if isinstance(body.get("options"), dict) else {}
    cmd, result_html, err = _assess_tool_plan(p, cfg, tool, opts)
    if err:
        return jsonify(error=err), 400
    busy_paths = {str(p)} | ({str(Path(x)) for x in cmd[2:] if x.endswith("_job.json")} if tool == "rollup" else set())
    with _jobs_lock:
        for jid, j in _jobs.items():
            if j["path"] in busy_paths and j["status"] in ("queued", "running"):
                if j.get("action") == "assess_tool" and j.get("cmd") == cmd:
                    return jsonify(job_ids=[jid])
                return jsonify(error="this assessment job is queued or running (%s) -- wait for it to finish" % j["name"]), 409
        job_id = _new_job_id()
        _jobs[job_id] = {
            "status": "queued", "path": str(p), "name": "%s -- %s" % (p.name, ASSESS_TOOLS[tool][0]),
            "action": "assess_tool", "tool": tool, "cmd": cmd, "result_html": result_html,
            "log": [], "started": None, "elapsed_s": 0, "result_index": None, "proc": None, "cancel_requested": False,
        }
    _job_queue.put(job_id)
    return jsonify(job_ids=[job_id])


@app.route("/api/generate-pdf", methods=["POST"])
def generate_pdf():
    """On-demand comprehensive PDF report from already-built results (no plot
    rebuild) -- lets a user defer the report and optionally make it filter-aware
    (auto-filter recommended exclusions applied to the stats views)."""
    body = request.get_json(force=True) or {}
    paths = body.get("paths") or []
    apply_filter = bool(body.get("apply_filter"))
    filter_site = body.get("filter_site") or "primary"
    if filter_site not in ("primary", "onboarding", "both"):
        filter_site = "primary"
    if not paths:
        return jsonify(error="paths must be a non-empty list"), 400
    job_ids = []
    for p in paths:
        job_path = Path(p)
        if not job_path.exists():
            return jsonify(error=f"job not found: {p}"), 400
        existing_id = None
        with _jobs_lock:
            for jid, j in _jobs.items():
                if (j["path"] == str(job_path) and j.get("action") == "pdf"
                        and j["status"] in ("queued", "running")):
                    existing_id = jid
                    break
        if existing_id is not None:
            job_ids.append(existing_id)
            continue
        job_id = _new_job_id()
        with _jobs_lock:
            _jobs[job_id] = {
                "status": "queued", "path": str(job_path), "name": job_path.name,
                "action": "pdf", "pdf_apply_filter": apply_filter, "pdf_filter_site": filter_site,
                "log": [], "started": None, "elapsed_s": 0,
                "result_index": None, "proc": None, "cancel_requested": False,
            }
        _job_queue.put(job_id)
        job_ids.append(job_id)
    return jsonify(job_ids=job_ids)


@app.route("/api/generate-reduce", methods=["POST"])
def generate_reduce():
    """PROTOTYPE. Queue a test-point reduction recommendation for each checked
    job's extracted CSV(s). Report only -- writes <stem>_testpoint_reduction.txt/
    .csv beside each CSV and streams the report into the job log; never modifies
    the CSV/pod/plots."""
    body = request.get_json(force=True) or {}
    paths = body.get("paths") or []
    try:
        target_pct = float(body.get("target_pct", 25.0))
    except (TypeError, ValueError):
        target_pct = 25.0
    target_pct = max(1.0, min(90.0, target_pct))
    mode = "adaptive" if body.get("mode") == "adaptive" else "target"
    if not paths:
        return jsonify(error="paths must be a non-empty list"), 400
    job_ids = []
    for p in paths:
        job_path = Path(p)
        if not job_path.exists():
            return jsonify(error=f"job not found: {p}"), 400
        existing_id = None
        with _jobs_lock:
            for jid, j in _jobs.items():
                if (j["path"] == str(job_path) and j.get("action") == "reduce"
                        and j["status"] in ("queued", "running")):
                    existing_id = jid
                    break
        if existing_id is not None:
            job_ids.append(existing_id)
            continue
        job_id = _new_job_id()
        with _jobs_lock:
            _jobs[job_id] = {
                "status": "queued", "path": str(job_path), "name": job_path.name,
                "action": "reduce", "reduce_pct": target_pct, "reduce_mode": mode,
                "log": [], "started": None, "elapsed_s": 0,
                "result_index": None, "proc": None, "cancel_requested": False,
            }
        _job_queue.put(job_id)
        job_ids.append(job_id)
    return jsonify(job_ids=job_ids)


@app.route("/api/job-abort/<job_id>", methods=["POST"])
def job_abort(job_id):
    with _jobs_lock:
        job = _jobs.get(job_id)
        if job is None:
            return jsonify(error="unknown job_id"), 404
        if job["status"] not in ("queued", "running"):
            return jsonify(error=f"job is already {job['status']}, nothing to abort"), 400
        job["cancel_requested"] = True
        proc = job.get("proc")
        if job["status"] == "queued":
            # Nothing has launched yet, so there's nothing for _worker() to
            # kill -- flip straight to the terminal state now rather than
            # waiting for _worker() to dequeue it, which could be minutes
            # away behind a slow PADB-R.exe extraction ahead of it in the
            # single-worker FIFO. _worker() still checks cancel_requested
            # itself (in case it races this and dequeues first) so it never
            # actually launches a job already marked cancelled here.
            job["status"] = "cancelled"
    if proc is not None and proc.poll() is None:
        # taskkill /T kills the whole process tree, not just the immediate
        # python.exe child -- necessary because PADB-R.exe runs as a
        # grandchild (padb_run.py -> padb_batch.py's subprocess.run), and a
        # plain proc.terminate() would only kill the python wrapper, leaving
        # PADB-R.exe orphaned and still running. Two PADB-R.exe instances
        # running concurrently interfere with each other (see module
        # docstring), so an orphan here would corrupt the *next* queued job,
        # not just fail to actually stop this one.
        subprocess.run(
            ["taskkill", "/PID", str(proc.pid), "/T", "/F"],
            capture_output=True, text=True,
        )
    # If still queued (never dequeued yet), _worker() checks cancel_requested
    # itself and skips straight to "cancelled" without launching anything.
    return jsonify(ok=True)


@app.route("/api/orphaned-padb")
def orphaned_padb():
    """Batch-invoked (has "-f <switchfile>") PADB-R.exe processes currently
    running system-wide, for the manual "Clean up orphaned PADB-R" button.
    Uses padb_batch's own idle-GUI-exempt detection so a PADB-R window
    someone has open by hand (no switches) is never listed here.

    Deliberately does not try to auto-exclude a PID this webapp instance's
    own _jobs thinks is legitimately still running -- PADB-R.exe is a
    grandchild of the tracked Popen (padb_run.py -> padb_batch.py's own
    subprocess.run), and reliably walking that ancestry is more complexity
    than a manual, confirm-before-kill button needs. Instead this reports
    whether ANY job in this instance is currently marked running, so the
    confirm dialog can warn accordingly and let the user make the final call
    (same reasoning as the existing per-job Abort button, just system-wide).

    A batch PADB-R.exe found here isn't necessarily orphaned in the sense of
    "nothing owns it" -- it could legitimately be this instance's own
    in-progress job. It's flagged for review here because this button exists
    specifically for the case documented in wait_for_exclusive_padb_r(): a
    Flask process that died mid-run leaves its child PADB-R.exe running,
    invisible to the fresh process that replaces it.

    Also reports already-orphaned R-Host.exe processes (PADB-R.NET's own
    per-analytic helper) whose PADB-R.exe parent is already gone -- real
    case (2026-08-28): 5 of these left over from a PADB-R.exe that was
    itself killed abruptly, with no live parent left for a `taskkill /T`
    to cascade from. These are killed directly (no /T needed -- R-Host.exe
    itself has no children), unlike the batch PADB-R.exe entries above.
    """
    exe_name = Path(DEFAULTS["padb_exe"]).name
    pids = padb_batch._running_batch_pids(exe_name)
    cmdlines = padb_batch._process_command_lines(exe_name) if pids else {}
    with _jobs_lock:
        any_running_here = any(j["status"] == "running" for j in _jobs.values())
    processes = [{"pid": pid, "cmdline": cmdlines.get(pid, ""), "kind": "padb_r"} for pid in pids]
    orphan_host_pids = padb_batch._orphaned_host_pids()
    processes += [{"pid": pid, "cmdline": "R-Host.exe (orphaned -- parent already gone)", "kind": "r_host"}
                  for pid in orphan_host_pids]
    return jsonify(processes=processes, has_running_job_here=any_running_here)


def _pid_running(pid):
    """True if a process with this PID is currently in the OS process table.
    Used to judge whether an elevated kill actually worked, rather than
    trusting taskkill's aggregate exit code across multiple PIDs. Fails safe
    to True (assume still alive -- never claim a kill we can't confirm)."""
    try:
        cp = subprocess.run(
            ["tasklist", "/FI", "PID eq {}".format(pid), "/FO", "CSV", "/NH"],
            capture_output=True, text=True,
        )
    except Exception:
        return True
    # tasklist prints a CSV row (with the PID quoted) when found, or an
    # "INFO: No tasks..." line when not. A row is not proof of life: a process that has EXITED stays listed while anything holds
    # a handle to it (an R-Host.exe whose parent died) -- padb_batch.pid_exited tells the two apart.
    return '"{}"'.format(pid) in cp.stdout and not padb_batch.pid_exited(pid)


def _elevated_taskkill(pids):
    """Retry taskkill for these PIDs *with elevation*, in a single batch so
    the user sees at most one UAC prompt (Start-Process -Verb RunAs). Returns
    (attempted, declined, err): attempted=False if the elevated helper
    couldn't even be launched; declined=True if the user dismissed the UAC
    prompt. Per-PID success is determined by the caller re-checking
    _pid_running afterward -- taskkill's exit code across multiple PIDs isn't
    reliably per-PID."""
    args = []
    for pid in pids:
        args += ["/PID", str(pid)]
    args += ["/T", "/F"]
    arg_list = ",".join("'{}'".format(a) for a in args)
    # Built with plain concatenation (not .format()/f-string) so the literal
    # PowerShell braces don't need escaping. Start-Process -Verb RunAs raises
    # ERROR_CANCELLED (1223) when the user declines the UAC prompt; catch that
    # so we can report it cleanly.
    ps_cmd = (
        "$ErrorActionPreference='Stop'; "
        "try { $p = Start-Process -FilePath taskkill -Verb RunAs "
        "-ArgumentList " + arg_list + " -Wait -PassThru -WindowStyle Hidden; "
        "if ($null -ne $p.ExitCode) { exit $p.ExitCode } else { exit 0 } } "
        "catch { Write-Error $_.Exception.Message; exit 1223 }"
    )
    try:
        cp = subprocess.run(
            ["powershell", "-NoProfile", "-Command", ps_cmd],
            capture_output=True, text=True,
        )
    except Exception as e:
        return (False, False, str(e))
    err = (cp.stdout + cp.stderr).strip()
    low = err.lower()
    declined = (cp.returncode == 1223
                or "canceled by the user" in low
                or "cancelled by the user" in low)
    return (True, declined, err)


@app.route("/api/orphaned-padb/kill", methods=["POST"])
def kill_orphaned_padb():
    """Kill specific PADB-R.exe PIDs by number, as selected in the confirm
    dialog -- never a blind "kill everything named PADB-R.exe" sweep, so an
    idle GUI window (already excluded from /api/orphaned-padb's own list,
    but this endpoint takes raw PIDs and could in principle be called with
    anything) can't be taken out by a stale/replayed request. /T also takes
    down PADB-R.exe's own R-Host.exe child processes, the other half of the
    cleanup this button exists for.

    On-demand elevation: any PID a normal (non-elevated) taskkill can't
    terminate -- typically an orphaned R-Host.exe whose termination needs
    SeDebugPrivilege, which this webapp process doesn't have unless launched
    elevated -- is retried once in a single elevated batch (one UAC prompt),
    so the button works without running the whole server as administrator."""
    body = request.get_json(force=True) or {}
    pids = [str(p) for p in (body.get("pids") or [])]
    results = []
    for pid in pids:
        cp = subprocess.run(
            ["taskkill", "/PID", pid, "/T", "/F"],
            capture_output=True, text=True,
        )
        results.append({
            "pid": pid,
            "ok": cp.returncode == 0,
            "output": (cp.stdout + cp.stderr).strip(),
        })

    failed = [r for r in results if not r["ok"]]
    if failed:
        attempted, declined, err = _elevated_taskkill([r["pid"] for r in failed])
        for r in failed:
            if declined:
                r["output"] = ("elevation declined at the Windows permission "
                               "(UAC) prompt -- not killed")
            elif not attempted:
                r["output"] = "could not launch elevated helper: " + err
            elif not _pid_running(r["pid"]):
                r["ok"] = True
                r["output"] = "terminated (elevated)"
            else:
                r["output"] = ("still running after elevated kill attempt"
                               + ((": " + err) if err else ""))
    return jsonify(results=results)


@app.route("/api/active-jobs")
def active_jobs():
    """Job IDs currently queued/running, for the browser to re-subscribe to
    on page load. Real report (2026-08-28): a page refresh (even just a
    normal reload, not a webapp restart) loses the Running Jobs panel
    entirely -- activePolls/status cards only ever exist in this browser
    tab's own JS memory, built when THIS tab submitted a job, with nothing
    to rediscover jobs that are still genuinely active server-side after a
    reload wipes that JS state. The job itself was never actually affected
    (_jobs lives in the Flask process, untouched by any browser action) --
    only the tab's knowledge of which job_ids to poll was lost."""
    with _jobs_lock:
        ids = [jid for jid, j in _jobs.items() if j["status"] in ("queued", "running")]
    return jsonify(job_ids=ids)


@app.route("/api/job-status/<job_id>")
def job_status(job_id):
    with _jobs_lock:
        job = _jobs.get(job_id)
        if job is None:
            return jsonify(error="unknown job_id"), 404
        elapsed = job["elapsed_s"]
        if job["status"] == "running" and job["started"] is not None:
            elapsed = round(time.monotonic() - job["started"], 1)
        result_index = job.get("result_index")
        # How many jobs are ahead of this one -- reported only while queued,
        # since it's meaningless once running/done. Added 2026-08-28: a queued
        # job with no other context just shows "queued 0s" forever while
        # something else runs, indistinguishable from stuck (some real compare
        # jobs here take 40+ minutes).
        #
        # Derived from the REAL worker queue, not _jobs insertion order. The
        # earlier insertion-order scan gave non-sequential / non-monotonic
        # counts whenever _jobs order diverged from execution order -- most
        # visibly the startup auto-resume jobs, which live in _jobs (status
        # "running"/"queued") but run on their own threads and never enter
        # _job_queue, so they were wrongly counted as being "ahead" of genuinely
        # queued work (and several could be "running" at once, inflating the
        # count). The single worker consumes _job_queue strictly FIFO, so this
        # job's index in that snapshot -- plus the one job the worker is actively
        # running (_worker_current_id) -- is the true, always-sequential wait.
        queue_position = None
        if job["status"] == "queued":
            with _job_queue.mutex:
                qlist = list(_job_queue.queue)
            queue_position = _queue_ahead(job_id, qlist, _worker_current_id)
        log_file = job.get("log_file")
        return jsonify(
            status=job["status"], name=job["name"], elapsed_s=elapsed,
            log_tail="\n".join(job["log"][-200:]),
            result_index=result_index,
            result_index_url=_result_url(result_index),
            log_url=_result_url(log_file) if log_file else None,
            queue_position=queue_position,
            too_big=job.get("too_big"),
        )


def main() -> None:
    url = "http://127.0.0.1:5000"
    # Refuse to become a SECOND instance: if :5000 is already served, another PADB
    # web app is running. Starting here would fail to bind the port anyway, but the
    # real damage is a lingering process whose worker + resume scan run jobs in
    # PARALLEL with the real instance. Exit before running resume or app.run().
    if _port_in_use():
        print("A PADB web app is already running on " + url + " -- open that tab "
              "instead of starting another instance.\n"
              "(Start_web.bat frees the port first; if you meant to restart, stop the "
              "existing one or just run Start_web.bat.)")
        sys.exit(1)
    # Only the real server (owns the port) resumes interrupted work.
    _resume_incomplete_v2_chains()
    threading.Timer(1.0, lambda: webbrowser.open(url)).start()
    app.run(host="127.0.0.1", port=5000, threaded=True, debug=False)


if __name__ == "__main__":
    main()
