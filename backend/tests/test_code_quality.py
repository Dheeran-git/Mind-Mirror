"""Code-quality metrics: complexity, documentation, antipatterns, duplicates."""
from __future__ import annotations

import time

import pytest

from backend.engines import code_quality as cq


def _fn(code: str, name: str, lang: str = "python", path: str = "m.py") -> dict:
    info = cq.analyze_file(path, lang, code)
    return next(f for f in info["functions"] if f["name"] == name)


def _ids(code: str, lang: str = "python", path: str = "m.py") -> list[str]:
    return [a["id"] for a in cq.analyze_file(path, lang, code)["antipatterns"]]


# ----------------------------------------------- Python complexity (exact)

PY = '''
def straight(a):
    b = a + 1
    return b


def branches(x):
    if x > 0:
        return 1
    elif x < 0:
        return -1
    else:
        return 0


def loops(xs):
    total = 0
    for x in xs:
        while x > 10:
            x -= 10
        total += x
    return total


def chain(a, b, c):
    if a and b or c:
        return 1
    return 0


def comp(xs):
    return [x for x in xs if x > 0 if x < 9]


def handlers():
    try:
        risky()
    except ValueError:
        return 1
    except (KeyError, TypeError):
        return 2
    finally:
        cleanup()


def ternary(x):
    with open("f") as f:
        assert f
        return 1 if x else 2


def outer(xs):
    def inner(y):
        if y:
            return 1
        return 0
    return [inner(x) for x in xs]


class Box:
    def get(self, key, default=None):
        if key in self.items:
            return self.items[key]
        return default
'''


@pytest.mark.parametrize("name,expected", [
    ("straight", 1),
    ("branches", 3),          # if + elif; else adds nothing
    ("loops", 3),             # for + while
    ("chain", 4),             # if + two extra operands (a and b, ... or c)
    ("comp", 4),              # the loop + two conditions
    ("handlers", 3),          # two handlers; try and finally add nothing
    ("ternary", 2),           # the conditional expression; with and assert add nothing
    ("outer", 2),             # the comprehension; the nested function is counted on its own
    ("inner", 2),
    ("Box.get", 2),
])
def test_python_complexity_is_exact(name, expected):
    assert _fn(PY, name)["complexity"] == expected


def test_match_counts_cases_but_not_the_wildcard():
    code = "def kind(v):\n    match v:\n        case 1:\n            return 'a'\n        case 2 | 3:\n            return 'b'\n        case _:\n            return 'c'\n"
    assert _fn(code, "kind")["complexity"] == 3


def test_python_function_details():
    info = cq.analyze_file("m.py", "python", PY)
    assert info["exact"] is True
    get = _fn(PY, "Box.get")
    assert get["params"] == 2                      # self is not counted
    assert _fn(PY, "loops")["max_nesting"] == 2
    assert _fn(PY, "branches")["max_nesting"] == 1  # elif is not deeper than its if
    assert _fn(PY, "straight")["length"] == 3
    assert info["complexity"]["max"] == 4 and info["complexity"]["total"] == sum(
        f["complexity"] for f in info["functions"])


def test_python_docstring_coverage():
    code = '"""Module."""\n\ndef public():\n    """Doc."""\n\ndef bare():\n    pass\n\ndef _private():\n    pass\n\nclass Thing:\n    """Doc."""\n    def method(self):\n        pass\n\ndef outer():\n    """Doc."""\n    def nested():\n        pass\n'
    docs = cq.analyze_file("m.py", "python", code)["docstrings"]
    # module, public, bare, Thing, Thing.method, outer; _private and nested are not counted
    assert docs == {"documented": 4, "total": 6}


def test_python_that_does_not_parse_is_estimated():
    info = cq.analyze_file("m.py", "python", "def broken(:\n    if x:\n        return 1\n")
    assert info["exact"] is False and info["loc"] == 3
    assert info["functions"] and info["functions"][0]["name"] == "broken"


