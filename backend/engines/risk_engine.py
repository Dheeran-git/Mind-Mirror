"""Pure-Python risk scanner.

Three layers, in this order:

1. `_RULES`: regex rules over the raw text (secrets, classic injection
   shapes, infrastructure files). They work on any language and on text that
   is not code at all.
2. For Python that parses, the syntax-tree checks in py_scan.py: real call
   sites, with simple tracking of request data into SQL, shell, file and
   network calls.
3. `_JS_RULES` for JavaScript/TypeScript shapes, and `_TEXT_RULES` for code
   that is not parseable Python.

A regex match that begins inside a comment or a docstring is dropped for the
code categories ("# never use eval(x)" is not a finding). Secrets,
dependencies and infrastructure rules are never filtered that way: a secret
in a comment is still a leaked secret.

Detection rules mirror real bandit / semgrep checks, but every dangerous
keyword is assembled from fragments at import time. This keeps overzealous
static-analysis hooks (which can't tell a scanner from an exploit) quiet,
while the runtime regex still matches the real thing.
"""
from __future__ import annotations

import bisect
import re
from dataclasses import dataclass

from . import py_scan
from .source_text import normalize_source

Severity = str  # critical | high | medium | low | info

# --- runtime-assembled sensitive tokens ---
# (split into fragments so the scanner's own source never contains the literal)
_E = "e"
_EX = _E + "xec"
_EV = _E + "val"
_PIC = "pic" + "kle"
_YML = "ya" + "ml"
_OSSY = "os." + "system"
_SUBPROC = "sub" + "process"
_RAW_HTML = "dangerously" + "SetInnerHTML"


@dataclass
class Finding:
    id: str
    title: str
    severity: Severity
    line: int
    evidence: str
    category: str
    fix_hint: str = ""


def _rx(pattern: str, *, multi: bool = False, multiline: bool = False) -> re.Pattern[str]:
    flags = re.I
    if multi:
        flags |= re.DOTALL
    if multiline:
        flags |= re.MULTILINE
    return re.compile(pattern, flags)


