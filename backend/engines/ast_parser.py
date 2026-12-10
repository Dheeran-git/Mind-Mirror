"""Turn a code snippet into the 5-layer flow graph the visualiser expects.

Layers: attack flow (untrusted input → function → sensitive operation), dead
code, dependencies, privilege, data sensitivity.

For Python that parses, structure comes from the stdlib `ast` module: which
function contains which line, who calls whom, what is decorated, what is
never referenced. For anything else (JavaScript, broken Python, three-line
snippets) a line-by-line heuristic does the same job less precisely. Either
way the output matches the frontend's `FlowGraph` contract.

What the graph is and is not: it is a map of where the scanner's findings
sit in the code and how control reaches them inside ONE file. It is not a
whole-program taint analysis. "Not called in this file" does not prove a
function is dead, and an edge means "this function contains (or calls) that
operation", not "an exploit path was proven".
"""
from __future__ import annotations

import ast
import re
from dataclasses import dataclass, field

from . import py_scan, sca
from .risk_engine import RiskResult
from .source_text import normalize_source

MAX_FUNCTION_NODES = 8
MAX_INPUT_NODES = 4
MAX_SINK_NODES = 6


@dataclass
class Node:
    id: str
    name: str
    kind: str
    risk: str
    line: int | None = None
    layers: list[str] = field(default_factory=list)
    detail: str = ""
    data_sensitivity: list[str] = field(default_factory=list)


@dataclass
class Edge:
    id: str
    source: str
    target: str
    tainted: bool = False
    label: str | None = None
    layer: str = "attack"


@dataclass
class Func:
    name: str
    line: int
    end: int
    decorated: bool = False
    method: bool = False
    nested: bool = False
    calls: set[str] = field(default_factory=set)


# ---------- heuristics ----------
_INPUT_SOURCES = re.compile(
    r"(request\.(?:args|form|json|values|data|files|cookies|headers|GET|POST|query_params|body)"
    r"|request\.get_json\(|\binput\(|sys\.argv|req\.(?:body|query|params|headers|cookies)"
    r"|event\[|process\.argv|location\.(?:hash|search|href)|document\.cookie)",
)
# Sensitive operations, named in full so the node label reads "db.execute",
# never "db.".
_SINK_RX = re.compile(
    r"(?<![\w.])("
    r"(?:cursor|cur|db|conn|connection|session|engine|pool|client)\.(?:execute|executemany|executescript|query|raw)"
    r"|" + "ev" + r"al|" + "ex" + r"ec|os\.system|os\.popen|subprocess\.\w+|child_process\.\w+"
    r"|pic" + r"kle\.loads?|yaml\.load|yaml\.unsafe_load|marshal\.loads?"
    r"|render_template_string|requests\.\w+|httpx\.\w+|urllib\.request\.urlopen|urlopen|fetch|axios\.\w+"
    r"|res\.redirect|response\.redirect|open|send_file|redirect|document\.write"
    r")\s*\("
    r"|\.(innerHTML|outerHTML)\s*="
)
_PII_HINTS = re.compile(
    r"(e_?mail|phone|\bssn\b|\bdob\b|date_of_birth|address|(?:first|last|full|user)_?name"
    r"|user_?id|\busers?\b|customer|passport|profile)", re.I)
_PCI_HINTS = re.compile(r"(card|cvv|payment|charge|billing|invoice|checkout)", re.I)
_HIPAA_HINTS = re.compile(r"(diagnos|patient|health|medical|\bmrn\b|prescription)", re.I)
_CRED_HINTS = re.compile(r"(password|passwd|token|session|secret|api_?key|credential)", re.I)

_ADMIN_NAME = re.compile(
    r"(admin|superuser|sudo|impersonat|promote|grant_|revoke_|set_role|delete_(?:user|account)|"
    r"reset_password|purge|wipe)", re.I)
_AUTH_CHECK = re.compile(
    r"(login_required|permission|require_role|requires_auth|admin_only|is_admin|is_staff|"
    r"is_superuser|has_perm|has_role|authorize|current_user|abort\(\s*40[13]|PermissionDenied|"
    r"Forbidden|verify_token|Depends\()", re.I)