# -------------------------------------------- other languages (estimated)

TS = '''// Adds two numbers.
export function add(a: number, b: number): number {
  return a + b;
}
async function fetchJson<T>(path: string, init?: RequestInit): Promise<T> {
  const res = await fetch(path, init);
  if (!res.ok) throw new Error("bad");
  return res.json();
}
const pick = <T,>(xs: T[], i?: number): T | undefined => xs?.[i ?? 0];
export const useThing = (opts: { a: number; b?: string }) => {
  const v = opts.a > 1 ? "x" : opts.b ?? "y";
  if (v === "x" || v === "z") {
    for (const c of v) { use(c); }
  }
  return v;
};
export function Panel({ title, rows }: { title: string; rows: string[] }) {
  const onClick = useCallback(() => {
    if (rows.length) open(title);
  }, [rows, title]);
  return rows.length > 0 && title ? rows : null;
}
class Repo {
  async load(id: string, force = false): Promise<void> {
    if (!id) return;
    while (force) { force = false; }
  }
}
if (process.env.X) {
  boot();
}
'''


def test_typescript_functions_are_found_with_sensible_numbers():
    info = cq.analyze_file("a.ts", "typescript", TS)
    assert info["exact"] is False
    by_name = {f["name"]: f for f in info["functions"]}
    assert set(by_name) == {"add", "fetchJson", "pick", "useThing", "Panel", "onClick", "load"}
    assert "if" not in by_name                       # a control statement is never a function
    assert by_name["add"]["complexity"] == 1 and by_name["add"]["documented"] is True
    assert by_name["fetchJson"]["complexity"] == 2 and by_name["fetchJson"]["params"] == 2
    # optional chaining, ?? and optional properties are not decisions
    assert by_name["pick"]["complexity"] == 1 and by_name["pick"]["params"] == 2
    assert by_name["useThing"]["complexity"] == 5    # ternary, if, ||, for
    assert by_name["load"]["complexity"] == 3 and by_name["load"]["params"] == 2
    # a destructured parameter list is not the function body
    assert by_name["Panel"]["end_line"] - by_name["Panel"]["line"] == 5
    assert by_name["onClick"]["complexity"] == 2 and by_name["onClick"]["params"] == 0


def test_go_and_java_and_ruby():
    go = "package main\n\n// Sum adds.\nfunc Sum(xs []int) int {\n\tt := 0\n\tfor _, x := range xs {\n\t\tif x > 0 && x < 10 {\n\t\t\tt += x\n\t\t}\n\t}\n\treturn t\n}\n\nfunc (s *Server) Handle(w http.ResponseWriter, r *http.Request) {\n\tswitch r.Method {\n\tcase \"GET\":\n\t\ts.get(w, r)\n\t}\n}\n"
    f = {x["name"]: x for x in cq.analyze_file("m.go", "go", go)["functions"]}
    assert f["Sum"]["complexity"] == 4 and f["Sum"]["documented"] is True
    assert f["Handle"]["params"] == 2 and f["Handle"]["complexity"] == 2

    java = "public class A {\n    /** Does it. */\n    public int run(int a, String b) throws IOException {\n        if (a > 0) { return 1; }\n        return a > 2 ? 3 : 4;\n    }\n    private static void helper() {\n        for (int i = 0; i < 3; i++) { if (i == 1) continue; }\n    }\n}\n"
    f = {x["name"]: x for x in cq.analyze_file("A.java", "java", java)["functions"]}
    assert f["run"]["complexity"] == 3 and f["run"]["params"] == 2 and f["run"]["documented"]
    assert f["helper"]["complexity"] == 3 and f["helper"]["params"] == 0

    ruby = "# Greets\ndef greet(name, loud = false)\n  if loud\n    puts name.upcase\n  elsif name.empty? or name.nil?\n    puts '?'\n  end\nend\n"
    f = cq.analyze_file("x.rb", "ruby", ruby)["functions"][0]
    assert (f["name"], f["complexity"], f["end_line"]) == ("greet", 4, 8)


