"""padb_bands.py -- named frequency-band config for the segment stepper.

A "band file" just partitions the swept x-axis into named chunks -- it does NOT
have to be RF-frequency specific; any swept x (Vgg, rate, offset, ...) works. It
is shared by:
  * padb_viewer.py  -- the overview's "Segment step -> Named bands" mode
  * padb_v2/padb_plots -- the HTML views' "Segment by: Named bands" mode

File shape (JSON):
    {"unit": "Hz",
     "bands": [{"name": "DAC Band", "lo": 9000, "hi": 8e6}, ...]}
`lo`/`hi` are expressed in `unit`; loaders convert them to the data's own x-axis
unit. `unit` may be omitted, in which case the values are assumed to already be
in the data's unit.

Discovery + auto-generation are centralised here so the viewer and the HTML
views behave identically (David 2026-09-24): drop a file next to the results and
every surface picks it up; if none exists we auto-generate an editable starter
from the actual swept data and invite the user to rename/re-range the bands.
"""
from __future__ import annotations

import json
import math
import re
from pathlib import Path

# Config-unit -> Hz scale (for converting a band file's `unit` to the data unit).
_UNIT_HZ = {"hz": 1.0, "khz": 1e3, "mhz": 1e6, "ghz": 1e9}

# Standard filenames looked up next to the data (parquet / results dir).
BAND_FILENAMES = ("bands.json", "padb_viewer_bands.json")

# Canonical SG6311A carrier-frequency bands (Hz). The DEFAULT for any test whose x-axis is a
# swept RF *carrier* frequency (David 2026-09-24). Kept here as the single source of truth
# (padb_make_bands + auto-generation both use it).
SG6311A_BANDS_HZ = [
    {"name": "DAC Band (9kHz-8MHz)", "lo": 9e3, "hi": 8e6},
    {"name": "LowBand (8-375MHz)", "lo": 8e6, "hi": 375e6},
    {"name": "MidBand (375-3200MHz)", "lo": 375e6, "hi": 3200e6},
    {"name": "HighBand (3.2-20GHz)", "lo": 3200e6, "hi": 20e9},
]


def _xmax_mhz(freqs, x_unit: str):
    s = {"hz": 1e-6, "khz": 1e-3, "mhz": 1.0, "ghz": 1e3}.get((x_unit or "").lower())
    if s is None:
        return None
    xs = [float(f) for f in freqs
          if f is not None and isinstance(f, (int, float)) and math.isfinite(float(f))]
    return (max(xs) * s) if xs else None


def is_rf_carrier(freqs, x_unit: str, x_label: str = "") -> bool:
    """True when the swept x-axis is a true RF *carrier* frequency (not an offset axis) that
    spans beyond the SG6311A LowBand edge -- i.e. the canonical carrier bands are the right
    default. Frequency unit + not an 'offset' axis (phase-noise offset stays a log split) +
    reaches past 375 MHz (multi-band). David 2026-09-24."""
    if (x_unit or "").strip().lower() not in _UNIT_HZ:
        return False
    if "offset" in (x_label or "").lower():
        return False
    xm = _xmax_mhz(freqs, x_unit)
    return xm is not None and xm > 375.0


def unit_scale(cfg_unit: str, data_unit: str) -> float:
    """Multiplier converting a value in `cfg_unit` into `data_unit`. Falls back to
    1.0 (no conversion) when either unit is unknown -- the values are then assumed
    to already be in the data's unit, which is the documented default."""
    c = (cfg_unit or "").strip().lower()
    d = (data_unit or "").strip().lower()
    if c in _UNIT_HZ and d in _UNIT_HZ:
        return _UNIT_HZ[c] / _UNIT_HZ[d]
    return 1.0


def closed_top(bands) -> list[bool]:
    """EDGE RULE (one definition, mirrored by the viewer's SQL and the pages' JS `PADB_bandSegs`): a band owns its LOWER edge but not its
    UPPER one -- lo <= x < hi -- so a point exactly on a shared edge (3.2 GHz between 375-3200 and 3200-20000 MHz) belongs to the band
    above only. The TOP band (the one reaching the highest edge) keeps its upper edge, so the data's last point is not orphaned.
    Returns, per band, whether its upper edge is included."""
    if not bands:
        return []
    top = max(float(b["hi"]) for b in bands)
    return [float(b["hi"]) == top for b in bands]


