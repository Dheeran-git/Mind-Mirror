"""Checks that need the real services. CI runs them where both are reachable.

1. The dependency lookup against the live OSV.dev database, on this
   repository's own manifests and on a package with well-known advisories.
2. The GitHub read path the app uses for a repository scan, a commit analysis
   and the deployments list, against this repository, with the token the CI
   job is given (read-only).

Prints one "[ ok]" / "[FAIL]" line per check and exits non-zero on a failure.
"""
from __future__ import annotations

import asyncio
import logging
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

logging.disable(logging.WARNING)

from backend.engines import github as github_engine  # noqa: E402
from backend.engines import github_visualize, sca  # noqa: E402

failed = 0


def say(ok: bool, what: str) -> None:
    global failed
    failed += not ok
    print(f"  [{'  ok' if ok else 'FAIL'}] {what}", flush=True)


async def check_osv() -> None:
    probe = [{"name": "lodash", "version": "4.17.15", "ecosystem": "npm", "source": "probe"}]
    out = await sca.scan(probe)
    ids = {v["id"] for v in out["vulnerabilities"]} | {a for v in out["vulnerabilities"] for a in v["aliases"]}
    say(out["online"] and "CVE-2021-23337" in ids,
        f"OSV.dev live: lodash 4.17.15 has {len(out['vulnerabilities'])} advisories "
        f"({out['took_ms']} ms){'' if out['online'] else ' - NOT live: ' + str(out.get('error'))}")

    manifests = {}
    for name in ("backend/requirements.txt", "frontend/package.json", "package.json"):
        path = ROOT / name
        if path.is_file():
            manifests[name] = path.read_text(encoding="utf-8")
    sbom = github_visualize.extract_sbom(manifests)
    out = await sca.scan(sbom)
    say(out["online"],
        f"OSV.dev live on this repository's manifests: {out['packages_checked']} packages checked, "
        f"{out['vulnerable_packages']} with advisories, {len(out['vulnerabilities'])} advisories, {out['took_ms']} ms")


async def check_github() -> None:
    token = os.getenv("GITHUB_TOKEN", "").strip()
    slug = os.getenv("GITHUB_REPOSITORY", "").strip()
    if not token or "/" not in slug:
        print("  [warn] GitHub read path skipped: no GITHUB_TOKEN / GITHUB_REPOSITORY in the environment")
        return
    owner, repo = slug.split("/", 1)
    try:
        viz = await github_visualize.visualize_repo(token, owner, repo)
        say(viz["scanned_files"] > 20 and len(viz["edges"]) > 20,
            f"Repository scan through the real GitHub API: {viz['scanned_files']} of {viz['total_files']} files, "
            f"{len(viz['edges'])} import edges, severities {viz['summary']}")
        quality = (viz.get("quality") or {}).get("summary") or {}
        dep = viz.get("sca") or {}
        say(bool(quality) and bool(dep),
            f"Scan carries code quality (grade {(quality.get('maintainability') or {}).get('grade')}, "
            f"{quality.get('functions')} functions) and dependencies ({dep.get('packages_checked')} packages, "
            f"source: {dep.get('source_label')})")
    except Exception as e:  # noqa: BLE001
        say(False, f"Repository scan raised {type(e).__name__}: {str(e)[:300]}")
    try:
        commit = await github_engine.fetch_latest_commit_changes(token, owner, repo)
        readable = [f for f in commit["files"] if f.get("content") is not None]
        say(bool(commit.get("sha")),
            f"Latest commit through the real GitHub API: {commit.get('short_sha')} on {commit.get('branch')}, "
            f"{len(commit['files'])} files listed, {len(readable)} with content")
    except Exception as e:  # noqa: BLE001
        say(False, f"Commit fetch raised {type(e).__name__}: {str(e)[:300]}")
    try:
        deployments = await github_engine.fetch_deployments(token, owner, repo)
        say(isinstance(deployments, list), f"Deployments list through the real GitHub API: {len(deployments)} entries")
    except Exception as e:  # noqa: BLE001
        say(False, f"Deployments fetch raised {type(e).__name__}: {str(e)[:300]}")


async def main() -> int:
    print(f"Live checks ({sys.platform}, Python {sys.version.split()[0]})")
    await check_osv()
    await check_github()
    print(f"RESULT {'failed' if failed else 'passed'}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