def test_strings_and_comments_do_not_count_as_code():
    js = 'function f() {\n  const s = "if (x) { while (y) {} }"; // if for while\n  /* if (a && b) {} */\n  return s;\n}\n'
    info = cq.analyze_file("a.js", "javascript", js)
    assert info["functions"][0]["complexity"] == 1 and info["functions"][0]["end_line"] == 5
    assert info["comment_lines"] == 1 and info["sloc"] == 4


# ------------------------------------------------------------ antipatterns

@pytest.mark.parametrize("pattern_id,bad,good", [
    ("bare-except", "try:\n    f()\nexcept:\n    log()\n", "try:\n    f()\nexcept ValueError:\n    log()\n"),
    ("swallowed-exception", "try:\n    f()\nexcept ValueError:\n    pass\n", "try:\n    f()\nexcept ValueError:\n    log()\n"),
    ("mutable-default-arg", "def f(a, b=[]):\n    return b\n", "def f(a, b=None):\n    return b\n"),
    ("mutable-default-arg", "def f(*, b=dict()):\n    return b\n", "def f(*, b=()):\n    return b\n"),
    ("wildcard-import", "from os.path import *\n", "from os.path import join\nprint(join)\n"),
    ("unused-import", "import os\nimport sys\nprint(sys.argv)\n", "import os\nimport sys\nprint(sys.argv, os.sep)\n"),
    ("unreachable-code", "def f():\n    return 1\n    print('never')\n", "def f():\n    print('once')\n    return 1\n"),
    ("comparison-to-none", "if x == None:\n    pass\n", "if x is None:\n    pass\n"),
    ("comparison-to-bool", "if x == True:\n    pass\n", "if x is True:\n    pass\n"),
    ("global-statement", "def f():\n    global n\n    n = 1\n", "def f(n):\n    return n + 1\n"),
    ("leftover-debugger", "def f():\n    breakpoint()\n", "def f():\n    return 1\n"),
    ("leftover-debugger", "import pdb\ndef f():\n    pdb.set_trace()\n", "import pdb\nprint(pdb)\n"),
    ("shadowed-builtin", "def f(list):\n    return list\n", "def f(items):\n    return items\n"),
    ("shadowed-builtin", "max = 3\n", "limit = 3\n"),
    ("todo-comment", "x = 1  # TODO: tidy\n", "x = 1  # tidy later is not a marker\n"),
])
def test_python_antipatterns(pattern_id, bad, good):
    assert pattern_id in _ids(bad)
    assert pattern_id not in _ids(good)


def test_python_antipatterns_avoid_known_false_positives():
    # a class attribute named like a builtin (ORM column) is not shadowing
    assert "shadowed-builtin" not in _ids("class Row:\n    format = 'x'\n    input = None\n")
    # __init__.py re-exports, __all__, and explicit `as` re-exports are used
    assert "unused-import" not in _ids("from .a import thing\n", path="pkg/__init__.py")
    assert "unused-import" not in _ids("from .a import thing\n__all__ = ['thing']\n")
    assert "unused-import" not in _ids("from .a import thing as thing\n")
    assert "unused-import" not in _ids("import os  # noqa: F401\n")
    # a name that only appears inside a string or docstring is not a finding to chase
    assert "todo-comment" not in _ids('MESSAGE = "TODO list app"\n')