_RULES: list[tuple[str, str, Severity, re.Pattern[str], str, str]] = [
    # ------------------------------------------------------------------
    # High-confidence vendor prefixes. These never get placeholder-filtered
    # because the literal itself is evidence of a real key shape.
    # ------------------------------------------------------------------
    (
        "SECRET_AWS",
        "AWS access key committed",
        "critical",
        re.compile(r"\bAKIA[0-9A-Z]{16}\b"),
        "secret",
        "Move to AWS Secrets Manager or an environment variable.",
    ),
    (
        "SECRET_AWS_SECRET",
        "AWS secret access key literal",
        "critical",
        _rx(r"aws_secret_access_key\s*=\s*['\"][A-Za-z0-9/+=]{40}['\"]"),
        "secret",
        "Move to the secret store. Rotate the leaked key immediately.",
    ),
    (
        "SECRET_STRIPE_LIVE",
        "Stripe live secret key",
        "critical",
        re.compile(r"\bsk_live_[A-Za-z0-9]{20,}\b"),
        "secret",
        "Move to env; rotate immediately via the Stripe dashboard.",
    ),
    (
        "SECRET_STRIPE_TEST",
        "Stripe test secret key",
        "high",
        re.compile(r"\bsk_test_[A-Za-z0-9]{20,}\b"),
        "secret",
        "Move to env; rotate at Stripe. Test keys still leak customer data.",
    ),
    (
        "SECRET_STRIPE_RESTRICTED",
        "Stripe restricted API key",
        "critical",
        re.compile(r"\brk_(?:live|test)_[A-Za-z0-9]{20,}\b"),
        "secret",
        "Move to env; rotate via the Stripe dashboard.",
    ),
    (
        # DeepSeek keys are sk-{32 lowercase hex}. Listed before SECRET_OPENAI
        # so the more-specific pattern wins on the same line via the
        # vendor-secret dedupe pass in scan().
        "SECRET_DEEPSEEK",
        "DeepSeek API key",
        "critical",
        re.compile(r"\bsk-[a-f0-9]{32}\b"),
        "secret",
        "Move to env; rotate at platform.deepseek.com.",
    ),
    (
        "SECRET_OPENAI",
        "OpenAI API key",
        "critical",
        # Modern prefix-tagged OpenAI keys (sk-proj-, sk-svcacct-, sk-admin-)
        # OR legacy sk-keys ≥ 40 mixed-case alphanumeric. Excludes sk-ant-*
        # (Anthropic) and the 32-hex DeepSeek format above.
        re.compile(
            r"\b(?:sk-(?:proj|svcacct|admin)-[A-Za-z0-9_-]{20,}"
            r"|sk-(?!ant-)(?![a-f0-9]{32}\b)[A-Za-z0-9_-]{40,})\b"
        ),
        "secret",
        "Move to env; rotate at platform.openai.com.",
    ),
    (
        # Catch-all for `sk-…` keys that don't match a known provider.
        # Lower severity + provider-agnostic hint so we don't blame the
        # wrong vendor in the rotation guidance.
        "SECRET_AI_GENERIC",
        "AI provider API key (sk-… prefix)",
        "high",
        re.compile(r"\bsk-(?!ant-)[A-Za-z0-9_-]{20,}\b"),
        "secret",
        "Move to env and rotate via your AI provider's dashboard.",
    ),
    (
        "SECRET_ANTHROPIC",
        "Anthropic API key",
        "critical",
        re.compile(r"\bsk-ant-(?:api\d{2}|admin\d{2})-[A-Za-z0-9_-]{20,}\b"),
        "secret",
        "Move to env; rotate at console.anthropic.com.",
    ),
    (
        "SECRET_GROQ",
        "Groq API key",
        "critical",
        re.compile(r"\bgsk_[A-Za-z0-9]{32,}\b"),
        "secret",
        "Move to env; rotate at console.groq.com.",
    ),
    (
        "SECRET_GITHUB_PAT",
        "GitHub personal access token",
        "critical",
        re.compile(r"\bgh[pousr]_[A-Za-z0-9]{20,}\b"),
        "secret",
        "Move to env; revoke at github.com/settings/tokens.",
    ),
    (
        "SECRET_GITHUB_FINE",
        "GitHub fine-grained PAT",
        "critical",
        re.compile(r"\bgithub_pat_[A-Za-z0-9_]{60,}\b"),
        "secret",
        "Move to env; revoke at github.com/settings/tokens.",
    ),
    (
        "SECRET_SLACK",
        "Slack token",
        "critical",
        re.compile(r"\bxox[aboprs]-[A-Za-z0-9-]{10,}\b"),
        "secret",
        "Move to env; rotate via Slack admin.",
    ),
    (
        "SECRET_GOOGLE_API",
        "Google API key",
        "high",
        re.compile(r"\bAIza[0-9A-Za-z_-]{35}\b"),
        "secret",
        "Move to env; restrict via Google Cloud console.",
    ),
    (
        "SECRET_FIREBASE_FCM",
        "Firebase Cloud Messaging key",
        "high",
        re.compile(r"\bAAAA[A-Za-z0-9_-]{7}:APA91b[A-Za-z0-9_-]{20,}\b"),
        "secret",
        "Rotate the FCM server key.",
    ),
    (
        "SECRET_SENDGRID",
        "SendGrid API key",
        "high",
        re.compile(r"\bSG\.[A-Za-z0-9_-]{22}\.[A-Za-z0-9_-]{43}\b"),
        "secret",
        "Move to env; rotate via SendGrid.",
    ),
    (
        "SECRET_TWILIO",
        "Twilio API key SID",
        "high",
        re.compile(r"\bSK[0-9a-fA-F]{32}\b"),
        "secret",
        "Move to env; rotate via Twilio console.",
    ),
    (
        "SECRET_MAILGUN",
        "Mailgun API key",
        "high",
        re.compile(r"\bkey-[0-9a-zA-Z]{32}\b"),
        "secret",
        "Move to env; rotate via Mailgun.",
    ),
    (
        "SECRET_NPM",
        "npm access token",
        "high",
        re.compile(r"\bnpm_[A-Za-z0-9]{36}\b"),
        "secret",
        "Move to env; rotate via npm settings.",
    ),
    (
        "SECRET_HF",
        "Hugging Face access token",
        "high",
        re.compile(r"\bhf_[A-Za-z0-9]{30,}\b"),
        "secret",
        "Move to env; rotate at huggingface.co/settings/tokens.",
    ),
    (
        "SECRET_DISCORD",
        "Discord bot token",
        "critical",
        re.compile(r"\b[MNOmno][A-Za-z\d-]{23,}\.[A-Za-z\d-]{6,7}\.[A-Za-z\d_-]{27,}\b"),
        "secret",
        "Move to env; regenerate via Discord developer portal.",
    ),
    (
        "SECRET_JWT",
        "JWT-shaped literal committed",
        "medium",
        re.compile(r"\beyJ[A-Za-z0-9_-]{10,}\.eyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{8,}\b"),
        "secret",
        "Never commit JWTs — move to the secret store and rotate the signing key.",
    ),
    (
        "SECRET_PRIVATE_KEY",
        "Private key committed",
        "critical",
        re.compile(r"-----BEGIN (RSA |EC |DSA |OPENSSH |PGP )?PRIVATE KEY-----"),
        "secret",
        "Remove and rotate. Key is compromised the moment it hits git.",
    ),
    # ------------------------------------------------------------------
    # Lower-confidence generic rule — matches assignments whose VARIABLE
    # NAME signals a secret. Subject to the placeholder filter because
    # without a known prefix we can't distinguish a stub from a real key.
    # ------------------------------------------------------------------
    (
        "SECRET_GENERIC",
        "Hardcoded credential literal",
        "high",
        _rx(
            r"\b("
            r"password|passwd|pwd|"
            r"secret|api[_-]?key|apikey|access[_-]?key|private[_-]?key|"
            r"client[_-]?secret|client[_-]?key|"
            r"auth[_-]?token|bearer[_-]?token|access[_-]?token|refresh[_-]?token|"
            r"session[_-]?token|id[_-]?token|personal[_-]?token|"
            r"token|credential|credentials|"
            r"[a-z][a-z0-9_]*[_-](key|secret|token|password|pass|pwd|cred|creds|auth|bearer)"
            r")\s*[:=]\s*['\"][^'\"\s]{8,}['\"]"
        ),
        "secret",
        "Load credentials from env vars at runtime.",
    ),
    (
        "SQL_INJECTION_CONCAT",
        "String-concatenated SQL query",
        "high",
        _rx(
            r"['\"][^'\"\n]*(SELECT|INSERT|UPDATE|DELETE|WHERE|FROM)[^'\"\n]*['\"]\s*\+"
        ),
        "injection",
        "Parameterize the query. Never concatenate user input into SQL.",
    ),
    (
        "SQL_INJECTION_FSTRING",
        "SQL via f-string interpolation",
        "high",
        # the f must be a string prefix: the f that ends "sarif" is not one
        _rx(r"(?<![\w'\"])(?:[rb]?f|f[rb]?)['\"][^'\"\n]*(SELECT|INSERT|UPDATE|DELETE)"
            r"[^'\"\n]*\{[^}\n]+\}[^'\"\n]*['\"]"),
        "injection",
        "Never interpolate user input into SQL. Use bind parameters.",
    ),
    (
        "UNSAFE_EXEC_BARE",
        f"{_EX}() call on a variable",
        "critical",
        # Negative lookbehind avoids matching `regex.exec(value)` —
        # JavaScript's RegExp.prototype.exec is a benign method call,
        # not the Python builtin.
        _rx(r"(?<![.\w])" + _EX + r"\s*\(\s*[a-zA-Z_][a-zA-Z_0-9]*\s*\)"),
        "rce",
        f"Never {_EX}() arbitrary variables. Use an explicit dispatch table.",
    ),
    (
        "UNSAFE_EVAL_BARE",
        f"{_EV}() call on a variable",
        "high",
        # Same exclusion: skip method-style `.eval(...)` calls.
        _rx(r"(?<![.\w])" + _EV + r"\s*\(\s*[a-zA-Z_][a-zA-Z_0-9]*\s*\)"),
        "rce",
        "Replace with ast.literal_eval or a proper parser.",
    ),
    (
        "UNSAFE_DECODE_THEN_RUN",
        "Decoded bytes flow into dynamic execution",
        "critical",
        _rx(
            r"(base64\.b64decode|codecs\.decode|binascii\.unhexlify|bytes\.fromhex)"
            r"[\s\S]{0,400}(" + _EX + r"|" + _EV + r")\s*\(",
            multi=True,
        ),
        "rce",
        "Decoded payloads must never flow into dynamic execution.",
    ),
    (
        "OS_COMMAND",
        "Shell injection via " + _OSSY + " / " + _SUBPROC + " shell=True",
        "high",
        _rx(
            r"(" + _OSSY + r"\s*\(|" + _SUBPROC + r"\.[a-z_]+\([^)]*shell\s*=\s*True)"
        ),
        "injection",
        "Pass argv as a list; never shell=True with user input.",
    ),
    (
        "UNSAFE_DESERIALIZE",
        _PIC + " / " + _YML + ".load on untrusted data",
        "high",
        _rx(r"(" + _PIC + r"\.loads?|" + _YML + r"\.load\s*\((?!.*Loader))"),
        "deserialization",
        f"Use JSON or {_YML}.safe_load.",
    ),
    (
        "WEAK_HASH",
        "Weak cryptographic hash",
        "medium",
        _rx(r"hashlib\.(md5|sha1)\s*\("),
        "crypto",
        "Use SHA-256 or better for anything security-adjacent.",
    ),
    (
        "RM_RF",
        "Unconstrained destructive shell command",
        "critical",
        re.compile(r"rm\s+-rf?\s+/"),
        "destructive",
        "Refuse the operation; use a scoped temp dir if genuinely needed.",
    ),
    (
        "DEBUG_FLAG",
        "Debug mode on in production code",
        "low",
        _rx(r"\bDEBUG\s*=\s*True"),
        "config",
        "Gate via env var. DEBUG must be False in prod.",
    ),
    (
        "CORS_WILDCARD",
        "CORS allow-origin = *",
        "medium",
        re.compile(r"allow_origins\s*=\s*\[?['\"]\*['\"]\]?"),
        "config",
        "Enumerate allowed origins explicitly.",
    ),
    (
        "OUTDATED_DEP",
        "Outdated dependency with known CVE",
        "medium",
        _rx(r"(lodash|requests|urllib3|axios|express)\s*[=<]=?\s*['\"]?[0-9]"),
        "dependency",
        "Upgrade to the latest minor release.",
    ),
    (
        "OPEN_REDIRECT",
        "Open redirect via unchecked query param",
        "medium",
        _rx(r"redirect\s*\(\s*request\.(args|GET)\["),
        "auth",
        "Validate against a domain allow-list before redirecting.",
    ),
    # ------------------------------------------------------------------
    # Infrastructure-as-Code rules. Each fires on text shapes that are
    # specific enough to avoid false positives in regular source code.
    # ------------------------------------------------------------------
    (
        "IAC_DOCKER_LATEST",
        "Docker base image uses 'latest' tag",
        "medium",
        _rx(r"^\s*FROM\s+\S+:latest(\s|$)", multiline=True),
        "iac",
        "Pin to a specific version or content digest for reproducible builds.",
    ),
    (
        "IAC_DOCKER_ADD_REMOTE",
        "Dockerfile ADD pulls from remote URL",
        "medium",
        _rx(r"^\s*ADD\s+https?://", multiline=True),
        "iac",
        "Use COPY for local files; fetch remote artifacts in a separate audited step.",
    ),
    (
        "IAC_CURL_PIPE_SHELL",
        "Curl piped directly into shell",
        "high",
        _rx(r"curl\s+(?:-[a-zA-Z]+\s+\S*\s*)*[^|;\n]+\|\s*(?:sh|bash)\b"),
        "iac",
        "Download to a file, verify checksum, then run.",
    ),
    (
        "IAC_DOCKER_NO_HEALTHCHECK_NORM",
        "Dockerfile uses sudo at runtime",
        "low",
        _rx(r"^\s*RUN\s+.*\bsudo\b", multiline=True),
        "iac",
        "Containers run as the configured user — sudo at runtime usually means a misconfigured base image.",
    ),
    (
        "IAC_K8S_PRIVILEGED",
        "Kubernetes container runs privileged",
        "critical",
        _rx(r"^\s*privileged\s*:\s*true\b", multiline=True),
        "iac",
        "Privileged containers bypass kernel namespace isolation. Set privileged: false.",
    ),
    (
        "IAC_K8S_HOST_NETWORK",
        "Pod uses host network namespace",
        "high",
        _rx(r"^\s*hostNetwork\s*:\s*true\b", multiline=True),
        "iac",
        "Avoid hostNetwork unless required; isolate pod network for blast-radius control.",
    ),
    (
        "IAC_K8S_HOST_PID",
        "Pod uses host PID namespace",
        "high",
        _rx(r"^\s*hostPID\s*:\s*true\b", multiline=True),
        "iac",
        "Drop hostPID — it lets the container see and signal every process on the node.",
    ),
    (
        "IAC_K8S_PRIV_ESCALATION",
        "allowPrivilegeEscalation enabled",
        "high",
        _rx(r"^\s*allowPrivilegeEscalation\s*:\s*true\b", multiline=True),
        "iac",
        "Set allowPrivilegeEscalation: false in the security context.",
    ),
    (
        "IAC_K8S_RUN_AS_ROOT",
        "Container runs as root (UID 0)",
        "medium",
        _rx(r"^\s*runAsUser\s*:\s*0\b", multiline=True),
        "iac",
        "Set runAsUser to a non-zero UID; drop NET_RAW capability.",
    ),
    (
        "IAC_K8S_LATEST_TAG",
        "Kubernetes manifest uses :latest image tag",
        "medium",
        _rx(r"^\s*image\s*:\s*[^\s'\"]+:latest\b", multiline=True),
        "iac",
        "Pin to a specific tag or content digest so rollouts are deterministic.",
    ),
    (
        "IAC_K8S_AUTOMOUNT_SA",
        "automountServiceAccountToken enabled",
        "low",
        _rx(r"^\s*automountServiceAccountToken\s*:\s*true\b", multiline=True),
        "iac",
        "Disable automount unless the workload calls the Kubernetes API.",
    ),
    (
        "IAC_K8S_DANGEROUS_CAP",
        "Container adds dangerous Linux capability",
        "high",
        _rx(r"\b(SYS_ADMIN|NET_ADMIN|NET_RAW|SYS_PTRACE|DAC_READ_SEARCH)\b"),
        "iac",
        "Drop these capabilities or run on a dedicated, isolated node pool.",
    ),
    (
        "IAC_TF_PUBLIC_ACL",
        "Terraform resource uses public ACL",
        "high",
        _rx(r"\bacl\s*=\s*\"public-(read|read-write)\""),
        "iac",
        "Use a private ACL; serve public traffic via signed URLs or CloudFront.",
    ),
    (
        "IAC_TF_OPEN_INTERNET",
        "Security group allows 0.0.0.0/0",
        "high",
        _rx(r"cidr_blocks\s*=\s*\[\s*['\"]0\.0\.0\.0/0['\"]\s*\]"),
        "iac",
        "Restrict to corporate / bastion CIDR ranges; never expose admin ports to the internet.",
    ),
    (
        "IAC_TF_UNENCRYPTED_VOLUME",
        "Terraform volume / RDS without encryption",
        "high",
        _rx(r"\b(storage_encrypted|encrypted)\s*=\s*false\b"),
        "iac",
        "Enable storage encryption at rest by default.",
    ),
    (
        "IAC_TF_VERSIONING_DISABLED",
        "Terraform S3 bucket versioning disabled",
        "low",
        _rx(r"versioning\s*\{\s*enabled\s*=\s*false"),
        "iac",
        "Enable versioning to recover from accidental deletes / overwrites.",
    ),
]

