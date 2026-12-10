"""One clock for the whole backend.

Timestamps are stored and compared as naive UTC datetimes (the JSON state
files and the API both use that form), so this returns UTC "now" without a
timezone attached.
"""
from __future__ import annotations

from datetime import datetime, timezone


def utcnow() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)
