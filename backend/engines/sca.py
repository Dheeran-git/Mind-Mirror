"""Software composition analysis: which declared dependencies have known
vulnerabilities.

Input is the SBOM the repository scan builds from dependency manifests
(package.json, requirements.txt, go.mod, pom.xml, ...): a list of
{name, version, ecosystem, source}.

Two data sources, tried in this order:

1. OSV.dev (https://osv.dev), the open vulnerability database that backs
   `osv-scanner` and GitHub's advisory data. One batch query for all packages,
   then one request per advisory for the details. Used when it is reachable
   within SCA_TIMEOUT_SEC.
2. The bundled snapshot in advisory_db.py: a curated list of well-known CVEs.
   Used when OSV.dev cannot be reached (offline demo, blocked network), so
   the feature still works, on a smaller list. The result says which source
   answered.

What "version" means here: a manifest declares a range ("^4.17.15",
">=2.19"), not what is installed. Without a lockfile the installed version
is unknown, so a package is checked at the lowest version its declaration
allows. That is the conservative reading: a finding means "this range allows
a vulnerable version". Each finding carries `pinned` to say whether the
manifest named one exact version.
"""
from __future__ import annotations

import asyncio
import logging
import math
import re
import time

import httpx

from .. import config
from .advisory_db import ADVISORIES, SNAPSHOT_DATE

log = logging.getLogger("mindmirror.sca")

# SBOM ecosystem label → OSV ecosystem name.
OSV_ECOSYSTEM: dict[str, str] = {
    "npm": "npm",
    "pypi": "PyPI",
    "go": "Go",
    "maven": "Maven",
    "rubygems": "RubyGems",
    "crates": "crates.io",
    "packagist": "Packagist",
}

_SEVERITY_RANK = {"critical": 4, "high": 3, "medium": 2, "low": 1, "info": 0}
MAX_ADVISORY_LOOKUPS = 200          # detail requests per scan
_CACHE_TTL_SEC = 6 * 3600


# --------------------------------------------------------------------------
# Names and versions
# --------------------------------------------------------------------------

def normalize_name(ecosystem: str, name: str) -> str:
    """Canonical spelling of a package name inside its ecosystem."""
    name = (name or "").strip()
    if ecosystem == "pypi":
        return re.sub(r"[-_.]+", "-", name).lower()   # PEP 503
    if ecosystem in {"npm", "rubygems", "crates", "packagist"}:
        return name.lower()
    return name                                        # go, maven: case-sensitive paths


_PRERELEASE = re.compile(r"(alpha|beta|preview|pre|rc|dev|snapshot|milestone|m\d|a\d|b\d|cr\d)", re.I)


def version_key(version: str) -> tuple:
    """Sort key for a version string. Handles the dotted-number forms these
    ecosystems use, pre-release tags ("2.0-beta9" sorts before "2.0") and
    vendor suffixes ("5.3.18.RELEASE", "32.0.0-jre" count as the release)."""
    v = (version or "").strip().lstrip("vV=").strip()
    m = re.match(r"^(\d+(?:\.\d+)*)(.*)$", v)
    if not m:
        return ((), 1, v.lower())
    nums = [int(x) for x in m.group(1).split(".")]
    while len(nums) > 1 and nums[-1] == 0:
        nums.pop()
    rest = m.group(2).lower()
    is_pre = bool(rest) and rest[0] in "-.abcmrdps_" and bool(_PRERELEASE.search(rest))
    if rest.startswith("+") or not is_pre:
        return (tuple(nums), 1, "")
    return (tuple(nums), 0, rest)


def _in_range(version: str, introduced: str, fixed: str | None) -> bool:
    key = version_key(version)
    if introduced not in ("", "0") and key < version_key(introduced):
        return False
    return fixed is None or key < version_key(fixed)


_VERSION_TOKEN = re.compile(r"\d+(?:\.(?:\d+|[xX*]))*(?:[-+_.][0-9A-Za-z][0-9A-Za-z.\-+_]*)?")
_NOT_A_VERSION = ("workspace:", "file:", "link:", "portal:", "git", "http", "github:", "npm:", "path:")