def in_band(x: float, lo: float, hi: float, closed_hi: bool) -> bool:
    return x >= lo and (x <= hi if closed_hi else x < hi)


def _clean_bands(raw, scale: float) -> list[dict]:
    out = []
    for b in raw or []:
        try:
            lo = float(b["lo"]) * scale
            hi = float(b["hi"]) * scale
        except (KeyError, TypeError, ValueError):
            continue
        if not (math.isfinite(lo) and math.isfinite(hi)):
            continue
        if hi < lo:
            lo, hi = hi, lo
        name = str(b.get("name", "")).strip() or f"{lo:g}-{hi:g}"
        out.append({"name": name, "lo": lo, "hi": hi})
    out.sort(key=lambda d: d["lo"])
    return out


MAX_BANDS = 64


def validate_bands(raw, max_bands: int = MAX_BANDS):
    """-> (clean list sorted by lo, None) or (None, human-readable error).  The same rules as the parquet viewer's band
    editor (qa_webapp_bands holds the two equal): names non-empty, <= 60 chars and unique; lo and hi finite with lo < hi."""
    import math
    if not isinstance(raw, list):
        return None, "bands must be a list"
    if len(raw) > max_bands:
        return None, "at most %d bands" % max_bands
    out, names = [], set()
    for i, b in enumerate(raw, 1):
        if not isinstance(b, dict):
            return None, "band %d: not an object" % i
        name = str(b.get("name", "")).strip()
        if not name:
            return None, "band %d: the name is empty" % i
        if len(name) > 60:
            return None, "band %d: name longer than 60 characters" % i
        try:
            lo, hi = float(b["lo"]), float(b["hi"])
        except (KeyError, TypeError, ValueError):
            return None, "band %d (%s): lo and hi must be numbers" % (i, name)
        if not (math.isfinite(lo) and math.isfinite(hi)):
            return None, "band %d (%s): lo and hi must be finite" % (i, name)
        if not lo < hi:
            return None, "band %d (%s): lo must be below hi" % (i, name)
        if name in names:
            return None, "band %d: duplicate name '%s'" % (i, name)
        names.add(name)
        out.append({"name": name, "lo": lo, "hi": hi})
    out.sort(key=lambda d: d["lo"])
    return out, None


def load_bands_file(path: Path, data_unit: str) -> list[dict]:
    """Read a named-band JSON at `path`, converting each band's lo/hi from the
    file's `unit` into `data_unit`. Returns [] on any problem (never raises)."""
    try:
        cfg = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    if isinstance(cfg, list):            # bare list of bands, already data-unit
        return _clean_bands(cfg, 1.0)
    if not isinstance(cfg, dict):
        return []
    if str(cfg.get("axis") or "").strip():
        return []                        # a CONDITION-axis file (e.g. the RF carrier): not bands on the swept x
    scale = unit_scale(cfg.get("unit", data_unit), data_unit)
    return _clean_bands(cfg.get("bands"), scale)


def read_axis_file(path):
    """A band file that names the axis it applies to -- {"axis": "<condition name>", "unit": ..., "bands": [...]} -- so the
    bands select values of that CONDITION (the RF carrier, say) instead of a window of the swept x. Returns
    {"axis", "unit", "bands"} (bands as written, in the file's unit) or None for an ordinary x-axis file / any problem."""
    try:
        cfg = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(cfg, dict):
        return None
    axis = str(cfg.get("axis") or "").strip()
    if not axis:
        return None
    return {"axis": axis, "unit": str(cfg.get("unit") or ""), "bands": _clean_bands(cfg.get("bands"), 1.0)}


def axis_unit(axis_name, default=""):
    """The unit in a condition's name: 'Frequency (MHz)' -> 'MHz'."""
    m = re.search(r"[(]([^)]+)[)]\s*$", str(axis_name or ""))
    return m.group(1).strip() if m else default


def _round_sig(x: float, sig: int = 3) -> float:
    if x == 0 or not math.isfinite(x):
        return 0.0
    d = sig - int(math.floor(math.log10(abs(x)))) - 1
    return round(x, d)


