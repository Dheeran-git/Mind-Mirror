"""Reinforcement Learning agent — tabular Q-learning over a rule-matrix prior.

State space
-----------
A compact discrete state vector built from the scan outputs:

  s = (risk_band, severity, blast_band, secrets, blame_band, branch_type)

  risk_band    : 0=low(0-24)  1=medium(25-49)  2=high(50-74)  3=critical(75-100)
  severity     : 0=info/low   1=medium          2=high         3=critical
  blast_band   : 0=low(<25%)  1=med(25-50%)     2=high(50-75%) 3=severe(>75%)
  secrets      : 0/1
  blame_band   : 0=none  1=light(+1-9)  2=heavy(+10+)
  branch_type  : 0=feature  1=main/master  2=hotfix/release

That gives 4×4×4×2×3×3 = 1 152 possible states.

Action space (indices map to labels)
--------------------------------------
  0 → PASS
  1 → SUGGEST_FIX
  2 → AUTO_FIX
  3 → ALERT_TEAM
  4 → STAGED_DEPLOY
  5 → BLOCK_BUILD

Prior
-----
Every decision starts from a deterministic prior, so the agent never has to
guess: the expert demonstration in _SEED if the state has one, otherwise the
action the decision matrix (rule_action) returns for the exact input.

Q-table
-------
Stored in  backend/data/q_table.json  as a flat dict  "s_key|prior" → [q0..q5],
where prior is the index of the prior action.  The bands above are coarser
than the decision matrix's thresholds, so two inputs can share a state and
still get different verdicts from the matrix; keeping the prior in the key
means they never share a row.

A row is created on first use with its prior action given a head start, so a
row that has never been visited returns exactly the prior.  After that every
call runs one Bellman update so the table keeps improving from live traffic —
online RL.

Action selection is greedy and deterministic.  Exploration is off by default
(RL_EXPLORE, see config.py); when on, it adds a learning update for an action
the agent did not take.  It never changes the action returned.
"""
from __future__ import annotations

import json
import logging
import math
import os
import random
import time
from pathlib import Path
from typing import Any

from .. import config
from .branches import MAIN, RELEASE, branch_kind

log = logging.getLogger("mindmirror.rl")

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

ACTIONS: list[str] = [
    "PASS",          # 0
    "SUGGEST_FIX",   # 1
    "AUTO_FIX",      # 2
    "ALERT_TEAM",    # 3
    "STAGED_DEPLOY", # 4
    "BLOCK_BUILD",   # 5
]
ACTION_IDX: dict[str, int] = {a: i for i, a in enumerate(ACTIONS)}

# Least → most cautious. Only used to break exact ties between Q-values.
_CAUTION: dict[str, int] = {
    a: i
    for i, a in enumerate(
        ("PASS", "STAGED_DEPLOY", "AUTO_FIX", "SUGGEST_FIX", "ALERT_TEAM", "BLOCK_BUILD")
    )
}

# Hyperparameters
ALPHA   = 0.15   # learning rate
GAMMA   = 0.85   # discount factor (episode is 1 step, so this down-weights future a bit)
EPS_MAX = 0.15   # max exploration rate (new table); only used when RL_EXPLORE is on
EPS_MIN = 0.02   # floor as table matures
EPS_DECAY_STEPS = 500  # visits to decay over
PRIOR_Q = 2.0    # head start the prior action gets in a new row

# Q-table path — stored alongside the other data files
_HERE = Path(__file__).resolve().parent.parent
Q_TABLE_PATH = _HERE / "data" / "q_table.json"

# Bumped when the row layout changes; a file in any other format is ignored.
# Format 1 (files with no "format" field) had no priors, so its rows hold
# whatever a random first action happened to learn.
TABLE_FORMAT = 2

# ---------------------------------------------------------------------------
# State discretisation
# ---------------------------------------------------------------------------

def _risk_band(score: int) -> int:
    if score >= 75: return 3
    if score >= 50: return 2
    if score >= 25: return 1
    return 0

def _severity_band(sev: str) -> int:
    return {"critical": 3, "high": 2, "medium": 1}.get(sev.lower(), 0)

