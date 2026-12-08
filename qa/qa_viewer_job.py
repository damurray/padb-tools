"""qa_viewer_job.py -- a parquet-viewer custom plot gets the SAME page-affecting job settings as the standard build.

The build records `padb_viewer_job.json` beside the results (padb_v2._write_viewer_job); the viewer merges it into the cfg
of every band/custom view (padb_viewer._viewer_job_settings). Pinned here:
  VJ-WRITE  a build writes exactly the page-affecting keys (and nothing about paths / publishing / build speed)
  VJ-SKIP   the viewer's own band render and a worker process never write it
  VJ-CFG    a viewer band render hands generate_report those settings (uncertainty_includes, spec_direction, spec_interp, ...)
  VJ-PAGE   a real page built that way carries result_default exactly like the standard page
  VJ-NONE   no file -> the cfg is what it was before this feature; a damaged file is ignored
Run: py qa/qa_viewer_job.py   (exit 1 on any FAIL)
"""
import io
import json
import sys
import tempfile
from contextlib import redirect_stdout
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import qa_padb
import padb_v2
import padb_viewer as V
import pyarrow.parquet as _pq  # noqa: F401

_P = _F = 0


def check(desc, cond, detail=""):
    global _P, _F
    ok = bool(cond)
    print(("  PASS  " if ok else "  FAIL  ") + desc + ("" if ok else "  -- " + str(detail)))
    if ok:
        _P += 1
    else:
        _F += 1


JOB = {"uncertainty_includes": "unknown", "spec_direction": "lo", "spec_interp": "linear",
       "result_default": "Result: Level (dBc)", "env_coverage_y_label": "dEnv (dB)",
       "views": ["scatter"], "publish_to": "", "csv_path": "x.csv", "results_dir": "r", "binary_encode": True}