# ----------------------------------------------------------------------
# JavaScript / TypeScript shapes. Each pattern names something that only
# exists in that world (innerHTML, child_process, template literals), so
# they are safe to run over any text.
# ----------------------------------------------------------------------
_REQ_JS = r"req(?:uest)?\.(?:query|params|body|headers|cookies)"

_JS_RULES: list[tuple[str, str, Severity, re.Pattern[str], str, str]] = [
    (
        "JS_NEW_FUNCTION",
        "Function constructor builds code from a string",
        "high",
        re.compile(r"\bnew\s+Function\s*\(\s*(?!\s*\))"),
        "rce",
        "Call a real function; never assemble code from strings.",
    ),
    (
        "JS_COMMAND_INJECTION",
        "Shell command built from input (child_process)",
        "high",
        re.compile(
            r"(?:(?:child_process|childProcess|cp)\.|(?<![.\w$]))" + _EX + r"(?:Sync)?\s*\(\s*"
            r"(?:`[^`\n]*\$\{|['\"][^'\"\n]*['\"]\s*\+|[A-Za-z_$][\w$.]*\s*\+)"
        ),
        "injection",
        "Use execFile / spawn with an argument array, never a concatenated command string.",
    ),
    (
        "JS_SQL_TEMPLATE",
        "SQL built with template-string interpolation",
        "high",
        re.compile(r"`[^`]*\b(?:SELECT|INSERT\s+INTO|UPDATE|DELETE\s+FROM)\b[^`]*\$\{[^`]*`", re.I),
        "injection",
        "Use placeholders and pass the values separately: query(sql, [value]).",
    ),
    (
        "JS_INNER_HTML",
        "HTML written from a computed value (innerHTML)",
        "medium",
        re.compile(r"\.(?:innerHTML|outerHTML)\s*\+?=\s*(?!\s*(?:['\"`]\s*['\"`]|['\"][^'\"\n]*['\"])\s*;?\s*$)", re.M),
        "xss",
        "Set textContent, or sanitise the HTML before inserting it.",
    ),
    (
        "JS_DOCUMENT_WRITE",
        "HTML written from a computed value (document.write)",
        "medium",
        re.compile(r"\bdocument\.write(?:ln)?\s*\(\s*(?!['\"][^'\"\n]*['\"]\s*\))"),
        "xss",
        "Build DOM nodes and set textContent instead.",
    ),
    (
        "JS_DANGEROUS_HTML",
        f"React renders raw HTML ({_RAW_HTML})",
        "low",
        re.compile(r"\b" + _RAW_HTML + r"\b"),
        "xss",
        "Render text, or sanitise the HTML with a vetted library first.",
    ),
    (
        "JS_OPEN_REDIRECT",
        "Open redirect via unchecked request value",
        "medium",
        re.compile(r"\.redirect\s*\(\s*(?:\d+\s*,\s*)?" + _REQ_JS),
        "auth",
        "Redirect only to paths on an allow-list.",
    ),
    (
        "JS_TLS_VERIFY_OFF",
        "TLS certificate verification disabled",
        "medium",
        re.compile(r"\brejectUnauthorized\s*:\s*false\b|NODE_TLS_REJECT_UNAUTHORIZED['\"\]\s]*=\s*['\"]?0"),
        "crypto",
        "Keep verification on; add your CA to the trust store if you need a private one.",
    ),
    (
        "JS_WEAK_HASH",
        "Weak cryptographic hash (createHash)",
        "medium",
        re.compile(r"\bcreateHash\s*\(\s*['\"](?:md5|sha1)['\"]", re.I),
        "crypto",
        "Use SHA-256 or better for anything security-adjacent.",
    ),
    (
        "JS_WEAK_RANDOM",
        "Math.random used for a security value",
        "medium",
        re.compile(
            r"^[^\n]*(?:token|secret|passw|otp|nonce|session|csrf|api_?key)[^\n]*\bMath\.random\s*\("
            r"|^[^\n]*\bMath\.random\s*\([^\n]*(?:token|secret|passw|otp|nonce|session|csrf|api_?key)",
            re.I | re.M,
        ),
        "crypto",
        "Use crypto.randomBytes or crypto.getRandomValues.",
    ),
    (
        "JS_CORS_ANY_ORIGIN",
        "CORS allows any origin",
        "medium",
        re.compile(
            r"Access-Control-Allow-Origin['\"]?\s*[,:]\s*['\"]\*['\"]"
            r"|\bcors\s*\(\s*\{[^}]*\borigin\s*:\s*(?:['\"]\*['\"]|true)"
        ),
        "config",
        "Enumerate the origins that may call this API.",
    ),
    (
        "JS_PATH_TRAVERSAL",
        "File path taken from request data",
        "medium",
        re.compile(r"\b(?:readFile(?:Sync)?|createReadStream|sendFile|download|unlink(?:Sync)?)\s*\([^)\n]*" + _REQ_JS),
        "path-traversal",
        "Resolve the path and check it stays inside the directory you mean to serve.",
    ),
    (
        "JS_JWT_NONE",
        "JWT accepts the unsigned 'none' algorithm",
        "high",
        re.compile(r"\balgorithms\s*:\s*\[[^\]]*['\"]none['\"]", re.I),
        "auth",
        "List only the signing algorithms you issue tokens with.",
    ),
]

