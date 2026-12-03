"""padb_assess -- v4.0 spec assessment and data cleaning (docs/V4_PLAN.md).

Additive layer: it reads through padb_core and never edits the existing views, jobs or outputs. Stage 0 (this
package skeleton) holds only the data FORMATS (scenarios, decisions) and the assess-job loader; the yield engine,
unit classification, cleaned-parquet writer and interactive report arrive in later stages.
"""
from __future__ import annotations

VERSION = "4.0-stage0"

ACTIONS = ("remove", "rerun", "keep")          # rerun = re-TEST the unit; remove = drop it from the cleaned set
SOURCES = ("recommended", "manual")
UNCERTAINTY_MODES = ("stored", "total", "split")
DEFAULT_MIN_UNITS = 6
DEFAULT_CONFIDENCE = 0.90
DEFAULT_RELIABILITY = 0.90