@pytest.mark.parametrize("pattern_id,bad,good", [
    ("console-log", "console.log(x);\n", "logger.info(x);\n"),
    ("debugger-statement", "debugger;\n", "const debuggerEnabled = false;\n"),
    ("var-declaration", "var x = 1;\n", "let x = 1;\n"),
    ("loose-equality", "if (a == b) { go(); }\n", "if (a === b || a <= b || (x) => a >= b) { go(); }\n"),
    ("loose-equality", "if (a != b) { go(); }\n", "if (a !== b && a == null) { go(); }\n"),
    ("empty-catch", "try { f(); } catch (e) {}\n", "try { f(); } catch (e) { report(e); }\n"),
    ("empty-catch", "try {\n  f();\n} catch (e) {\n}\n", "try {\n  f();\n} catch (e) {\n  // ignored on purpose\n}\n"),
    ("any-type", "const x: any = 1;\n", "const anything: unknown = 1;\n"),
    ("any-type", "return v as any;\n", "return v as Company;\n"),
    ("lint-suppression", "// @ts-ignore\nfoo();\n", "// see ts docs\nfoo();\n"),
    ("nested-ternary", "const v = a ? (b ? 1 : 2) : 3;\n", "const v = a?.b ?? (c ? 1 : 2);\n"),
    ("todo-comment", "foo(); // FIXME later\n", 'foo("FIXME is in a string");\n'),
])
def test_typescript_antipatterns(pattern_id, bad, good):
    assert pattern_id in _ids(bad, "typescript", "a.ts")
    assert pattern_id not in _ids(good, "typescript", "a.ts")


def test_console_log_is_fine_in_a_command_line_script():
    assert "console-log" not in _ids("console.log('done');\n", "javascript", "scripts/build.mjs")
    assert "console-log" not in _ids("#!/usr/bin/env node\nconsole.log('done');\n", "javascript", "x.js")
    assert "any-type" not in _ids("const x: any = 1;\n", "javascript", "a.js")     # TypeScript only


def test_size_checks_come_from_the_function_metrics():
    long_fn = "def big(a, b, c, d, e, f, g):\n" + "".join(f"    x{i} = {i}\n" for i in range(70)) + "    return a\n"
    ids = _ids(long_fn)
    assert "long-function" in ids and "too-many-params" in ids
    deep = "def deep(x):\n" + "".join("    " * (i + 1) + "if x:\n" for i in range(6)) + "    " * 7 + "return 1\n"
    assert "deep-nesting" in _ids(deep)
    busy = "def busy(x):\n" + "".join(f"    if x == {i}:\n        return {i}\n" for i in range(25)) + "    return -1\n"
    found = [a for a in cq.analyze_file("m.py", "python", busy)["antipatterns"] if a["id"] == "high-complexity"]
    assert found and found[0]["severity"] == "high" and "scores 26" in found[0]["title"]
    assert not {"long-function", "too-many-params", "deep-nesting", "high-complexity"} & set(_ids(PY))


def test_per_file_caps_keep_the_real_counts():
    code = "".join(f"import mod{i}\n" for i in range(30))
    info = cq.analyze_file("m.py", "python", code)
    assert info["antipattern_counts"]["unused-import"] == 30
    assert len([a for a in info["antipatterns"] if a["id"] == "unused-import"]) == cq.PER_ID_CAP


# -------------------------------------------------------------- duplicates

BLOCK = '''def normalise(rows):
    cleaned = []
    for row in rows:
        value = row.strip().lower()
        if not value or value.startswith("#"):
            continue
        cleaned.append(value.replace("  ", " "))
    cleaned.sort(key=len)
    return [c for c in cleaned if len(c) < 80]
'''


def _dups(files: dict[str, str]) -> dict:
    return cq.find_duplicates(files, {p: "python" for p in files})