def main():
    tmp = Path(tempfile.mkdtemp(prefix="qa_vjob_"))
    base = tmp / "synth.csv"
    qa_padb.make_synthetic_csv(base)
    pq = tmp / "synth.parquet"
    with redirect_stdout(io.StringIO()):
        padb_v2._csv_to_parquet(base, pq)

    # VJ-WRITE / VJ-SKIP
    padb_v2._write_viewer_job(dict(JOB), tmp)
    rec = json.loads((tmp / padb_v2.VIEWER_JOB_FILE).read_text(encoding="utf-8"))["settings"]
    check("VJ-WRITE: the page-affecting keys are recorded",
          rec.get("uncertainty_includes") == "unknown" and rec.get("spec_direction") == "lo"
          and rec.get("spec_interp") == "linear" and rec.get("result_default") == "Result: Level (dBc)", rec)
    check("VJ-WRITE: nothing about paths, publishing, views or build speed is recorded",
          not ({"views", "publish_to", "csv_path", "results_dir", "binary_encode"} & set(rec)), rec)
    sub = tmp / "sub"; sub.mkdir()
    padb_v2._write_viewer_job({**JOB, "_x_window": [1, 2]}, sub)
    padb_v2._write_viewer_job({**JOB, "_worker_view": "scatter"}, sub)
    check("VJ-SKIP: a viewer band render and a worker process never write the file", not list(sub.iterdir()))

    # a real build writes it too (generate_report is the one choke point)
    out = tmp / "res"
    with redirect_stdout(io.StringIO()):
        padb_v2.generate_report(base, {"views": ["scatter"], "publish_to": "", "export_parquet": False,
                                       "spec_direction": "lo", "result_default": "Result: Level (dBc)"}, out)
    _f2 = out / padb_v2.VIEWER_JOB_FILE
    r2 = json.loads(_f2.read_text(encoding="utf-8"))["settings"] if _f2.exists() else {}
    check("VJ-WRITE: generate_report writes it beside the results", r2.get("spec_direction") == "lo", r2)

    # VJ-CFG: the band render passes them on
    V.DS = V.DataSet(pq)
    V.DS.bands = []
    V._band_cache.clear()
    captured = {}
    real = padb_v2.generate_report

    def spy(csv_path, cfg, output_dir):
        captured.update(cfg)
        return real(csv_path, cfg, output_dir)

    padb_v2.generate_report = spy
    try:
        (pq.parent / padb_v2.VIEWER_JOB_FILE).write_text(json.dumps({"version": 1, "settings": JOB}), encoding="utf-8")
        with redirect_stdout(io.StringIO()):
            path, _n = V._render_view_band("scatter", V.DS.x_min, V.DS.x_max, full=False)
        check("VJ-CFG: the band render hands generate_report the job's settings",
              captured.get("uncertainty_includes") == "unknown" and captured.get("spec_direction") == "lo"
              and captured.get("spec_interp") == "linear" and captured.get("env_coverage_y_label") == "dEnv (dB)", captured)
        check("VJ-CFG: build-only job keys are NOT passed (the band render keeps its own views / results_dir / publish)",
              captured.get("views") == ["scatter"] and captured.get("publish_to") == ""
              and str(captured.get("results_dir", "")).startswith("viewer_band_") and "binary_encode" not in captured
              and "csv_path" not in captured, captured)
        page = Path(path).read_text(encoding="utf-8") if path else ""
        check("VJ-PAGE: the page carries result_default like the standard page",
              'var RESULT_DEFAULT="Result: Level (dBc)";' in page, page[:200])

        # VJ-NONE
        for bad in (None, "{not json", json.dumps({"settings": 5})):
            captured.clear(); V._band_cache.clear()
            f = pq.parent / padb_v2.VIEWER_JOB_FILE
            if bad is None:
                f.unlink()
            else:
                f.write_text(bad, encoding="utf-8")
            with redirect_stdout(io.StringIO()):
                V._render_view_band("scatter", V.DS.x_min, V.DS.x_max, full=False)
            check("VJ-NONE: %s -> none of the job settings reach the plot" % ("no file" if bad is None else "damaged file"),
                  "uncertainty_includes" not in captured and "spec_direction" not in captured and "result_default" not in captured,
                  captured)
    finally:
        padb_v2.generate_report = real

    # VJ-VIEWS: ONE rule for which views a dataset gets (padb_viewsel), used by the standard build AND the viewer
    import padb_viewsel as VS
    import padb_plots
    check("VJ-VIEWS: ALL_VIEWS == every view padb_v2 can render (and nothing else)",
          list(VS.ALL_VIEWS) == list(padb_v2._VIEW_FN), (VS.ALL_VIEWS, list(padb_v2._VIEW_FN)))
    v2src = Path(padb_v2.__file__).read_text(encoding="utf-8")
    check("VJ-VIEWS: padb_v2 takes its default views from padb_viewsel, not a list of its own",
          "views = _viewsel.views_for(True)" in v2src and "views = _viewsel.views_for(False)" in v2src, "padb_v2 view selection")
    steps = ["", "Room", "room", "Ambient", "25.0 Deg C", "55.0 Deg C", "-40.0 Deg C", "Hot", "Cold", None]
    check("VJ-VIEWS: is_room_step agrees with how the standard build labels Room (padb_plots._parse_temp_tag)",
          all(VS.is_room_step(s) == (padb_plots._parse_temp_tag(s) == "Room") for s in steps),
          [(s, VS.is_room_step(s), padb_plots._parse_temp_tag(s)) for s in steps])
    check("VJ-VIEWS: one non-Room temperature is NOT room-only; a custom room_values step counts as Room",
          not VS.is_room_only(["55.0 Deg C"]) and VS.is_room_only(["Room", "Ambient"])
          and VS.is_room_only(["Lab"], ["Lab"]) and not VS.is_room_only(["Lab"]))
    # what the viewer actually serves (/api/meta), Room-only vs multi-temperature, and the job's room_values
    cl = V.app.test_client()
    sidecar = pq.parent / padb_v2.VIEWER_JOB_FILE

    def meta_views(temps, rv=None):
        V.DS.temps = list(temps)
        if rv is None:
            if sidecar.exists():
                sidecar.unlink()
        else:
            sidecar.write_text(json.dumps({"version": 1, "settings": {"room_values": rv}}), encoding="utf-8")
        return [v for v, _l in cl.get("/api/meta").get_json()["views"]]

    check("VJ-VIEWS: Room-only data is offered the standard Room-only views (incl. Reference), no env views",
          meta_views(["Room"]) == list(VS.ROOM_ONLY_VIEWS), meta_views(["Room"]))
    check("VJ-VIEWS: multi-temperature data is offered every view (Env Coverage and Distribution included)",
          meta_views(["Room", "55.0 Deg C"]) == list(VS.ALL_VIEWS))
    check("VJ-VIEWS: a single NON-Room temperature gets every view, as the standard build gives it",
          meta_views(["55.0 Deg C"]) == list(VS.ALL_VIEWS))
    check("VJ-VIEWS: the job's room_values decide (two steps that are both 'Room' here -> Room-only)",
          meta_views(["Lab", "Bench"], ["Lab", "Bench"]) == list(VS.ROOM_ONLY_VIEWS)
          and meta_views(["Lab", "Bench"]) == list(VS.ALL_VIEWS))
    with redirect_stdout(io.StringIO()):
        rp, _ = V._render_view_band("reference", V.DS.x_min, V.DS.x_max, full=False)
    check("VJ-VIEWS: a Reference view really renders from the viewer", bool(rp) and Path(rp).exists() and Path(rp).stat().st_size > 5000, rp)

    # VJ-KEYS: the carried settings are derived from the job schema, so a new analysis key is carried by default
    import padb_jobschema as JS
    carried = set(padb_v2.VIEWER_JOB_KEYS)
    auto = {k for k, s in JS.SCHEMA.items() if s.get("kind") in ("plot", "both") and s.get("group") == "analysis"}
    check("VJ-KEYS: every plot/analysis schema key is either carried or on the stated exclusion list",
          auto <= carried | set(VS.VIEWER_JOB_EXCLUDE), sorted(auto - carried - set(VS.VIEWER_JOB_EXCLUDE)))
    check("VJ-KEYS: every exclusion names a real schema key (a rename cannot silently un-exclude)",
          set(VS.VIEWER_JOB_EXCLUDE) <= set(JS.SCHEMA), sorted(set(VS.VIEWER_JOB_EXCLUDE) - set(JS.SCHEMA)))
    check("VJ-KEYS: the settings that matter for a padbloader slice are carried",
          {"uncertainty_includes", "spec_direction", "spec_interp", "result_default", "room_values", "primary_site",
           "confidence", "proportion", "y_lim", "log_x"} <= carried, sorted(carried))

    print("\n%d passed, %d failed" % (_P, _F))
    sys.exit(1 if _F else 0)


if __name__ == "__main__":
    main()
