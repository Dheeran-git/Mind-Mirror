"""The RL agent as it runs in the gate.

What it is
----------
A table of action values Q(s, a) over a small discrete state, learned by
temporal-difference control (rl_train) in a simulated release gate (rl_env),
and used here to pick an action for a real push.

State
-----
  s = (risk_band, severity, blast_band, secrets, blame_band, branch_type)

  risk_band    : 0=low(0-24)  1=medium(25-49)  2=high(50-74)  3=critical(75-100)
  severity     : 0=info/low   1=medium          2=high         3=critical
  blast_band   : 0=low(<25%)  1=med(25-50%)     2=high(50-75%) 3=severe(>75%)
  secrets      : 0/1
  blame_band   : 0=none  1=light(+1-9)  2=heavy(+10+)
  branch_type  : 0=feature  1=main/master  2=hotfix/release

4*4*4*2*3*3 = 1,152 states.

Actions: PASS, SUGGEST_FIX, AUTO_FIX, ALERT_TEAM, STAGED_DEPLOY, BLOCK_BUILD.

Three layers decide
-------------------
1. The prior. With no trained policy deployed, and in every state the
   training did not cover with enough samples, the agent returns a
   hand-written answer: the expert example in _SEED if the state has one,
   otherwise the decision matrix (rule_action). An untrained agent therefore
   behaves exactly like the rules.

2. The trained policy. `deploy` installs a table learned in the simulator.
   In a state it covers, the action with the highest learned value wins.
   Actions the training sampled too rarely are not trusted: they are scored
   below every action that was sampled enough.

3. Verdicts from people. `feedback` records what a person said about a
   decision (correct, too strict, too lenient, caused an incident) as a
   preference per state and action that is added to the values above. This
   is the only learning that happens while the gate runs, and it only
   happens when somebody gives a verdict: there is no automatic reward.

Two safety rules are applied after all of that and cannot be learned away:
an exposed secret always blocks, and an alert becomes a block when more than
75% of sessions are in the blast radius.

Everything is saved to backend/data/q_table.json.
"""
from __future__ import annotations

import json
import logging
import math
import time
from pathlib import Path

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

# Least -> most cautious. Used to break exact ties between values, and to
# decide which actions a "too strict" or "too lenient" verdict speaks about.
_CAUTION: dict[str, int] = {
    a: i
    for i, a in enumerate(
        ("PASS", "STAGED_DEPLOY", "AUTO_FIX", "SUGGEST_FIX", "ALERT_TEAM", "BLOCK_BUILD")
    )
}

PRIOR_Q = 1.0            # value of the prior's action where no trained value applies (the others are 0)
MIN_EVIDENCE = 10        # samples an action needs in training before its value is trusted here
UNKNOWN_BELOW = 0.5      # an untrusted action is scored this far under the worst trusted one
FEEDBACK_STEP = 0.4      # how far one verdict moves a preference
FEEDBACK_CAP = 4.0       # and how far preferences can go in total

# What a person can say about a decision.
VERDICTS: dict[str, str] = {
    "correct": "The decision was right",
    "too_strict": "Too strict: the change was fine",
    "too_lenient": "Too lenient: it should have been held back",
    "incident": "It went out and caused an incident",
}

# Q-table path, stored alongside the other data files
_HERE = Path(__file__).resolve().parent.parent
Q_TABLE_PATH = _HERE / "data" / "q_table.json"

# Bumped when the layout changes; a file in any other format is ignored.
# Formats 1 and 2 held values produced by an automatic, hand-written reward.
TABLE_FORMAT = 3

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
# Rule-matrix prior
# ---------------------------------------------------------------------------
# The deterministic decision matrix. It is the prior for every state without
# an expert seed, and is usable on its own as the rules-only baseline.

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
# What the agent holds, and its file
# ---------------------------------------------------------------------------

_POLICY: dict | None = None            # the deployed table: {"q", "n", "baseline", "meta"}
_PREFS: dict[str, list[float]] = {}    # per state: what people's verdicts add to each action
_VERDICTS: dict[str, int] = {}         # per state: verdicts received
_SEEN: dict[str, dict] = {}            # per state met while running: {"n", "prior", "action"}
_VISITS: int = 0                       # decisions taken
_FEEDBACK: int = 0                     # verdicts received
_DIRTY: bool = False
_LOADED: bool = False