def _fmt(x: float) -> str:
    """Compact human label for a band edge (no trailing zeros)."""
    x = _round_sig(x, 4)
    if x == int(x):
        return str(int(x))
    return ("%g" % x)


def _merge_thin(edges, xs, min_pts: int = 2):
    """Merge every band that holds fewer than `min_pts` distinct x values into its LOWER neighbour (the first band into the next one):
    an even split of [min, max] knows nothing about where the data is, so on a sparse or filtered sweep it left a single point -- say
    20 GHz -- alone in a band of its own (user report 2026-12-09). Band i owns lo <= x < hi; the top band keeps its upper edge. The two
    ends (the true data min / max) never move. Port of PADB_autoBandsJS in padb_plots.py -- change both together (qa_truth TR-ZOOM)."""
    edges = list(edges)
    while len(edges) > 2:
        n = len(edges) - 1
        for i in range(n):
            a, b = edges[i], edges[i + 1]
            c = sum(1 for x in xs if x >= a and (x < b or (i == n - 1 and x <= b)))
            if c < min_pts:
                del edges[1 if i == 0 else i]
                break
        else:
            break
    return edges


def auto_bands(freqs, x_unit: str, target: int = 4) -> list[dict]:
    """Derive an editable starter set of ~`target` bands from the actual swept x
    values. Log-spaced edges when the data spans >=2 decades (common for RF
    sweeps), else linear; interior edges rounded to nice values, the true data
    min/max kept at the ends. Names are generic ("Band k (lo-hi unit)") on the
    assumption the user will rename them."""
    xs = sorted({float(f) for f in freqs
                 if f is not None and isinstance(f, (int, float)) and math.isfinite(float(f))})
    if len(xs) < 2:
        return []
    lo, hi = xs[0], xs[-1]
    if hi <= lo:
        return []
    n = max(1, min(target, len(xs) - 1))
    pos = [x for x in xs if x > 0]
    if lo > 0 and hi / lo >= 100:        # spans >=2 decades -> log-spaced edges
        lg0, lg1 = math.log10(lo), math.log10(hi)
        edges = [10 ** (lg0 + (lg1 - lg0) * i / n) for i in range(n + 1)]
    elif lo <= 0 and len(pos) >= 2 and pos[-1] / pos[0] >= 100:
        # a 0 at the low end (a 0 Hz offset): the log split is made from the POSITIVE x only, and the true minimum stays the
        # first band's lower edge. Without this a 0 forced a linear split that the thin-band merge collapsed to ONE band.
        lg0, lg1 = math.log10(pos[0]), math.log10(hi)
        edges = [lo] + [10 ** (lg0 + (lg1 - lg0) * i / n) for i in range(1, n + 1)]
    else:                                # linear edges
        edges = [lo + (hi - lo) * i / n for i in range(n + 1)]
    # Round interior edges to nice values; keep true min/max at the ends.
    edges = [lo] + [_round_sig(e, 2) for e in edges[1:-1]] + [hi]
    # Enforce strictly increasing (rounding can collide); drop dupes.
    clean = [edges[0]]
    for e in edges[1:]:
        if e > clean[-1]:
            clean.append(e)
    if len(clean) < 2:
        clean = [lo, hi]
    clean = _merge_thin(clean, xs)
    bands = []
    for i in range(len(clean) - 1):
        a, b = clean[i], clean[i + 1]
        u = (" " + x_unit) if x_unit else ""
        bands.append({"name": f"Band {i + 1} ({_fmt(a)}-{_fmt(b)}{u})", "lo": a, "hi": b})
    return bands


def write_auto_bands(path: Path, bands: list[dict], x_unit: str) -> None:
    """Write an auto-generated band file (values already in the data unit) with a
    comment inviting the user to edit names/ranges. Never overwrites silently --
    callers only call this when no file exists."""
    doc = {
        "_comment": ("AUTO-GENERATED starter bands from the swept x-axis -- EDIT ME. "
                     "Rename each band and adjust 'lo'/'hi' to your real band edges. "
                     "'unit' is the value unit for lo/hi (here the data's own x unit); "
                     "set it to Hz/kHz/MHz/GHz to enter edges in that unit instead. "
                     "Delete this file to regenerate, or replace it with your own."),
        "_auto_generated": True,
        "unit": x_unit or "",
        "bands": [{"name": b["name"], "lo": b["lo"], "hi": b["hi"]} for b in bands],
    }
    Path(path).write_text(json.dumps(doc, indent=2), encoding="utf-8")