_SEV_RANK = {"critical": 4, "high": 3, "medium": 2, "low": 1, "info": 0}


def _severity_to_risk(sev: str) -> str:
    return sev if sev in {"critical", "high", "medium", "low"} else "low"


def _classify_sensitivity(text: str) -> list[str]:
    tags: list[str] = []
    if _PII_HINTS.search(text):
        tags.append("PII")
    if _PCI_HINTS.search(text):
        tags.append("PCI-DSS")
    if _HIPAA_HINTS.search(text):
        tags.append("HIPAA")
    if _CRED_HINTS.search(text):
        tags.append("Credentials")
    return tags


def _unique(items: list[str]) -> list[str]:
    return list(dict.fromkeys(items))


def _strip_comment(line: str) -> str:
    """The code part of a line: everything before a `#` or `//` comment that
    is not inside a string literal."""
    quote: str | None = None
    i = 0
    while i < len(line):
        ch = line[i]
        if quote:
            if ch == "\\":
                i += 2
                continue
            if ch == quote:
                quote = None
        elif ch in "\"'`":
            quote = ch
        elif ch == "#" or (ch == "/" and line[i + 1 : i + 2] == "/"):
            # "#" also opens CSS colours and C preprocessor lines, and "//"
            # appears in URLs; those sit inside strings or are harmless to cut.
            return line[:i]
        i += 1
    return line


# ---------- structure ----------

def _python_structure(code: str) -> tuple[list[Func], set[int], set[str], set[str]] | None:
    """(functions, lines that are only docstrings, names referenced anywhere,
    names in __all__) for Python that parses; None otherwise."""
    tree = py_scan.parse(code)
    if tree is None:
        return None

    imported: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported.update((a.asname or a.name).split(".")[0] for a in node.names)
        elif isinstance(node, ast.ImportFrom):
            imported.update(a.asname or a.name for a in node.names)

    def called_names(body_root: ast.AST) -> set[str]:
        out: set[str] = set()
        for n in ast.walk(body_root):
            if isinstance(n, ast.Call):
                f = n.func
                if isinstance(f, ast.Name):
                    out.add(f.id)
                elif isinstance(f, ast.Attribute):
                    # pkg.load() is the package's function, not a local `load`.
                    if not (isinstance(f.value, ast.Name) and f.value.id in imported):
                        out.add(f.attr)
        return out

    funcs: list[Func] = []

    def visit(node: ast.AST, in_class: bool, in_func: bool) -> None:
        for child in ast.iter_child_nodes(node):
            if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)):
                funcs.append(Func(
                    name=child.name,
                    line=child.lineno,
                    end=getattr(child, "end_lineno", child.lineno) or child.lineno,
                    decorated=bool(child.decorator_list),
                    method=in_class,
                    nested=in_func,
                    calls=called_names(child),
                ))
                visit(child, False, True)
            elif isinstance(child, ast.ClassDef):
                visit(child, True, in_func)
            else:
                visit(child, in_class, in_func)

    visit(tree, False, False)

    doc_lines: set[int] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Expr) and isinstance(node.value, ast.Constant) \
                and isinstance(node.value.value, str):
            doc_lines.update(range(node.lineno, (node.end_lineno or node.lineno) + 1))

    # Any use of a name counts as a reference: a call, a callback handed to
    # another function, an entry in a dispatch table.
    referenced = called_names(tree)
    for node in ast.walk(tree):
        if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Load):
            referenced.add(node.id)

    exported: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Assign) and any(
            isinstance(t, ast.Name) and t.id == "__all__" for t in node.targets
        ) and isinstance(node.value, (ast.List, ast.Tuple)):
            exported.update(
                e.value for e in node.value.elts
                if isinstance(e, ast.Constant) and isinstance(e.value, str)
            )
    return funcs, doc_lines, referenced, exported