def test_a_shared_function_is_one_block_with_right_lines():
    a = "import os\n\n\n" + BLOCK + "\ndef only_a():\n    return os.sep\n"
    b = '"""Other module."""\nimport sys\n\n' + BLOCK + "\ndef only_b():\n    return sys.argv\n"
    out = _dups({"a.py": a, "b.py": b})
    assert out["block_count"] == 1
    block = out["blocks"][0]
    assert block["lines"] == 8                      # nine lines; the bare `continue` is not counted
    assert block["occurrences"] == [
        {"path": "a.py", "start": 4, "end": 12},
        {"path": "b.py", "start": 4, "end": 12},
    ]
    assert block["preview"].startswith("def normalise(rows):")
    assert out["duplicated_lines"] == 16 and 0 < out["pct"] <= 100
    assert out["by_file"]["a.py"]["duplicated_lines"] == 8


def test_formatting_and_comments_do_not_hide_a_duplicate():
    reindented = "class K:\n" + "".join(
        ("    " + ln if ln.strip() else ln) + ("\n    # a comment in between\n\n" if i == 3 else "\n")
        for i, ln in enumerate(BLOCK.splitlines())
    )
    out = _dups({"a.py": BLOCK, "b.py": reindented})
    assert out["block_count"] == 1 and out["blocks"][0]["lines"] == 8


def test_three_copies_are_one_block_and_unrelated_files_have_none():
    out = _dups({"a.py": BLOCK, "b.py": BLOCK, "c.py": BLOCK})
    assert out["block_count"] == 1 and len(out["blocks"][0]["occurrences"]) == 3
    assert out["pct"] == 100.0
    other = "def area(w, h):\n    return w * h\n\ndef perimeter(w, h):\n    return 2 * (w + h)\n"
    clean = _dups({"a.py": BLOCK, "b.py": other})
    assert clean["blocks"] == [] and clean["pct"] == 0.0 and clean["by_file"] == {}


def test_no_block_is_reported_twice_or_inside_another():
    out = _dups({"a.py": BLOCK + "\n" + BLOCK.replace("normalise", "again"), "b.py": BLOCK})
    covered: set[tuple[str, int]] = set()
    for block in out["blocks"]:
        for occ in block["occurrences"]:
            span = {(occ["path"], n) for n in range(occ["start"], occ["end"] + 1)}
            assert not span & covered
            covered |= span


def test_imports_headers_and_short_runs_are_not_duplicates():
    header = "# Copyright 2026 Example\n# Licensed under MIT\n# All rights reserved\n# line four\n# line five\n# line six\n# line seven\n"
    imports = "import os\nimport sys\nimport json\nimport re\nimport time\nimport math\nimport random\n"
    a = header + imports + "print(os, sys, json, re, time, math, random)\n"
    b = header + imports + "raise SystemExit(len([os, sys, json, re, time, math, random]))\n"
    assert _dups({"a.py": a, "b.py": b})["blocks"] == []
    short = "x = 1\ny = 2\nz = 3\na = 4\nb = 5\nc = 6\n"          # six lines, but far too little text
    assert _dups({"a.py": short, "b.py": short})["blocks"] == []
    # files that are not source code take no part
    assert cq.find_duplicates({"a.md": BLOCK, "b.md": BLOCK}, {"a.md": "markdown", "b.md": "markdown"})["blocks"] == []


# -------------------------------------------------------------- repository

MESSY = "def tangle(a, b=[]):\n" + "".join(
    f"    if a == {i}:\n        try:\n            b.append({i})\n        except:\n            pass\n" for i in range(14)
) + "    return b\n"
TIDY = '"""Shapes."""\n\n\ndef area(width, height):\n    """Area of a rectangle."""\n    return width * height\n\n\ndef perimeter(width, height):\n    """Perimeter of a rectangle."""\n    return 2 * (width + height)\n'