def _row(value: object) -> list[float] | None:
    if isinstance(value, list) and len(value) == len(ACTIONS):
        try:
            return [float(x) for x in value]
        except (TypeError, ValueError):
            return None
    return None


def _clean_policy(raw: object) -> dict | None:
    """A deployed table as read from disk, or None if it is not usable."""
    if not isinstance(raw, dict):
        return None
    q, n, baseline = raw.get("q"), raw.get("n"), raw.get("baseline")
    if not (isinstance(q, dict) and isinstance(n, dict) and isinstance(baseline, dict)):
        return None
    out_q, out_n, out_base = {}, {}, {}
    for key, values in q.items():
        row, counts, base = _row(values), _row(n.get(key)), baseline.get(key)
        if row is None or counts is None or not describe_state(key):
            continue
        if not isinstance(base, int) or not 0 <= base < len(ACTIONS):
            continue
        out_q[key], out_n[key], out_base[key] = row, [int(c) for c in counts], base
    if not out_q:
        return None
    meta = raw.get("meta") if isinstance(raw.get("meta"), dict) else {}
    return {"q": out_q, "n": out_n, "baseline": out_base, "meta": meta}


def _load() -> None:
    global _POLICY, _PREFS, _VERDICTS, _SEEN, _VISITS, _FEEDBACK, _LOADED
    _POLICY, _PREFS, _VERDICTS, _SEEN, _VISITS, _FEEDBACK = None, {}, {}, {}, 0, 0
    _LOADED = True
    if not Q_TABLE_PATH.exists():
        return
    try:
        raw = json.loads(Q_TABLE_PATH.read_text(encoding="utf-8"))
        if not isinstance(raw, dict) or raw.get("format") != TABLE_FORMAT:
            log.warning(
                "rl: ignoring %s (table format %r, expected %d); starting from the rules",
                Q_TABLE_PATH.name, raw.get("format") if isinstance(raw, dict) else None, TABLE_FORMAT,
            )
            return
        _POLICY = _clean_policy(raw.get("policy"))
        for key, values in (raw.get("prefs") or {}).items():
            row = _row(values)
            if row is not None and describe_state(key):
                _PREFS[key] = row
        _VERDICTS = {k: int(v) for k, v in (raw.get("verdicts") or {}).items() if describe_state(k)}
        for key, seen in (raw.get("seen") or {}).items():
            if describe_state(key) and isinstance(seen, dict):
                _SEEN[key] = {
                    "n": int(seen.get("n", 0)),
                    "prior": int(seen.get("prior", 0)) % len(ACTIONS),
                    "action": int(seen.get("action", 0)) % len(ACTIONS),
                }
        _VISITS = int(raw.get("visits", 0))
        _FEEDBACK = int(raw.get("feedback", 0))
    except Exception as exc:  # noqa: BLE001  (a damaged file must not stop the gate)
        log.warning("rl: could not read %s (%s); starting from the rules", Q_TABLE_PATH.name, exc)
        _POLICY, _PREFS, _VERDICTS, _SEEN, _VISITS, _FEEDBACK = None, {}, {}, {}, 0, 0


def _ensure_loaded() -> None:
    if not _LOADED:
        _load()


def _save() -> None:
    global _DIRTY
    try:
        Q_TABLE_PATH.parent.mkdir(parents=True, exist_ok=True)
        Q_TABLE_PATH.write_text(
            json.dumps(
                {
                    "format": TABLE_FORMAT, "visits": _VISITS, "feedback": _FEEDBACK,
                    "seen": _SEEN, "prefs": _PREFS, "verdicts": _VERDICTS, "policy": _POLICY,
                },
                separators=(",", ":"),
            ),
            encoding="utf-8",
        )
        _DIRTY = False
    except Exception as exc:  # noqa: BLE001
        log.warning("rl: could not save %s: %s", Q_TABLE_PATH.name, exc)


def reset() -> None:
    """Forget the in-memory copy; the next call reloads Q_TABLE_PATH."""
    global _POLICY, _PREFS, _VERDICTS, _SEEN, _VISITS, _FEEDBACK, _DIRTY, _LOADED
    _POLICY, _PREFS, _VERDICTS, _SEEN = None, {}, {}, {}
    _VISITS, _FEEDBACK, _DIRTY, _LOADED = 0, 0, False, False