_FUNC_START_RXS = (
    re.compile(r"^\s*(?:export\s+)?(?:default\s+)?(?:async\s+)?function\s*\*?\s*(\w+)\s*\("),
    re.compile(r"^\s*(?:export\s+)?(?:const|let|var)\s+(\w+)\s*=\s*(?:async\s*)?(?:\([^)]*\)|\w+)\s*=>"),
    re.compile(r"^\s*(?:export\s+)?(?:const|let|var)\s+(\w+)\s*=\s*(?:async\s+)?function\b"),
    re.compile(r"^\s*(?:async\s+)?def\s+(\w+)\s*\("),
    re.compile(r"^\s*func\s+(?:\([^)]*\)\s*)?(\w+)\s*\("),
    re.compile(r"^\s*(?:pub\s+)?(?:async\s+)?fn\s+(\w+)\s*[(<]"),
)


def _heuristic_structure(clean: list[str]) -> list[Func]:
    starts: list[tuple[str, int, bool]] = []
    for i, ln in enumerate(clean, 1):
        for rx in _FUNC_START_RXS:
            m = rx.match(ln)
            if m:
                starts.append((m.group(1), i, "export" in ln))
                break
    funcs: list[Func] = []
    for idx, (name, line, exported) in enumerate(starts):
        limit = (starts[idx + 1][1] - 1) if idx + 1 < len(starts) else len(clean)
        funcs.append(Func(name=name, line=line, end=_block_end(clean, line, limit), decorated=exported))
    return funcs


def _block_end(clean: list[str], start: int, limit: int) -> int:
    """Last line of the block opening at line `start` (1-based), no later
    than `limit`. Brace languages: where the first `{` is closed again; a
    one-line arrow function ends on its own line. Indented languages: the
    last line indented deeper than the header."""
    header = clean[start - 1]
    if "{" in "".join(clean[start - 1 : min(limit, start + 2)]):
        depth = 0
        opened = False
        for i in range(start, limit + 1):
            for ch in clean[i - 1]:
                if ch == "{":
                    depth += 1
                    opened = True
                elif ch == "}":
                    depth -= 1
            if opened and depth <= 0:
                return i
        return limit
    if header.rstrip().endswith(":"):
        indent = len(header) - len(header.lstrip())
        end = start
        for i in range(start + 1, limit + 1):
            ln = clean[i - 1]
            if not ln.strip():
                continue
            if len(ln) - len(ln.lstrip()) <= indent:
                break
            end = i
        return end
    return start


def _enclosing(funcs: list[Func], line: int) -> Func | None:
    """Innermost function containing `line`."""
    best: Func | None = None
    for f in funcs:
        if f.line <= line <= f.end and (best is None or f.line >= best.line):
            best = f
    return best


def _unreferenced(funcs: list[Func], referenced: set[str], exported: set[str]) -> list[str]:
    """Top-level functions nothing in this file refers to. Decorated functions
    (routes, CLI commands, fixtures), methods, private helpers, entry points
    and tests are left out: a framework or another module calls those."""
    # A file where nothing defined is ever used is a library module: its
    # functions are its public surface, called from elsewhere. Only a file
    # that visibly wires some of its functions up can be said to leave
    # others out.
    if not any(f.decorated or f.name in referenced for f in funcs):
        return []
    out: list[str] = []
    for f in funcs:
        if f.decorated or f.method or f.nested or f.name in exported:
            continue
        if f.name.startswith("_") or f.name == "main" or f.name.startswith("test"):
            continue
        if f.name not in referenced:
            out.append(f.name)
    return _unique(out)


def _privilege_gaps(code_lines: list[str], funcs: list[Func]) -> list[str]:
    gaps: list[str] = []
    for f in funcs:
        if not _ADMIN_NAME.search(f.name):
            continue
        # A decorator sits on the lines just above the def.
        start = max(0, f.line - 4)
        text = "\n".join(code_lines[start : f.end])
        if _AUTH_CHECK.search(text):
            continue
        gaps.append(
            f"Line {f.line}: {f.name}() looks like a privileged operation "
            "but nothing in it checks who is calling"
        )
        if len(gaps) >= 3:
            break
    return gaps


# ---------- graph ----------

