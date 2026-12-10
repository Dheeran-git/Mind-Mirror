"""Python-aware checks for the risk scanner.

The scanner's regex rules see text. This module sees Python's syntax tree, so
it reports real call sites: nothing inside a comment, a string or a docstring,
and nothing that depends on how a line happens to be formatted.

Two services for risk_engine:

`ignored_spans(code, tree)`
    Character ranges of comments and docstrings, so regex matches that begin
    inside one can be dropped ("# never use eval(x)" is not a finding).

`findings(code, tree)`
    The AST checks. Each finding is a plain dict {rule, title, severity,
    line, category, hint}; risk_engine turns them into its Finding type.

Taint tracking is deliberately simple. Inside one function (or the module
body) a name is "request data" when it is assigned from request.args /
request.form / request.json / input() / sys.argv, from the parameters of a
route handler, or from any expression that mentions such a name. It is
flow-insensitive: a name tainted anywhere in the function is tainted
everywhere in it. Passing a value through a known sanitiser
(secure_filename, int, basename, ...) clears it.
"""
from __future__ import annotations

import ast
import io
import re
import tokenize
import warnings

from .source_text import normalize_source

_FUNC = (ast.FunctionDef, ast.AsyncFunctionDef)

# keywords assembled from fragments, as in risk_engine
_EX = "ex" + "ec"
_EV = "ev" + "al"
_PIC = "pic" + "kle"

_REQUEST_BASES = {"request", "req"}
_REQUEST_ATTRS = {
    "args", "form", "json", "values", "data", "files", "cookies", "headers", "GET", "POST",
    "query_params", "body", "params", "query", "view_args", "path_params",
}
_ROUTE_DECORATORS = {"route", "get", "post", "put", "delete", "patch", "websocket", "api_view"}
_SANITISERS = {
    "secure_filename", "basename", "escape", "quote", "quote_plus", "int", "float", "bool",
    "len", "UUID", "safe_join", "abspath_checked", "bleach", "clean", "hexdigest", "isoformat",
}
_SECURITY_NAME = re.compile(
    r"(token|secret|passw|otp|nonce|salt|session|csrf|reset|api_?key|auth|verification|credential)", re.I)
_SQL = re.compile(
    r"\b(?:select\b[\s\S]*\bfrom\b|insert\s+into\b|update\b[\s\S]*\bset\b|delete\s+from\b|"
    r"drop\s+table\b|where\b[\s\S]*=)", re.I)
_EXECUTE_METHODS = {"execute", "executemany", "executescript", "exec_driver_sql", "raw"}
_QUERY_METHODS = _EXECUTE_METHODS | {"query", "read_sql", "read_sql_query"}
_HTTP_METHODS = {"get", "post", "put", "delete", "head", "patch", "request", "urlopen", "fetch"}
_HTTP_BASES = {"requests", "httpx", "urllib", "urllib2", "aiohttp", "session", "client", "http"}
_FILE_CALLS = {
    "open", "io.open", "send_file", "os.remove", "os.unlink", "os.rmdir", "shutil.rmtree",
    "os.listdir", "codecs.open",
}
_DECODERS = {"b64decode", "decompress", "unhexlify", "fromhex", "loads", "decode", "b32decode",
             "a2b_base64", "atob"}
# Loaders that construct arbitrary Python objects. A loader with any other
# name is a project's own subclass, which cannot be judged from here.
_UNSAFE_YAML_LOADERS = {"Loader", "CLoader", "UnsafeLoader", "CUnsafeLoader", "FullLoader", "CFullLoader"}
_GUARDS = {
    # a call to one of these in the same function means the value is checked
    "redirect": re.compile(r"safe|allowed_host|validate|same_origin|is_local", re.I),
    "path": re.compile(r"safe_join|secure_filename|is_relative_to|commonpath|commonprefix|validate", re.I),
    "url": re.compile(r"allow_?list|white_?list|is_allowed|allowed_host|validate|is_safe", re.I),
}
_RANDOM_FUNCS = {"random", "randint", "randrange", "choice", "choices", "getrandbits", "sample", "uniform"}


# --------------------------------------------------------------------------
# Parsing and comment / docstring spans
# --------------------------------------------------------------------------

