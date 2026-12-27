"""padb_refdata -- the per-user REFERENCE DATA registry: which real datasets the gate and the audits compare against.

The Bulleit gate (qa/known_good.py) and the master audit (qa/master_audit.py) need real datasets, but the ones that exist depend on whose
machine this is.  Instead of paths baked into the repository, each user registers their own: a small JSON file beside padb_config.json
(`padb_reference_data.json`; env `PADB_REFDATA_PATH` points it elsewhere, for tests).  Nothing in it is required: with no registry the
gate and the audit behave exactly as before (known_good.json, the built-in Harmonics path).

An entry:  {"name": "harm", "kind": "job" | "parquet" | "csv", "path": "<absolute, or a job file name in the data folder>",
            "family": "free text, e.g. Bulleit harmonics", "roles": ["gate", "audit"], "note": ""}
  gate   -> a job (pages compared byte for byte) or a padbloader parquet (conversion compared), see known_good.py
  audit  -> a data set the master audit builds pages from (a CSV, or a job whose data file is a CSV / PADB-style parquet)

`facts()` describes a dataset (rows, serials, temperatures, limits, DUTs per cell) and says what it can and cannot prove -- e.g. a set
with ONE DUT per cell cannot verify standard deviation or quartiles.  `recommend()` ranks candidates by how much of the audit they
exercise.  Analysis layer: this module does not import the extraction-side padb_config (qa_separation).
"""
from __future__ import annotations

import json
import os
import re
from pathlib import Path

import padb_settings

KINDS = ("job", "parquet", "csv")
ROLES = ("gate", "audit")
_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,47}$")
SAMPLE_ROWS = 500_000


def registry_path() -> Path:
    if os.environ.get("PADB_REFDATA_PATH"):
        return Path(os.environ["PADB_REFDATA_PATH"])
    return padb_settings.CONFIG_PATH.parent / "padb_reference_data.json"


def data_dir() -> Path | None:
    v = padb_settings.read_value("data_dir")
    return Path(v) if v else None


def load() -> tuple[list[dict], str]:
    """(entries, problem).  A missing file is an empty registry with no problem; an unreadable one is empty WITH a problem text."""
    p = registry_path()
    if not p.exists():
        return [], ""
    try:
        d = json.loads(p.read_text(encoding="utf-8"))
        ents = d.get("datasets") if isinstance(d, dict) else None
        if not isinstance(ents, list):
            return [], "%s has no 'datasets' list" % p.name
        return [e for e in ents if isinstance(e, dict)], ""
    except (OSError, ValueError) as exc:
        return [], "%s unreadable: %s" % (p.name, exc)


