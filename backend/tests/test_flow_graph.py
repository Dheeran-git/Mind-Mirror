"""The flow graph built from one file: what becomes a node, what is called
dead, and how findings are wired to the code around them."""
from __future__ import annotations

import json
from pathlib import Path

from backend.engines import ast_parser, risk_engine

SCENARIOS = {
    s["id"]: s
    for s in json.loads(
        (Path(__file__).resolve().parent.parent / "data" / "scenarios.json").read_text(encoding="utf-8")
    )["scenarios"]
}


def _graph(code: str) -> dict:
    return ast_parser.build_graph(code, risk_engine.scan(code))


def _names(graph: dict, kind: str | None = None) -> list[str]:
    return [n["name"] for n in graph["nodes"] if kind is None or n["kind"] == kind]


def _edges(graph: dict) -> set[tuple[str, str]]:
    return {(e["source"], e["target"]) for e in graph["edges"]}


FLASK = '''from flask import Flask, request
import pickle, subprocess
app = Flask(__name__)

@app.route("/run")
def run():
    cmd = request.args.get("cmd")
    return subprocess.check_output(cmd, shell=True)

@app.route("/load", methods=["POST"])
def load():
    return pickle.loads(request.data)

def helper(x):
    return x + 1

def delete_user(uid):
    return helper(uid)

def forgotten():
    return 1
'''


def test_every_edge_joins_two_existing_nodes():
    for code in [s["code"] for s in SCENARIOS.values()] + [FLASK, "", "x = 1\n", "def broken(:\n  pass\n"]:
        g = _graph(code)
        ids = [n["id"] for n in g["nodes"]]
        assert len(ids) == len(set(ids))
        assert ids[0] == "entry"
        for e in g["edges"]:
            assert e["source"] in ids and e["target"] in ids
        # nothing floats free: every node but the entry has an incoming edge
        targets = {e["target"] for e in g["edges"]}
        assert {i for i in ids if i not in ("entry", "priv-guest")} <= targets


def test_comment_lines_are_not_operations():
    g = _graph(SCENARIOS["s5-comfortable-window"]["code"])       # line 1 is "# dashboard_query.py"
    assert not any(n["line"] == 1 for n in g["nodes"])
    g = _graph("# cursor.execute(query) would go here\nx = 1\n")
    assert _names(g, "sink") == []


def test_operation_names_are_complete():
    g = _graph(FLASK + "\ndef q(cur, sql):\n    cur.execute(sql)\n    return requests.get('http://x')\n")
    sinks = _names(g, "sink")
    assert any(n.startswith("subprocess.check_output · line") for n in sinks)
    assert not any(n.split(" ·")[0].endswith(".") for n in sinks)        # never "db." or "subprocess."
    assert all(" · line " in n for n in sinks if not n.startswith("Privileged"))


def test_assigning_to_a_name_is_not_an_operation():
    g = _graph("query = 'hello'\nexecute = 3\nfetch = None\n")
    assert _names(g, "sink") == []


def test_decorated_handlers_and_helpers_are_not_dead():
    g = _graph(FLASK)
    assert g["dead_functions"] == ["delete_user", "forgotten"]   # defined, never referenced
    kinds = {n["name"]: n["kind"] for n in g["nodes"]}
    assert kinds["run()"] == "function" and kinds["load()"] == "function"   # routes: the framework calls them
    assert kinds["helper()"] == "function"            # called by delete_user
    assert kinds["forgotten()"] == "dead"


def test_a_library_module_has_no_dead_functions():
    """A file that only defines functions is someone's import, not dead code."""
    for sid in ("s2-sql-injection", "s3-obfuscated-exec", "s4-tight-deadline"):
        assert _graph(SCENARIOS[sid]["code"])["dead_functions"] == []


def test_a_package_function_is_not_a_call_to_a_local_one():
    code = "import pickle\n\ndef loads(blob):\n    return blob\n\ndef use(b):\n    return pickle.loads(b)\n\nuse(b'')\n"
    assert _graph(code)["dead_functions"] == ["loads"]
    # ...but a real call to the local function counts
    assert _graph(code + "loads(b'')\n")["dead_functions"] == []