def declared_version(entry: dict) -> tuple[str | None, bool]:
    """(lowest version the manifest entry allows, whether it is an exact pin).

    Returns (None, False) when the declaration names no usable version
    ("*", "latest", a git URL, a Maven ${property}, an upper bound only)."""
    raw = str(entry.get("version") or "").strip()
    ecosystem = entry.get("ecosystem", "")
    op = entry.get("op")
    if not raw or raw.lower() in {"*", "latest", "x", "next", "any"} or raw.lower().startswith(_NOT_A_VERSION):
        return None, False
    if "${" in raw or "$(" in raw:      # a Maven/Gradle property, resolved elsewhere
        return None, False
    if op in {"<", "<=", "!=", ">"}:
        return None, False
    if op is None and raw.lstrip().startswith("<"):
        lower = re.search(r">=?\s*v?(\d[^\s,|]*)", raw)
        if not lower:
            return None, False
        raw = lower.group(1)
    m = _VERSION_TOKEN.search(raw)
    if not m:
        return None, False
    version = re.sub(r"(\.[xX*])+$", "", m.group(0))

    if ecosystem in {"go", "maven"}:
        pinned = True
    elif op is not None:
        pinned = op in {"==", "==="}
    else:
        bare = raw.lstrip("vV=").strip()
        pinned = bare == m.group(0) and not re.search(r"[\^~<>*|, ]|\.[xX]", raw.lstrip("="))
    return version, pinned


# --------------------------------------------------------------------------
# Bundled snapshot
# --------------------------------------------------------------------------

_INDEX: dict[tuple[str, str], list[dict]] = {}
for _eco, _pkg, _cve, _sev, _summary, _ranges in ADVISORIES:
    _INDEX.setdefault((_eco, normalize_name(_eco, _pkg)), []).append(
        {"id": _cve, "severity": _sev, "summary": _summary, "ranges": _ranges}
    )
_SNAPSHOT_PACKAGES = len(_INDEX)


def _nvd_url(advisory_id: str) -> str:
    return f"https://nvd.nist.gov/vuln/detail/{advisory_id}"


def _fixed_for(version: str, ranges: list[tuple[str, str | None]]) -> str | None:
    for introduced, fixed in ranges:
        if _in_range(version, introduced, fixed):
            return fixed
    return None


def match_offline(ecosystem: str, name: str, version: str) -> list[dict]:
    """Advisories in the bundled snapshot that affect this exact version."""
    out: list[dict] = []
    for adv in _INDEX.get((ecosystem, normalize_name(ecosystem, name)), []):
        if any(_in_range(version, lo, hi) for lo, hi in adv["ranges"]):
            out.append({
                "id": adv["id"],
                "aliases": [],
                "summary": adv["summary"],
                "severity": adv["severity"],
                "fixed_in": _fixed_for(version, adv["ranges"]),
                "url": _nvd_url(adv["id"]),
            })
    return out


_MENTION_RXS = (
    # requirements / comment style: name==1.2.3, name@1.2.3
    re.compile(r"(?<![\w.@/-])(@?[A-Za-z0-9][\w.\-/]*)\s*(?:==|@)\s*v?(\d+(?:\.\d+){1,3})"),
    # package.json style: "name": "^1.2.3"
    re.compile(r"[\"'](@?[A-Za-z0-9][\w.\-/]*)[\"']\s*:\s*[\"'][\^~]?v?(\d+(?:\.\d+){1,3})[\"']"),
)


def find_in_text(code: str) -> list[dict]:
    """Package versions named in a piece of source (a "name==1.2.3" in a
    comment or a requirements line) that the bundled snapshot knows to be
    vulnerable. Offline and instant; used to draw the dependency layer of the
    flow graph for a single snippet."""
    seen: set[tuple[str, str]] = set()
    out: list[dict] = []
    for rx in _MENTION_RXS:
        for m in rx.finditer(code):
            name, version = m.group(1), m.group(2)
            for (ecosystem, pkg) in _INDEX:
                if pkg != normalize_name(ecosystem, name) or (pkg, version) in seen:
                    continue
                hits = match_offline(ecosystem, name, version)
                if hits:
                    seen.add((pkg, version))
                    hits.sort(key=lambda h: -_SEVERITY_RANK.get(h["severity"], 0))
                    out.append({
                        "package": name, "version": version, "ecosystem": ecosystem,
                        "line": code.count("\n", 0, m.start()) + 1,
                        "advisories": hits,
                    })
    return out


# --------------------------------------------------------------------------
# OSV.dev
# --------------------------------------------------------------------------

_CVSS3 = {
    "AV": {"N": 0.85, "A": 0.62, "L": 0.55, "P": 0.2},
    "AC": {"L": 0.77, "H": 0.44},
    "UI": {"N": 0.85, "R": 0.62},
    "CIA": {"H": 0.56, "L": 0.22, "N": 0.0},
    "PR_U": {"N": 0.85, "L": 0.62, "H": 0.27},
    "PR_C": {"N": 0.85, "L": 0.68, "H": 0.5},
}