def parse(code: str) -> ast.Module | None:
    """The syntax tree, or None when the text is not Python that parses."""
    code = normalize_source(code)
    try:
        with warnings.catch_warnings():
            # the code being scanned may use invalid escapes and the like;
            # that is its problem, not something to print from here
            warnings.simplefilter("ignore")
            return ast.parse(code)
    except (SyntaxError, ValueError, RecursionError, MemoryError):
        return None


def _line_starts(code: str) -> list[int]:
    starts = [0]
    for i, ch in enumerate(code):
        if ch == "\n":
            starts.append(i + 1)
    return starts


def ignored_spans(code: str, tree: ast.Module) -> list[tuple[int, int]]:
    """Sorted [start, end) character ranges of comments and docstrings."""
    starts = _line_starts(code)
    lines = code.split("\n")

    def offset(line: int, byte_col: int) -> int:
        text = lines[line - 1] if 0 < line <= len(lines) else ""
        chars = len(text.encode("utf-8")[:byte_col].decode("utf-8", errors="ignore"))
        return starts[line - 1] + chars if 0 < line <= len(starts) else len(code)

    spans: list[tuple[int, int]] = []
    try:
        for tok in tokenize.generate_tokens(io.StringIO(code).readline):
            if tok.type == tokenize.COMMENT:
                row, col = tok.start
                begin = starts[row - 1] + col
                spans.append((begin, begin + len(tok.string)))
    except (tokenize.TokenError, IndentationError, SyntaxError):
        pass
    for node in ast.walk(tree):
        if isinstance(node, ast.Expr) and isinstance(node.value, ast.Constant) \
                and isinstance(node.value.value, str):
            spans.append((
                offset(node.lineno, node.col_offset),
                offset(node.end_lineno or node.lineno, node.end_col_offset or 0),
            ))
    spans.sort()
    return spans


def string_spans(code: str) -> list[tuple[int, int, bool]]:
    """Sorted (start, end, holds_line_breaks) ranges of plain string literals.

    f-strings are left out: text inside one is code that runs. A literal that
    holds line breaks, typed or as "\\n", is how a file carries a sample of
    other code (a test fixture, a prompt, a template).
    """
    starts = _line_starts(code)
    spans: list[tuple[int, int, bool]] = []
    try:
        for tok in tokenize.generate_tokens(io.StringIO(code).readline):
            if tok.type != tokenize.STRING:
                continue
            text = tok.string
            quote = min((i for i in (text.find("'"), text.find('"')) if i >= 0), default=0)
            if "f" in text[:quote].lower():
                continue                    # Python before 3.12 gives an f-string as one STRING
            begin = starts[tok.start[0] - 1] + tok.start[1]
            end = starts[tok.end[0] - 1] + tok.end[1]
            spans.append((begin, end, tok.start[0] != tok.end[0] or "\\n" in text))
    except (tokenize.TokenError, IndentationError, SyntaxError):
        pass
    spans.sort()
    return spans


_RUNS_TEXT = {"exec", "eval", "compile", "execfile", "run_code", "runsource", "run_string"}


def runs_text_as_code(tree: ast.Module) -> bool:
    """True when the file executes text somewhere (exec, eval, compile): then a
    string that holds code is not just a sample, it may be what runs."""
    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            name = node.func.id if isinstance(node.func, ast.Name) else (
                node.func.attr if isinstance(node.func, ast.Attribute) else "")
            if name in _RUNS_TEXT:
                return True
    return False


def generic_comment_spans(code: str) -> list[tuple[int, int]]:
    """Comment ranges of C-family text (// and /* */), used for everything
    that is not Python. `#` is not treated as a comment marker here: in YAML,
    shell and Markdown it means other things, and those files matter."""
    spans: list[tuple[int, int]] = []
    i, n = 0, len(code)
    quote = ""
    while i < n:
        ch = code[i]
        if quote:
            if ch == "\\":
                i += 2
                continue
            if ch == quote or (ch == "\n" and quote != "`"):
                quote = ""
            i += 1
            continue
        if ch in "\"'`":
            quote = ch
        elif code.startswith("//", i) and (i == 0 or code[i - 1] != ":"):
            end = code.find("\n", i)
            end = n if end < 0 else end
            spans.append((i, end))
            i = end
            continue
        elif code.startswith("/*", i):
            end = code.find("*/", i + 2)
            end = n if end < 0 else end + 2
            spans.append((i, end))
            i = end
            continue
        i += 1
    return spans