def test_callbacks_count_as_references():
    code = "def on_done(x):\n    return x\n\ndef start():\n    return schedule(on_done)\n\nstart()\n"
    assert _graph(code)["dead_functions"] == []


def test_a_finding_is_wired_to_the_call_that_uses_it():
    g = _graph(SCENARIOS["s2-sql-injection"]["code"])
    assert ("fn-fetch_user", "sink-4") in _edges(g)
    assert ("sink-4", "sink-5") in _edges(g)                       # the built query flows into db.execute
    by_id = {n["id"]: n for n in g["nodes"]}
    assert by_id["sink-4"]["risk"] == "high" and by_id["sink-5"]["name"] == "db.execute · line 5"


def test_inputs_lead_into_their_function():
    g = _graph(FLASK)
    edges = _edges(g)
    assert ("entry", "src-7") in edges and ("src-7", "fn-run") in edges
    assert ("fn-run", "sink-8") in edges
    assert len(g["taint_sources"]) == 2


def test_dependency_layer_uses_real_advisories():
    g = _graph(SCENARIOS["s5-comfortable-window"]["code"])
    dep = next(n for n in g["nodes"] if n["kind"] == "dependency")
    assert dep["name"].startswith("lodash 4.17.") and dep["layers"] == ["dependency"]
    assert dep["detail"].startswith("CVE-")
    cve = g["dependency_cves"][0]
    assert cve["package"] == "lodash" and cve["cve"] in cve["all_cves"] and cve["fixed_in"]
    # the dependency finding is not also drawn as an attack-flow operation
    assert not any(n["kind"] == "sink" and n["line"] == dep["line"] for n in g["nodes"])
    # an up-to-date pin is not a dependency node
    assert not any(n["kind"] == "dependency" for n in _graph("# lodash==4.17.21\nx = 1\n")["nodes"])


def test_privilege_gap_needs_a_privileged_name_and_no_check():
    gap = "def delete_user(uid):\n    return db.execute('DELETE FROM users WHERE id = %s', (uid,))\n"
    assert len(_graph(gap)["privilege_gaps"]) == 1
    checked = "@login_required\n" + gap
    assert _graph(checked)["privilege_gaps"] == []
    inline = "def delete_user(uid):\n    if not current_user.is_admin:\n        abort(403)\n    return 1\n"
    assert _graph(inline)["privilege_gaps"] == []
    assert _graph("def list_items():\n    return []\n")["privilege_gaps"] == []


def test_sensitivity_tags_are_not_repeated():
    g = _graph(SCENARIOS["s2-sql-injection"]["code"])
    assert g["data_sensitivity"] == ["PII"]
    assert g["explanation"].count("PII") == 1
    assert "String-concatenated SQL query" in g["explanation"]


def test_non_python_falls_back_to_the_heuristic():
    js = '''const app = require("express")();
function getUser(req, res) {
  const q = "SELECT * FROM users WHERE id = " + req.query.id;
  db.query(q, (err, rows) => res.json(rows));
}
const double = (a) => a * 2;
app.get("/user", getUser);
app.get("/go", (req, res) => res.redirect(req.query.next));
'''
    g = _graph(js)
    assert "getUser()" in _names(g, "function")
    assert g["dead_functions"] == ["double"]
    edges = _edges(g)
    assert ("src-3", "fn-getUser") in edges and ("sink-3", "sink-4") in edges
    # the one-line arrow function does not swallow the lines after it
    assert ("src-8", "fn-double") not in edges
    assert any(n["name"] == "res.redirect · line 8" for n in g["nodes"])


def test_node_counts_stay_bounded():
    many = "\n".join(f"def f{i}(x):\n    return cursor.execute('SELECT ' + x)\n" for i in range(40))
    g = _graph(many)
    kinds = [n["kind"] for n in g["nodes"]]
    assert kinds.count("sink") <= ast_parser.MAX_SINK_NODES
    assert kinds.count("function") + kinds.count("dead") <= ast_parser.MAX_FUNCTION_NODES
