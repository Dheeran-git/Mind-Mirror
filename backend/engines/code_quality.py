"""Code-quality metrics for the files of a repository scan.

Four things are measured, all from the file text, with no external linter:

Cyclomatic complexity (McCabe), per function
    One, plus one for every decision point.
    Python is parsed with the stdlib `ast`, so its numbers are exact: `if` and
    `elif`, `for`, `while`, each `except` handler, each conditional
    expression, each comprehension loop and each comprehension condition,
    each extra operand of an `and`/`or` chain, and each `case` of a `match`
    (a bare wildcard excepted). `with`, `assert`, `else` and `finally` add
    nothing. A nested function is its own entry and does not add to the
    function around it.
    Other languages are estimated: strings and comments are blanked, function
    starts are found with per-language patterns, the body is found by brace
    matching (`def ... end` for Ruby, indentation otherwise), and decision
    keywords inside it are counted (`if`, `for`, `while`, `case`, `catch`,
    `&&`, `||`, the ternary `?`). Each file reports `exact` so the two kinds
    are never mixed up.

Documentation coverage
    Python: the module, every public class and every public function or
    method that is not nested in another function; documented means it has a
    docstring. Other languages: every detected function; documented means the
    line above it is a comment.

Antipatterns
    Lint-style checks. Python's run on the syntax tree (bare except,
    swallowed exception, mutable default argument, wildcard import, unused
    import, unreachable code, comparison to None/True/False with ==, global
    statement, leftover debugger call, shadowed builtin). JavaScript and
    TypeScript's run on the comment-free text (console.log, debugger, var,
    loose equality, empty catch, any, lint suppression, nested ternary).
    Every language gets TODO/FIXME comments and the size checks derived from
    the function metrics (long function, too many parameters, deep nesting,
    high complexity).

Duplicate code
    Each source line is normalised (indentation and runs of spaces removed,
    comments dropped). Blank lines, import lines and lines that are only
    brackets or `else`/`end` are ignored. A duplicate is a run of at least
    six consecutive remaining lines that appears identically in two places
    and is at least 100 characters long. Runs are extended as far as every
    copy still matches, so a block is reported once, at its full length.

Maintainability score (0-100 per file, higher is better)
    100
    - min(25, 2.5 x (average complexity - 5))        when the average is above 5
    - min(15, 0.75 x (highest complexity - 10))      when the highest is above 10
    - min(25, weighted antipatterns per 100 lines)   high 5, medium 2, low 0.5
    - min(20, 0.5 x duplicated %)
    - 10 x (share of documentable items without documentation)
    Grades: A from 85, B from 70, C from 55, D from 40, E below. The
    repository score is the average of its files weighted by code lines.
"""
from __future__ import annotations

import ast
import io
import re
import tokenize
from pathlib import PurePosixPath

from . import py_scan
from .source_text import normalize_source

SOURCE_LANGS: frozenset[str] = frozenset({
    "python", "javascript", "typescript", "go", "rust", "java", "ruby", "php",
    "csharp", "c", "cpp", "solidity", "shell",
})
_HASH_LANGS = {"python", "ruby", "shell"}
_JS_LANGS = {"javascript", "typescript"}

LONG_FUNCTION_LINES = 60
MAX_PARAMS = 6
MAX_NESTING = 4
PER_ID_CAP = 8
PER_FILE_CAP = 40
MIN_DUPLICATE_CHARS = 100

# id -> (title, severity, hint)
ANTIPATTERNS: dict[str, tuple[str, str, str]] = {
    "bare-except": ("Bare except", "medium", "Catch the exceptions you expect; a bare except also swallows KeyboardInterrupt and SystemExit."),
    "swallowed-exception": ("Exception swallowed", "medium", "Handle the error or log it; an empty handler hides failures."),
    "mutable-default-arg": ("Mutable default argument", "medium", "Default to None and build the list or dict inside the function; the default object is shared between calls."),
    "wildcard-import": ("Wildcard import", "low", "Import the names you use; a wildcard hides where each name comes from."),
    "unused-import": ("Unused import", "low", "Remove imports nothing in the module uses."),
    "unreachable-code": ("Unreachable code", "medium", "Code after return, raise, break or continue never runs; delete it or fix the control flow."),
    "comparison-to-none": ("Comparison to None with ==", "low", "Use `is None` / `is not None`."),
    "comparison-to-bool": ("Comparison to True or False", "low", "Test the value itself: `if flag:` / `if not flag:`."),
    "global-statement": ("Global statement", "low", "Pass the value in and return it instead of changing module state."),
    "leftover-debugger": ("Leftover debugger call", "medium", "Remove breakpoint() / set_trace() before merging."),
    "shadowed-builtin": ("Name shadows a builtin", "low", "Rename it; the builtin becomes unusable in this scope."),
    "console-log": ("console.log left in code", "low", "Remove it or use the project's logger."),
    "debugger-statement": ("debugger statement", "medium", "Remove it before merging."),
    "var-declaration": ("var declaration", "low", "Use let or const; var is function-scoped and hoisted."),
    "loose-equality": ("Loose equality", "low", "Use === / !== so values are not coerced before comparing."),
    "empty-catch": ("Empty catch block", "medium", "Handle or log the error; an empty catch hides failures."),
    "any-type": ("TypeScript any", "low", "Give the value a real type, or `unknown` if it truly is."),
    "lint-suppression": ("Lint or type check suppressed", "low", "Fix the underlying problem instead of silencing the checker."),
    "nested-ternary": ("Nested ternary", "low", "Use if/else or extract a function; nested ternaries are hard to read."),
    "todo-comment": ("TODO or FIXME left in code", "low", "Resolve it, or track it in an issue instead of the source."),
    "long-function": ("Long function", "low", f"Split it; functions over {LONG_FUNCTION_LINES} lines are hard to test and review."),
    "too-many-params": ("Too many parameters", "low", "Group related parameters into one object."),
    "deep-nesting": ("Deeply nested code", "medium", "Return early or move the inner block into its own function."),
    "high-complexity": ("High cyclomatic complexity", "medium", "Split the function; every branch needs its own test."),
}
_SEV_RANK = {"high": 0, "medium": 1, "low": 2}
_SHADOWABLE = frozenset({
    "list", "dict", "set", "str", "int", "float", "tuple", "len", "max", "min", "sum",
    "filter", "map", "open", "input", "file", "object", "bytes", "next", "iter", "all",
    "any", "hash", "dir", "vars", "format",
})
_TODO_RX = re.compile(r"\b(TODO|FIXME|HACK|XXX)\b")