def save(entries: list[dict]) -> Path:
    p = registry_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_name(p.name + ".tmp")
    tmp.write_text(json.dumps({"version": 1, "datasets": entries}, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    padb_settings.replace_file(tmp, p)
    return p


def check_entry(e: dict) -> str:
    """'' when an entry is well-formed, else why not (the file's existence is facts()' business, not this one's)."""
    name = e.get("name")
    if not isinstance(name, str) or not _NAME_RE.match(name):
        return "name must be 1-48 letters, digits, '_', '.', '-' and start with a letter or digit"
    if e.get("kind") not in KINDS:
        return "kind must be one of %s" % ", ".join(KINDS)
    roles = e.get("roles")
    if not isinstance(roles, list) or not roles or any(r not in ROLES for r in roles):
        return "roles must be a non-empty list drawn from %s" % ", ".join(ROLES)
    if not isinstance(e.get("path"), str) or not e["path"].strip():
        return "path is required"
    if "gate" in roles and e["kind"] == "csv":
        return "a csv cannot be a gate dataset (the gate compares jobs and padbloader parquets)"
    return ""


def add(entry: dict) -> tuple[bool, str]:
    """Add or replace (by name).  (ok, why)."""
    e = {"name": entry.get("name"), "kind": entry.get("kind"), "path": str(entry.get("path", "")).strip(),
         "family": str(entry.get("family", "") or ""), "roles": list(entry.get("roles") or []), "note": str(entry.get("note", "") or "")}
    why = check_entry(e)
    if why:
        return False, why
    ents, bad = load()
    if bad and registry_path().exists():
        return False, "the registry file is unreadable (%s); fix or remove it first" % bad
    ents = [x for x in ents if x.get("name") != e["name"]] + [e]
    save(ents)
    return True, ""


def remove(name: str) -> bool:
    ents, _bad = load()
    keep = [x for x in ents if x.get("name") != name]
    if len(keep) == len(ents):
        return False
    save(keep)
    return True


def resolve_path(e: dict) -> Path:
    """Absolute path of an entry; a bare job file name is looked up in the data folder."""
    p = Path(e["path"])
    if p.is_absolute() or e.get("kind") != "job":
        return p
    dd = data_dir()
    return (dd / p) if dd else p


def _job_data_path(jp: Path) -> tuple[Path | None, str]:
    try:
        j = json.loads(jp.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError) as exc:
        return None, "job file unreadable: %s" % exc
    for k in ("parquet_path", "csv_path"):
        if j.get(k):
            dp = Path(j[k])
            dp = dp if dp.is_absolute() else (jp.parent / dp).resolve()
            return dp, ""
    return None, "the job names no csv_path / parquet_path, so its data cannot be located"


_SERIAL_KEY = re.compile(r"serial|unit id|dut id|s/n", re.I)


def cell_group(text) -> str:
    """The Group text without its serial-number key: a 'cell' is a condition x frequency, and the DUTs are what is counted in it.
    Fragments split on 2+ spaces; a colon-less fragment is PADB's value padding and belongs to the key before it."""
    out, skipping = [], False
    for frag in re.split(r"\s{2,}", str(text)):
        if ":" in frag:
            skipping = bool(_SERIAL_KEY.search(frag.split(":", 1)[0]))
        if not skipping and frag.strip():
            out.append(frag.strip())
    return "  ".join(out)


def _read_table(p: Path):
    import pandas as pd
    if p.suffix.lower() == ".csv":
        df = pd.read_csv(p, nrows=SAMPLE_ROWS, low_memory=False)
        return df, len(df) >= SAMPLE_ROWS
    import pyarrow.parquet as pq
    f = pq.ParquetFile(p)
    n = f.metadata.num_rows
    df = f.read().to_pandas() if n <= SAMPLE_ROWS else next(f.iter_batches(batch_size=SAMPLE_ROWS)).to_pandas()
    return df, n > SAMPLE_ROWS


def facts(e: dict) -> dict:
    """What a dataset is, and what it can prove.  Never raises: problems are returned in 'problems' / 'exists'."""
    out = {"name": e.get("name"), "exists": False, "problems": [], "limits_of_proof": []}
    path = resolve_path(e)
    out["resolved_path"] = str(path)
    if not path.exists():
        out["problems"].append("file not found: %s" % path)
        return out
    data = path
    if e.get("kind") == "job":
        data, why = _job_data_path(path)
        if data is None:
            out["problems"].append(why)
            out["exists"] = True
            return out
        if not data.exists():
            out["exists"] = True
            out["problems"].append("the job's data file is missing: %s" % data)
            return out
        out["data_path"] = str(data)
    out["exists"] = True
    out["size_mb"] = round(data.stat().st_size / 1e6, 2)
    try:
        df, sampled = _read_table(data)
    except Exception as exc:  # noqa: BLE001
        out["problems"].append("cannot read the data: %s" % exc)
        return out
    out["sampled"] = bool(sampled)
    out["rows"] = int(len(df))
    cols = list(df.columns)
    if "Group" in cols and "Serial Number" not in cols:
        # the original PADB scatter CSV keeps the serial only inside Group ("Serial Number: US123  Port: RF1 ...")
        ser_s = df["Group"].astype(str).str.extract(r"Serial Number:\s*(\S+)")[0]
        if ser_s.notna().any():
            df["Serial Number"] = ser_s
            cols = list(df.columns)
    if "Serial Number" in cols and "Group" in cols:                  # PADB-style table (scatter CSV or its parquet)
        out["format"] = "padb-style"
        ser, xcol = "Serial Number", next((c for c in cols if "frequency" in c.lower() and c != "Group"), None)
        out["serials"] = int(df[ser].nunique())
        lim = [c for c in cols if c.lower().startswith(("upper limit", "lower limit"))]
        out["has_limits"] = any(df[c].notna().any() for c in lim)
        out["temps"] = int(df["Test Step"].nunique()) if "Test Step" in cols else 1
        out["x_column"] = xcol
        df["_cell"] = df["Group"].map(cell_group)
        keys = ["_cell"] + ([xcol] if xcol else []) + (["Test Step"] if "Test Step" in cols else [])
        out["x_values"] = int(df[xcol].nunique()) if xcol else 0
    elif "serial" in cols and "value" in cols:                       # padbloader long format
        out["format"] = "padbloader"
        out["serials"] = int(df["serial"].nunique())
        out["has_limits"] = bool(any(c in cols and df[c].notna().any() for c in ("limit_upper", "limit_lower")))
        out["temps"] = int(df["step"].nunique()) if "step" in cols else 1
        keys = [c for c in cols if c.startswith("c_") and df[c].notna().any()]
        out["algorithms"] = int(df["algorithm"].nunique()) if "algorithm" in cols else 1
        out["x_values"] = 0
        ser = "serial"
        if "algorithm" in cols:
            keys = ["algorithm"] + keys
    else:
        out["format"] = "unknown"
        out["problems"].append("neither a PADB-style table (Serial Number + Group) nor a padbloader file (serial + value)")
        return out
    per = df.groupby(keys, dropna=False)[ser].nunique() if keys else None
    out["median_duts_per_cell"] = float(per.median()) if per is not None and len(per) else 0.0
    out["max_duts_per_cell"] = int(per.max()) if per is not None and len(per) else 0
    out["cells"] = int(len(per)) if per is not None else 0
    lp = out["limits_of_proof"]
    if out["max_duts_per_cell"] <= 1:
        lp.append("one DUT per cell: standard deviation, quartiles and tolerance intervals cannot be verified on this set (n, mean, min and max can)")
    elif out["median_duts_per_cell"] < 3:
        lp.append("most cells hold fewer than 3 DUTs: spread statistics are only weakly exercised")
    if out["temps"] <= 1:
        lp.append("a single temperature: the temperature-aggregate views (distribution, env_coverage) are not exercised")
    if not out["has_limits"]:
        lp.append("no limits in the data: pass/fail and spec-line checks are not exercised")
    if sampled:
        lp.append("only the first %d rows were read for these facts" % SAMPLE_ROWS)
    return out


def score(f: dict) -> tuple[int, list[str]]:
    """How much of the audit a dataset exercises (higher is better) and the reasons.  Deliberately simple and explainable."""
    if not f.get("exists") or f.get("problems") or f.get("format") in (None, "unknown"):
        return -1, list(f.get("problems") or ["not usable"])
    s, why = 0, []
    m = f.get("median_duts_per_cell", 0)
    if m >= 3:
        s += 3; why.append("median %.0f DUTs per cell (spread statistics verifiable)" % m)
    elif m >= 2:
        s += 1; why.append("median %.0f DUTs per cell" % m)
    else:
        why.append("one DUT per cell")
    if f.get("temps", 1) > 1:
        s += 2; why.append("%d temperatures" % f["temps"])
    if f.get("has_limits"):
        s += 1; why.append("has limits")
    if f.get("serials", 0) >= 5:
        s += 1; why.append("%d serials" % f["serials"])
    if 1_000 <= f.get("rows", 0) <= 2_000_000:
        s += 1; why.append("%d rows (audit-sized)" % f["rows"])
    return s, why


def discover(dirs: list[Path] | None = None, limit: int = 60) -> list[dict]:
    """Candidates on disk that are not registered yet: plot jobs in the data folder whose data resolves, and padbloader/PADB parquets
    in the given folders.  Each carries its facts, score and reasons; best first."""
    have = {str(resolve_path(e)).lower() for e in load()[0]}
    cands: list[dict] = []
    dd = data_dir()
    if dd and dd.is_dir():
        for jp in sorted(dd.glob("*_v2_job.json"))[:400]:
            if str(jp).lower() in have:
                continue
            cands.append({"name": re.sub(r"[^A-Za-z0-9_.-]+", "_", jp.stem.replace("_v2_job", ""))[:48] or "job",
                          "kind": "job", "path": jp.name, "roles": ["gate", "audit"]})
    for d in (dirs or []):
        d = Path(d)
        if d.is_dir():
            for pp in sorted(d.glob("*.parquet"))[:200]:
                if str(pp).lower() in have:
                    continue
                cands.append({"name": re.sub(r"[^A-Za-z0-9_.-]+", "_", pp.stem)[:48], "kind": "parquet", "path": str(pp), "roles": ["gate"]})
    res = []
    for c in cands[:limit]:
        f = facts(c)
        sc, why = score(f)
        res.append({**c, "score": sc, "reasons": why, "facts": f})
    res.sort(key=lambda r: -r["score"])
    return res


def recommend(entries: list[dict] | None = None) -> list[dict]:
    """The registered entries, scored and with what each can and cannot prove -- best first."""
    out = []
    for e in (load()[0] if entries is None else entries):
        f = facts(e)
        sc, why = score(f)
        out.append({**e, "score": sc, "reasons": why, "facts": f})
    out.sort(key=lambda r: -r["score"])
    return out


def gate_overrides(cfg: dict) -> tuple[dict, list[str]]:
    """known_good's config with the registry's 'gate' datasets in place of its built-in lists.  No gate entries -> cfg unchanged.
    A job inside the data folder is given by file name (as known_good.json does), any other by absolute path."""
    ents = [e for e in load()[0] if "gate" in (e.get("roles") or []) and not check_entry(e)]
    if not ents:
        return cfg, []
    new = dict(cfg)
    dd = Path(cfg.get("data_dir") or data_dir() or ".")
    jobs, pqs, notes = [], [], []
    for e in ents:
        p = resolve_path(e)
        if e["kind"] == "job":
            try:
                jobs.append(p.name if p.parent.resolve() == dd.resolve() else str(p))
            except OSError:
                jobs.append(str(p))
        elif e["kind"] == "parquet":
            pqs.append(str(p))
    new["jobs"], new["parquets"] = jobs, pqs
    notes.append("reference registry %s: %d job(s), %d parquet(s)" % (registry_path().name, len(jobs), len(pqs)))
    return new, notes


def audit_entries() -> list[dict]:
    return [e for e in load()[0] if "audit" in (e.get("roles") or []) and not check_entry(e)]
