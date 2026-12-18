"""gate_ledger -- remember WHAT was tested, so "the gate was green" can be checked against what is being shipped.

Every gate step (`qa_selfcheck --record`, `known_good`) writes one entry to qa/.gate_ledger.json (git-ignored, per clone):
    kind     'selfcheck-fast' | 'selfcheck-full' | 'known_good'
    verdict  'GREEN' | 'AMBER' | 'RED'
    head     the commit the tree was on,  tree = a fingerprint of the exact working-tree content (see `fingerprint`)
    at       when (epoch seconds), detail = a small dict (counts, suites run, ...)
`qa/ship_check.py` then answers "is the tree I am about to commit the tree that passed?" -- an edit made after the gate ran changes the
fingerprint, so a stale green cannot be shipped by accident.  Only the latest entry per kind is kept, plus a short history.
"""
from __future__ import annotations

import hashlib
import json
import os
import subprocess
import time
from pathlib import Path

QA = Path(__file__).resolve().parent
HERE = QA.parent
HISTORY_MAX = 60


def ledger_path() -> Path:
    return Path(os.environ.get("PADB_GATE_LEDGER") or (QA / ".gate_ledger.json"))


def _git(*args, cwd=None) -> str:
    r = subprocess.run(["git", *args], cwd=str(cwd or HERE), capture_output=True)
    return r.stdout.decode("utf-8", "replace") if r.returncode == 0 else ""


def fingerprint(cwd=None) -> dict:
    """{'head': commit, 'tree': sha256 hex, 'dirty': bool}: HEAD plus every tracked change (`git diff HEAD`, binary-safe) plus the
    path and content of every untracked, non-ignored file.  Two trees with the same fingerprint have the same committed-to-be content."""
    root = Path(cwd) if cwd else HERE
    head = _git("rev-parse", "HEAD", cwd=root).strip()
    h = hashlib.sha256()
    diff = subprocess.run(["git", "diff", "HEAD", "--binary"], cwd=str(root), capture_output=True).stdout
    h.update(diff)
    untracked = sorted(p for p in _git("ls-files", "-o", "--exclude-standard", cwd=root).splitlines() if p.strip())
    for rel in untracked:
        h.update(b"\0U:" + rel.encode("utf-8"))
        try:
            h.update((root / rel).read_bytes())
        except OSError:
            h.update(b"<unreadable>")
    return {"head": head, "tree": h.hexdigest(), "dirty": bool(diff or untracked)}


def _load() -> dict:
    try:
        d = json.loads(ledger_path().read_text(encoding="utf-8"))
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def record(kind: str, verdict: str, detail: dict | None = None, cwd=None) -> dict:
    fp = fingerprint(cwd)
    entry = {"kind": kind, "verdict": verdict, "head": fp["head"], "tree": fp["tree"], "dirty": fp["dirty"],
             "at": time.time(), "detail": detail or {}}
    d = _load()
    d.setdefault("latest", {})[kind] = entry
    hist = d.setdefault("history", [])
    hist.append(entry)
    del hist[:-HISTORY_MAX]
    p = ledger_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(d, indent=1), encoding="utf-8")
    os.replace(tmp, p)
    return entry


def latest(kind: str) -> dict | None:
    e = _load().get("latest", {}).get(kind)
    return e if isinstance(e, dict) and "verdict" in e else None


def commits_since(head: str, cwd=None) -> int | None:
    """How many commits HEAD is ahead of `head` (None if `head` is not an ancestor / unknown)."""
    out = _git("rev-list", "--count", "%s..HEAD" % head, cwd=cwd).strip()
    return int(out) if out.isdigit() else None