# --------------------------------------------------------------------------
# Splitting a file into code and comments
# --------------------------------------------------------------------------

def _split(code: str, lang: str) -> tuple[list[str], list[str], list[str]]:
    """Per line: (code with comments removed, the same with string contents
    blanked, the comment text). Line count matches the input."""
    hash_comments = lang in _HASH_LANGS or lang == "php"
    slash_comments = lang not in _HASH_LANGS
    triple = lang == "python"
    backtick = lang in _JS_LANGS or lang == "go"

    plain: list[str] = []
    skel: list[str] = []
    comments: list[str] = []
    cur_p: list[str] = []
    cur_s: list[str] = []
    cur_c: list[str] = []
    state = "code"          # code | str | block
    quote = ""
    i, n = 0, len(code)

    def newline() -> None:
        plain.append("".join(cur_p))
        skel.append("".join(cur_s))
        comments.append("".join(cur_c))
        cur_p.clear()
        cur_s.clear()
        cur_c.clear()

    while i < n:
        ch = code[i]
        if ch == "\n":
            newline()
            if state == "str" and len(quote) == 1 and quote != "`":
                state = "code"            # an unterminated one-line string ends with its line
            i += 1
            continue
        if state == "code":
            if hash_comments and ch == "#":
                end = code.find("\n", i)
                end = n if end < 0 else end
                cur_c.append(code[i:end])
                i = end
                continue
            if slash_comments and code.startswith("//", i):
                end = code.find("\n", i)
                end = n if end < 0 else end
                cur_c.append(code[i:end])
                i = end
                continue
            if slash_comments and code.startswith("/*", i):
                state = "block"
                cur_c.append("/*")
                i += 2
                continue
            if triple and (code.startswith('"""', i) or code.startswith("'''", i)):
                state, quote = "str", code[i : i + 3]
                cur_p.append(quote)
                cur_s.append('""')
                i += 3
                continue
            if ch in "\"'" or (backtick and ch == "`"):
                state, quote = "str", ch
                cur_p.append(ch)
                cur_s.append('"')
                i += 1
                continue
            cur_p.append(ch)
            cur_s.append(ch)
            i += 1
        elif state == "str":
            if ch == "\\" and i + 1 < n and code[i + 1] != "\n":
                cur_p.append(code[i : i + 2])
                i += 2
                continue
            if code.startswith(quote, i):
                cur_p.append(quote)
                if len(quote) == 1:
                    cur_s.append('"')
                state = "code"
                i += len(quote)
                continue
            cur_p.append(ch)
            i += 1
        else:  # block comment
            if code.startswith("*/", i):
                cur_c.append("*/")
                state = "code"
                i += 2
                continue
            cur_c.append(ch)
            i += 1
    newline()
    return plain, skel, comments


# --------------------------------------------------------------------------
# Python: exact, from the syntax tree
# --------------------------------------------------------------------------

_NEST = (ast.If, ast.For, ast.AsyncFor, ast.While, ast.Try, ast.With, ast.AsyncWith)
_TRY_STAR = getattr(ast, "TryStar", ())
_MATCH = getattr(ast, "Match", ())
_FUNC = (ast.FunctionDef, ast.AsyncFunctionDef)


def _py_complexity(func: ast.AST) -> int:
    """McCabe complexity of one function, not descending into nested ones."""
    total = 1
    stack = list(ast.iter_child_nodes(func))
    while stack:
        node = stack.pop()
        if isinstance(node, _FUNC):
            continue
        if isinstance(node, (ast.If, ast.For, ast.AsyncFor, ast.While, ast.ExceptHandler, ast.IfExp)):
            total += 1
        elif isinstance(node, ast.BoolOp):
            total += len(node.values) - 1
        elif isinstance(node, ast.comprehension):
            total += 1 + len(node.ifs)
        elif _MATCH and isinstance(node, _MATCH):
            for case in node.cases:
                wildcard = (
                    isinstance(case.pattern, ast.MatchAs)
                    and case.pattern.pattern is None and case.pattern.name is None
                    and case.guard is None
                )
                total += 0 if wildcard else 1
        stack.extend(ast.iter_child_nodes(node))
    return total


def _py_nesting(stmts: list[ast.stmt], depth: int = 0) -> int:
    deepest = depth
    for st in stmts:
        if isinstance(st, _FUNC + (ast.ClassDef,)):
            continue
        if isinstance(st, ast.If):
            deepest = max(deepest, _py_nesting(st.body, depth + 1))
            if len(st.orelse) == 1 and isinstance(st.orelse[0], ast.If):
                deepest = max(deepest, _py_nesting(st.orelse, depth))          # elif
            else:
                deepest = max(deepest, _py_nesting(st.orelse, depth + 1))
        elif isinstance(st, (ast.For, ast.AsyncFor, ast.While)):
            deepest = max(deepest, _py_nesting(st.body, depth + 1), _py_nesting(st.orelse, depth + 1))
        elif isinstance(st, (ast.Try,) + ((_TRY_STAR,) if _TRY_STAR else ())):
            for block in (st.body, st.orelse, st.finalbody, *[h.body for h in st.handlers]):
                deepest = max(deepest, _py_nesting(block, depth + 1))
        elif isinstance(st, (ast.With, ast.AsyncWith)):
            deepest = max(deepest, _py_nesting(st.body, depth + 1))
        elif _MATCH and isinstance(st, _MATCH):
            for case in st.cases:
                deepest = max(deepest, _py_nesting(case.body, depth + 1))
    return deepest


def _py_params(func: ast.AST) -> int:
    a = func.args
    names = [x.arg for x in (*a.posonlyargs, *a.args, *a.kwonlyargs)]
    if names and names[0] in ("self", "cls"):
        names = names[1:]
    return len(names) + (1 if a.vararg else 0) + (1 if a.kwarg else 0)


