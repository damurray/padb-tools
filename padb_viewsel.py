"""padb_viewsel.py -- WHICH views a dataset gets, in ONE place (imported by padb_v2 and padb_viewer; light: no pandas/scipy).

The standard build and the parquet viewer must offer the same views for the same test. Before this module each kept its own
list (the viewer's had drifted: no Reference). `qa/qa_viewer_job.py` pins ALL_VIEWS == padb_v2._VIEW_FN.
"""

ALL_VIEWS = ("scatter", "stat_summary", "boxplot", "distribution", "env_coverage", "summary", "reference")
# env_coverage / distribution compute deltas against Room and need non-Room data, so Room-only data does not get them.
ROOM_ONLY_VIEWS = ("scatter", "boxplot", "reference", "summary", "stat_summary")
NEEDS_ENV = tuple(v for v in ALL_VIEWS if v not in ROOM_ONLY_VIEWS)

LABELS = {"scatter": "Scatter", "boxplot": "Boxplot", "stat_summary": "Stat Summary", "summary": "Summary",
          "reference": "Reference", "env_coverage": "Env Coverage", "distribution": "Distribution"}


def views_for(room_only: bool) -> list:
    """The default view list: Room-only data gets ROOM_ONLY_VIEWS, anything else all of them."""
    return list(ROOM_ONLY_VIEWS if room_only else ALL_VIEWS)


def is_room_step(step, room_values=("Room",)) -> bool:
    """True when a Test Step value counts as Room: blank / 'room' / 'ambient' (padb_plots._parse_temp_tag) or one of the job's
    `room_values`. Mirrors how the standard build labels a Temperature as Room (pinned against _parse_temp_tag)."""
    s = "" if step is None else str(step).strip()
    return s.lower() in ("", "room", "ambient") or s in set(room_values or ())


def is_room_only(steps, room_values=("Room",)) -> bool:
    """True when EVERY test step counts as Room (so no temperature deltas exist). One non-Room temperature is NOT room-only."""
    return all(is_room_step(s, room_values) for s in steps)


# ---- the job settings a parquet-viewer plot inherits from the standard build ------------------------------------------------
VIEWER_JOB_FILE = "padb_viewer_job.json"
# DERIVED from the job schema (padb_jobschema.SCHEMA: plot-kind keys of the "analysis" group) so a new analysis key is carried by
# default. Excluded, each for a stated reason: the viewer sets the x axis from the data itself; limits / filters / bands are the
# viewer's own editable controls; the viewer decides lite vs full and the view list.
VIEWER_JOB_EXCLUDE = frozenset({
    "views", "x_col", "x_label", "x_unit", "freq_scale", "env_coverage_freq_scale",
    "limits_file", "limit_overrides", "filters_file", "filter_config", "box_drop_points",
    "room_only_full_views", "secondary_plots", "freq_bands"})
# primary_site: a "source"-group key that still changes the page (which site is the reference). confidence: SCHEMA defines it twice
# (plot and assess) and the later assess entry shadows the plot one, so it is named here.
VIEWER_JOB_EXTRA = ("primary_site", "confidence")


def viewer_job_keys() -> tuple:
    import padb_jobschema as _js
    keys = [k for k, s in _js.SCHEMA.items()
            if s.get("kind") in ("plot", "both") and s.get("group") == "analysis" and k not in VIEWER_JOB_EXCLUDE]
    return tuple(keys) + VIEWER_JOB_EXTRA