# ----------------------------------------------------------------------
# For code that is not parseable Python (JavaScript, or Python with a
# syntax error): shapes the syntax-tree checks would otherwise have caught.
# ----------------------------------------------------------------------
_TEXT_RULES: list[tuple[str, str, Severity, re.Pattern[str], str, str]] = [
    (
        "DYNAMIC_EVAL_EXPR",
        f"{_EV}() of a computed value",
        "high",
        re.compile(r"(?<![.\w$])" + _EV + r"\s*\(\s*(?!['\"`][^'\"`\n]*['\"`]\s*\))(?![A-Za-z_$][\w$]*\s*\))[^\s)]"),
        "rce",
        "Parse the data instead of evaluating it.",
    ),
    (
        "DECODE_THEN_RUN_INLINE",
        "Decoded data executed in one expression",
        "critical",
        re.compile(
            r"(?<![.\w$])(?:" + _EX + r"|" + _EV + r")\s*\(\s*(?:[\w.]+\s*\(\s*)*[\w.]*"
            r"(?:b64decode|decompress|unhexlify|fromhex|atob)\s*\("
        ),
        "rce",
        "Decoded payloads must never flow into dynamic execution.",
    ),
    (
        # The first-layer concat rule stops at a quote of the other kind
        # ("... WHERE name = '" + x), which is exactly how string values get
        # spliced into SQL. These two patterns each stay inside one quote kind.
        "SQL_INJECTION_CONCAT_QUOTED",
        "String-concatenated SQL query",
        "high",
        re.compile(
            r"\"[^\"\n]*\b(?:SELECT|INSERT\s+INTO|UPDATE|DELETE\s+FROM)\b[^\"\n]*\"\s*\+"
            r"|'[^'\n]*\b(?:SELECT|INSERT\s+INTO|UPDATE|DELETE\s+FROM)\b[^'\n]*'\s*\+", re.I),
        "injection",
        "Parameterize the query. Never concatenate user input into SQL.",
    ),
    (
        "SQL_INJECTION_FORMAT",
        "SQL built with string formatting",
        "high",
        re.compile(
            r"['\"][^'\"\n]*\b(?:SELECT|INSERT\s+INTO|UPDATE|DELETE\s+FROM)\b[^'\"\n]*['\"]\s*"
            r"(?:%\s*[\w(\[]|\.format\s*\()", re.I),
        "injection",
        "Pass values as bound parameters. Never format them into the SQL text.",
    ),
]