def _finding(pattern_id: str, line: int, lines: list[str], *, severity: str | None = None,
             title: str | None = None) -> dict:
    base_title, base_sev, hint = ANTIPATTERNS[pattern_id]
    evidence = lines[line - 1].strip()[:160] if 0 < line <= len(lines) else ""
    return {
        "id": pattern_id, "title": title or base_title, "severity": severity or base_sev,
        "line": line, "evidence": evidence, "hint": hint,
    }


def _py_antipatterns(tree: ast.AST, path: str, code: str, lines: list[str]) -> list[dict]:
    out: list[dict] = []

    def add(pattern_id: str, node: ast.AST, **kw) -> None:
        out.append(_finding(pattern_id, getattr(node, "lineno", 1), lines, **kw))

    is_init = PurePosixPath(path).name == "__init__.py"
    exported: set[str] = set()
    class_level: set[int] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.ClassDef):
            class_level.update(id(st) for st in node.body)
        if isinstance(node, ast.Assign) and any(
            isinstance(t, ast.Name) and t.id == "__all__" for t in node.targets
        ) and isinstance(node.value, (ast.List, ast.Tuple)):
            exported.update(e.value for e in node.value.elts
                            if isinstance(e, ast.Constant) and isinstance(e.value, str))

    for node in ast.walk(tree):
        if isinstance(node, ast.ExceptHandler):
            if node.type is None:
                add("bare-except", node)
            if all(
                isinstance(st, ast.Pass)
                or (isinstance(st, ast.Expr) and isinstance(st.value, ast.Constant) and st.value.value is Ellipsis)
                for st in node.body
            ):
                add("swallowed-exception", node)
        elif isinstance(node, _FUNC):
            for default in (*node.args.defaults, *[d for d in node.args.kw_defaults if d is not None]):
                mutable = isinstance(default, (ast.List, ast.Dict, ast.Set)) or (
                    isinstance(default, ast.Call) and isinstance(default.func, ast.Name)
                    and default.func.id in {"list", "dict", "set"}
                )
                if mutable:
                    add("mutable-default-arg", default)
            for arg in (*node.args.posonlyargs, *node.args.args, *node.args.kwonlyargs):
                if arg.arg in _SHADOWABLE:
                    add("shadowed-builtin", arg)
        elif isinstance(node, ast.ImportFrom):
            if any(a.name == "*" for a in node.names):
                add("wildcard-import", node)
        elif isinstance(node, ast.Compare):
            for op, right in zip(node.ops, node.comparators):
                if not isinstance(op, (ast.Eq, ast.NotEq)):
                    continue
                for side in (node.left, right):
                    if isinstance(side, ast.Constant):
                        if side.value is None:
                            add("comparison-to-none", node)
                        elif side.value is True or side.value is False:
                            add("comparison-to-bool", node)
        elif isinstance(node, ast.Global):
            add("global-statement", node)
        elif isinstance(node, ast.Call):
            f = node.func
            if (isinstance(f, ast.Name) and f.id == "breakpoint") or (
                isinstance(f, ast.Attribute) and f.attr == "set_trace"
                and isinstance(f.value, ast.Name) and f.value.id in {"pdb", "ipdb"}
            ):
                add("leftover-debugger", node)
        elif isinstance(node, (ast.Assign, ast.AnnAssign)) and id(node) not in class_level:
            targets = node.targets if isinstance(node, ast.Assign) else [node.target]
            for t in targets:
                if isinstance(t, ast.Name) and t.id in _SHADOWABLE:
                    add("shadowed-builtin", node)

        # unreachable code: anything after a jump in the same block
        for block_name in ("body", "orelse", "finalbody"):
            block = getattr(node, block_name, None)
            if not isinstance(block, list):
                continue
            for idx, st in enumerate(block[:-1]):
                if isinstance(st, (ast.Return, ast.Raise, ast.Break, ast.Continue)):
                    add("unreachable-code", block[idx + 1])
                    break

    # unused imports: a name bound by an import and never mentioned again
    if not is_init:
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                bound = [(a.asname or a.name.split(".")[0], a) for a in node.names]
            elif isinstance(node, ast.ImportFrom) and node.module != "__future__":
                bound = [(a.asname or a.name, a) for a in node.names if a.name != "*"]
            else:
                continue
            line = lines[node.lineno - 1] if 0 < node.lineno <= len(lines) else ""
            if "noqa" in line:
                continue
            for name, alias in bound:
                if name in exported or alias.asname == alias.name:
                    continue
                uses = len(re.findall(rf"(?<![\w.]){re.escape(name)}\b", code))
                inside = sum(
                    len(re.findall(rf"(?<![\w.]){re.escape(name)}\b", lines[n - 1]))
                    for n in range(node.lineno, (node.end_lineno or node.lineno) + 1)
                    if 0 < n <= len(lines)
                )
                if uses <= inside:
                    add("unused-import", node, title=f"Unused import: {name}")
    return out