# --------------------------------------------------------------------------
# Small helpers over expressions
# --------------------------------------------------------------------------

def _dotted(node: ast.AST) -> str:
    """`os.path.join` for an attribute chain, `open` for a name, else ''."""
    parts: list[str] = []
    while isinstance(node, ast.Attribute):
        parts.append(node.attr)
        node = node.value
    if isinstance(node, ast.Name):
        parts.append(node.id)
    elif isinstance(node, ast.Call):
        inner = _dotted(node.func)
        parts.append(inner + "()" if inner else "()")
    else:
        return ""
    return ".".join(reversed(parts))


def _is_const(node: ast.AST | None) -> bool:
    if node is None:
        return True
    if isinstance(node, ast.Constant):
        return True
    if isinstance(node, (ast.Tuple, ast.List, ast.Set)):
        return all(_is_const(e) for e in node.elts)
    if isinstance(node, ast.JoinedStr):
        return not any(isinstance(v, ast.FormattedValue) for v in node.values)
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
        return _is_const(node.left) and _is_const(node.right)
    return False


def _const_text(node: ast.AST) -> str:
    """The literal text inside an expression that builds a string."""
    out: list[str] = []
    for n in ast.walk(node):
        if isinstance(n, ast.Constant) and isinstance(n.value, str):
            out.append(n.value)
    return " ".join(out)


def _kw(call: ast.Call, name: str) -> ast.AST | None:
    return next((k.value for k in call.keywords if k.arg == name), None)


def _is_true(node: ast.AST | None) -> bool:
    return isinstance(node, ast.Constant) and node.value is True


def _is_false(node: ast.AST | None) -> bool:
    return isinstance(node, ast.Constant) and node.value is False


def _request_access(node: ast.AST) -> bool:
    """True when the expression reads request data, stdin or argv."""
    for n in ast.walk(node):
        if isinstance(n, ast.Attribute):
            base = n.value
            if n.attr in _REQUEST_ATTRS and (
                (isinstance(base, ast.Name) and base.id in _REQUEST_BASES)
                or (isinstance(base, ast.Attribute) and base.attr == "request")
            ):
                return True
            if n.attr == "argv" and isinstance(base, ast.Name) and base.id == "sys":
                return True
        elif isinstance(n, ast.Call):
            f = n.func
            if isinstance(f, ast.Name) and f.id in {"input", "raw_input"}:
                return True
            if isinstance(f, ast.Attribute) and f.attr == "get_json":
                return True
    return False


def _names(node: ast.AST) -> set[str]:
    return {n.id for n in ast.walk(node) if isinstance(n, ast.Name)}


def _target_names(target: ast.AST) -> set[str]:
    if isinstance(target, ast.Name):
        return {target.id}
    if isinstance(target, (ast.Tuple, ast.List)):
        out: set[str] = set()
        for e in target.elts:
            out |= _target_names(e)
        return out
    if isinstance(target, ast.Starred):
        return _target_names(target.value)
    return set()


# --------------------------------------------------------------------------
# Scopes
# --------------------------------------------------------------------------

def _scope_nodes(scope: ast.AST) -> list[ast.AST]:
    """Every node of a function or module, not descending into nested functions."""
    out: list[ast.AST] = []
    stack = list(ast.iter_child_nodes(scope))
    while stack:
        node = stack.pop()
        out.append(node)
        if isinstance(node, _FUNC):
            continue
        stack.extend(ast.iter_child_nodes(node))
    return out


def _is_route_handler(func: ast.AST) -> bool:
    for dec in getattr(func, "decorator_list", []):
        target = dec.func if isinstance(dec, ast.Call) else dec
        if isinstance(target, ast.Attribute) and target.attr in _ROUTE_DECORATORS:
            return True
    return False


