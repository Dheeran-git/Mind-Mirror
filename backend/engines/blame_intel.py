"""Historical blame intelligence — tracks authors, repos, and vuln patterns."""
from __future__ import annotations

import json
import threading
from datetime import datetime, timedelta
from pathlib import Path

_LOCK = threading.RLock()


def _load(path: Path) -> dict:
    if not path.exists():
        return {"entries": []}
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return {"entries": []}


def _save(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2), encoding="utf-8")


def _weight(occurrences: int) -> int:
    if occurrences >= 3:
        return 12
    if occurrences == 2:
        return 8
    if occurrences == 1:
        return 4
    return 0


def lookup(path: Path, author: str, vuln_type: str) -> dict:
    with _LOCK:
        data = _load(path)
        entries = data.get("entries", [])
        cutoff = datetime.utcnow() - timedelta(days=30)
        # Count exact author+vuln_type matches in the last 30 days
        recent = [
            e
            for e in entries
            if e.get("author") == author
            and _matches_type(e.get("vuln_type", ""), vuln_type)
            and _ts(e.get("ts")) >= cutoff
        ]
        history = [
            {
                "timestamp": e.get("ts"),
                "action": e.get("action"),
                "vuln_type": e.get("vuln_type"),
                "branch": e.get("branch"),
            }
            for e in entries
            if e.get("author") == author
        ][-6:]
        occurrences = len(recent)
        return {
            "occurrences": occurrences,
            "weight": _weight(occurrences),
            "pattern": vuln_type,
            "history": history,
        }


def record(
    path: Path, author: str, branch: str, vuln_type: str, action: str
) -> None:
    with _LOCK:
        data = _load(path)
        entries = data.get("entries", [])
        entries.append(
            {
                "ts": datetime.utcnow().isoformat(),
                "author": author,
                "branch": branch,
                "vuln_type": vuln_type,
                "action": action,
            }
        )
        data["entries"] = entries[-500:]
        _save(path, data)


# Demo history written on first run, so author history has something to show
# before any real push has been analysed. Each row: (author, days ago, branch,
# scanner rule whose title is the finding, action taken). Days are counted
# back from the moment of seeding, so the entries meant to count fall inside
# the 30-day window and the older ones show as history without adding weight.
_SEED_ROWS: tuple[tuple[str, int, str, str, str], ...] = (
    ("junior_dev", 21, "main", "SECRET_AWS", "BLOCK_BUILD"),
    ("junior_dev", 12, "main", "SECRET_AWS", "BLOCK_BUILD"),
    ("junior_dev", 5, "hotfix/config", "SECRET_AWS", "BLOCK_BUILD"),
    ("dev_team", 16, "feature/cleanup", "WEAK_HASH", "SUGGEST_FIX"),
    ("dev_team", 9, "hotfix/import", "UNSAFE_EXEC_BARE", "BLOCK_BUILD"),
    ("senior_dev", 64, "feature/profile", "SQL_INJECTION_CONCAT", "SUGGEST_FIX"),
    ("senior_dev", 41, "feature/search", "OPEN_REDIRECT", "SUGGEST_FIX"),
    ("maya_chen", 14, "feature/api-v2", "CORS_WILDCARD", "SUGGEST_FIX"),
    ("priya_r", 7, "feature/onboard", "DEBUG_FLAG", "ALERT_TEAM"),
)


def seed_entries(now: datetime | None = None) -> list[dict]:
    """The demo history, dated relative to `now`."""
    from . import risk_engine  # here, not at import: only seeding needs the rule titles

    titles = {rule[0]: rule[1] for rule in risk_engine._RULES}
    now = now or datetime.utcnow()
    rows = sorted(_SEED_ROWS, key=lambda r: -r[1])  # oldest first, like a real log
    return [
        {
            "ts": (now - timedelta(days=days, hours=3)).isoformat(),
            "author": author,
            "branch": branch,
            "vuln_type": titles.get(rule_id, rule_id),
            "action": action,
            "seed": True,
        }
        for author, days, branch, rule_id, action in rows
    ]


def seed(path: Path) -> None:
    """Replace the blame log with the demo history."""
    with _LOCK:
        _save(path, {"entries": seed_entries()})


def all_authors(path: Path) -> list[dict]:
    with _LOCK:
        data = _load(path)
        entries = data.get("entries", [])
        by_author: dict[str, dict] = {}
        cutoff = datetime.utcnow() - timedelta(days=30)
        for e in entries:
            if _ts(e.get("ts")) < cutoff:
                continue
            author = e.get("author", "unknown")
            bucket = by_author.setdefault(
                author, {"author": author, "patterns": {}, "occurrences": 0}
            )
            vt = e.get("vuln_type", "unknown")
            bucket["patterns"][vt] = bucket["patterns"].get(vt, 0) + 1
            bucket["occurrences"] += 1
        out: list[dict] = []
        for v in by_author.values():
            top_pattern = max(v["patterns"].items(), key=lambda kv: kv[1])[0] if v["patterns"] else ""
            out.append(
                {
                    "author": v["author"],
                    "pattern": top_pattern,
                    "occurrences": v["occurrences"],
                    "weight": _weight(max(v["patterns"].values()) if v["patterns"] else 0),
                }
            )
        return sorted(out, key=lambda r: r["occurrences"], reverse=True)


def _ts(v) -> datetime:
    if not v:
        return datetime.min
    try:
        return datetime.fromisoformat(v.replace("Z", ""))
    except Exception:
        return datetime.min


def _matches_type(stored: str, query: str) -> bool:
    s = (stored or "").lower()
    q = (query or "").lower()
    if not s or not q:
        return False
    if s == q:
        return True
    tokens = [t for t in q.split() if len(t) > 3]
    return any(t in s for t in tokens) or any(t in q for t in s.split() if len(t) > 3)