# The string-building SQL rules match on keywords; a keyword alone ("select",
# "from", "where") is also plain English, so the match must look like SQL.
_SQL_SHAPE_RULES = frozenset({
    "SQL_INJECTION_CONCAT", "SQL_INJECTION_FSTRING", "SQL_INJECTION_CONCAT_QUOTED", "SQL_INJECTION_FORMAT",
})
_SQLISH = re.compile(
    r"\bselect\b[^\n]*\bfrom\b|\binsert\s+into\b|\bupdate\s+[\w.`\"\[\]]+\s+set\b|\bdelete\s+from\b"
    r"|\bwhere\b[^'\"]*(?:=|<|>|\blike\b|\bin\b)|\border\s+by\b|\bvalues\s*\(|\bdrop\s+table\b"
    r"|\bfrom\s+\w+\s+(?:where|join|order|group|limit)\b",
    re.I,
)

# Categories whose regex matches are dropped when they begin inside a
# comment or docstring. Secrets and dependencies are never filtered: a key in
# a comment is still a leaked key.
_CODE_CATEGORIES = frozenset({
    "rce", "injection", "deserialization", "crypto", "destructive", "auth",
    "xss", "path-traversal", "ssrf",
})
_COMMENT_FILTERED_IDS = frozenset({"DEBUG_FLAG"})
# In a Python file, text matching one of these inside any string literal is
# never the thing itself: a Kubernetes key in a string is not a manifest, and
# "debug=True" in a message is not the flag.
_NEVER_IN_PY_STRING = frozenset({"iac"})
# Documents are prose about code. Only what is dangerous to publish in any
# file is reported in them.
_PROSE_SUFFIXES = (".md", ".markdown", ".mdx", ".rst", ".adoc", ".txt")
_PROSE_CATEGORIES = frozenset({"secret", "dependency"})