class _Scope:
    def __init__(self, scope: ast.AST, inherited: set[str]):
        self.nodes = _scope_nodes(scope)
        self.name = getattr(scope, "name", "")
        self.tainted: set[str] = set(inherited)
        if isinstance(scope, _FUNC) and _is_route_handler(scope):
            a = scope.args
            self.tainted |= {
                x.arg for x in (*a.posonlyargs, *a.args, *a.kwonlyargs)
                if x.arg not in {"self", "cls", "request", "req", "db", "session"}
            }
        self.built: dict[str, tuple[int, str]] = {}      # name -> (line built, literal text)
        self._solve()
        called = {
            _dotted(n.func).rsplit(".", 1)[-1] for n in self.nodes if isinstance(n, ast.Call)
        }
        self.guarded = {
            kind for kind, rx in _GUARDS.items() if any(rx.search(name) for name in called if name)
        }

    def is_tainted(self, expr: ast.AST | None) -> bool:
        if expr is None:
            return False
        if isinstance(expr, ast.Call):
            last = _dotted(expr.func).rsplit(".", 1)[-1]
            if last in _SANITISERS:
                return False
        return _request_access(expr) or bool(_names(expr) & self.tainted)

    def is_direct(self, expr: ast.AST | None) -> bool:
        """The expression itself reads request data (not through a variable)."""
        return expr is not None and _request_access(expr)

    def dynamic_string(self, expr: ast.AST | None) -> tuple[int, str] | None:
        """(line, literal text) when `expr` builds a string from non-constant parts."""
        if expr is None:
            return None
        if isinstance(expr, ast.Name) and expr.id in self.built:
            return self.built[expr.id]
        if isinstance(expr, ast.JoinedStr):
            if any(isinstance(v, ast.FormattedValue) for v in expr.values):
                return expr.lineno, _const_text(expr)
            return None
        if isinstance(expr, ast.BinOp):
            text = _const_text(expr)
            if isinstance(expr.op, ast.Add) and text and not _is_const(expr):
                return expr.lineno, text
            if isinstance(expr.op, ast.Mod) and isinstance(expr.left, (ast.Constant, ast.JoinedStr)) \
                    and isinstance(getattr(expr.left, "value", ""), str) and not _is_const(expr.right):
                return expr.lineno, text
            return None
        if isinstance(expr, ast.Call) and isinstance(expr.func, ast.Attribute) and expr.func.attr == "format" \
                and isinstance(expr.func.value, ast.Constant) and isinstance(expr.func.value.value, str) \
                and (expr.args or expr.keywords) \
                and not all(_is_const(a) for a in [*expr.args, *[k.value for k in expr.keywords]]):
            return expr.lineno, expr.func.value.value
        return None

    def _solve(self) -> None:
        assigns: list[tuple[list[ast.AST], ast.AST | None, ast.AST]] = []
        for node in self.nodes:
            if isinstance(node, ast.Assign):
                assigns.append((list(node.targets), node.value, node))
            elif isinstance(node, (ast.AnnAssign, ast.AugAssign)) and node.value is not None:
                assigns.append(([node.target], node.value, node))
            elif isinstance(node, (ast.For, ast.AsyncFor)):
                assigns.append(([node.target], node.iter, node))
            elif isinstance(node, (ast.With, ast.AsyncWith)):
                for item in node.items:
                    if item.optional_vars is not None:
                        assigns.append(([item.optional_vars], item.context_expr, node))
            elif isinstance(node, ast.NamedExpr):
                assigns.append(([node.target], node.value, node))
        assigns.sort(key=lambda a: (getattr(a[2], "lineno", 0), getattr(a[2], "col_offset", 0)))

        for _ in range(4):
            changed = False
            for targets, value, node in assigns:
                names: set[str] = set()
                for t in targets:
                    names |= _target_names(t)
                if not names:
                    continue
                if self.is_tainted(value) and not names <= self.tainted:
                    self.tainted |= names
                    changed = True
                built = self.dynamic_string(value)
                if built is not None and len(names) == 1:
                    name = next(iter(names))
                    line, text = built
                    if isinstance(node, ast.AugAssign) and name in self.built:
                        line, text = self.built[name][0], self.built[name][1] + " " + text
                    elif isinstance(value, ast.Name):
                        pass                      # alias of an already-built string: keep its line
                    else:
                        line = getattr(value, "lineno", line)
                    if self.built.get(name) != (line, text):
                        self.built[name] = (line, text)
                        changed = True
            if not changed:
                break


# --------------------------------------------------------------------------
# The checks
# --------------------------------------------------------------------------