def _analyze_python(path: str, code: str, lines: list[str]) -> dict | None:
    tree = py_scan.parse(code)
    if tree is None:
        return None

    functions: list[dict] = []
    documentable = 1
    documented = 1 if ast.get_docstring(tree) else 0

    def visit(node: ast.AST, prefix: str, in_func: bool) -> None:
        nonlocal documentable, documented
        for child in ast.iter_child_nodes(node):
            if isinstance(child, _FUNC):
                has_doc = bool(ast.get_docstring(child))
                end = getattr(child, "end_lineno", child.lineno) or child.lineno
                functions.append({
                    "name": prefix + child.name, "line": child.lineno, "end_line": end,
                    "length": end - child.lineno + 1, "complexity": _py_complexity(child),
                    "params": _py_params(child), "max_nesting": _py_nesting(child.body),
                    "documented": has_doc,
                })
                if not in_func and not child.name.startswith("_"):
                    documentable += 1
                    documented += has_doc
                visit(child, prefix, True)
            elif isinstance(child, ast.ClassDef):
                if not in_func and not child.name.startswith("_"):
                    documentable += 1
                    documented += bool(ast.get_docstring(child))
                visit(child, f"{prefix}{child.name}.", in_func)
            else:
                visit(child, prefix, in_func)

    visit(tree, "", False)
    functions.sort(key=lambda f: f["line"])

    # comment-only lines, plus the lines docstrings occupy
    comment_lines: set[int] = set()
    try:
        for tok in tokenize.generate_tokens(io.StringIO(code).readline):
            if tok.type == tokenize.COMMENT and not tok.line[: tok.start[1]].strip():
                comment_lines.add(tok.start[0])
    except (tokenize.TokenError, IndentationError, SyntaxError):
        pass
    todo = [
        _finding("todo-comment", i, lines)
        for i, ln in enumerate(lines, 1)
        if "#" in ln and _TODO_RX.search(ln.split("#", 1)[1])
    ]
    for node in ast.walk(tree):
        if isinstance(node, ast.Expr) and isinstance(node.value, ast.Constant) \
                and isinstance(node.value.value, str):
            comment_lines.update(range(node.lineno, (node.end_lineno or node.lineno) + 1))
    blank = {i for i, ln in enumerate(lines, 1) if not ln.strip()}

    module_cx = 1 + sum(
        1 for node in ast.walk(tree)
        if isinstance(node, (ast.If, ast.For, ast.AsyncFor, ast.While, ast.ExceptHandler, ast.IfExp))
    )
    return {
        "exact": True,
        "functions": functions,
        "file_complexity": module_cx,
        "documentable": documentable,
        "documented": documented,
        "comment_lines": len(comment_lines - blank),
        "sloc": len(lines) - len(blank | comment_lines),
        "antipatterns": _py_antipatterns(tree, path, code, lines) + todo,
    }


# --------------------------------------------------------------------------
# Everything else: estimated from the text
# --------------------------------------------------------------------------

_CONTROL = frozenset({
    "if", "for", "while", "switch", "catch", "return", "else", "do", "new", "throw", "sizeof",
    "case", "try", "synchronized", "using", "lock", "foreach", "when", "with",
    "typeof", "await", "yield", "delete", "in", "of", "elif", "except", "unless", "until",
    "match", "defer", "go", "select",
})

_FUNC_RXS: dict[str, tuple[re.Pattern[str], ...]] = {
    "js": (
        re.compile(r"^\s*(?:export\s+)?(?:default\s+)?(?:async\s+)?function\s*\*?\s*([A-Za-z_$][\w$]*)?"
                   r"\s*(?:<[^>()]*>)?\s*\("),
        re.compile(r"^\s*(?:export\s+)?(?:const|let|var)\s+([A-Za-z_$][\w$]*)\s*(?::[^=]+)?=\s*(?:async\s*)?"
                   r"(?:function\b|(?:<[^>()]*>\s*)?\([^()]*\)\s*(?::[^=]+?)?=>|[A-Za-z_$][\w$]*\s*=>)"),
        # a function handed straight to a wrapper: useCallback(() => ...), memo(function ...)
        re.compile(r"^\s*(?:export\s+)?(?:const|let|var)\s+([A-Za-z_$][\w$]*)\s*(?::[^=]+)?=\s*"
                   r"(?:[A-Za-z_$][\w$]*\.)?[A-Za-z_$][\w$]*(?:<[^>()]*>)?\(\s*(?:async\s*)?"
                   r"(?:function\b|\([^()]*\)\s*(?::[^=]+?)?=>|[A-Za-z_$][\w$]*\s*=>)"),
        re.compile(r"^\s*(?:(?:public|private|protected|static|async|readonly|override|get|set)\s+)*"
                   r"([A-Za-z_$#][\w$]*)\s*\([^()]*\)\s*(?::\s*[^{;=]+)?\{"),
    ),
    "go": (re.compile(r"^\s*func\s+(?:\([^)]*\)\s*)?([A-Za-z_]\w*)\s*[(\[]"),),
    "rust": (re.compile(r"^\s*(?:pub(?:\([^)]*\))?\s+)?(?:const\s+)?(?:async\s+)?(?:unsafe\s+)?fn\s+([A-Za-z_]\w*)"),),
    "php": (re.compile(r"^\s*(?:(?:public|private|protected|static|final|abstract)\s+)*function\s+&?([A-Za-z_]\w*)\s*\("),),
    "solidity": (re.compile(r"^\s*(?:function\s+([A-Za-z_]\w*)|(constructor))\s*\("),),
    "ruby": (re.compile(r"^\s*def\s+(?:self\.)?([A-Za-z_]\w*[?!=]?)"),),
    "shell": (re.compile(r"^\s*(?:function\s+)?([A-Za-z_][\w-]*)\s*\(\s*\)\s*\{?"),
              re.compile(r"^\s*function\s+([A-Za-z_][\w-]*)\s*\{?")),
    "python": (re.compile(r"^\s*(?:async\s+)?def\s+([A-Za-z_]\w*)\s*\("),),
    "c": (re.compile(r"^\s*(?:[A-Za-z_][\w<>\[\],.*&:~]*[\s*&]+)+([A-Za-z_~][\w:~]*)\s*\([^;{}]*\)\s*"
                     r"(?:const\s*)?(?:noexcept\s*)?(?:override\s*)?(?:throws\s+[\w.,\s]+)?\{?\s*$"),),
}
_FAMILY = {
    "javascript": "js", "typescript": "js", "go": "go", "rust": "rust", "php": "php",
    "solidity": "solidity", "ruby": "ruby", "shell": "shell", "python": "python",
    "java": "c", "csharp": "c", "c": "c", "cpp": "c",
}

_DECISION = re.compile(r"\b(?:if|for|foreach|while|case|catch|elif|elsif|unless|except)\b|&&|\|\|")
_TERNARY = re.compile(r"(?<![?.])\?(?![.?:\)\],;>=])")
_WORD_BOOL = re.compile(r"\b(?:and|or)\b")


def _decisions(text: str, lang: str) -> int:
    count = len(_DECISION.findall(text))
    if lang in {"python", "ruby"}:
        count += len(_WORD_BOOL.findall(text))
    elif lang != "shell":
        count += len(_TERNARY.findall(text))
    return count