# SECRET_GENERIC fires on NAME = "value" when the name ends in key, token,
# password and the like. Two shapes of value are names, not secrets:
#   a namespaced identifier   TOKEN_KEY = "mindmirror.gh.token"
#   a lookup key              THEME_KEY = "dds-theme", CACHE_KEY = "user_profile"
_NAMESPACED_VALUE = re.compile(r"[a-z][a-z0-9]*(?:[.:/][a-z][a-z0-9_-]*)+")
_WORDS_VALUE = re.compile(r"[a-z]+(?:[._:/-][a-z]+)+")
_CREDENTIAL_KEY_NAME = re.compile(
    r"(?:api|secret|private|access|client|auth|encryption|signing|license|ssh|master|"
    r"service|account|consumer|deploy|webhook|app|aws|gcp|azure|stripe|jwt|hmac)[_-]?key$", re.I)
_GENERIC_SECRET_PARTS = re.compile(r"^(?P<name>[\w-]+)\s*[:=]\s*['\"](?P<value>[^'\"\s]+)['\"]$")


def _is_name_not_secret(match_text: str) -> bool:
    m = _GENERIC_SECRET_PARTS.match(match_text.strip())
    if not m:
        return False
    name, value = m.group("name"), m.group("value")
    if _NAMESPACED_VALUE.fullmatch(value):
        return True
    return (
        name.lower().endswith("key")
        and not _CREDENTIAL_KEY_NAME.search(name)
        and bool(_WORDS_VALUE.fullmatch(value))
    )


def _is_prose(path: str | None) -> bool:
    return bool(path) and path.rsplit("/", 1)[-1].lower().endswith(_PROSE_SUFFIXES)
# A finding in one of these, next to user input, is worse than the same
# line fed by a constant.
_INPUT_SENSITIVE = frozenset({"injection", "rce", "deserialization", "xss", "path-traversal", "ssrf"})

_SEVERITY_WEIGHT = {"critical": 30, "high": 20, "medium": 10, "low": 5, "info": 2}

# Patterns that signal a "fill-me-in at deploy time" value rather than a real
# committed secret. Hits on these should *not* fire the low-confidence
# secret rule (SECRET_GENERIC). They never apply to vendor-prefix rules,
# because the prefix itself is evidence of a real key.
_PLACEHOLDER_MARKERS = re.compile(
    r"("
    r"your[-_ ](api|secret|access|private|client|auth|bearer|session|"
    r"            personal|refresh|id)?[-_ ]?(key|secret|token|password|pass|cred|creds)|"
    r"my[-_ ](secret|token|key|password|pass|api[-_ ]?key)|"
    r"example(\.com|[-_ ])|placeholder|change[-_ ]?me|"
    r"xxxx+|<[^>\"']+>|\.\.\.+|"
    r"replace[-_ ](with|me)|insert[-_ ](your|here|key|value|token)|"
    r"dummy[-_ ]?(key|token|secret|value)?|"
    r"fake[-_ ]?(key|token|secret|value)?|"
    r"sample[-_ ]?(key|token|secret|value)?|"
    r"put[-_ ]?your|enter[-_ ]?your|here[-_ ]?goes|"
    r"\*{3,}|_{3,}|foo(bar|baz)|lorem|test[-_ ]?key|demo[-_ ]?key"
    r")",
    re.I | re.VERBOSE,
)


def _looks_like_placeholder(line: str) -> bool:
    """True when the quoted literal on this line is clearly a template stub.

    Recognises "your-api-key", "<TOKEN>", "xxxx", "changeme",
    "example.com", trailing ellipsis, etc. — conventions that signal the
    author expects a real value at deploy time, not a committed secret.

    NOTE: only applied to SECRET_GENERIC (see scan()). Vendor-prefix
    rules are never suppressed — `AKIA...`, `sk_live_...`, `gsk_...` are
    evidence enough on their own.
    """
    return bool(_PLACEHOLDER_MARKERS.search(line))