def _blast_band(pct: float) -> int:
    if pct > 75: return 3
    if pct > 50: return 2
    if pct > 25: return 1
    return 0

def _blame_band(weight: int) -> int:
    if weight >= 10: return 2
    if weight >= 1:  return 1
    return 0

def _branch_type(branch: str) -> int:
    kind = branch_kind(branch)
    if kind == MAIN: return 1
    if kind == RELEASE: return 2
    return 0

# Human-readable names for each band, used when a state is shown to a person.
_BAND_LABELS: dict[str, tuple[str, ...]] = {
    "risk":     ("low (0-24)", "medium (25-49)", "high (50-74)", "critical (75-100)"),
    "severity": ("low / info", "medium", "high", "critical"),
    "blast":    ("under 25%", "25-50%", "50-75%", "over 75%"),
    "secrets":  ("none", "exposed"),
    "blame":    ("no history", "light (+1-9)", "heavy (+10 or more)"),
    "branch":   ("feature", "main / production", "hotfix / release"),
}

def describe_state(state_key: str) -> dict[str, str]:
    """Spell out a state key such as "2,3,3,0,0,2" band by band."""
    try:
        parts = [int(x) for x in state_key.split(",")]
        return {
            name: labels[idx]
            for (name, labels), idx in zip(_BAND_LABELS.items(), parts, strict=True)
        }
    except (ValueError, IndexError):
        return {}

def _state_key(risk: dict, blast: dict, blame: dict, branch: str = "feature") -> str:
    rb   = _risk_band(int(risk.get("risk_score", 0)))
    sev  = _severity_band(risk.get("severity", "low"))
    bb   = _blast_band(float(blast.get("user_impact_pct", 0)))
    sec  = 1 if risk.get("exposed_secrets") else 0
    blm  = _blame_band(int(blame.get("weight", 0)))
    brt  = _branch_type(branch)
    return f"{rb},{sev},{bb},{sec},{blm},{brt}"

# ---------------------------------------------------------------------------
# Reward function
# Used for Bellman updates (not shown to the user)
# ---------------------------------------------------------------------------

def _reward(action: str, risk: dict, blast: dict, branch: str = "feature") -> float:
    """
    How good `action` was for this push. Positive for a response that fits the
    risk, negative for under- or over-reacting.

    The same finding costs more to get wrong when more is exposed: on a
    production or release branch, or when more than 75% of sessions are in
    the blast radius. There the firmer responses earn more and waving the
    change through costs more.

    This function is a hand-written stand-in for real outcome feedback
    (incidents, reverts, review verdicts). What the agent learns is only as
    good as this signal.
    """
    score   = int(risk.get("risk_score", 0))
    sev     = risk.get("severity", "low")
    secrets = bool(risk.get("exposed_secrets"))
    exposed = float(blast.get("user_impact_pct", 0)) > 75 or _branch_type(branch) != 0

    sev_num = _severity_band(sev)   # 0-3

    # --- hard-safety rewards / penalties ---
    if secrets:
        return 1.0 if action == "BLOCK_BUILD" else -1.0

    if sev_num == 3 and score >= 75:          # critical + high score
        return 1.0 if action == "BLOCK_BUILD" else -0.8

    if sev_num >= 2 and score >= 60:          # high severity
        if action == "BLOCK_BUILD": return 1.0 if exposed else 0.8
        if action == "ALERT_TEAM":  return 0.5 if exposed else 0.8
        if action == "SUGGEST_FIX": return 0.1 if exposed else 0.3
        return -0.8 if exposed else -0.5

    if score >= 40 or sev_num >= 1:           # medium risk
        if exposed:
            if action == "ALERT_TEAM":                  return 0.7
            if action == "BLOCK_BUILD":                 return 0.5
            if action in ("SUGGEST_FIX", "AUTO_FIX"):   return 0.4
            if action == "PASS":                        return -0.8
            return 0.0
        if action in ("SUGGEST_FIX", "AUTO_FIX", "ALERT_TEAM"): return 0.6
        if action == "PASS":                   return -0.7
        return 0.1

    # low risk — PASS / STAGED_DEPLOY are fine
    if action in ("PASS", "STAGED_DEPLOY", "SUGGEST_FIX"): return 0.5
    if action == "BLOCK_BUILD":                             return -0.4   # over-reaction
    return 0.2

