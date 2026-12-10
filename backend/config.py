"""Runtime configuration for MindMirror."""
from __future__ import annotations

import io
import logging
import os
from pathlib import Path

from dotenv import dotenv_values

BACKEND_DIR = Path(__file__).resolve().parent
PROJECT_DIR = BACKEND_DIR.parent
DATA_DIR = BACKEND_DIR / "data"
DATA_DIR.mkdir(exist_ok=True)


def read_env_file(path: Path) -> dict[str, str]:
    """The settings in one .env file, whatever encoding it was saved in.

    Windows editors and PowerShell's `>` save UTF-8 with a byte-order mark, or
    UTF-16; read as plain UTF-8 the first setting would be lost, or the file
    would not load at all.
    """
    try:
        raw = path.read_bytes()
    except OSError:
        return {}
    if raw.startswith((b"\xff\xfe", b"\xfe\xff")):
        text = raw.decode("utf-16", errors="replace")
    elif b"\x00" in raw[:64]:
        text = raw.decode("utf-16-le", errors="replace")
    else:
        text = raw.decode("utf-8-sig", errors="replace")
    try:
        values = dotenv_values(stream=io.StringIO(text))
    except Exception:  # noqa: BLE001 - a malformed file must not stop the app
        return {}
    return {k: v for k, v in values.items() if k and v is not None}


def _load_env_file(path: Path) -> None:
    for key, value in read_env_file(path).items():
        # A value in .env wins over the environment. An empty one ("KEY=", as
        # in a fresh copy of .env.example) does not blank out a value that the
        # environment already has.
        if value.strip() or key not in os.environ:
            os.environ[key] = value.strip()


# Load from project root and backend dir (either is fine)
ENV_FILES = [p for p in (PROJECT_DIR / ".env", BACKEND_DIR / ".env") if p.is_file()]
for _env_file in ENV_FILES:
    _load_env_file(_env_file)

_TRUE = {"1", "true", "yes", "on"}
_FALSE = {"0", "false", "no", "off"}


def _flag(name: str, default: bool = False) -> bool:
    value = os.getenv(name, "").strip().lower()
    if value in _TRUE:
        return True
    if value in _FALSE:
        return False
    return default


def _number(name: str, default: float) -> float:
    """A numeric setting; anything that is not a number falls back to the default."""
    try:
        return float(os.getenv(name, "").strip() or default)
    except ValueError:
        return default


# LLM provider — Claude via the Anthropic API. The Anthropic SDK finds the
# credentials itself (ANTHROPIC_API_KEY, or a profile from `ant auth login`);
# this module never reads the key.
LLM_PROVIDER = "anthropic"
DEFAULT_LLM_MODEL = "claude-opus-5-5"
LLM_MODEL = os.getenv("LLM_MODEL", "").strip() or DEFAULT_LLM_MODEL
# How much the model thinks before answering: low | medium | high | xhigh | max.
# Low keeps a CI decision fast and cheap; raise it if quality needs it.
LLM_EFFORT = os.getenv("LLM_EFFORT", "low").strip().lower()
if LLM_EFFORT not in {"low", "medium", "high", "xhigh", "max"}:
    LLM_EFFORT = "low"
# Thinking counts toward this limit too, so leave room above the short reply.
LLM_MAX_TOKENS = int(_number("LLM_MAX_TOKENS", 16000))
# Seconds to wait for the LLM before the simulator answers instead. Claude
# needs longer than the providers this project used earlier, so a smaller value
# (left over in an old .env) is raised to the minimum.
LLM_TIMEOUT_MIN_SEC = 20.0
LLM_TIMEOUT_REQUESTED = _number("LLM_TIMEOUT_SEC", 30.0)
LLM_TIMEOUT_SEC = max(LLM_TIMEOUT_REQUESTED, LLM_TIMEOUT_MIN_SEC)
# Send the source code to the LLM along with the scan results. On by default:
# reading the code is what lets the LLM agent catch something the scanner
# missed, or dismiss something it over-rated. Set LLM_SEND_CODE=false to send
# the scanner's findings only (the code then never leaves this machine).
LLM_SEND_CODE = _flag("LLM_SEND_CODE", default=True)
# Longest source excerpt sent with one request, in characters.
LLM_CODE_MAX_CHARS = int(_number("LLM_CODE_MAX_CHARS", 12000))
# How the five seeded demo scenarios get their LLM answer: "live" asks Claude
# (when enabled), "simulate" always uses the built-in simulator so the
# walkthrough is identical on every run. Scenario 3 is scripted either way.
SCENARIO_LLM = os.getenv("SCENARIO_LLM", "live").strip().lower()
if SCENARIO_LLM not in {"live", "simulate"}:
    SCENARIO_LLM = "live"
# Files of one commit analysed at the same time (each may call the LLM).
ANALYZE_CONCURRENCY = max(1, int(_number("ANALYZE_CONCURRENCY", 4)))
ALLOWED_ORIGINS = [
    o.strip() for o in os.getenv(
        "ALLOWED_ORIGINS",
        "http://localhost:5173,http://127.0.0.1:5173,http://localhost:4173",
    ).split(",") if o.strip()
]

DEBT_PATH = DATA_DIR / "debt.json"
BLAME_PATH = DATA_DIR / "blame_log.json"
SCENARIOS_PATH = DATA_DIR / "scenarios.json"
HISTORY_PATH = DATA_DIR / "history.json"

_log_level = os.getenv("LOG_LEVEL", "INFO").strip().upper()
logging.basicConfig(
    level=_log_level if _log_level in {"DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"} else "INFO",
    format="%(asctime)s %(levelname)s %(name)s - %(message)s",
)
log = logging.getLogger("mindmirror")

# On when a key is in the environment. Signed in with `ant auth login` instead?
# Set LLM_ENABLED=true. LLM_ENABLED=false forces the simulator.
_llm_setting = os.getenv("LLM_ENABLED", "auto").strip().lower()
if _llm_setting in _TRUE:
    LLM_ENABLED = True
elif _llm_setting in _FALSE:
    LLM_ENABLED = False
else:
    LLM_ENABLED = bool(
        os.getenv("ANTHROPIC_API_KEY", "").strip()
        or os.getenv("ANTHROPIC_AUTH_TOKEN", "").strip()
    )

# RL agent exploration. Off unless explicitly enabled: the agent always returns
# its best-known action. When on, it also learns about actions it did not take,
# so over time its reward function, not the decision matrix, shapes the policy.
RL_EXPLORE = _flag("RL_EXPLORE")

# Dependency scanning: look packages up in the live OSV.dev database, falling
# back to the bundled advisory snapshot when it cannot be reached.
# SCA_ONLINE=false uses the snapshot only (nothing leaves this machine).
SCA_ONLINE = _flag("SCA_ONLINE", default=True)
OSV_API_URL = os.getenv("OSV_API_URL", "https://api.osv.dev").strip().rstrip("/")
SCA_TIMEOUT_SEC = _number("SCA_TIMEOUT_SEC", 12.0)

GITHUB_CLIENT_ID = os.getenv("GITHUB_CLIENT_ID", "").strip()
GITHUB_ENABLED = bool(GITHUB_CLIENT_ID)