def findings(code: str, tree: ast.Module) -> list[dict]:
    """Every AST finding for a parsed Python file, in source order."""
    out: list[dict] = []
    seen: set[tuple[str, int]] = set()

    def report(rule: str, node_or_line, title: str, severity: str, category: str, hint: str) -> None:
        line = node_or_line if isinstance(node_or_line, int) else getattr(node_or_line, "lineno", 1)
        if (rule, line) in seen:
            return
        seen.add((rule, line))
        out.append({"rule": rule, "title": title, "severity": severity, "line": line,
                    "category": category, "hint": hint})

    imports: set[str] = set()
    from_jinja: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imports |= {a.name.split(".")[0] for a in node.names}
        elif isinstance(node, ast.ImportFrom) and node.module:
            imports.add(node.module.split(".")[0])
            if node.module.split(".")[0] == "jinja2":
                from_jinja |= {a.asname or a.name for a in node.names}

    module_scope = _Scope(tree, set())
    scopes: list[tuple[ast.AST, _Scope]] = [(tree, module_scope)]
    for node in ast.walk(tree):
        if isinstance(node, _FUNC):
            scopes.append((node, _Scope(node, module_scope.tainted)))

    for scope_node, scope in scopes:
        # names a `random` call is being assigned to, per statement
        assigned_for: dict[int, set[str]] = {}
        for node in scope.nodes:
            if isinstance(node, (ast.Assign, ast.AnnAssign)) and node.value is not None:
                targets = node.targets if isinstance(node, ast.Assign) else [node.target]
                names: set[str] = set()
                for t in targets:
                    names |= _target_names(t)
                    if isinstance(t, ast.Attribute):
                        names.add(t.attr)
                for sub in ast.walk(node.value):
                    assigned_for[id(sub)] = names
            elif isinstance(node, ast.Return) and node.value is not None:
                for sub in ast.walk(node.value):
                    assigned_for.setdefault(id(sub), set())

        for node in scope.nodes:
            # --- SQL assembled outside a call: flag where it is built
            if isinstance(node, (ast.Assign, ast.AugAssign, ast.AnnAssign, ast.Return)) and node.value is not None:
                built = scope.dynamic_string(node.value) if not isinstance(node.value, ast.Name) else None
                if built and _SQL.search(built[1]):
                    report("PY_SQL_BUILT", built[0], "SQL built with string formatting", "high", "injection",
                           "Pass values as bound parameters: execute(sql, params). Never format them into the SQL text.")

            if isinstance(node, ast.Attribute) and node.attr == "CERT_NONE" \
                    and isinstance(node.value, ast.Name) and node.value.id == "ssl":
                report("PY_TLS_VERIFY_OFF", node, "TLS certificate verification disabled (ssl.CERT_NONE)",
                       "medium", "crypto", "Keep certificate verification on; trust a private CA explicitly if needed.")
            if isinstance(node, ast.Assign) and _is_false(node.value) and any(
                isinstance(t, ast.Attribute) and t.attr == "check_hostname" for t in node.targets
            ):
                report("PY_TLS_VERIFY_OFF", node, "TLS hostname verification disabled (check_hostname = False)",
                       "medium", "crypto", "Keep hostname checking on; without it any valid certificate is accepted.")

            if not isinstance(node, ast.Call):
                continue
            name = _dotted(node.func)
            last = name.rsplit(".", 1)[-1]
            first = node.args[0] if node.args else None

            # ---- dynamic execution
            if name == _EX and first is not None and not _is_const(first):
                decoded = any(
                    isinstance(n, ast.Call) and _dotted(n.func).rsplit(".", 1)[-1] in _DECODERS
                    for n in ast.walk(first)
                )
                report("PY_EXEC_DYNAMIC", node,
                       f"{_EX}() of decoded data" if decoded else f"{_EX}() of a computed value",
                       "critical", "rce", f"Never {_EX}() data. Use an explicit dispatch table of known functions.")
            elif name == _EV and first is not None and not _is_const(first):
                direct = scope.is_tainted(first)
                decoded = any(
                    isinstance(n, ast.Call) and _dotted(n.func).rsplit(".", 1)[-1] in _DECODERS
                    for n in ast.walk(first)
                )
                report("PY_EVAL_DYNAMIC", node,
                       f"{_EV}() of request data" if direct
                       else f"{_EV}() of decoded data" if decoded else f"{_EV}() of a computed value",
                       "critical" if direct or decoded else "high", "rce",
                       "Replace with ast.literal_eval or a real parser.")
            elif name == "__import__" and first is not None and not _is_const(first):
                report("PY_DYNAMIC_IMPORT", node, "Import of a computed module name", "medium", "rce",
                       "Import from a fixed allow-list of module names.")

            # ---- shell commands
            elif name in {"os.system", "os.popen", "commands.getoutput", "commands.getstatusoutput",
                          "subprocess.getoutput", "subprocess.getstatusoutput"}:
                if first is not None and not _is_const(first):
                    report("PY_SHELL_DYNAMIC", node, f"Shell command built from a variable ({name})",
                           "high", "injection", "Pass argv as a list to subprocess.run without a shell.")
            elif name.startswith("subprocess.") and _is_true(_kw(node, "shell")):
                if first is not None and not _is_const(first):
                    report("PY_SHELL_DYNAMIC", node, "Shell command built from a variable (shell=True)",
                           "high", "injection", "Pass argv as a list and drop shell=True.")

            # ---- SQL passed straight to a query method
            if last in _QUERY_METHODS and first is not None:
                built = scope.dynamic_string(first)
                if built and (last in _EXECUTE_METHODS or _SQL.search(built[1])):
                    report("PY_SQL_BUILT", built[0], "SQL built with string formatting", "high", "injection",
                           "Pass values as bound parameters: execute(sql, params). Never format them into the SQL text.")

            # ---- deserialisation
            if name in {f"{_PIC}.load", f"{_PIC}.loads", f"c{_PIC.capitalize()}.load", f"c{_PIC.capitalize()}.loads",
                        "dill.load", "dill.loads", "marshal.load", "marshal.loads", "jsonpickle.decode",
                        "yaml.unsafe_load", "pandas.read_pickle", "pd.read_pickle"}:
                report("PY_UNSAFE_DESERIALIZE", node, f"{name}() can run code from the data it loads",
                       "high", "deserialization", "Use JSON, or sign and verify the data before loading it.")
            elif name in {"yaml.load", "yaml.load_all"}:
                loader = _kw(node, "Loader") or (node.args[1] if len(node.args) > 1 else None)
                if loader is None or _dotted(loader).rsplit(".", 1)[-1] in _UNSAFE_YAML_LOADERS:
                    report("PY_UNSAFE_DESERIALIZE", node, "yaml.load without a safe loader", "high",
                           "deserialization", "Use yaml.safe_load, or pass Loader=yaml.SafeLoader.")
            elif name == "torch.load" and not _is_true(_kw(node, "weights_only")):
                report("PY_UNSAFE_MODEL_LOAD", node, "torch.load can run code from the file it loads",
                       "medium", "deserialization", "Pass weights_only=True, or load safetensors files.")
            elif last == "load" and name.split(".")[0] in {"numpy", "np"} and _is_true(_kw(node, "allow_pickle")):
                report("PY_UNSAFE_MODEL_LOAD", node, "numpy.load with allow_pickle=True can run code",
                       "medium", "deserialization", "Leave allow_pickle off and store plain arrays.")

            # ---- templates and HTML
            if last == "render_template_string" and first is not None and not _is_const(first):
                report("PY_TEMPLATE_INJECTION", node, "Server-side template injection (render_template_string)",
                       "high", "injection", "Render a fixed template and pass the values as template variables.")
            elif (name == "jinja2.Template" or (name == "Template" and "Template" in from_jinja)) \
                    and first is not None and not _is_const(first):
                report("PY_TEMPLATE_INJECTION", node, "Server-side template injection (jinja2.Template)",
                       "high", "injection", "Compile fixed templates only; pass user values as variables.")
            elif last in {"Markup", "mark_safe"} and first is not None \
                    and (scope.dynamic_string(first) or scope.is_tainted(first)):
                report("PY_XSS_MARKUP", node, f"HTML marked safe from a computed string ({last})",
                       "medium", "xss", "Escape the values first, or build the HTML in a template.")
            if _is_false(_kw(node, "autoescape")):
                report("PY_XSS_AUTOESCAPE", node, "Template auto-escaping turned off", "medium", "xss",
                       "Leave autoescape on so values are escaped by default.")

            # ---- files and archives
            if name in _FILE_CALLS and scope.is_tainted(first) and "path" not in scope.guarded:
                direct = scope.is_direct(first)
                report("PY_PATH_TRAVERSAL", node, f"File path taken from request data ({name})",
                       "high" if direct else "medium", "path-traversal",
                       "Resolve the path and check it stays inside the directory you mean to serve.")
            elif last == "extractall" and "tarfile" in imports and not node.args \
                    and _kw(node, "filter") is None and _kw(node, "members") is None:
                report("PY_TAR_EXTRACT", node, "Archive extracted without checking member paths",
                       "medium", "path-traversal", "Pass filter=\"data\" (Python 3.12+) or validate each member's path.")

            # ---- outbound requests
            url = first if first is not None else _kw(node, "url")
            base = name.split(".")[0].lower()
            if last in _HTTP_METHODS and (base in _HTTP_BASES or last == "urlopen") and scope.is_tainted(url) \
                    and "url" not in scope.guarded:
                report("PY_SSRF", node, "Outbound request to a URL taken from request data",
                       "high" if scope.is_direct(url) else "medium", "ssrf",
                       "Allow-list the hosts this code may call and reject everything else.")

            # ---- TLS and crypto
            if _is_false(_kw(node, "verify")) and last != "decode":
                report("PY_TLS_VERIFY_OFF", node, "TLS certificate verification disabled (verify=False)",
                       "medium", "crypto", "Remove verify=False; point verify at your CA bundle if you need a private CA.")
            if name == "ssl._create_unverified_context":
                report("PY_TLS_VERIFY_OFF", node, "TLS certificate verification disabled (unverified context)",
                       "medium", "crypto", "Use ssl.create_default_context().")
            if name == "hashlib.new" and isinstance(first, ast.Constant) \
                    and str(first.value).lower() in {"md5", "sha1"}:
                report("PY_WEAK_HASH", node, "Weak cryptographic hash (hashlib.new)", "medium", "crypto",
                       "Use SHA-256 or better for anything security-adjacent.")
            if last == "new" and name.split(".")[-2:-1] and name.split(".")[-2] in {"DES", "DES3", "ARC4", "Blowfish", "ARC2"}:
                report("PY_WEAK_CIPHER", node, f"Weak cipher ({name.split('.')[-2]})", "medium", "crypto",
                       "Use AES-GCM or ChaCha20-Poly1305.")
            if any(isinstance(a, ast.Attribute) and a.attr == "MODE_ECB" for a in node.args) or name.endswith("modes.ECB"):
                report("PY_WEAK_CIPHER", node, "ECB mode leaks patterns in the plaintext", "medium", "crypto",
                       "Use an authenticated mode such as GCM.")
            if name.startswith("random.") and last in _RANDOM_FUNCS:
                context = assigned_for.get(id(node), set()) | {scope.name}
                if any(_SECURITY_NAME.search(c or "") for c in context):
                    report("PY_WEAK_RANDOM", node, "Predictable random number used for a security value",
                           "medium", "crypto", "Use the secrets module (secrets.token_urlsafe, secrets.randbelow).")

            # ---- authentication
            if name.endswith("jwt.decode") or (last == "decode" and name.split(".")[0] in {"jwt", "jose"}):
                options = _kw(node, "options")
                unverified = _is_false(_kw(node, "verify"))
                if isinstance(options, ast.Dict):
                    for k, v in zip(options.keys, options.values):
                        if isinstance(k, ast.Constant) and k.value == "verify_signature" and _is_false(v):
                            unverified = True
                if unverified:
                    report("PY_JWT_UNVERIFIED", node, "JWT decoded without verifying the signature", "high",
                           "auth", "Verify the signature with the expected key and a fixed algorithm list.")
                algos = _kw(node, "algorithms")
                if isinstance(algos, (ast.List, ast.Tuple)) and any(
                    isinstance(e, ast.Constant) and str(e.value).lower() == "none" for e in algos.elts
                ):
                    report("PY_JWT_UNVERIFIED", node, "JWT accepts the unsigned 'none' algorithm", "high",
                           "auth", "List only the signing algorithms you issue tokens with.")
            if last in {"redirect", "HttpResponseRedirect"} and scope.is_tainted(first) \
                    and "redirect" not in scope.guarded:
                report("PY_OPEN_REDIRECT", node, "Open redirect via unchecked request value", "medium", "auth",
                       "Redirect only to paths on an allow-list.")

            # ---- configuration
            if last == "run" and _is_true(_kw(node, "debug")):
                report("PY_DEBUG_SERVER", node, "Debug server enabled (debug=True)", "medium", "config",
                       "Turn the debugger off outside local development: it lets a visitor run code.")

    out.sort(key=lambda f: (f["line"], f["rule"]))
    return out