def cvss3_base_score(vector: str) -> float | None:
    """Base score of a CVSS v3.x vector string, per the FIRST specification."""
    try:
        parts = dict(p.split(":", 1) for p in vector.split("/") if ":" in p)
        if not str(parts.get("CVSS", "")).startswith("3"):
            return None
        changed = parts["S"] == "C"
        c, i, a = (_CVSS3["CIA"][parts[k]] for k in ("C", "I", "A"))
        iss = 1 - (1 - c) * (1 - i) * (1 - a)
        impact = 7.52 * (iss - 0.029) - 3.25 * (iss - 0.02) ** 15 if changed else 6.42 * iss
        pr = _CVSS3["PR_C" if changed else "PR_U"][parts["PR"]]
        exploit = 8.22 * _CVSS3["AV"][parts["AV"]] * _CVSS3["AC"][parts["AC"]] * pr * _CVSS3["UI"][parts["UI"]]
        if impact <= 0:
            return 0.0
        raw = min(1.08 * (impact + exploit), 10) if changed else min(impact + exploit, 10)
        return math.ceil(raw * 10 - 1e-9) / 10
    except (KeyError, ValueError):
        return None


def _severity_from_score(score: float) -> str:
    if score >= 9.0:
        return "critical"
    if score >= 7.0:
        return "high"
    if score >= 4.0:
        return "medium"
    return "low"


def _osv_severity(record: dict) -> str:
    label = str((record.get("database_specific") or {}).get("severity") or "").lower()
    if label in {"critical", "high", "low"}:
        return label
    if label in {"moderate", "medium"}:
        return "medium"
    for sev in record.get("severity") or []:
        if str(sev.get("type", "")).upper().startswith("CVSS_V3"):
            score = cvss3_base_score(str(sev.get("score", "")))
            if score is not None:
                return _severity_from_score(score)
    return "medium"   # published without a usable rating


def _osv_fixed(record: dict, ecosystem: str, name: str, version: str) -> str | None:
    """Smallest fixed release above `version` for this package."""
    want_eco = OSV_ECOSYSTEM.get(ecosystem, ecosystem)
    want_name = normalize_name(ecosystem, name)
    candidates: list[str] = []
    for aff in record.get("affected") or []:
        pkg = aff.get("package") or {}
        if str(pkg.get("ecosystem", "")).split(":")[0] != want_eco:
            continue
        if normalize_name(ecosystem, str(pkg.get("name", ""))) != want_name:
            continue
        for rng in aff.get("ranges") or []:
            if rng.get("type") == "GIT":
                continue
            for event in rng.get("events") or []:
                fixed = event.get("fixed")
                if fixed and version_key(fixed) > version_key(version):
                    candidates.append(str(fixed))
    return min(candidates, key=version_key) if candidates else None


def _display_id(record: dict) -> str:
    for alias in record.get("aliases") or []:
        if str(alias).startswith("CVE-"):
            return str(alias)
    return str(record.get("id", ""))


def _summary_of(record: dict) -> str:
    text = str(record.get("summary") or "").strip()
    if not text:
        text = " ".join(str(record.get("details") or "").split())
        text = re.split(r"(?<=[.!?])\s", text, maxsplit=1)[0]
    text = text or "No description published."
    return text if len(text) <= 180 else text[:179] + "…"


def _collapse_aliases(records: list[dict]) -> list[dict]:
    """OSV can hold several records for one vulnerability (a GHSA entry, a
    PYSEC entry, the CVE itself). Keep one per vulnerability, preferring the
    record that carries a severity rating."""
    groups: list[tuple[set[str], list[dict]]] = []
    for rec in records:
        ids = {str(rec.get("id", ""))} | {str(a) for a in rec.get("aliases") or []}
        merged_ids, merged_recs = set(ids), [rec]
        rest: list[tuple[set[str], list[dict]]] = []
        for gids, grecs in groups:
            if gids & merged_ids:
                merged_ids |= gids
                merged_recs = grecs + merged_recs
            else:
                rest.append((gids, grecs))
        groups = rest + [(merged_ids, merged_recs)]

    def rated(rec: dict) -> int:
        if (rec.get("database_specific") or {}).get("severity"):
            return 2
        return 1 if rec.get("severity") else 0

    out: list[dict] = []
    for ids, recs in groups:
        best = max(recs, key=lambda r: (rated(r), str(r.get("id", "")).startswith("GHSA-")))
        best = dict(best)
        best["aliases"] = sorted(ids - {str(best.get("id", ""))})
        out.append(best)
    return out