def _brace_end(skel: list[str], start: int, col: int = 0) -> tuple[int, int] | None:
    """(end line, deepest brace depth inside the body) for the function whose
    header starts on line `start` (1-based), or None when no body follows.

    The body's `{` is the first one outside the parameter list: braces inside
    the parentheses are destructuring patterns or default values, and a `{`
    straight after a `:` is a TypeScript return type, not the body.
    """
    depth = 0
    deepest = 0
    opened = False
    parens = 0
    type_braces = 0
    last = ""
    for i in range(start, len(skel) + 1):
        if not opened and parens == 0 and type_braces == 0 and i > start + 3:
            return None
        line = skel[i - 1]
        for ch in (line[col:] if i == start else line):
            if opened:
                if ch == "{":
                    depth += 1
                    deepest = max(deepest, depth)
                elif ch == "}":
                    depth -= 1
                    if depth <= 0:
                        return i, max(0, deepest - 1)
                continue
            if type_braces:
                type_braces += (ch == "{") - (ch == "}")
            elif ch == "(":
                parens += 1
            elif ch == ")":
                parens = max(0, parens - 1)
            elif ch == "{" and parens == 0:
                if last == ":":
                    type_braces = 1
                else:
                    opened, depth, deepest = True, 1, 1
            if not ch.isspace():
                last = ch
        if not opened and parens == 0 and type_braces == 0 and line.rstrip().endswith(";"):
            return None
    return (len(skel), max(0, deepest - 1)) if opened else None


def _indent_end(skel: list[str], start: int) -> int:
    header = skel[start - 1]
    indent = len(header) - len(header.lstrip())
    end = start
    for i in range(start + 1, len(skel) + 1):
        ln = skel[i - 1]
        if not ln.strip():
            continue
        if len(ln) - len(ln.lstrip()) <= indent:
            break
        end = i
    return end


def _ruby_end(skel: list[str], start: int) -> int:
    header = skel[start - 1]
    indent = len(header) - len(header.lstrip())
    for i in range(start + 1, len(skel) + 1):
        ln = skel[i - 1]
        if ln.strip() == "end" and len(ln) - len(ln.lstrip()) == indent:
            return i
    return _indent_end(skel, start)


def _arrow_columns(line: str) -> tuple[int, int] | None:
    """For a line defining an arrow function: (column where its parameter
    list opens, column just after the `=>`)."""
    arrow = line.find("=>")
    if arrow < 0:
        return None
    head = line[:arrow].rstrip()
    if head.endswith(")"):
        depth = 0
        for j in range(len(head) - 1, -1, -1):
            if head[j] == ")":
                depth += 1
            elif head[j] == "(":
                depth -= 1
                if depth == 0:
                    return j, arrow + 2
    eq = line.find("=")
    return (line.find("(", eq) if 0 <= eq < arrow and "(" in line[eq:arrow] else -1), arrow + 2


def _param_count(skel: list[str], start: int, col: int = 0) -> int:
    if col < 0:
        return 1                      # `x => ...`: one bare parameter
    text = " ".join([skel[start - 1][col:], *skel[start : start + 5]])
    open_at = text.find("(")
    if open_at < 0:
        return 0
    depth = 0
    for j in range(open_at, len(text)):
        if text[j] in "([{<":
            depth += 1
        elif text[j] in ")]}>":
            depth -= 1
            if depth == 0:
                inner = text[open_at + 1 : j].strip()
                if not inner:
                    return 0
                # commas at the top level of the parameter list
                level, commas = 0, 0
                for ch in inner:
                    if ch in "([{<":
                        level += 1
                    elif ch in ")]}>":
                        level -= 1
                    elif ch == "," and level == 0:
                        commas += 1
                names = [p.strip() for p in inner.split(",")]
                first = names[0].split(":")[0].strip() if names else ""
                return commas + 1 - (1 if first in ("self", "this", "&self", "&mut self") else 0)
    return 0


def _has_doc_above(lines: list[str], comments: list[str], start: int) -> bool:
    i = start - 2
    while i >= 0:
        raw = lines[i].strip()
        if not raw:
            return False
        if raw.startswith("@") or raw.startswith("#[") or raw in ("export", "export default"):
            i -= 1
            continue
        return bool(comments[i].strip()) and not _strip_ws(lines[i].replace(comments[i], ""))
    return False


def _strip_ws(text: str) -> str:
    return text.strip()


def _js_antipatterns(path: str, lang: str, lines: list[str], skel: list[str],
                     comments: list[str]) -> list[dict]:
    out: list[dict] = []
    # A command-line script prints on purpose; console.log is only a leftover
    # in application code.
    parts = set(PurePosixPath(path).parts)
    cli = bool(lines and lines[0].startswith("#!")) or bool(parts & {"scripts", "bin", "tools", "cli"})
    for i, ln in enumerate(skel, 1):
        if not cli and re.search(r"\bconsole\.(?:log|debug)\s*\(", ln):
            out.append(_finding("console-log", i, lines))
        if re.match(r"^\s*debugger\s*;?\s*$", ln):
            out.append(_finding("debugger-statement", i, lines))
        if re.match(r"^\s*(?:export\s+)?var\s+[A-Za-z_$]", ln):
            out.append(_finding("var-declaration", i, lines))
        for m in re.finditer(r"(?<![=!<>])==(?!=)|!=(?!=)", ln):
            around = ln[max(0, m.start() - 8) : m.end() + 8]
            if not re.search(r"\bnull\b|\bundefined\b", around):
                out.append(_finding("loose-equality", i, lines))
                break
        if lang == "typescript" and re.search(r":\s*any\b|\bas\s+any\b|<any>", ln):
            out.append(_finding("any-type", i, lines))
        if len(_TERNARY.findall(ln)) >= 2:
            out.append(_finding("nested-ternary", i, lines))
        if re.search(r"@ts-ignore|@ts-nocheck|eslint-disable", comments[i - 1]):
            out.append(_finding("lint-suppression", i, lines))
    return out


