"""
memory.py: the ONLY module that writes, and it writes to memory/ and nowhere else.

Step 2 adds goals: memory/goals.md (your goals, editable by hand) and
memory/goals-progress.json (which tick-box goals are done, per day/week/month).
Step 5 adds one-file-per-fact memories, and forget(), which moves a memory to
memory/forgotten/ (recoverable by hand) instead of deleting it.
"""
from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path

import data

GOALS_TEMPLATE = """# Goals

Edit freely. One goal per line under each heading.
- A goal with {metric} is tracked automatically; the first number is the target.
  Metrics: {calls} {interested} {new_leads} {hot} {clients} {mrr}
- A goal starting with [ ] is a tick-box you check off in JARVIS.
  Tick-boxes reset at the start of each day / week / month.

## Daily
- 60 calls {calls}
- 3 interested leads {interested}
- [ ] Clear today's follow-ups

## Weekly
- 300 calls {calls}
- 12 interested leads {interested}
- [ ] Catch-up with Prabh

## Monthly
- 40 paying clients {clients}
- $6,000 MRR {mrr}
- [ ] Agree final pricing with Prabh
- [ ] First ads client signed
"""


def _safe(p: Path) -> Path:
    """Refuse any path that is not inside the memory directory."""
    root = data.memory_dir().resolve()
    p = p.resolve()
    if root != p and root not in p.parents:
        raise PermissionError(f"memory.py only writes inside {root}")
    return p


def _write(p: Path, text: str) -> None:
    p = _safe(p)
    p.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=p.parent, prefix=".tmp-")
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write(text)
    os.replace(tmp, p)   # atomic: a crash never leaves a half-written file


def goals_file() -> Path:
    p = data.memory_dir() / "goals.md"
    if not p.exists():
        _write(p, GOALS_TEMPLATE)
    return p


def read_goals() -> str:
    return goals_file().read_text(encoding="utf-8")


def _progress_file() -> Path:
    return data.memory_dir() / "goals-progress.json"


def goal_progress() -> dict:
    p = _progress_file()
    if not p.exists():
        return {}
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except ValueError:
        return {}


def set_goal_done(period_key: str, goal_id: str, done: bool) -> dict:
    prog = goal_progress()
    ids = set(prog.get(period_key, []))
    ids.add(goal_id) if done else ids.discard(goal_id)
    prog[period_key] = sorted(ids)
    _write(_progress_file(), json.dumps(prog, indent=1))
    return prog


# ── facts: one dated file per fact ───────────────────────────────────────────
def _slug(s: str, n: int = 48) -> str:
    import re
    s = re.sub(r"[^a-z0-9]+", "-", s.lower()).strip("-")
    return (s[:n].rsplit("-", 1)[0] if len(s) > n else s) or "note"


def remember(fact: str) -> Path:
    """Write one fact to memory/<date>-<slug>.md. Returns the path. Never overwrites."""
    fact = " ".join(fact.split()).strip()
    if not fact:
        raise ValueError("nothing to remember")
    day = data.today().isoformat()
    base = data.memory_dir() / f"{day}-{_slug(fact)}"
    p, k = base.with_suffix(".md"), 2
    while p.exists():
        p = base.with_name(f"{base.name}-{k}").with_suffix(".md")
        k += 1
    _write(p, f"---\ntype: memory\ndate: {day}\n---\n\n{fact}\n")
    return p


def memories() -> list[dict]:
    """Saved facts, oldest first: {file, date, text, path}. Read-only."""
    out = []
    d = data.memory_dir()
    if not d.exists():
        return out
    for p in sorted(d.glob("????-??-??-*.md")):
        body = p.read_text(encoding="utf-8").split("---", 2)[-1].strip()
        out.append({"file": p.name, "date": p.name[:10], "text": body, "path": str(p)})
    return out


def forget(name: str) -> Path:
    """Move memory/<name> to memory/forgotten/<name>. Never deletes. Returns the new path."""
    src = _safe(data.memory_dir() / Path(name).name)
    if not src.is_file() or not src.name[:4].isdigit():
        raise FileNotFoundError(name)
    dst_dir = _safe(data.memory_dir() / "forgotten")
    dst_dir.mkdir(parents=True, exist_ok=True)
    dst = _safe(dst_dir / src.name)
    os.replace(src, dst)
    return dst


# ── goals: change one target, say exactly what changed ───────────────────────
def set_goal(period: str, metric: str, target: float, label: str) -> tuple[str | None, str]:
    """Set the target of the {metric} goal under ## Daily/Weekly/Monthly.
    Returns (old line or None if added, new line)."""
    import re
    head = {"day": "Daily", "week": "Weekly", "month": "Monthly"}[period]
    lines = read_goals().splitlines()
    money = metric == "mrr"
    tgt = f"${target:,.0f}" if money else f"{target:,.0f}"
    sec = next((i for i, l in enumerate(lines) if re.match(rf"^\s*##\s+{head}\b", l, re.I)), None)
    if sec is None:
        lines += ["", f"## {head}"]
        sec = len(lines) - 1
    end = next((i for i in range(sec + 1, len(lines)) if lines[i].lstrip().startswith("## ")), len(lines))
    for i in range(sec + 1, end):
        if "{" + metric + "}" in lines[i]:
            old = lines[i]
            lines[i] = re.sub(r"\$?\d[\d,]*(?:\.\d+)?k?", tgt, old, count=1)
            _write(goals_file(), "\n".join(lines) + "\n")
            return old.strip(), lines[i].strip()
    new = f"- {tgt} {label} {{{metric}}}"
    ins = end
    while ins > sec + 1 and not lines[ins - 1].strip():
        ins -= 1
    lines.insert(ins, new)
    _write(goals_file(), "\n".join(lines) + "\n")
    return None, new