_query_cache: dict[tuple[str, str, str], tuple[float, list[str]]] = {}
_record_cache: dict[str, dict] = {}
# Tests swap in an httpx.MockTransport here so the OSV code path runs
# without a network.
_TRANSPORT: httpx.AsyncBaseTransport | None = None


def clear_cache() -> None:
    _query_cache.clear()
    _record_cache.clear()


def _osv_version(ecosystem: str, version: str) -> str:
    return version.lstrip("vV") if ecosystem == "go" else version


async def _osv_lookup(packages: list[dict]) -> tuple[dict[int, list[dict]], bool]:
    """Ask OSV.dev about every package. Returns ({index in `packages`:
    [records]}, truncated). Raises on any network or protocol problem."""
    now = time.time()
    ids_for: dict[int, list[str]] = {}
    to_ask: list[int] = []
    for idx, p in enumerate(packages):
        key = (p["ecosystem"], p["norm"], p["checked_version"])
        hit = _query_cache.get(key)
        if hit and now - hit[0] < _CACHE_TTL_SEC:
            ids_for[idx] = hit[1]
        else:
            to_ask.append(idx)

    timeout = httpx.Timeout(config.SCA_TIMEOUT_SEC, connect=min(4.0, config.SCA_TIMEOUT_SEC))
    async with httpx.AsyncClient(
        base_url=config.OSV_API_URL, timeout=timeout, transport=_TRANSPORT
    ) as client:
        for start in range(0, len(to_ask), 500):
            chunk = to_ask[start : start + 500]
            body = {"queries": [
                {
                    "package": {
                        "name": packages[i]["norm"] if packages[i]["ecosystem"] == "pypi" else packages[i]["name"],
                        "ecosystem": OSV_ECOSYSTEM[packages[i]["ecosystem"]],
                    },
                    "version": _osv_version(packages[i]["ecosystem"], packages[i]["checked_version"]),
                }
                for i in chunk
            ]}
            resp = await client.post("/v1/querybatch", json=body)
            resp.raise_for_status()
            results = resp.json().get("results")
            if not isinstance(results, list) or len(results) != len(chunk):
                raise ValueError("unexpected reply shape from OSV querybatch")
            for i, res in zip(chunk, results):
                ids = [str(v["id"]) for v in (res or {}).get("vulns") or [] if v.get("id")]
                ids_for[i] = ids
                p = packages[i]
                _query_cache[(p["ecosystem"], p["norm"], p["checked_version"])] = (now, ids)

        wanted: list[str] = []
        for ids in ids_for.values():
            for vid in ids:
                if vid not in _record_cache and vid not in wanted:
                    wanted.append(vid)
        truncated = len(wanted) > MAX_ADVISORY_LOOKUPS
        wanted = wanted[:MAX_ADVISORY_LOOKUPS]

        gate = asyncio.Semaphore(10)

        missed = 0

        async def fetch(vid: str) -> None:
            # One advisory that cannot be read must not cost the whole lookup:
            # it is left out, and the report is marked incomplete.
            nonlocal missed
            async with gate:
                try:
                    r = await client.get(f"/v1/vulns/{vid}")
                    r.raise_for_status()
                    data = r.json()
                except (httpx.HTTPError, ValueError):
                    missed += 1
                    return
                if isinstance(data, dict) and data.get("id"):
                    _record_cache[vid] = data

        await asyncio.gather(*[fetch(v) for v in wanted])
        if wanted and missed == len(wanted):
            raise httpx.ConnectError("no advisory details could be read from OSV.dev")
        truncated = truncated or missed > 0

    records_for = {
        idx: [_record_cache[v] for v in ids if v in _record_cache]
        for idx, ids in ids_for.items()
    }
    return records_for, truncated


# --------------------------------------------------------------------------
# Public entry point
# --------------------------------------------------------------------------

def _prepare(sbom: list[dict]) -> tuple[list[dict], int]:
    """Entries that can be checked (known ecosystem, usable version), and the
    count of the ones that cannot."""
    usable: list[dict] = []
    skipped = 0
    seen: set[tuple[str, str, str]] = set()
    for entry in sbom:
        ecosystem = entry.get("ecosystem", "")
        version, pinned = declared_version(entry)
        if ecosystem not in OSV_ECOSYSTEM or not version or not entry.get("name"):
            skipped += 1
            continue
        norm = normalize_name(ecosystem, entry["name"])
        key = (ecosystem, norm, version)
        if key in seen:
            continue
        seen.add(key)
        usable.append({
            "name": entry["name"], "norm": norm, "ecosystem": ecosystem,
            "declared": str(entry.get("version") or ""), "checked_version": version,
            "pinned": pinned, "source": entry.get("source", ""),
        })
    return usable, skipped