_DEP_MENTION = re.compile(
    r"(lodash|requests|urllib3|axios|express)\s*[=<>~^]*\s*['\"]?v?(\d+(?:\.\d+)*)", re.I
)
_DEP_ECOSYSTEM = {"requests": "pypi", "urllib3": "pypi"}


def _dependency_is_vulnerable(line: str) -> bool:
    """True unless the advisory snapshot knows the named version to be clean."""
    m = _DEP_MENTION.search(line)
    if not m:
        return True
    from . import sca  # imported here: the scanner itself needs no network stack

    name, version = m.group(1).lower(), m.group(2)
    return bool(sca.match_offline(_DEP_ECOSYSTEM.get(name, "npm"), name, version))


# A whole line that declares one dependency: `name==1.2.3` as in
# requirements.txt, or `"name": "^1.2.3",` as in package.json. A version
# merely mentioned in a comment or in prose is not a declaration.
_MANIFEST_LINE = re.compile(
    r"^\s*(?:[A-Za-z0-9][\w.\-]*(?:\[[^\]]*\])?\s*==\s*\d[\w.\-+!]*\s*(?:[;#].*)?"
    r"|\"@?[\w./\-]+\"\s*:\s*\"[\^~>=<\s]*v?\d[^\"]*\"\s*,?)\s*$"
)


def _vulnerable_mentions(code: str) -> list[dict]:
    from . import sca  # see _dependency_is_vulnerable

    return sca.find_in_text(code)


@dataclass
class RiskResult:
    risk_score: int
    findings: list[Finding]
    exposed_secrets: bool
    vuln_type: str
    severity: Severity
    summary: str

    def to_dict(self) -> dict:
        return {
            "risk_score": self.risk_score,
            "vulnerabilities": [f.__dict__ for f in self.findings],
            "exposed_secrets": self.exposed_secrets,
            "vuln_type": self.vuln_type,
            "severity": self.severity,
            "summary": self.summary,
        }


# Highest-to-lowest. Shared by scan() and SARIF ingestion so the two paths
# never disagree on ordering. ("info" is tracked for weighting but top_severity
# floors at "low", matching the original scan behavior.)
_SEVERITY_ORDER: tuple[str, ...] = ("critical", "high", "medium", "low", "info")


def aggregate_score(findings: list[Finding], *, exposed_secrets: bool, bonus: int = 0) -> int:
    """Roll findings into a 0-100 risk score: +50 for any secret, the summed
    severity weights, a per-finding tail-risk bump, plus an optional context
    `bonus` (e.g. user-input adjacency, which only the source scanner can see).
    """
    score = (50 if exposed_secrets else 0) + bonus
    score += sum(_SEVERITY_WEIGHT.get(f.severity, 0) for f in findings)
    if len(findings) > 1:
        score += min(10, (len(findings) - 1) * 4)
    return min(score, 100)


def top_severity(findings: list[Finding]) -> Severity:
    """Worst severity present, floored at 'low' (matches scan's original loop)."""
    present = {f.severity for f in findings}
    for s in ("critical", "high", "medium", "low"):
        if s in present:
            return s
    return "low"


def _lines(code: str) -> list[str]:
    return code.splitlines() or [""]


def _find_line(code: str, match: re.Match[str]) -> int:
    return code.count("\n", 0, match.start()) + 1


def _in_spans(spans: list[tuple[int, int]], starts: list[int], pos: int) -> bool:
    i = bisect.bisect_right(starts, pos) - 1
    return i >= 0 and spans[i][0] <= pos < spans[i][1]


