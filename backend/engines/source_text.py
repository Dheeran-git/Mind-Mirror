"""One way of reading source text, shared by every analyser.

Files written on Windows often start with a byte-order mark and end their
lines with CR LF. Left in, the mark stops a Python file from parsing (so the
syntax-tree checks silently give way to the cruder text rules) and the stray
carriage returns end up inside evidence lines. The analysers therefore all
look at the same normalised text. Line numbers are unchanged by it.
"""
from __future__ import annotations

BOM = "﻿"


def normalize_source(code: str) -> str:
    """`code` without a leading byte-order mark and with Unix line endings."""
    if not code:
        return code
    if code[0] == BOM:
        code = code[1:]
    if "\r" in code:
        code = code.replace("\r\n", "\n").replace("\r", "\n")
    return code