def write_preset_bands(path: Path, preset: str = "sg6311a") -> None:
    """Write the canonical SG6311A carrier-band preset (values in Hz) with a comment inviting
    edits. Marked `_preset` (not `_auto_generated`) so it loads as the user's choice and is
    never re-generated. Used as the default for swept-RF-carrier x-axes."""
    doc = {
        "_comment": ("SG6311A carrier-frequency bands (DAC/Low/Mid/High) -- the default for a "
                     "swept RF carrier x-axis. EDIT to rename/re-range if your test differs. "
                     "'unit' is Hz. Delete to let auto-generation take over."),
        "_preset": preset,
        "unit": "Hz",
        "bands": [{"name": b["name"], "lo": b["lo"], "hi": b["hi"]} for b in SG6311A_BANDS_HZ],
    }
    Path(path).write_text(json.dumps(doc, indent=2), encoding="utf-8")


def _is_offset_axis(x_label) -> bool:
    return "offset" in str(x_label or "").lower()


def _unedited_starter(path) -> bool:
    """True for a band file this tool auto-generated and nobody has touched: flagged _auto_generated AND every band still
    has the starter's own name ("Band 3 (10000000-15000000 Hz)"). A renamed or re-ranged band means a person wrote it."""
    try:
        d = json.loads(Path(path).read_text(encoding="utf-8"))
    except Exception:
        return False
    names = [str(b.get("name", "")) for b in (d.get("bands") or []) if isinstance(b, dict)]
    return bool(d.get("_auto_generated")) and bool(names) and all(re.match(r"^Band \d+ \(", n) for n in names)


def find_or_create_bands(freqs, x_unit, search_dirs, allow_create=True, target=4, x_label=""):
    """Resolve the named bands for a dataset.

    1. Look for an existing band file (BAND_FILENAMES) in each of `search_dirs`.
    2. If none and `allow_create`: for a swept-RF-*carrier* x-axis (`is_rf_carrier`) write the
       canonical SG6311A carrier preset (the DEFAULT for carrier sweeps, David 2026-09-24);
       an OFFSET axis (phase noise) gets NO bands; any other sweep gets a data-derived log/linear starter.

    Returns (bands_in_data_units, path_or_None, created_bool). `bands` is [] when the data has
    no usable swept x and nothing could be created.
    """
    dirs = [Path(d) for d in search_dirs if d]
    for d in dirs:
        for fn in BAND_FILENAMES:
            p = d / fn
            if p.exists():
                if _is_offset_axis(x_label) and _unedited_starter(p):
                    # an auto-generated even split of an OFFSET axis (made by an earlier version) means nothing -- no bands
                    return [], None, False
                return load_bands_file(p, x_unit), p, False
    if not allow_create or not dirs:
        return [], None, False
    if _is_offset_axis(x_label):
        # A phase-noise / offset sweep has no instrument bands: the SG6311A carrier bands belong to the RF carrier (a condition,
        # e.g. Center Frequency), and an even split of an offset axis is meaningless. A band file a person writes still loads.
        return [], None, False
    out = dirs[0] / "padb_viewer_bands.json"
    if is_rf_carrier(freqs, x_unit, x_label):
        # Swept RF carrier -> canonical SG6311A bands are the default.
        try:
            write_preset_bands(out, "sg6311a")
        except OSError:
            return _clean_bands(SG6311A_BANDS_HZ, unit_scale("hz", x_unit)), None, True
        return load_bands_file(out, x_unit), out, True
    bands = auto_bands(freqs, x_unit, target=target)
    if not bands:
        return [], None, False
    try:
        write_auto_bands(out, bands, x_unit)
    except OSError:
        return bands, None, True   # still usable in-memory even if the write failed
    return bands, out, True
