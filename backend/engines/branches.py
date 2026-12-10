"""Classify a git branch name: production line, release/hotfix line, or feature work.

Every engine that treats production branches differently (the RL agent's
state, the arbiter, the LLM simulator) asks this module, so they can never
disagree about what "main" means.

Matching is on whole words of the branch name, not substrings: a branch
called `feature/maintenance` is not `main`, and `feature/search` is not a
release candidate just because it contains the letters "rc".
"""
from __future__ import annotations

import re

MAIN = "main"
RELEASE = "release"
FEATURE = "feature"

_MAIN_WORDS = {"main", "master", "trunk", "prod", "production", "live"}
_RELEASE_WORDS = {"hotfix", "hotfixes", "release", "releases", "rel", "rc", "stable"}
_RC_RX = re.compile(r"^rc\d+$")


def _words(branch: str) -> list[str]:
    return [w for w in re.split(r"[^a-z0-9]+", (branch or "").lower()) if w]


def branch_kind(branch: str) -> str:
    """Return MAIN, RELEASE or FEATURE for a branch name."""
    words = _words(branch)
    if any(w in _MAIN_WORDS for w in words):
        return MAIN
    if any(w in _RELEASE_WORDS or _RC_RX.match(w) for w in words):
        return RELEASE
    return FEATURE


def is_main(branch: str) -> bool:
    return branch_kind(branch) == MAIN


def is_release(branch: str) -> bool:
    return branch_kind(branch) == RELEASE