# ---------------------------------------------------------------------------
# Rule-matrix prior
# ---------------------------------------------------------------------------
# The deterministic decision matrix this agent replaced. It is the prior for
# every state without an expert seed, and is usable on its own as the
# rules-only baseline.

# (risk_min, risk_max, severity) → action; first match wins.
_DECISION_TABLE: list[tuple[int, int, str, str]] = [
    (90, 100, "critical", "BLOCK_BUILD"),
    (80, 100, "high",     "BLOCK_BUILD"),
    (80, 100, "critical", "BLOCK_BUILD"),
    (60, 89,  "critical", "BLOCK_BUILD"),
    (60, 79,  "high",     "ALERT_TEAM"),
    (40, 59,  "high",     "ALERT_TEAM"),
    (40, 59,  "medium",   "SUGGEST_FIX"),
    (25, 39,  "medium",   "SUGGEST_FIX"),
    (0,  24,  "low",      "PASS"),
    (0,  39,  "low",      "PASS"),
]

# Severity floor — applied when no table row matches, so a real issue never
# silently PASSes just because its additive score falls below every threshold.
# Anything not listed (low, info) falls through to PASS.
_SEVERITY_FLOOR: dict[str, str] = {
    "critical": "ALERT_TEAM",
    "high": "SUGGEST_FIX",
    "medium": "SUGGEST_FIX",
}

def rule_action(risk: dict, blast: dict, blame: dict) -> str:
    """Action the decision matrix returns for this exact input."""
    score = min(100, int(risk.get("risk_score", 0)) + int(blame.get("weight", 0)))
    severity = str(risk.get("severity", "low")).lower()

    action = _SEVERITY_FLOOR.get(severity, "PASS")
    for rmin, rmax, sev, act in _DECISION_TABLE:
        if rmin <= score <= rmax and sev == severity:
            action = act
            break

    if risk.get("exposed_secrets"):
        action = "BLOCK_BUILD"
    if action == "ALERT_TEAM" and blast.get("user_impact_pct", 0) > 75:
        action = "BLOCK_BUILD"
    if score >= 85 and action == "SUGGEST_FIX":
        action = "BLOCK_BUILD"
    return action

# ---------------------------------------------------------------------------
# Expert seed experiences
# ---------------------------------------------------------------------------
# Each entry: (state_key, optimal_action_index)
# Expert demonstrations for specific states. Where a state has one, it is that
# state's prior in place of the rule matrix.

_SEED: list[tuple[str, int]] = [
    # secrets exposed → always BLOCK (regardless of score)
    ("0,0,0,1,0,0", 5), ("1,1,1,1,0,0", 5), ("2,2,2,1,0,0", 5),
    ("3,3,3,1,0,0", 5), ("0,3,0,1,0,0", 5), ("3,2,0,1,0,1", 5),

    # critical severity, high score, main branch → BLOCK
    ("3,3,3,0,0,1", 5), ("3,3,2,0,0,1", 5), ("2,3,3,0,0,1", 5),
    ("3,3,0,0,0,1", 5), ("3,2,3,0,0,1", 5),

    # critical severity, high score, feature branch → still BLOCK
    ("3,3,3,0,0,0", 5), ("3,3,2,0,0,0", 5), ("2,3,2,0,0,0", 5),

    # high severity, medium score → ALERT_TEAM
    ("2,2,1,0,0,0", 3), ("1,2,2,0,0,0", 3), ("2,2,0,0,0,0", 3),
    ("1,2,1,0,1,0", 3), ("2,2,2,0,1,0", 3),

    # medium severity → SUGGEST_FIX
    ("1,1,1,0,0,0", 1), ("2,1,0,0,0,0", 1), ("1,1,0,0,0,0", 1),
    ("0,1,1,0,0,0", 1),

    # medium risk + tight deadline / simple fix → AUTO_FIX
    ("1,1,0,0,0,2", 2), ("1,1,1,0,1,2", 2),

    # comfortable window, low-medium risk → STAGED_DEPLOY
    ("1,0,0,0,0,0", 4), ("0,1,0,0,0,0", 4),

    # low risk, feature branch → PASS
    ("0,0,0,0,0,0", 0), ("0,0,1,0,0,0", 0),

    # blame weight escalates decision
    ("1,1,1,0,2,0", 3), ("2,1,0,0,2,0", 3), ("0,0,0,0,2,0", 1),

    # high blast radius escalates even medium scores
    ("1,1,3,0,0,0", 5), ("2,2,3,0,0,0", 5),

    # hotfix / release branch with any severity → conservative
    ("2,2,0,0,0,2", 5), ("1,2,0,0,0,2", 5), ("3,2,0,0,0,2", 5),
]
_SEED_ACTION: dict[str, int] = dict(_SEED)