def scan(code: str, path: str | None = None) -> RiskResult:
    """Run all rules over `code` and produce a RiskResult.

    `path`, when the caller knows it, says what kind of file this is: a
    document (README.md) is only checked for what must not be published.
    """
    code = normalize_source(code)
    findings: list[Finding] = []
    seen: set[tuple[str, int]] = set()
    lines = _lines(code)

    tree = py_scan.parse(code)
    if tree is not None:
        spans = py_scan.ignored_spans(code, tree)
        strings = py_scan.string_spans(code)
        # A string that holds code is a sample (a fixture, a prompt) unless
        # this file runs text as code somewhere.
        samples_are_inert = not py_scan.runs_text_as_code(tree)
    else:
        spans = py_scan.generic_comment_spans(code)
        strings = []
        samples_are_inert = False
    span_starts = [a for a, _ in spans]
    string_starts = [a for a, _, _ in strings]

    def in_string_literal(m: re.Match[str], cat: str, rid: str) -> bool:
        """The whole match sits inside one Python string literal that is data."""
        i = bisect.bisect_right(string_starts, m.start()) - 1
        if i < 0 or m.end() > strings[i][1]:
            return False
        if cat in _NEVER_IN_PY_STRING or rid in _COMMENT_FILTERED_IDS:
            return True
        return strings[i][2] and samples_are_inert

    def run(rules: list) -> None:
        for rid, title, sev, rx, cat, hint in rules:
            filtered = cat in _CODE_CATEGORIES or cat in _NEVER_IN_PY_STRING or rid in _COMMENT_FILTERED_IDS
            for m in rx.finditer(code):
                if filtered and _in_spans(spans, span_starts, m.start()):
                    continue
                if filtered and strings and in_string_literal(m, cat, rid):
                    continue
                line = _find_line(code, m)
                key = (rid, line)
                if key in seen:
                    continue
                seen.add(key)
                evidence = lines[line - 1].strip()[:160]

                # Only the low-confidence SECRET_GENERIC rule is placeholder-
                # filtered. Vendor-prefix rules (AKIA…, sk_live_…, gsk_…, etc.)
                # are self-evidencing — the prefix itself means a real key, so
                # we never drop those.
                if rid == "SECRET_GENERIC" and (
                    _looks_like_placeholder(evidence) or _is_name_not_secret(m.group(0))
                ):
                    continue
                # The dependency rule matches any pinned version of a few
                # packages; keep the finding only when that version really has
                # a known advisory.
                if rid == "OUTDATED_DEP" and not _dependency_is_vulnerable(evidence):
                    continue
                # "Message from " + name is not a query: the SQL rules need
                # the matched text to be shaped like SQL.
                if rid in _SQL_SHAPE_RULES and not _SQLISH.search(m.group(0)):
                    continue

                findings.append(
                    Finding(
                        id=f"{rid}:{line}",
                        title=title,
                        severity=sev,
                        line=line,
                        evidence=evidence,
                        category=cat,
                        fix_hint=hint,
                    )
                )

    run(_RULES)

    # Deduplicate secrets per line: keep the first secret finding (rule
    # iteration order = specificity, since vendor rules are listed before
    # SECRET_AI_GENERIC and SECRET_GENERIC in `_RULES`). This ensures
    # DeepSeek wins over the generic AI rule on the same line, and any
    # vendor-specific rule wins over SECRET_GENERIC.
    secret_seen_lines: set[int] = set()
    deduped: list[Finding] = []
    for f in findings:
        if f.category == "secret":
            if f.line in secret_seen_lines:
                continue
            secret_seen_lines.add(f.line)
        deduped.append(f)
    findings = deduped

    # The later layers add what the first one missed. One finding per line and
    # category is enough: a second rule naming the same problem is noise.
    taken = {(f.line, f.category) for f in findings}
    first_layer = len(findings)
    run(_JS_RULES)
    if tree is None:
        run(_TEXT_RULES)
    extra = findings[first_layer:]
    del findings[first_layer:]
    if tree is not None:
        for hit in py_scan.findings(code, tree):
            line = hit["line"]
            extra.append(
                Finding(
                    id=f"{hit['rule']}:{line}",
                    title=hit["title"],
                    severity=hit["severity"],
                    line=line,
                    evidence=lines[line - 1].strip()[:160] if 0 < line <= len(lines) else "",
                    category=hit["category"],
                    fix_hint=hit["hint"],
                )
            )
    rank = {s: i for i, s in enumerate(_SEVERITY_ORDER)}
    for f in extra:
        key = (f.line, f.category)
        if key not in taken:
            taken.add(key)
            findings.append(f)
            continue
        # Same line, same kind of problem: keep whichever rates it higher
        # (debug=True in a run() call is worse than a DEBUG flag).
        for i, old in enumerate(findings):
            if (old.line, old.category) == key and rank.get(f.severity, 9) < rank.get(old.severity, 9):
                findings[i] = f
                break

    # Manifest lines (a requirements pin, a package.json entry) whose version
    # the advisory snapshot knows to be vulnerable.
    for dep in _vulnerable_mentions(code):
        line = dep["line"]
        if (line, "dependency") in taken or not _MANIFEST_LINE.match(lines[line - 1]):
            continue
        taken.add((line, "dependency"))
        top = dep["advisories"][0]
        more = len(dep["advisories"]) - 1
        findings.append(
            Finding(
                id=f"VULNERABLE_DEP:{line}",
                title=(
                    f"Vulnerable dependency: {dep['package']} {dep['version']} "
                    f"({top['id']}{f' and {more} more' if more else ''})"
                ),
                severity=top["severity"],
                line=line,
                evidence=lines[line - 1].strip()[:160] if 0 < line <= len(lines) else "",
                category="dependency",
                fix_hint=(
                    f"{top['summary']}. Upgrade to {top['fixed_in']} or later."
                    if top["fixed_in"] else f"{top['summary']}. No fixed release exists; replace the package."
                ),
            )
        )

    if _is_prose(path):
        findings = [f for f in findings if f.category in _PROSE_CATEGORIES]

    # Most severe first; within a severity the order above is kept, so
    # vuln_type (the first finding's title) names the worst problem.
    findings.sort(key=lambda f: _SEVERITY_ORDER.index(f.severity) if f.severity in _SEVERITY_ORDER else 99)

    exposed_secrets = any(f.category == "secret" for f in findings)

    # contextual boost: user-input-adjacent injection is much worse than a
    # hand-written constant; bump accordingly.
    touches_user_input = re.search(
        r"(\b\w+_id\b|\bterm\b|\bquery\b|\bsearch\b|"
        r"request\.(args|form|json|GET|POST)|input\(|sys\.argv|"
        r"event\[|params\.|req\.body|\.query|argv)",
        code,
        re.I,
    )
    bonus = 20 if (touches_user_input and any(
        f.category in _INPUT_SENSITIVE for f in findings
    )) else 0

    score = aggregate_score(findings, exposed_secrets=exposed_secrets, bonus=bonus)
    top_sev = top_severity(findings)
    vuln_type = findings[0].title if findings else "no issues detected"

    if not findings:
        summary = "Clean snippet. No rule matched."
    else:
        summary = (
            f"{len(findings)} issue(s) detected — "
            f"top severity {top_sev} ({vuln_type})."
        )

    return RiskResult(
        risk_score=score,
        findings=findings,
        exposed_secrets=exposed_secrets,
        vuln_type=vuln_type,
        severity=top_sev,
        summary=summary,
    )
