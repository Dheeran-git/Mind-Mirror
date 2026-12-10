"""Files written on Windows (CR LF line endings, a byte-order mark at the top)
must be analysed exactly like the same file written anywhere else."""
from __future__ import annotations

import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from backend.engines import ast_parser, blast_radius, code_quality, py_scan, risk_engine
from backend.engines.source_text import normalize_source
from backend.main import app

ROOT = Path(__file__).resolve().parents[2]
SCENARIOS = json.loads(
    (ROOT / "backend" / "data" / "scenarios.json").read_text(encoding="utf-8")
)["scenarios"]

PY = '''import os
from flask import request

def run():
    """Runs a command."""
    name = request.args["name"]
    if name:
        os.system("convert " + name)
    return eval(request.args["expr"])
'''
JS = '''const express = require("express");
// handler
function show(req, res) {
  if (req.query.q) {
    document.getElementById("out").innerHTML = req.query.q;
  }
  return eval(req.body.code);
}
'''

VARIANTS = {
    "crlf": lambda c: c.replace("\n", "\r\n"),
    "bom": lambda c: "﻿" + c,
    "bom+crlf": lambda c: "﻿" + c.replace("\n", "\r\n"),
    "old-mac-cr": lambda c: c.replace("\n", "\r"),
}


def test_normalize_source_strips_the_mark_and_unifies_line_endings():
    assert normalize_source("﻿a = 1\r\nb = 2\rc = 3\n") == "a = 1\nb = 2\nc = 3\n"
    assert normalize_source("") == ""
    assert normalize_source("x = '﻿'\n") == "x = '﻿'\n"      # only a leading mark goes
    same = "a = 1\nb = 2\n"
    assert normalize_source(same) is same                              # untouched text is not copied


def _report(code: str, name: str, lang: str) -> dict:
    rr = risk_engine.scan(code)
    d = rr.to_dict()
    graph = ast_parser.build_graph(code, rr)
    quality = code_quality.analyze_file(name, lang, code)
    return {
        "risk": (d["risk_score"], d["severity"], d["vuln_type"], d["exposed_secrets"]),
        "findings": [(v["line"], v["category"], v["severity"], v["evidence"]) for v in d["vulnerabilities"]],
        "graph": ([(n["id"], n.get("kind"), n.get("risk")) for n in graph["nodes"]], len(graph["edges"])),
        "blast": blast_radius.calculate(code, d["exposed_secrets"], d["severity"]),
        "quality": (quality["exact"], quality["loc"], quality["sloc"], quality["comment_lines"],
                    [(f["name"], f["line"], f["complexity"], f["length"]) for f in quality["functions"]],
                    [(a["id"], a["line"]) for a in quality["antipatterns"]]),
    }


SAMPLES = [(s["id"], s["code"], "x.py", "python") for s in SCENARIOS] + [
    ("python-sample", PY, "app.py", "python"),
    ("javascript-sample", JS, "app.js", "javascript"),
]


@pytest.mark.parametrize("variant", sorted(VARIANTS))
@pytest.mark.parametrize("sample", SAMPLES, ids=[s[0] for s in SAMPLES])
def test_windows_line_endings_and_marks_do_not_change_any_result(sample, variant):
    _id, code, name, lang = sample
    assert _report(VARIANTS[variant](code), name, lang) == _report(code, name, lang)


def test_a_python_file_with_a_byte_order_mark_still_gets_the_syntax_tree_checks():
    assert py_scan.parse("﻿" + PY) is not None
    quality = code_quality.analyze_file("app.py", "python", "﻿" + PY.replace("\n", "\r\n"))
    assert quality["exact"] is True                      # measured from the syntax tree, not estimated


def test_evidence_lines_carry_no_stray_carriage_return():
    rr = risk_engine.scan(PY.replace("\n", "\r\n"))
    assert rr.findings
    assert all("\r" not in f.evidence for f in rr.findings)


def test_the_api_gives_the_same_answer_for_a_windows_file():
    client = TestClient(app)
    body = {"author": "eol_tester", "branch": "feature/eol", "deadline": None}
    plain = client.post("/api/analyze", json={**body, "code": PY}).json()
    windows = client.post("/api/analyze", json={**body, "author": "eol_tester_2",
                                                "code": "﻿" + PY.replace("\n", "\r\n")}).json()
    assert windows["final_action"] == plain["final_action"]
    assert windows["risk"]["risk_score"] == plain["risk"]["risk_score"]
    assert [v["line"] for v in windows["risk"]["vulnerabilities"]] == [v["line"] for v in plain["risk"]["vulnerabilities"]]