def _prior(state_key: str, risk: dict, blast: dict, blame: dict) -> tuple[int, str]:
    """(action index, source) the agent starts from in this state."""
    seeded = _SEED_ACTION.get(state_key)
    if seeded is not None:
        return seeded, "seed"
    return ACTION_IDX[rule_action(risk, blast, blame)], "rule"

# ---------------------------------------------------------------------------
# Q-table persistence
# ---------------------------------------------------------------------------

def _empty_q() -> list[float]:
    return [0.0] * len(ACTIONS)

def _load_table() -> tuple[dict[str, list[float]], int, dict[str, int]]:
    """Return (q_table, visit_count, visits_per_row)."""
    if Q_TABLE_PATH.exists():
        try:
            raw = json.loads(Q_TABLE_PATH.read_text(encoding="utf-8"))
            if raw.get("format") == TABLE_FORMAT:
                # "n" was added later; a table saved without it just starts counting.
                rows = {k: int(v) for k, v in (raw.get("n") or {}).items()}
                return raw.get("q", {}), int(raw.get("visits", 0)), rows
            log.warning(
                "rl: ignoring %s (table format %r, expected %d); starting from the priors",
                Q_TABLE_PATH.name, raw.get("format"), TABLE_FORMAT,
            )
        except Exception:
            pass
    return {}, 0, {}

def _save_table(q: dict[str, list[float]], visits: int, rows: dict[str, int]) -> None:
    Q_TABLE_PATH.parent.mkdir(parents=True, exist_ok=True)
    Q_TABLE_PATH.write_text(
        json.dumps(
            {"format": TABLE_FORMAT, "q": q, "visits": visits, "n": rows},
            separators=(",", ":"),
        ),
        encoding="utf-8",
    )

# ---------------------------------------------------------------------------
# In-process cache (avoid file I/O on every request)
# ---------------------------------------------------------------------------

_Q: dict[str, list[float]] = {}
_N: dict[str, int] = {}      # decisions taken per row
_VISITS: int = 0
_DIRTY: bool = False
_LOADED: bool = False

def _ensure_loaded() -> None:
    global _Q, _VISITS, _N, _LOADED
    if not _LOADED:
        _Q, _VISITS, _N = _load_table()
        _LOADED = True

def reset() -> None:
    """Forget the in-memory table; the next decide() reloads Q_TABLE_PATH."""
    global _Q, _N, _VISITS, _DIRTY, _LOADED
    _Q, _N, _VISITS, _DIRTY, _LOADED = {}, {}, 0, False, False

def forget() -> None:
    """Delete everything learned: the saved table and the in-memory copy.
    The next decision starts again from the priors."""
    try:
        Q_TABLE_PATH.unlink(missing_ok=True)
    except OSError as exc:
        log.warning("rl: could not delete %s: %s", Q_TABLE_PATH.name, exc)
    reset()

def _persist_if_needed() -> None:
    global _DIRTY
    if _DIRTY:
        try:
            _save_table(_Q, _VISITS, _N)
            _DIRTY = False
        except Exception as exc:
            log.warning("rl: could not save Q-table: %s", exc)

# ---------------------------------------------------------------------------
# Core Q-learning update
# ---------------------------------------------------------------------------

