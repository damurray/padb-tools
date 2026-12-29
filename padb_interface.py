"""padb_interface -- which data sources the web app shows: PADB-R.exe extraction, padbloader parquet files, or both.

The mode is one key of the per-user padb_config.json (`interface_mode`: "both" | "padb_r" | "padbloader"; absent = "both", which renders
the page exactly as before).  It only decides what the web app OFFERS; it never changes a job file, a result or a page built by the tools.

  * The page hides what the mode does not use (a CSS rule on the page's `data-mode`, elements tagged `data-source`).
  * The server REFUSES the operations the mode does not use (a hidden button is not a guard): `refused(path, mode)` is the table.
  * Environment `PADB_INTERFACE_MODE` overrides the saved key (the QA gate pins it to "both" so a saved choice cannot break suites).

Read and written through padb_settings (the analysis layer must not import the extraction-side padb_config).
"""
from __future__ import annotations

import os

MODES = ("both", "padb_r", "padbloader")
DEFAULT = "both"
CONFIG_KEY = "interface_mode"
ENV = "PADB_INTERFACE_MODE"
LABELS = {"both": "PADB-R.exe and padbloader", "padb_r": "PADB-R.exe only", "padbloader": "padbloader only"}

# URL prefix -> the data source that owns the operation.  An operation is refused when its source is switched off.
# Shared operations (jobs table, plots, assessments, publish, viewer, reference data) are deliberately absent.
SOURCE_OF = (
    ("/api/upload-pod", "padb_r"), ("/api/convert-pod", "padb_r"), ("/api/convert-job", "padb_r"), ("/api/generate-job", "padb_r"),
    ("/api/schedule", "padb_r"), ("/api/compare-csvs", "padb_r"), ("/api/compare-preview", "padb_r"), ("/api/compare-create", "padb_r"), ("/api/unschedule", "padb_r"), ("/api/orphaned-padb", "padb_r"), ("/api/sites", "padb_r"),
    ("/api/upload-parquet", "padbloader"), ("/api/generate-parquet-jobs", "padbloader"), ("/api/generate-task", "padbloader"),
    ("/api/watcher", "padbloader"), ("/api/padbloader-files", "padbloader"), ("/api/memory-budget", "padbloader"),
    ("/api/job-setup", "padbloader"),
)
_NAMES = {"padb_r": "PADB-R.exe", "padbloader": "padbloader"}


def normalise(m) -> str | None:
    s = str(m or "").strip().lower().replace("-", "_").replace(" ", "_")
    return s if s in MODES else None


def get_mode() -> str:
    """The mode in force: the environment override, else the saved key, else "both" (an unknown saved value is "both" too)."""
    env = normalise(os.environ.get(ENV))
    if env:
        return env
    import padb_settings
    return normalise(padb_settings.read_value(CONFIG_KEY)) or DEFAULT


def set_mode(m) -> str:
    """Save the mode.  ValueError for anything but a mode name."""
    mode = normalise(m)
    if mode is None:
        raise ValueError("interface mode must be one of %s" % ", ".join(MODES))
    import padb_settings
    padb_settings.write_value(CONFIG_KEY, mode)
    return mode


def padb_settings_path():
    """Where the mode is saved (the per-user padb_config.json)."""
    import padb_settings
    return padb_settings.CONFIG_PATH


def source_of(path: str) -> str | None:
    for prefix, src in SOURCE_OF:
        if path == prefix or path.startswith(prefix + "/"):
            return src
    return None


def refused(path: str, mode: str) -> str | None:
    """None when `path` may be served in `mode`; else the sentence that says why not."""
    src = source_of(path)
    if src is None or mode == "both" or mode == src:
        return None
    return ("%s is switched off: this web app is set to %s. Change the interface mode at the top of the page to use it."
            % (_NAMES[src], LABELS[mode]))


def run_jobs_off(mode: str) -> bool:
    """Extraction (Run) jobs cannot be started in padbloader-only mode."""
    return mode == "padbloader"