def build_graph(code: str, risk: RiskResult) -> dict:
    """Construct nodes + edges that the frontend renders in ReactFlow."""
    code = normalize_source(code)
    lines = code.splitlines()
    nodes: list[Node] = [
        Node(
            id="entry",
            name="Code push",
            kind="input",
            risk="safe",
            layers=["attack"],
            detail="Entry point: the push that triggered the pipeline.",
        )
    ]
    edges: list[Edge] = []
    edge_ids: set[str] = set()

    def link(source: str, target: str, *, tainted: bool = False, label: str | None = None,
             layer: str = "attack") -> None:
        eid = f"e-{source}-{target}"
        if source == target or eid in edge_ids:
            return
        edge_ids.add(eid)
        edges.append(Edge(id=eid, source=source, target=target, tainted=tainted, label=label, layer=layer))

    # 1. structure
    parsed = _python_structure(code)
    if parsed is not None:
        funcs, doc_lines, referenced, exported = parsed
        dead_fns = _unreferenced(funcs, referenced, exported)
    else:
        doc_lines = set()
        funcs = []
        dead_fns = []
    clean = [
        "" if (i in doc_lines) else _strip_comment(ln)
        for i, ln in enumerate(lines, 1)
    ]
    if parsed is None:
        funcs = _heuristic_structure(clean)
        body = "\n".join(clean)
        uses = {f.name: len(re.findall(rf"\b{re.escape(f.name)}\b", body)) for f in funcs}
        if any(f.decorated or uses[f.name] > 1 for f in funcs):   # see _unreferenced
            dead_fns = _unique([
                f.name for f in funcs
                if not f.decorated and not f.name.startswith("_") and f.name != "main"
                and uses[f.name] == 1
            ])

    privilege_gaps = _privilege_gaps(lines, funcs)

    # 2. findings by line
    findings_at: dict[int, list] = {}
    dep_findings = [f for f in risk.findings if f.category == "dependency"]
    for f in risk.findings:
        if f.category != "dependency":
            findings_at.setdefault(f.line, []).append(f)
    for fs in findings_at.values():
        fs.sort(key=lambda f: -_SEV_RANK.get(f.severity, 0))

    # 3. untrusted inputs
    taint_sources: list[str] = []
    input_lines: list[tuple[int, str]] = []
    for i, ln in enumerate(clean, 1):
        m = _INPUT_SOURCES.search(ln)
        if m:
            taint_sources.append(f"line {i}: {lines[i - 1].strip()[:80]}")
            input_lines.append((i, m.group(0).rstrip("(")))
    taint_sources = taint_sources[:12]
    funcs_with_input = {
        f.name for i, _ in input_lines if (f := _enclosing(funcs, i)) is not None
    }

    # 4. sensitive operations: every finding line, plus every call to a sink
    sink_lines: dict[int, str] = {}
    for i, ln in enumerate(clean, 1):
        m = _SINK_RX.search(ln)
        if m:
            sink_lines[i] = (m.group(1) or f".{m.group(2)}")
    candidates: list[tuple[int, int]] = []          # (line, severity rank or -1)
    for i in sorted(set(sink_lines) | set(findings_at)):
        if not (1 <= i <= len(lines)):
            continue
        top = findings_at[i][0] if i in findings_at else None
        candidates.append((i, _SEV_RANK.get(top.severity, 0) if top else -1))
    # Keep the most severe ones when there are too many, then show in file order.
    chosen = sorted(sorted(candidates, key=lambda c: (-c[1], c[0]))[:MAX_SINK_NODES])

    # 5. which functions matter: those holding an input or a chosen operation first
    important = {f.name for i, _ in chosen if (f := _enclosing(funcs, i)) is not None} | funcs_with_input
    ordered = [f for f in funcs if f.name in important] + [f for f in funcs if f.name not in important]
    shown: list[Func] = []
    for f in ordered:
        if f.name not in {s.name for s in shown}:
            shown.append(f)
        if len(shown) >= MAX_FUNCTION_NODES:
            break
    shown.sort(key=lambda f: f.line)
    shown_names = {f.name for f in shown}

    data_sensitivity: list[str] = []

    # input nodes
    for i, what in input_lines[:MAX_INPUT_NODES]:
        nid = f"src-{i}"
        nodes.append(Node(
            id=nid, name=f"Input · line {i}", kind="input", risk="medium", line=i,
            layers=["attack", "privilege"], detail=f"Untrusted input: {what}",
        ))
        link("entry", nid, tainted=True)
        owner = _enclosing(funcs, i)
        if owner is not None and owner.name in shown_names:
            link(nid, f"fn-{owner.name}", tainted=True)

    # function nodes
    for f in shown:
        is_dead = f.name in dead_fns
        sens = _classify_sensitivity(f.name)
        nodes.append(Node(
            id=f"fn-{f.name}",
            name=f"{f.name}()",
            kind="dead" if is_dead else "function",
            risk="dead" if is_dead else "safe",
            line=f.line,
            layers=["attack", "dead"] if is_dead else ["attack"],
            detail=(
                "Not called anywhere in this file. If no other module imports it, "
                "it is dead code that still ships and can still be attacked."
            ) if is_dead else f"Function defined at line {f.line}",
            data_sensitivity=sens,
        ))

    # operation nodes
    assigned_at: dict[int, str] = {}
    for i, _rank in chosen:
        m = re.match(r"\s*(?:(?:const|let|var)\s+)?(\w+)\s*(?::[^=]+)?=(?!=)", clean[i - 1])
        if m:
            assigned_at[i] = m.group(1)
    for i, _rank in chosen:
        line_findings = findings_at.get(i, [])
        top = line_findings[0] if line_findings else None
        text = lines[i - 1]
        sens = _unique(
            [s for f in line_findings for s in _classify_sensitivity(f.evidence)]
            + _classify_sensitivity(text)
        )
        data_sensitivity.extend(sens)
        if i in sink_lines:
            label = sink_lines[i]
        else:
            label = top.title if len(top.title) <= 34 else top.title[:33] + "…"
        detail = text.strip()[:160]
        if top is not None:
            detail = f"{top.title}: {detail}"[:200]
        sid = f"sink-{i}"
        nodes.append(Node(
            id=sid, name=f"{label} · line {i}", kind="sink",
            risk=_severity_to_risk(top.severity) if top else "low",
            line=i, layers=["attack", "data"], detail=detail, data_sensitivity=sens,
        ))
        owner = _enclosing(funcs, i)
        tainted = top is not None or (owner is not None and owner.name in funcs_with_input)
        # A value built on an earlier finding line and used here: draw the hand-off.
        fed_by = next(
            (
                j for j, var in assigned_at.items()
                if j < i and j in findings_at and _enclosing(funcs, j) is owner
                and re.search(rf"\b{re.escape(var)}\b", clean[i - 1].split("=", 1)[-1] if i in assigned_at else clean[i - 1])
            ),
            None,
        )
        same_line_input = any(n.id == f"src-{i}" for n in nodes)
        if fed_by is not None:
            link(f"sink-{fed_by}", sid, tainted=True, label="flows into")
        elif same_line_input:
            link(f"src-{i}", sid, tainted=True)
        elif owner is not None and owner.name in shown_names:
            link(f"fn-{owner.name}", sid, tainted=tainted)
        else:
            link("entry", sid, tainted=tainted)

    # call edges between the functions on the graph
    risky_funcs = {f.name for i, _ in chosen if i in findings_at and (f := _enclosing(funcs, i)) is not None}
    for f in shown:
        for callee in sorted(f.calls & shown_names - {f.name}):
            link(f"fn-{f.name}", f"fn-{callee}", tainted=callee in risky_funcs, label="calls")

    # anything still unreachable hangs off the entry node
    has_incoming = {e.target for e in edges}
    for f in shown:
        if f"fn-{f.name}" not in has_incoming:
            link("entry", f"fn-{f.name}", tainted=f.name in risky_funcs or f.name in funcs_with_input)

    # 6. dependency layer: package versions named in the code with known advisories
    dep_cves: list[dict] = []
    for dep in sca.find_in_text(code):
        top = dep["advisories"][0]
        ids = [a["id"] for a in dep["advisories"]]
        dep_cves.append({
            "package": dep["package"],
            "version": dep["version"],
            "ecosystem": dep["ecosystem"],
            "cve": top["id"],
            "all_cves": ids,
            "severity": top["severity"],
            "summary": top["summary"],
            "fixed_in": top["fixed_in"],
            "url": top["url"],
            "chain": ["your code", dep["package"], top["summary"]],
        })
        did = f"dep-{dep['package']}"
        more = f" (+{len(ids) - 1} more)" if len(ids) > 1 else ""
        fix = f" Fixed in {top['fixed_in']}." if top["fixed_in"] else ""
        nodes.append(Node(
            id=did,
            name=f"{dep['package']} {dep['version']}",
            kind="dependency",
            risk=top["severity"],
            line=dep["line"],
            layers=["dependency"],
            detail=f"{top['id']}{more}: {top['summary']}.{fix}",
        ))
        link("entry", did, tainted=True, layer="dependency")
    # A dependency the scanner flagged that the advisory snapshot can't name a
    # CVE for still gets its node.
    known_lines = {d["line"] for d in sca.find_in_text(code)} if dep_cves else set()
    for f in dep_findings:
        if f.line in known_lines:
            continue
        did = f"dep-line-{f.line}"
        if any(n.id == did for n in nodes):
            continue
        nodes.append(Node(
            id=did, name=f"Dependency · line {f.line}", kind="dependency",
            risk=_severity_to_risk(f.severity), line=f.line, layers=["dependency"],
            detail=f"{f.title}: {f.evidence}"[:200],
        ))
        link("entry", did, tainted=True, layer="dependency")

    # 7. privilege layer
    if privilege_gaps:
        nodes.append(Node(
            id="priv-guest", name="Any caller", kind="function", risk="low",
            layers=["privilege"], detail="A request with no proven identity or role.",
        ))
        nodes.append(Node(
            id="priv-admin", name="Privileged operation", kind="sink", risk="high",
            layers=["privilege"], detail=privilege_gaps[0],
        ))
        link("priv-guest", "priv-admin", tainted=True, label="no role check", layer="privilege")

    # 8. data sensitivity: fall back to the whole snippet
    data_sensitivity = _unique(data_sensitivity)
    if not data_sensitivity:
        data_sensitivity = _classify_sensitivity("\n".join(clean)) or ["Operational"]

    return {
        "nodes": [n.__dict__ for n in nodes],
        "edges": [e.__dict__ for e in edges],
        "taint_sources": taint_sources,
        "dead_functions": dead_fns,
        "dependency_cves": dep_cves,
        "privilege_gaps": privilege_gaps,
        "data_sensitivity": sorted(data_sensitivity),
        "explanation": _build_explanation(risk, taint_sources, dep_cves, privilege_gaps, data_sensitivity),
    }