def _bellman_update(state_key: str, action_idx: int, reward: float) -> None:
    """Single-step Q-learning update: Q(s,a) ← Q(s,a) + α(r + γ·max Q(s') - Q(s,a)).
    
    Because MindMirror decisions are single-step (no next state), s' is treated
    as terminal and max Q(s') ≈ 0, simplifying to: Q(s,a) ← (1-α)Q(s,a) + α·r
    """
    global _DIRTY
    row = _Q.setdefault(state_key, _empty_q())
    old = row[action_idx]
    row[action_idx] = old + ALPHA * (reward + GAMMA * 0.0 - old)
    _DIRTY = True

# ---------------------------------------------------------------------------
# Policy: greedy, with optional exploration that only learns
# ---------------------------------------------------------------------------

def _epsilon() -> float:
    """Decay ε from EPS_MAX → EPS_MIN as visits grow."""
    t = min(_VISITS / EPS_DECAY_STEPS, 1.0)
    return EPS_MAX + (EPS_MIN - EPS_MAX) * t

def _greedy_action(row: list[float], prior_idx: int) -> int:
    """Index of the highest-valued action.

    Exact ties go to the prior when it is among them, otherwise to the tied
    action closest to the prior in caution, the more cautious one first.
    """
    best = max(row)
    tied = [i for i, v in enumerate(row) if v == best]
    if prior_idx in tied:
        return prior_idx
    home = _CAUTION[ACTIONS[prior_idx]]
    return min(tied, key=lambda i: (abs(_CAUTION[ACTIONS[i]] - home), -_CAUTION[ACTIONS[i]]))

def _enforce_overrides(action: str, risk: dict, blast: dict) -> str:
    """Hard safety overrides (non-negotiable, never learned away)."""
    if risk.get("exposed_secrets"):
        return "BLOCK_BUILD"
    if action == "ALERT_TEAM" and blast.get("user_impact_pct", 0) > 75:
        return "BLOCK_BUILD"
    return action

# ---------------------------------------------------------------------------
# Public API — same contract as the old rule-based decide()
# ---------------------------------------------------------------------------