def forget() -> None:
    """Delete everything: the deployed policy, the verdicts and the counts,
    in memory and on disk. The next decision comes from the rules again."""
    try:
        Q_TABLE_PATH.unlink(missing_ok=True)
    except OSError as exc:
        log.warning("rl: could not delete %s: %s", Q_TABLE_PATH.name, exc)
    reset()


# ---------------------------------------------------------------------------
# Deploying a trained table
# ---------------------------------------------------------------------------

def deploy(q: dict[str, list[float]], counts: dict[str, list[int]],
           baseline: dict[str, int], meta: dict | None = None) -> dict:
    """Install a trained table as the live policy and save it.

    `q[state]` are the learned action values, `counts[state]` the samples
    behind each of them and `baseline[state]` the action the training itself
    kept until it had evidence. Verdicts already given by people are kept.
    """
    global _POLICY
    _ensure_loaded()
    policy = _clean_policy({"q": q, "n": counts, "baseline": baseline, "meta": dict(meta or {})})
    if policy is None:
        raise ValueError("the table holds no usable rows")
    policy["meta"]["deployed_at"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    policy["meta"]["states"] = sum(1 for key in policy["q"] if _trusted(policy, key) is not None)
    _POLICY = policy
    _save()
    return policy_info()


def undeploy() -> dict:
    """Back to the rules. Verdicts and counts are kept."""
    global _POLICY
    _ensure_loaded()
    _POLICY = None
    _save()
    return policy_info()


def policy_info() -> dict:
    """Which policy is live, in a shape the UI can show."""
    _ensure_loaded()
    if _POLICY is None:
        return {"source": "prior", "label": "Hand-written rules (no trained policy deployed)"}
    meta = _POLICY["meta"]
    return {"source": "trained", "label": _policy_label(meta), **meta}


def _policy_label(meta: dict) -> str:
    name = str(meta.get("algorithm_name") or "Trained policy")
    episodes = meta.get("episodes")
    return f"{name}, {episodes:,} simulated sprints" if isinstance(episodes, int) else name


def _min_evidence(policy: dict) -> int:
    try:
        return max(MIN_EVIDENCE, int(policy["meta"].get("min_evidence", 0)))
    except (TypeError, ValueError):
        return MIN_EVIDENCE


def _trusted(policy: dict, state_key: str) -> list[bool] | None:
    """Which actions of this state have enough samples to be believed, or
    None if the state is not covered (then the prior decides)."""
    counts = policy["n"].get(state_key)
    if counts is None:
        return None
    need = _min_evidence(policy)
    if counts[policy["baseline"][state_key]] < need:
        return None
    return [c >= need for c in counts]


def _scores(state_key: str, prior_idx: int) -> tuple[list[float], str, list[bool] | None]:
    """(score per action, "trained" or "prior", which actions are trusted)."""
    trusted = _trusted(_POLICY, state_key) if _POLICY is not None else None
    if trusted is None:
        scores = [0.0] * len(ACTIONS)
        scores[prior_idx] = PRIOR_Q
        source = "prior"
    else:
        row = _POLICY["q"][state_key]
        floor = min(v for v, ok in zip(row, trusted) if ok) - UNKNOWN_BELOW
        scores = [v if ok else floor for v, ok in zip(row, trusted)]
        source = "trained"
    prefs = _PREFS.get(state_key)
    if prefs:
        scores = [v + h for v, h in zip(scores, prefs)]
    return scores, source, trusted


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


def _confidence(scores: list[float], chosen: int, source: str, hard_rule: bool) -> float:
    """How sure the agent is: from how far its choice is ahead of the next
    best action. A decision that only rests on the rules is capped."""
    if hard_rule:
        return 0.97
    margin = scores[chosen] - max((v for i, v in enumerate(scores) if i != chosen), default=0.0)
    value = 0.55 + 0.40 * (1.0 - math.exp(-max(0.0, margin) / 0.5))
    return round(min(value, 0.80) if source == "prior" else value, 2)


# ---------------------------------------------------------------------------
# Deciding
# ---------------------------------------------------------------------------

def decide(
    risk: dict,
    blast: dict,
    blame: dict,
    branch: str = "feature",
) -> dict:
    """The RL agent's decision for one push, in the standard wire shape."""
    global _VISITS, _DIRTY

    t0 = time.perf_counter()
    _ensure_loaded()

    state_key = _state_key(risk, blast, blame, branch)
    prior_idx, prior_source = _prior(state_key, risk, blast, blame)
    scores, source, trusted = _scores(state_key, prior_idx)

    learned_idx = _greedy_action(scores, prior_idx)
    learned = ACTIONS[learned_idx]
    action = _enforce_overrides(learned, risk, blast)
    hard_rule = action != learned or bool(risk.get("exposed_secrets"))

    seen = _SEEN.setdefault(state_key, {"n": 0, "prior": prior_idx, "action": learned_idx})
    seen["n"] += 1
    seen["prior"], seen["action"] = prior_idx, ACTION_IDX[action]
    _VISITS += 1
    _DIRTY = True
    if _VISITS % 10 == 0:
        _save()

    feats = describe_state(state_key)
    said = [
        f"risk {feats['risk']}", f"severity {feats['severity']}",
        f"blast radius {feats['blast']}", f"{feats['branch']} branch",
    ]
    if feats["secrets"] == "exposed":
        said.append("secrets exposed")
    if feats["blame"] != "no history":
        said.append(f"author history {feats['blame']}")

    prior_name = ACTIONS[prior_idx]
    origin = "an expert example" if prior_source == "seed" else "the decision matrix"
    verdicts = _VERDICTS.get(state_key, 0)
    if source == "trained":
        meta = _POLICY["meta"]
        runner = max((i for i in range(len(ACTIONS)) if i != learned_idx), key=scores.__getitem__)
        why = (
            f"Trained policy ({_policy_label(meta)}): {learned} has the highest learned value here, "
            f"{scores[learned_idx]:.2f} against {scores[runner]:.2f} for {ACTIONS[runner]}."
        )
        if learned != prior_name:
            why += f" The hand-written rules would say {prior_name}."
    elif learned == prior_name:
        why = (
            f"{prior_name}, from {origin}. "
            + ("The deployed policy has too few samples of this state to overrule the rules."
               if _POLICY is not None else "No trained policy is deployed, so the rules decide.")
        )
    else:
        why = f"The rules say {prior_name} ({origin}), but verdicts from people moved it to {learned}."
    notes: list[str] = []
    if verdicts and source == "trained":
        notes.append(f"Includes {verdicts} verdict{'' if verdicts == 1 else 's'} from people on this state.")
    if risk.get("exposed_secrets"):
        notes.append("Hard rule: exposed secrets always block.")
    elif action != learned:
        notes.append(
            f"Hard rule: a blast radius of {blast.get('user_impact_pct', 0)}% turns {learned} into {action}."
        )
    reasoning = "State: " + ", ".join(said) + ". " + why + (" " + " ".join(notes) if notes else "")

    if source == "trained":
        meta = _POLICY["meta"]
        model = f"rl/{meta.get('algorithm', 'trained')}@v3"
        samples = _POLICY["n"][state_key]
    else:
        model = "rl/rules-prior@v3"
        samples = None

    return {
        "action":     action,
        "confidence": _confidence(scores, learned_idx, source, hard_rule),
        "reasoning":  reasoning,
        "time_ms":    max(1, int((time.perf_counter() - t0) * 1000)),
        "model":      model,
        # What the agent saw and what it weighed, so the decision can be inspected.
        "state": {"key": state_key, "features": feats},
        "prior": {"action": prior_name, "source": prior_source},
        "policy": {"source": source, "label": policy_info()["label"]},
        "q_values": {a: round(scores[i], 4) for i, a in enumerate(ACTIONS)},
        "trusted": {a: bool(trusted[i]) for i, a in enumerate(ACTIONS)} if trusted else None,
        "samples": {a: int(samples[i]) for i, a in enumerate(ACTIONS)} if samples else None,
        "preferences": {a: round(h, 2) for a, h in zip(ACTIONS, _PREFS.get(state_key, [])) if h} or None,
        "learned_action": learned,
        "learned_override": learned != prior_name,
        "hard_rule": hard_rule,
        "verdicts": verdicts,
        "row_visits": seen["n"],
        "visits": _VISITS,
    }


# ---------------------------------------------------------------------------
# Learning from people's verdicts
# ---------------------------------------------------------------------------

def feedback(state_key: str, action: str, verdict: str, prior: str | None = None) -> dict:
    """Record what a person said about the agent's `action` in `state_key`.

    A verdict moves preferences, which are added to the action values:

      correct       the action taken gains a step
      too_strict    the action taken, and every stricter one, loses a step
      too_lenient   the action taken, and every more lenient one, loses a step
      incident      as too_lenient, with twice the step

    So one verdict speaks about every action it implies something about, and
    a single click rarely flips a decision that has a clear lead.
    """
    global _FEEDBACK
    _ensure_loaded()
    if not describe_state(state_key):
        raise ValueError("unknown state")
    if action not in ACTION_IDX:
        raise ValueError("unknown action")
    if verdict not in VERDICTS:
        raise ValueError("unknown verdict")
    if state_key.split(",")[3] == "1":
        return {
            "applied": False,
            "message": "An exposed secret always blocks. That is a fixed safety rule, so verdicts do not change it.",
        }

    prior_idx = ACTION_IDX.get(prior or "", ACTION_IDX[action])
    before = _greedy_action(_scores(state_key, prior_idx)[0], prior_idx)

    prefs = _PREFS.setdefault(state_key, [0.0] * len(ACTIONS))
    level = _CAUTION[action]
    if verdict == "correct":
        moves = {ACTION_IDX[action]: FEEDBACK_STEP}
    else:
        step = FEEDBACK_STEP * (2 if verdict == "incident" else 1)
        stricter = verdict == "too_strict"
        moves = {
            i: -step for i, a in enumerate(ACTIONS)
            if (_CAUTION[a] >= level if stricter else _CAUTION[a] <= level)
        }
    for i, change in moves.items():
        prefs[i] = round(max(-FEEDBACK_CAP, min(FEEDBACK_CAP, prefs[i] + change)), 4)
    _VERDICTS[state_key] = _VERDICTS.get(state_key, 0) + 1
    _FEEDBACK += 1
    _save()

    scores, source, _trust = _scores(state_key, prior_idx)
    after = _greedy_action(scores, prior_idx)
    runner = max((i for i in range(len(ACTIONS)) if i != after), key=scores.__getitem__)
    lead = scores[after] - scores[runner]
    if after != before:
        message = f"Noted. In this state the agent now prefers {ACTIONS[after]} over {ACTIONS[before]}."
    elif verdict == "correct":
        message = f"Noted. {ACTIONS[after]} is now ahead of {ACTIONS[runner]} by {lead:.2f}."
    else:
        message = (
            f"Noted. {ACTIONS[after]} still leads {ACTIONS[runner]} by {lead:.2f}; "
            "more verdicts like this one would change the decision."
        )
    return {
        "applied": True,
        "message": message,
        "state": state_key,
        "verdict": verdict,
        "before": ACTIONS[before],
        "after": ACTIONS[after],
        "changed": after != before,
        "source": source,
        "q_values": {a: round(scores[i], 4) for i, a in enumerate(ACTIONS)},
        "preferences": {a: prefs[i] for i, a in enumerate(ACTIONS) if prefs[i]},
        "verdicts": _VERDICTS[state_key],
    }


# ---------------------------------------------------------------------------
# What the agent has seen, for the screen
# ---------------------------------------------------------------------------

def snapshot(limit: int = 60) -> dict:
    """One entry per state the agent has met while running, most-met first."""
    _ensure_loaded()
    rows: list[dict] = []
    for state_key, seen in _SEEN.items():
        prior_idx = seen["prior"]
        scores, source, _trust = _scores(state_key, prior_idx)
        best = _greedy_action(scores, prior_idx)
        rows.append({
            "state": state_key,
            "features": describe_state(state_key),
            "prior": ACTIONS[prior_idx],
            "prior_source": "seed" if _SEED_ACTION.get(state_key) == prior_idx else "rule",
            "best": ACTIONS[best],
            "changed": best != prior_idx,
            "source": source,
            "q_values": {a: round(scores[i], 4) for i, a in enumerate(ACTIONS)},
            "visits": seen["n"],
            "verdicts": _VERDICTS.get(state_key, 0),
        })
    rows.sort(key=lambda r: (-r["visits"], r["state"]))
    return {
        "visits": _VISITS,
        "feedback": _FEEDBACK,
        "rows_seen": len(rows),
        "rows_changed": sum(1 for r in rows if r["changed"]),
        "rows_trained": sum(1 for r in rows if r["source"] == "trained"),
        "state_space": 4 * 4 * 4 * 2 * 3 * 3,
        "actions": list(ACTIONS),
        "policy": policy_info(),
        "settings": {
            "prior_q": PRIOR_Q, "min_evidence": MIN_EVIDENCE,
            "feedback_step": FEEDBACK_STEP, "feedback_cap": FEEDBACK_CAP,
        },
        "rows": rows[:limit],
    }