def _empty_catches(lines: list[str], skel: list[str], comments: list[str]) -> list[dict]:
    out: list[dict] = []
    for i, ln in enumerate(skel, 1):
        m = re.search(r"\bcatch\b\s*(?:\([^)]*\))?\s*\{", ln)
        if not m:
            continue
        rest = ln[m.end():].strip()
        if rest.startswith("}"):
            if not comments[i - 1].strip():
                out.append(_finding("empty-catch", i, lines))
            continue
        if rest or comments[i - 1].strip():
            continue
        for j in range(i + 1, min(len(skel), i + 6) + 1):
            if comments[j - 1].strip():
                break
            body = skel[j - 1].strip()
            if not body:
                continue
            if body.startswith("}"):
                out.append(_finding("empty-catch", i, lines))
            break
    return out


def _analyze_text(path: str, lang: str, lines: list[str], plain: list[str], skel: list[str],
                  comments: list[str]) -> dict:
    family = _FAMILY.get(lang, "c")
    patterns = _FUNC_RXS[family]
    functions: list[dict] = []
    for i, ln in enumerate(skel, 1):
        if not ln.strip():
            continue
        name = None
        name_paren = 0
        for rx in patterns:
            m = rx.match(ln)
            if m:
                name = next((g for g in m.groups() if g), None) or "(anonymous)"
                # where the parameter list opens, when the pattern ends on it
                name_paren = m.end() - 1 if m.group(0).endswith("(") else 0
                break
        if name is None or name in _CONTROL:
            continue
        first_word = ln.strip().split("(")[0].split()
        if first_word and first_word[0] in _CONTROL:
            continue
        nesting = 0
        param_col = name_paren
        if family == "ruby":
            end = _ruby_end(skel, i)
        elif family in {"python"}:
            end = _indent_end(skel, i)
        else:
            arrow = _arrow_columns(ln) if family == "js" and "function" not in ln.split("=>")[0] else None
            if arrow is not None:
                param_col, body_col = arrow
            else:
                body_col = max(0, ln.find("function")) if family == "js" else 0
                param_col = max(param_col, body_col)
            found = _brace_end(skel, i, body_col)
            if found is None:
                if arrow is not None:
                    end = i                                  # expression-bodied arrow function
                else:
                    continue                                 # a declaration, not a definition
            else:
                end, nesting = found
        body = "\n".join(skel[i - 1 : end])
        if family in {"ruby", "python"}:
            nesting = max(
                (max(0, (len(b) - len(b.lstrip()) - (len(ln) - len(ln.lstrip()))) // 2 - 1)
                 for b in skel[i:end] if b.strip()),
                default=0,
            )
        functions.append({
            "name": name, "line": i, "end_line": end, "length": end - i + 1,
            "complexity": 1 + _decisions(body, lang),
            "params": _param_count(skel, i, param_col),
            "max_nesting": nesting, "documented": _has_doc_above(lines, comments, i),
        })

    # a function found inside another one keeps its own numbers; drop exact repeats
    seen: set[tuple[str, int]] = set()
    unique = []
    for f in functions:
        key = (f["name"], f["line"])
        if key not in seen:
            seen.add(key)
            unique.append(f)
    functions = unique

    blank = sum(1 for ln in lines if not ln.strip())
    comment_only = sum(
        1 for ln, p, c in zip(lines, plain, comments) if ln.strip() and c.strip() and not p.strip()
    )
    antipatterns: list[dict] = [
        _finding("todo-comment", i, lines)
        for i, c in enumerate(comments, 1) if c and _TODO_RX.search(c)
    ]
    if lang in _JS_LANGS:
        antipatterns += _js_antipatterns(path, lang, lines, skel, comments)
    if family in {"js", "c", "php"}:
        antipatterns += _empty_catches(lines, skel, comments)

    documentable = [f for f in functions if f["name"] != "(anonymous)"]
    return {
        "exact": False,
        "functions": functions,
        "file_complexity": 1 + _decisions("\n".join(skel), lang),
        "documentable": len(documentable),
        "documented": sum(1 for f in documentable if f["documented"]),
        "comment_lines": comment_only,
        "sloc": len(lines) - blank - comment_only,
        "antipatterns": antipatterns,
    }


# --------------------------------------------------------------------------
# One file
# --------------------------------------------------------------------------

def _size_findings(functions: list[dict], lines: list[str]) -> list[dict]:
    out: list[dict] = []
    for f in functions:
        label = f["name"]
        if f["length"] > LONG_FUNCTION_LINES:
            out.append(_finding("long-function", f["line"], lines,
                                title=f"Long function: {label} is {f['length']} lines"))
        if f["params"] > MAX_PARAMS:
            out.append(_finding("too-many-params", f["line"], lines,
                                title=f"Too many parameters: {label} takes {f['params']}"))
        if f["max_nesting"] > MAX_NESTING:
            out.append(_finding("deep-nesting", f["line"], lines,
                                title=f"Deeply nested code: {label} nests {f['max_nesting']} levels"))
        if f["complexity"] >= 11:
            out.append(_finding(
                "high-complexity", f["line"], lines,
                severity="high" if f["complexity"] >= 21 else "medium",
                title=f"High cyclomatic complexity: {label} scores {f['complexity']}",
            ))
    return out


def _empty_file(path: str, lang: str) -> dict:
    return {
        "path": path, "lang": lang, "exact": False, "loc": 0, "sloc": 0, "comment_lines": 0,
        "functions": [], "complexity": {"total": 1, "max": 1, "avg": 1.0},
        "docstrings": {"documented": 0, "total": 0},
        "antipatterns": [], "antipattern_counts": {},
    }


def analyze_file(path: str, lang: str, code: str) -> dict:
    """Metrics for one file. Never raises: text that cannot be analysed comes
    back with empty metrics."""
    try:
        return _analyze_file(path, lang, code)
    except Exception:  # noqa: BLE001 - one odd file must not sink a repository scan
        return _empty_file(path, lang)


def _analyze_file(path: str, lang: str, code: str) -> dict:
    code = normalize_source(code)
    if "\x00" in code:
        return _empty_file(path, lang)
    lines = code.splitlines()
    measured = _analyze_python(path, code, lines) if lang == "python" else None
    if measured is None:
        plain, skel, comments = _split(code, lang)
        # _split keeps one entry per newline; align with splitlines()
        plain, skel, comments = plain[: len(lines)], skel[: len(lines)], comments[: len(lines)]
        while len(plain) < len(lines):
            plain.append(""), skel.append(""), comments.append("")
        measured = _analyze_text(path, lang, lines, plain, skel, comments)

    functions = measured["functions"]
    found = measured["antipatterns"] + _size_findings(functions, lines)
    found.sort(key=lambda a: (_SEV_RANK.get(a["severity"], 3), a["line"], a["id"]))
    counts: dict[str, int] = {}
    kept: list[dict] = []
    for a in found:
        counts[a["id"]] = counts.get(a["id"], 0) + 1
        if counts[a["id"]] <= PER_ID_CAP and len(kept) < PER_FILE_CAP:
            kept.append(a)

    if functions:
        scores = [f["complexity"] for f in functions]
        complexity = {"total": sum(scores), "max": max(scores), "avg": round(sum(scores) / len(scores), 2)}
    else:
        cx = measured["file_complexity"]
        complexity = {"total": cx, "max": cx, "avg": float(cx)}
    return {
        "path": path,
        "lang": lang,
        "exact": measured["exact"],
        "loc": len(lines),
        "sloc": max(0, measured["sloc"]),
        "comment_lines": measured["comment_lines"],
        "functions": functions,
        "complexity": complexity,
        "docstrings": {"documented": measured["documented"], "total": measured["documentable"]},
        "antipatterns": kept,
        "antipattern_counts": counts,
    }


# --------------------------------------------------------------------------
# Duplicate code
# --------------------------------------------------------------------------

_IMPORT_LINE = re.compile(
    r"^(?:import\b|from\s+\S+\s+import\b|#\s*include\b|using\s+[\w.]+;|use\s+[\w:\\{]|require\b|package\s"
    r"|(?:const|let|var)\s+[\w{}\s,$]+=\s*require\s*\(|export\s+\*?\s*(?:\{[^}]*\}\s*)?from\b)"
)
_TRIVIAL_LINE = re.compile(
    r"^(?:[\s{}()\[\];,:<>/]*|else:?|end|try:?|finally:?|do|then|fi|done|esac|\}\s*else\s*\{?|pass"
    r"|return|break;?|continue;?)$"
)


def _significant(code: str, lang: str) -> list[tuple[int, str]]:
    plain, _skel, _comments = _split(normalize_source(code), lang)
    out: list[tuple[int, str]] = []
    for i, ln in enumerate(plain, 1):
        text = " ".join(ln.split())
        if not text or _TRIVIAL_LINE.match(text) or _IMPORT_LINE.match(text):
            continue
        out.append((i, text))
    return out


def find_duplicates(contents: dict[str, str], lang_of: dict[str, str], *, min_lines: int = 6) -> dict:
    """Runs of identical code lines that appear in more than one place."""
    min_lines = max(2, int(min_lines))
    files: list[tuple[str, list[tuple[int, str]]]] = []
    for path in sorted(contents):
        lang = lang_of.get(path, "")
        if lang not in SOURCE_LANGS:
            continue
        try:
            files.append((path, _significant(contents[path], lang)))
        except Exception:  # noqa: BLE001
            continue

    ids: dict[str, int] = {}
    seqs: list[list[int]] = []
    for _path, sig in files:
        seqs.append([ids.setdefault(text, len(ids)) for _, text in sig])
    total_lines = sum(len(s) for s in seqs)

    windows: dict[tuple[int, ...], list[tuple[int, int]]] = {}
    for fi, seq in enumerate(seqs):
        for pos in range(len(seq) - min_lines + 1):
            windows.setdefault(tuple(seq[pos : pos + min_lines]), []).append((fi, pos))

    used: list[bytearray] = [bytearray(len(s)) for s in seqs]
    blocks: list[dict] = []
    for fi, seq in enumerate(seqs):
        pos = 0
        while pos <= len(seq) - min_lines:
            if used[fi][pos]:
                pos += 1
                continue
            key = tuple(seq[pos : pos + min_lines])
            group = [(f, p) for f, p in windows.get(key, ()) if not any(used[f][p : p + min_lines])]
            # copies inside one file must not overlap
            chosen: list[tuple[int, int]] = []
            for f, p in sorted(group):
                if all(f != cf or abs(p - cp) >= min_lines for cf, cp in chosen):
                    chosen.append((f, p))
            if len(chosen) < 2 or (fi, pos) not in chosen:
                pos += 1
                continue
            text_len = sum(len(files[fi][1][pos + k][1]) for k in range(min_lines))
            if text_len < MIN_DUPLICATE_CHARS:
                pos += 1
                continue
            length = min_lines
            while True:
                nxt = None
                ok = True
                for f, p in chosen:
                    q = p + length
                    if q >= len(seqs[f]) or used[f][q]:
                        ok = False
                        break
                    if nxt is None:
                        nxt = seqs[f][q]
                    elif seqs[f][q] != nxt:
                        ok = False
                        break
                    if any(of == f and op != p and op <= q < op + length + 1 and op > p for of, op in chosen):
                        ok = False
                        break
                if not ok:
                    break
                length += 1
            occurrences = []
            for f, p in chosen:
                for k in range(p, p + length):
                    used[f][k] = 1
                sig = files[f][1]
                occurrences.append({"path": files[f][0], "start": sig[p][0], "end": sig[p + length - 1][0]})
            first_path, first_sig = files[chosen[0][0]]
            start_line = first_sig[chosen[0][1]][0]
            original = contents[first_path].splitlines()
            preview = "\n".join(ln[:120] for ln in original[start_line - 1 : start_line + 5])
            blocks.append({"lines": length, "occurrences": occurrences, "preview": preview})
            pos += length

    blocks.sort(key=lambda b: (-b["lines"] * len(b["occurrences"]), b["occurrences"][0]["path"]))
    by_file: dict[str, dict] = {}
    duplicated = 0
    for fi, (path, _sig) in enumerate(files):
        n = sum(used[fi])
        duplicated += n
        if n:
            by_file[path] = {"duplicated_lines": n, "pct": round(100 * n / max(1, len(seqs[fi])), 1)}
    return {
        "blocks": blocks,
        "block_count": len(blocks),
        "duplicated_lines": duplicated,
        "total_lines": total_lines,
        "pct": round(100 * duplicated / total_lines, 1) if total_lines else 0.0,
        "by_file": by_file,
    }


# --------------------------------------------------------------------------
# A whole repository
# --------------------------------------------------------------------------

def _grade(score: int) -> str:
    if score >= 85:
        return "A"
    if score >= 70:
        return "B"
    if score >= 55:
        return "C"
    if score >= 40:
        return "D"
    return "E"


def _file_score(info: dict, duplication_pct: float) -> int:
    score = 100.0
    cx = info["complexity"]
    if info["functions"]:
        score -= min(25.0, max(0.0, cx["avg"] - 5) * 2.5)
        score -= min(15.0, max(0.0, cx["max"] - 10) * 0.75)
    weights = {"high": 5.0, "medium": 2.0, "low": 0.5}
    weighted = sum(
        weights[ANTIPATTERNS[pid][1]] * n if pid != "high-complexity" else 2.0 * n
        for pid, n in info["antipattern_counts"].items()
    )
    score -= min(25.0, 100.0 * weighted / max(1, info["sloc"]))
    score -= min(20.0, 0.5 * duplication_pct)
    docs = info["docstrings"]
    if docs["total"]:
        score -= 10.0 * (1 - docs["documented"] / docs["total"])
    return int(round(max(0.0, min(100.0, score))))


def analyze_repo(contents: dict[str, str], lang_of: dict[str, str]) -> dict:
    """Metrics for every source file of a scan, rolled up for the repository."""
    infos: dict[str, dict] = {}
    for path in sorted(contents):
        lang = lang_of.get(path, "")
        if lang in SOURCE_LANGS:
            infos[path] = analyze_file(path, lang, contents[path])
    try:
        dup = find_duplicates(contents, lang_of)
    except Exception:  # noqa: BLE001
        dup = {"blocks": [], "block_count": 0, "duplicated_lines": 0, "total_lines": 0, "pct": 0.0, "by_file": {}}

    files: dict[str, dict] = {}
    hotspots: list[dict] = []
    findings: list[dict] = []
    by_id: dict[str, int] = {}
    distribution = {"low": 0, "moderate": 0, "high": 0, "very_high": 0}
    total_functions = 0
    complexity_sum = 0
    complexity_max = 0
    documented = documentable = 0
    sloc = comment_lines = 0
    weighted_score = 0.0

    for path, info in infos.items():
        dup_pct = dup["by_file"].get(path, {}).get("pct", 0.0)
        score = _file_score(info, dup_pct)
        docs = info["docstrings"]
        files[path] = {
            "lang": info["lang"], "exact": info["exact"], "sloc": info["sloc"],
            "functions": len(info["functions"]),
            "complexity_max": info["complexity"]["max"], "complexity_avg": info["complexity"]["avg"],
            "docstring_pct": round(100 * docs["documented"] / docs["total"], 1) if docs["total"] else None,
            "antipatterns": sum(info["antipattern_counts"].values()),
            "duplication_pct": dup_pct, "score": score, "grade": _grade(score),
        }
        sloc += info["sloc"]
        comment_lines += info["comment_lines"]
        weighted_score += score * info["sloc"]
        documented += docs["documented"]
        documentable += docs["total"]
        for pid, n in info["antipattern_counts"].items():
            by_id[pid] = by_id.get(pid, 0) + n
        findings.extend({"path": path, **a} for a in info["antipatterns"])
        for f in info["functions"]:
            total_functions += 1
            complexity_sum += f["complexity"]
            complexity_max = max(complexity_max, f["complexity"])
            band = "low" if f["complexity"] <= 5 else "moderate" if f["complexity"] <= 10 \
                else "high" if f["complexity"] <= 20 else "very_high"
            distribution[band] += 1
            hotspots.append({
                "path": path, "name": f["name"], "line": f["line"], "end_line": f["end_line"],
                "length": f["length"], "complexity": f["complexity"],
                "max_nesting": f["max_nesting"], "params": f["params"],
            })

    hotspots.sort(key=lambda h: (-h["complexity"], -h["length"], h["path"], h["line"]))
    findings.sort(key=lambda a: (_SEV_RANK.get(a["severity"], 3), a["path"], a["line"]))
    by_severity = {"high": 0, "medium": 0, "low": 0}
    for a_id, n in by_id.items():
        if a_id != "high-complexity":
            by_severity[ANTIPATTERNS[a_id][1]] += n
    # high-complexity is medium or high depending on the function
    for info in infos.values():
        for f in info["functions"]:
            if f["complexity"] >= 21:
                by_severity["high"] += 1
            elif f["complexity"] >= 11:
                by_severity["medium"] += 1

    repo_score = int(round(weighted_score / sloc)) if sloc else 100
    return {
        "summary": {
            "files_analyzed": len(infos),
            "functions": total_functions,
            "sloc": sloc,
            "comment_ratio": round(comment_lines / (sloc + comment_lines), 3) if (sloc + comment_lines) else 0.0,
            "complexity": {
                "avg": round(complexity_sum / total_functions, 2) if total_functions else 0.0,
                "max": complexity_max,
                "distribution": distribution,
            },
            "docstrings": {
                "documented": documented, "total": documentable,
                "pct": round(100 * documented / documentable, 1) if documentable else None,
            },
            "antipatterns": {
                "total": sum(by_id.values()),
                "by_severity": by_severity,
                "by_id": sorted(
                    ({"id": pid, "title": ANTIPATTERNS[pid][0], "severity": ANTIPATTERNS[pid][1], "count": n}
                     for pid, n in by_id.items()),
                    key=lambda r: (-r["count"], r["id"]),
                ),
            },
            "duplication": {
                "pct": dup["pct"], "duplicated_lines": dup["duplicated_lines"],
                "total_lines": dup["total_lines"], "blocks": dup["block_count"],
            },
            "maintainability": {"score": repo_score, "grade": _grade(repo_score)},
            "exact_files": sum(1 for i in infos.values() if i["exact"]),
            "estimated_files": sum(1 for i in infos.values() if not i["exact"]),
        },
        "files": files,
        "hotspots": hotspots[:15],
        "antipatterns": findings[:80],
        "duplicates": dup["blocks"][:12],
    }