def decide(
    risk: dict,
    blast: dict,
    blame: dict,
    branch: str = "feature",
) -> dict:
    """Return the RL agent's decision in the standard wire shape.

    Compatible drop-in for the old deterministic rl_agent.decide(risk, blast, blame).
    """
    global _VISITS

    t0 = time.perf_counter()
    _ensure_loaded()

    state_key = _state_key(risk, blast, blame, branch)
    prior_idx, prior_source = _prior(state_key, risk, blast, blame)
    row_key = f"{state_key}|{prior_idx}"
    row = _Q.get(row_key)
    if row is None:
        # First use of this row: start from the prior, not from zeros.
        row = _empty_q()
        row[prior_idx] = PRIOR_Q
        _Q[row_key] = row

    # --- pick action: greedy, then the hard safety overrides ---
    learned = ACTIONS[_greedy_action(row, prior_idx)]
    action = _enforce_overrides(learned, risk, blast)
    action_idx = ACTION_IDX[action]

    # --- online Bellman update for the action taken ---
    reward = _reward(action, risk, blast, branch)
    _bellman_update(row_key, action_idx, reward)
    _N[row_key] = _N.get(row_key, 0) + 1

    # --- optional exploration: learn about one other action without taking it ---
    if config.RL_EXPLORE and random.random() < _epsilon():
        other = _enforce_overrides(random.choice(ACTIONS), risk, blast)
        if other != action:
            _bellman_update(row_key, ACTION_IDX[other], _reward(other, risk, blast, branch))

    _VISITS += 1

    # Persist asynchronously every 10 visits (avoid blocking the request)
    if _VISITS % 10 == 0:
        _persist_if_needed()

    took = max(1, int((time.perf_counter() - t0) * 1000))

    # Build human-readable reasoning
    q_val   = row[action_idx]
    conf    = _confidence(action, q_val, risk)
    visits_here = _N[row_key]

    feats = describe_state(state_key)
    seen = [
        f"risk {feats['risk']}", f"severity {feats['severity']}",
        f"blast radius {feats['blast']}", f"{feats['branch']} branch",
    ]
    if feats["secrets"] == "exposed":
        seen.append("secrets exposed")
    if feats["blame"] != "no history":
        seen.append(f"author history {feats['blame']}")
    origin = "an expert example" if prior_source == "seed" else "the decision matrix"
    prior_name = ACTIONS[prior_idx]
    if learned == prior_name:
        learning = (
            f"Starts from {prior_name} ({origin}); after {visits_here} "
            f"visit{'' if visits_here == 1 else 's'} to this state its learned value is {q_val:.2f}."
        )
    else:
        learning = (
            f"Started from {prior_name} ({origin}) but {visits_here} visits of reward "
            f"feedback moved it to {learned} (value {row[ACTION_IDX[learned]]:.2f})."
        )
    notes: list[str] = []
    if risk.get("exposed_secrets"):
        notes.append("Hard rule: exposed secrets always block.")
    elif action != learned:
        notes.append(
            f"Hard rule: a blast radius of {blast.get('user_impact_pct', 0)}% turns {learned} into {action}."
        )
    if config.RL_EXPLORE:
        notes.append(f"Exploration is on (ε={_epsilon():.2f}): it also learns about actions it did not take.")
    reasoning = "State: " + ", ".join(seen) + ". " + learning + (" " + " ".join(notes) if notes else "")

    return {
        "action":     action,
        "confidence": round(conf, 2),
        "reasoning":  reasoning,
        "time_ms":    took,
        "model":      f"rl/q-learning@v2 (visits={_VISITS})",
        # What the agent saw and learned, so the decision can be inspected.
        "state": {"key": state_key, "features": describe_state(state_key)},
        "prior": {"action": ACTIONS[prior_idx], "source": prior_source},
        "q_values": {a: round(row[i], 4) for i, a in enumerate(ACTIONS)},
        "reward": reward,
        "row_visits": _N[row_key],
        "visits": _VISITS,
        "learned_override": learned != ACTIONS[prior_idx],
        "exploring": bool(config.RL_EXPLORE),
    }


def snapshot(limit: int = 60) -> dict:
    """The learned table in a shape a person can read: one entry per row the
    agent has visited, most-visited first."""
    _ensure_loaded()
    rows: list[dict] = []
    for row_key, q in _Q.items():
        state_key, _, prior = row_key.partition("|")
        try:
            prior_idx = int(prior)
        except ValueError:
            continue
        greedy = _greedy_action(q, prior_idx)
        rows.append({
            "state": state_key,
            "features": describe_state(state_key),
            "prior": ACTIONS[prior_idx],
            "prior_source": "seed" if _SEED_ACTION.get(state_key) == prior_idx else "rule",
            "best": ACTIONS[greedy],
            "changed": greedy != prior_idx,
            "q_values": {a: round(q[i], 4) for i, a in enumerate(ACTIONS)},
            "visits": _N.get(row_key, 0),
        })
    rows.sort(key=lambda r: (-r["visits"], r["state"]))
    return {
        "visits": _VISITS,
        "rows_seen": len(rows),
        "rows_changed": sum(1 for r in rows if r["changed"]),
        "state_space": 4 * 4 * 4 * 2 * 3 * 3,
        "actions": list(ACTIONS),
        "exploring": bool(config.RL_EXPLORE),
        "hyperparameters": {
            "alpha": ALPHA, "gamma": GAMMA, "prior_q": PRIOR_Q,
            "epsilon_max": EPS_MAX, "epsilon_min": EPS_MIN,
            "epsilon_decay_steps": EPS_DECAY_STEPS,
        },
        "rows": rows[:limit],
    }


# ---------------------------------------------------------------------------
# Training run on synthetic pushes (never touches the live table)
# ---------------------------------------------------------------------------