def _build_explanation(
    risk: RiskResult,
    taint: list[str],
    cves: list[dict],
    privilege: list[str],
    sensitivity: list[str],
) -> str:
    parts: list[str] = []
    code_findings = [f for f in risk.findings if f.category != "dependency"]
    if risk.exposed_secrets:
        parts.append("secrets are exposed, so every service that trusts them is at risk")
    elif code_findings:
        top = max(code_findings, key=lambda f: _SEV_RANK.get(f.severity, 0))
        n = len(code_findings)
        parts.append(
            f"of {n} finding{'' if n == 1 else 's'}, the worst being "
            f"\"{top.title}\" ({top.severity}, line {top.line})"
        )
    if taint and code_findings:
        n = len(taint)
        parts.append(f"{n} untrusted input{'' if n == 1 else 's'} reach{'es' if n == 1 else ''} the same code")
    if cves:
        names = ", ".join(_unique([c["package"] for c in cves]))
        parts.append(f"a dependency with known vulnerabilities is pinned ({names})")
    if privilege:
        parts.append("a privileged operation has no visible role check")
    tags = [t for t in _unique(sensitivity) if t != "Operational"]
    if tags and (risk.findings or cves):
        parts.append(f"data at risk: {', '.join(tags)}")
    if not parts:
        if risk.findings:
            n = len(risk.findings)
            return f"{n} finding{'' if n == 1 else 's'} in this push; see the list for details."
        return "No risky flow detected in this push."
    text = "; ".join(parts)
    return "This push matters because " + text + "."