def _row(pkg: dict, adv: dict) -> dict:
    return {
        "id": adv["id"],
        "aliases": adv.get("aliases", []),
        "package": pkg["name"],
        "ecosystem": pkg["ecosystem"],
        "version": pkg["checked_version"],
        "declared": pkg["declared"],
        "pinned": pkg["pinned"],
        "source": pkg["source"],
        "summary": adv["summary"],
        "severity": adv["severity"],
        "fixed_in": adv.get("fixed_in"),
        "url": adv["url"],
    }


def _finish(source: str, label: str, rows: list[dict], packages: list[dict], skipped: int,
            total: int, t0: float, *, error: str | None = None, truncated: bool = False) -> dict:
    rows.sort(key=lambda r: (-_SEVERITY_RANK.get(r["severity"], 0), r["package"].lower(), r["id"]))
    by_severity = {s: 0 for s in ("critical", "high", "medium", "low")}
    for r in rows:
        by_severity[r["severity"]] = by_severity.get(r["severity"], 0) + 1
    return {
        "source": source,
        "source_label": label,
        "online": source == "osv.dev",
        "error": error,
        "truncated": truncated,
        "packages_total": total,
        "packages_checked": len(packages),
        "packages_unversioned": skipped,
        "vulnerable_packages": len({(r["ecosystem"], r["package"].lower()) for r in rows}),
        "vulnerabilities": rows,
        "by_severity": by_severity,
        "snapshot": {"date": SNAPSHOT_DATE, "advisories": len(ADVISORIES), "packages": _SNAPSHOT_PACKAGES},
        "took_ms": int((time.perf_counter() - t0) * 1000),
    }


def scan_offline(sbom: list[dict], *, error: str | None = None, t0: float | None = None) -> dict:
    """Check the SBOM against the bundled snapshot only."""
    t0 = t0 if t0 is not None else time.perf_counter()
    packages, skipped = _prepare(sbom)
    rows = [
        _row(p, adv)
        for p in packages
        for adv in match_offline(p["ecosystem"], p["name"], p["checked_version"])
    ]
    label = (
        f"Bundled advisory snapshot ({len(ADVISORIES)} advisories for "
        f"{_SNAPSHOT_PACKAGES} packages, {SNAPSHOT_DATE})"
    )
    return _finish("bundled", label, rows, packages, skipped, len(sbom), t0, error=error)


async def scan(sbom: list[dict]) -> dict:
    """Check the SBOM for known vulnerabilities: OSV.dev when reachable,
    otherwise the bundled snapshot. Never raises."""
    t0 = time.perf_counter()
    if not config.SCA_ONLINE:
        return scan_offline(sbom, error="Live lookups are turned off (SCA_ONLINE=false).", t0=t0)

    packages, skipped = _prepare(sbom)
    if not packages:
        return scan_offline(sbom, t0=t0)   # nothing to look up

    try:
        records_for, truncated = await asyncio.wait_for(
            _osv_lookup(packages), timeout=config.SCA_TIMEOUT_SEC
        )
    except Exception as e:  # noqa: BLE001 - any failure means "use the snapshot"
        if isinstance(e, (asyncio.TimeoutError, httpx.TimeoutException)):
            why = f"OSV.dev did not answer within {config.SCA_TIMEOUT_SEC:g} seconds"
        elif isinstance(e, httpx.HTTPStatusError):
            why = f"OSV.dev answered HTTP {e.response.status_code}"
        elif isinstance(e, httpx.HTTPError):
            why = "OSV.dev could not be reached from this machine"
        else:
            why = f"OSV.dev lookup failed ({type(e).__name__})"
        log.warning("sca: %s (%s); using the bundled snapshot", why, e)
        return scan_offline(sbom, error=why + ".", t0=t0)

    rows: list[dict] = []
    for idx, pkg in enumerate(packages):
        for rec in _collapse_aliases(records_for.get(idx, [])):
            rows.append(_row(pkg, {
                "id": _display_id(rec),
                "aliases": [a for a in [str(rec.get("id", ""))] + list(rec.get("aliases") or [])
                            if a and a != _display_id(rec)],
                "summary": _summary_of(rec),
                "severity": _osv_severity(rec),
                "fixed_in": _osv_fixed(rec, pkg["ecosystem"], pkg["name"], pkg["checked_version"]),
                "url": f"https://osv.dev/vulnerability/{rec.get('id', '')}",
            }))
    return _finish("osv.dev", "OSV.dev live database", rows, packages, skipped, len(sbom), t0,
                   truncated=truncated)