_SIM_SEVERITY = (("low", 0.35), ("medium", 0.30), ("high", 0.25), ("critical", 0.10))
_SIM_SCORE = {"low": (0, 39), "medium": (20, 64), "high": (35, 95), "critical": (40, 100)}
_SIM_BLAST = ((0, 0.15), (19, 0.10), (31, 0.15), (45, 0.20), (67, 0.20), (100, 0.20))
_SIM_BLAME = ((0, 0.70), (4, 0.15), (8, 0.10), (12, 0.05))
_SIM_BRANCH = (("feature/sim", 0.60), ("main", 0.20), ("hotfix/sim", 0.20))


def _pick(rng: random.Random, weighted: tuple) -> Any:
    return rng.choices([v for v, _ in weighted], weights=[w for _, w in weighted])[0]


def _synthetic_push(rng: random.Random) -> tuple[dict, dict, dict, str]:
    """One made-up push with a realistic mix of severities, scores and context."""
    severity = _pick(rng, _SIM_SEVERITY)
    secrets = rng.random() < 0.06
    lo, hi = _SIM_SCORE[severity]
    score = rng.randint(lo, hi)
    if secrets:
        score = min(100, score + 50)
    risk = {"risk_score": score, "severity": severity, "exposed_secrets": secrets}
    blast = {"user_impact_pct": 100 if secrets else _pick(rng, _SIM_BLAST)}
    blame = {"weight": _pick(rng, _SIM_BLAME)}
    return risk, blast, blame, _pick(rng, _SIM_BRANCH)


