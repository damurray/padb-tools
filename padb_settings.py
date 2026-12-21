"""padb_settings -- read and write ONE key of the per-user padb_config.json from the ANALYSIS layer.

`padb_config` belongs to the extraction side (PADB-R path, output folders, publish root); the analysis layer (padb_sizeguard, the loader,
the viewer's engine) must not import it (docs/V3_PLAN.md, Separation; `qa_separation` fails if it does).  The memory budget is the one
setting both sides need, so its file access lives here, in the analysis layer, and `padb_config` imports the path from here: ONE definition of
where the file is.  Only the keys asked for are touched; every other key in the file is preserved.  Environment `PADB_CONFIG_PATH` points the
file somewhere else (tests).
"""
from __future__ import annotations

import json
import os
import time
from pathlib import Path

PADB_DIR = Path.home() / "OneDrive - Keysight Technologies" / "Documents" / "Padb"
CONFIG_PATH = Path(os.environ["PADB_CONFIG_PATH"]) if os.environ.get("PADB_CONFIG_PATH") else PADB_DIR / "padb_config.json"


def read_value(key: str, default=None):
    """One key of padb_config.json; `default` when the file or the key is missing or the file is unreadable (never raises)."""
    try:
        with open(CONFIG_PATH, encoding="utf-8") as f:
            d = json.load(f)
        return d.get(key, default) if isinstance(d, dict) else default
    except (OSError, ValueError):
        return default


def replace_file(tmp, dst, tries: int = 8, delay: float = 0.06) -> None:
    """os.replace(tmp, dst), retried briefly when Windows refuses it (PermissionError: a virus scanner, the search indexer or OneDrive holds
    the freshly written file for a moment).  The last failure is raised, never swallowed.  Same rule as the web app's job editor."""
    for i in range(tries):
        try:
            os.replace(tmp, dst)
            return
        except PermissionError:
            if i == tries - 1:
                raise
            time.sleep(delay * (i + 1))


def write_value(key: str, value) -> Path:
    """Set one key (merge: all other keys kept, the file and its folder created if needed); returns the path written."""
    cfg = {}
    try:
        with open(CONFIG_PATH, encoding="utf-8") as f:
            cfg = json.load(f)
        if not isinstance(cfg, dict):
            cfg = {}
    except (OSError, ValueError):
        cfg = {}
    cfg[key] = value
    CONFIG_PATH.parent.mkdir(parents=True, exist_ok=True)
    tmp = CONFIG_PATH.with_name(CONFIG_PATH.name + ".tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(cfg, f, indent=4, ensure_ascii=False)
        f.write("\n")
    replace_file(tmp, CONFIG_PATH)
    return CONFIG_PATH