def test_repo_report_has_the_documented_shape():
    contents = {"pkg/tidy.py": TIDY, "pkg/messy.py": MESSY, "web/app.ts": TS, "README.md": "# hi\n", "cfg.yaml": "a: 1\n"}
    langs = {"pkg/tidy.py": "python", "pkg/messy.py": "python", "web/app.ts": "typescript", "README.md": "markdown", "cfg.yaml": "yaml"}
    r = cq.analyze_repo(contents, langs)
    assert set(r) == {"summary", "files", "hotspots", "antipatterns", "duplicates"}
    s = r["summary"]
    assert set(s) == {"files_analyzed", "functions", "sloc", "comment_ratio", "complexity", "docstrings",
                      "antipatterns", "duplication", "maintainability", "exact_files", "estimated_files"}
    assert s["files_analyzed"] == 3 and set(r["files"]) == {"pkg/tidy.py", "pkg/messy.py", "web/app.ts"}
    assert (s["exact_files"], s["estimated_files"]) == (2, 1)
    assert set(s["complexity"]["distribution"]) == {"low", "moderate", "high", "very_high"}
    assert sum(s["complexity"]["distribution"].values()) == s["functions"]
    assert set(s["antipatterns"]["by_severity"]) == {"high", "medium", "low"}
    assert sum(b["count"] for b in s["antipatterns"]["by_id"]) == s["antipatterns"]["total"]
    assert sum(s["antipatterns"]["by_severity"].values()) == s["antipatterns"]["total"]
    assert set(r["files"]["pkg/tidy.py"]) == {"lang", "exact", "sloc", "functions", "complexity_max", "complexity_avg",
                                               "docstring_pct", "antipatterns", "duplication_pct", "score", "grade"}
    top = r["hotspots"][0]
    assert (top["path"], top["name"]) == ("pkg/messy.py", "tangle") and top["complexity"] == s["complexity"]["max"]
    assert set(top) == {"path", "name", "line", "end_line", "length", "complexity", "max_nesting", "params"}
    assert all(set(a) == {"path", "id", "title", "severity", "line", "evidence", "hint"} for a in r["antipatterns"])
    severities = [a["severity"] for a in r["antipatterns"]]
    assert severities == sorted(severities, key=["high", "medium", "low"].index)


def test_a_tidy_file_outscores_a_messy_one():
    r = cq.analyze_repo({"tidy.py": TIDY, "messy.py": MESSY}, {"tidy.py": "python", "messy.py": "python"})
    tidy, messy = r["files"]["tidy.py"], r["files"]["messy.py"]
    assert tidy["grade"] == "A" and tidy["docstring_pct"] == 100.0
    assert messy["score"] < tidy["score"] and messy["grade"] in {"C", "D", "E"}
    assert r["summary"]["maintainability"]["grade"] in {"A", "B", "C", "D", "E"}


@pytest.mark.parametrize("junk", ["", "\x00\x01\x02", "}" * 500, "{" * 500, "x" * 200_000, "def (:\n" * 50,
                                   '"""never closed', "/* never closed", "'" * 9])
def test_nothing_makes_it_raise(junk):
    for lang in ("python", "typescript", "go", "ruby", "java", "shell"):
        info = cq.analyze_file("f", lang, junk)
        assert info["path"] == "f" and info["loc"] >= 0
    r = cq.analyze_repo({"a.py": junk, "b.ts": junk}, {"a.py": "python", "b.ts": "typescript"})
    assert r["summary"]["files_analyzed"] == 2


def test_empty_repo():
    r = cq.analyze_repo({}, {})
    assert r["summary"]["maintainability"] == {"score": 100, "grade": "A"}
    assert r["summary"]["docstrings"]["pct"] is None and r["hotspots"] == []


def test_two_hundred_files_are_fast():
    contents = {}
    for i in range(200):
        body = "".join(
            f"def f{i}_{j}(a, b):\n    if a > {j}:\n        return a + b + {i}\n    for k in range(b):\n        a += k * {j}\n    return a\n\n"
            for j in range(50)
        )
        contents[f"pkg/m{i}.py"] = body
    t0 = time.perf_counter()
    r = cq.analyze_repo(contents, {p: "python" for p in contents})
    assert time.perf_counter() - t0 < 8
    assert r["summary"]["functions"] == 200 * 50