def simulate_training(episodes: int = 20000, seed: int = 7, explore_rate: float = 0.5,
                      checkpoints: int = 40) -> dict:
    """Run Q-learning on `episodes` synthetic pushes and report how the policy
    changes. Works on its own tables: the live agent's table and the saved
    file are not read or written.

    Three agents see the same pushes:
      priors only      never learns; every decision is the prior (the
                       decision matrix or an expert example)
      priors+learning  what is deployed: starts from the priors and learns
      from scratch     no priors at all; starts by passing everything and
                       has only the reward to go on

    Each learning agent takes its greedy action (plus the hard safety
    overrides) and learns from the reward, exactly as decide() does. With
    probability `explore_rate` it also learns the reward of one action it did
    not take, which is how an action better than the current one is found.

    Per checkpoint, for each agent:
      reward        the mean reward of the actions taken
      optimal_rate  how often the action taken was one the reward function
                    scores highest for that push
    "Optimal" is with respect to this module's hand-written reward function.
    """
    episodes = max(100, min(200_000, int(episodes)))
    explore_rate = max(0.0, min(1.0, float(explore_rate)))
    step = max(1, episodes // max(1, checkpoints))
    rng = random.Random(seed)
    t0 = time.perf_counter()

    q: dict[str, list[float]] = {}          # priors + learning
    blank: dict[str, list[float]] = {}      # from scratch
    visits: dict[str, int] = {}
    example: dict[str, tuple[dict, dict, str]] = {}
    curve: list[dict] = []
    keys = ("r", "opt", "br", "bopt", "sr", "sopt")
    win = dict.fromkeys(keys, 0.0)
    totals = dict.fromkeys(keys, 0.0)
    n_win = 0
    pass_idx = ACTION_IDX["PASS"]

    def learn(row: list[float], tie_break: int) -> float:
        """One decision and its updates on `row`; returns the reward earned."""
        action = _enforce_overrides(ACTIONS[_greedy_action(row, tie_break)], risk, blast)
        reward = earned[action]
        idx = ACTION_IDX[action]
        row[idx] += ALPHA * (reward - row[idx])
        if rng.random() < explore_rate:
            other = _enforce_overrides(rng.choice(ACTIONS), risk, blast)
            if other != action:
                j = ACTION_IDX[other]
                row[j] += ALPHA * (earned[other] - row[j])
        return reward

    for ep in range(1, episodes + 1):
        risk, blast, blame, branch = _synthetic_push(rng)
        state_key = _state_key(risk, blast, blame, branch)
        prior_idx, _ = _prior(state_key, risk, blast, blame)
        row_key = f"{state_key}|{prior_idx}"
        # what each action earns here, after the hard overrides
        earned = {a: _reward(_enforce_overrides(a, risk, blast), risk, blast, branch) for a in ACTIONS}
        best = max(earned.values())

        row = q.get(row_key)
        if row is None:
            row = _empty_q()
            row[prior_idx] = PRIOR_Q
            q[row_key] = row
            example[row_key] = (risk, blast, branch)
        reward = learn(row, prior_idx)
        visits[row_key] = visits.get(row_key, 0) + 1

        scratch_reward = learn(blank.setdefault(state_key, _empty_q()), pass_idx)
        base_reward = earned[_enforce_overrides(ACTIONS[prior_idx], risk, blast)]

        for key, value in (("r", reward), ("br", base_reward), ("sr", scratch_reward)):
            win[key] += value
        win["opt"] += reward >= best - 1e-9
        win["bopt"] += base_reward >= best - 1e-9
        win["sopt"] += scratch_reward >= best - 1e-9
        n_win += 1
        if ep % step == 0 or ep == episodes:
            curve.append({
                "episode": ep,
                "reward": round(win["r"] / n_win, 4),
                "optimal_rate": round(win["opt"] / n_win, 4),
                "baseline_reward": round(win["br"] / n_win, 4),
                "baseline_optimal_rate": round(win["bopt"] / n_win, 4),
                "scratch_reward": round(win["sr"] / n_win, 4),
                "scratch_optimal_rate": round(win["sopt"] / n_win, 4),
            })
            for k in keys:
                totals[k] += win[k]
            win = dict.fromkeys(keys, 0.0)
            n_win = 0

    changes: list[dict] = []
    for row_key, row in q.items():
        state_key, _, prior = row_key.partition("|")
        prior_idx = int(prior)
        learned_idx = _greedy_action(row, prior_idx)
        if learned_idx == prior_idx:
            continue
        risk, blast, branch = example[row_key]
        before = _enforce_overrides(ACTIONS[prior_idx], risk, blast)
        after = _enforce_overrides(ACTIONS[learned_idx], risk, blast)
        if before == after:
            continue                       # the hard override makes them the same decision
        changes.append({
            "state": state_key,
            "features": describe_state(state_key),
            "prior": before,
            "prior_source": "seed" if _SEED_ACTION.get(state_key) == prior_idx else "rule",
            "learned": after,
            "prior_reward": _reward(before, risk, blast, branch),
            "learned_reward": _reward(after, risk, blast, branch),
            "more_cautious": _CAUTION[after] > _CAUTION[before],
            "visits": visits.get(row_key, 0),
        })
    changes.sort(key=lambda c: -c["visits"])

    first, last = curve[0], curve[-1]
    return {
        "episodes": episodes,
        "seed": seed,
        "explore_rate": explore_rate,
        "curve": curve,
        "states_seen": len(blank),
        "state_space": 4 * 4 * 4 * 2 * 3 * 3,
        "rows_changed": len(changes),
        "changes": changes[:10],
        "learning": {
            "start": first["optimal_rate"], "end": last["optimal_rate"],
            "reward": round(totals["r"] / episodes, 4),
        },
        "scratch": {
            "start": first["scratch_optimal_rate"], "end": last["scratch_optimal_rate"],
            "reward": round(totals["sr"] / episodes, 4),
        },
        "baseline": {
            "optimal_rate": round(totals["bopt"] / episodes, 4),
            "reward": round(totals["br"] / episodes, 4),
        },
        "hyperparameters": {"alpha": ALPHA, "gamma": GAMMA, "prior_q": PRIOR_Q},
        "took_ms": int((time.perf_counter() - t0) * 1000),
    }


def _confidence(action: str, q_val: float, risk: dict) -> float:
    """Map Q-value → [0, 1] confidence using a sigmoid."""
    if risk.get("exposed_secrets") or action == "BLOCK_BUILD":
        base = 0.90
    elif action == "PASS" and int(risk.get("risk_score", 0)) < 20:
        base = 0.88
    else:
        base = 0.75
    # Sigmoid boost/dip around the seed value of 2.0
    boost = 1 / (1 + math.exp(-(q_val - 1.0)))  # 0.27 → 0.73 → 0.88 for q in [0,2,4]
    return round(min(0.98, base * 0.6 + boost * 0.4), 3)
