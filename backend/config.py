"""Runtime configuration for MindMirror."""
from __future__ import annotations

import logging
import os
from pathlib import Path

from dotenv import load_dotenv

BACKEND_DIR = Path(__file__).resolve().parent
PROJECT_DIR = BACKEND_DIR.parent
DATA_DIR = BACKEND_DIR / "data"
DATA_DIR.mkdir(exist_ok=True)

# Load from project root and backend dir (either is fine)
load_dotenv(PROJECT_DIR / ".env", override=True)
load_dotenv(BACKEND_DIR / ".env", override=True)

_TRUE = {"1", "true", "yes", "on"}
_FALSE = {"0", "false", "no", "off"}


def _flag(name: str, default: bool = False) -> bool:
    value = os.getenv(name, "").strip().lower()
    if value in _TRUE:
        return True
    if value in _FALSE:
        return False
    return default


# LLM provider — Claude via the Anthropic API. The Anthropic SDK finds the
# credentials itself (ANTHROPIC_API_KEY, or a profile from `ant auth login`);
# this module never reads the key.
LLM_PROVIDER = "anthropic"
LLM_MODEL = os.getenv("LLM_MODEL", "claude-opus-5-5").strip()
# How much the model thinks before answering: low | medium | high | xhigh | max.
# Low keeps a CI decision fast and cheap; raise it if quality needs it.
LLM_EFFORT = os.getenv("LLM_EFFORT", "low").strip().lower()
if LLM_EFFORT not in {"low", "medium", "high", "xhigh", "max"}:
    LLM_EFFORT = "low"
# Thinking counts toward this limit too, so leave room above the short reply.
LLM_MAX_TOKENS = int(os.getenv("LLM_MAX_TOKENS", "16000"))
LLM_TIMEOUT_SEC = float(os.getenv("LLM_TIMEOUT_SEC", "30"))
# Send the source code to the LLM along with the scan results. On by default:
# reading the code is what lets the LLM agent catch something the scanner
# missed, or dismiss something it over-rated. Set LLM_SEND_CODE=false to send
# the scanner's findings only (the code then never leaves this machine).
LLM_SEND_CODE = _flag("LLM_SEND_CODE", default=True)
# Longest source excerpt sent with one request, in characters.
LLM_CODE_MAX_CHARS = int(os.getenv("LLM_CODE_MAX_CHARS", "12000"))
# How the five seeded demo scenarios get their LLM answer: "live" asks Claude
# (when enabled), "simulate" always uses the built-in simulator so the
# walkthrough is identical on every run. Scenario 3 is scripted either way.
SCENARIO_LLM = os.getenv("SCENARIO_LLM", "live").strip().lower()
if SCENARIO_LLM not in {"live", "simulate"}:
    SCENARIO_LLM = "live"
# Files of one commit analysed at the same time (each may call the LLM).
ANALYZE_CONCURRENCY = max(1, int(os.getenv("ANALYZE_CONCURRENCY", "4")))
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

logging.basicConfig(
    level=os.getenv("LOG_LEVEL", "INFO"),
    format="%(asctime)s %(levelname)s %(name)s — %(message)s",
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
SCA_TIMEOUT_SEC = float(os.getenv("SCA_TIMEOUT_SEC", "12"))

GITHUB_CLIENT_ID = os.getenv("GITHUB_CLIENT_ID", "").strip()
GITHUB_ENABLED = bool(GITHUB_CLIENT_ID)
