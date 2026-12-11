"""The environment the RL agent is trained in: a release gate as a Markov
decision process.

Why an environment at all
-------------------------
A gate decision has consequences that arrive later and by chance. A change
that is waved through may or may not turn into an incident; blocking a change
that was in fact harmless costs a delayed release; and how an author is
treated today changes what that author pushes next week. Reinforcement
learning needs those consequences to learn from, so they are simulated here
with stated probabilities and costs. Nothing in this module is fitted to real
incident data: it is a model, every number of it is in `Model` below and is
shown in the RL lab.

The process
-----------
One episode is a *sprint*: `HORIZON` pushes by one author.

State (what the agent sees, the same six features the live agent uses):
    risk band, severity, blast-radius band, secret exposed, author history
    band, branch type                               4*4*4*2*3*3 = 1,152 states

Action: PASS, SUGGEST_FIX, AUTO_FIX, ALERT_TEAM, STAGED_DEPLOY, BLOCK_BUILD.

What happens after an action (the agent never sees these directly):
  1. The finding is real with a probability that grows with severity and
     risk band; a secret is always real.
  2. If real, the action may remove it: a block always does, an alert, an
     automatic fix or a suggested fix each do so with their own probability.
  3. If real and not removed, it becomes an incident with a probability set
     by the branch. A staged rollout does not remove anything; it contains
     most of the damage of a minor problem and little of a serious one (a
     canary catches a regression, it does not contain a breach).
  4. Reward = value of the change delivered - friction of the action -
     cost of the incident.
  5. The author's history band moves: being stopped on a real issue teaches,
     shipping one unnoticed makes it a habit. The next push is drawn for the
     new band, and worse history means riskier pushes.

Step 5 is what makes this sequential: an action that is slightly worse now
(alerting instead of quietly auto-fixing) can pay off over the following
pushes, and only an agent that discounts future reward can find that.

Because every quantity depends only on the banded state and the action, the
model can also be solved exactly. `solve` runs value iteration and `evaluate`
computes the exact expected reward of any policy, which is how training is
scored: without sampling noise, and against the true optimum.
"""
from __future__ import annotations

import bisect
import random
from dataclasses import asdict, dataclass, field
from functools import lru_cache

from . import rl_agent
from .rl_agent import ACTIONS, _blast_band, _risk_band, _severity_band

A_PASS, A_SUGGEST, A_AUTOFIX, A_ALERT, A_STAGED, A_BLOCK = (ACTIONS.index(a) for a in (
    "PASS", "SUGGEST_FIX", "AUTO_FIX", "ALERT_TEAM", "STAGED_DEPLOY", "BLOCK_BUILD"))
N_ACTIONS = len(ACTIONS)

N_RISK, N_SEV, N_BLAST, N_SECRET, N_BLAME, N_BRANCH = 4, 4, 4, 2, 3, 3
N_STATES = N_RISK * N_SEV * N_BLAST * N_SECRET * N_BLAME * N_BRANCH

SEVERITIES = ("low", "medium", "high", "critical")
BRANCHES = ("feature/sim", "main", "hotfix/sim")          # branch types 0, 1, 2
HORIZON = 10                                               # pushes in one sprint


def encode(rb: int, sev: int, bb: int, sec: int, blm: int, brt: int) -> int:
    return ((((rb * N_SEV + sev) * N_BLAST + bb) * N_SECRET + sec) * N_BLAME + blm) * N_BRANCH + brt


def decode(s: int) -> tuple[int, int, int, int, int, int]:
    s, brt = divmod(s, N_BRANCH)
    s, blm = divmod(s, N_BLAME)
    s, sec = divmod(s, N_SECRET)
    s, bb = divmod(s, N_BLAST)
    rb, sev = divmod(s, N_SEV)
    return rb, sev, bb, sec, blm, brt


def state_key(s: int) -> str:
    """The same "rb,sev,bb,sec,blm,brt" key the live agent uses."""
    return ",".join(str(x) for x in decode(s))


def index_of_key(key: str) -> int:
    return encode(*(int(x) for x in key.split(",")))


@dataclass(frozen=True)
class Model:
    """Every assumption of the environment, in one place."""

    # --- what an author pushes, by history band (0 none, 1 light, 2 heavy) ---
    severity_by_history: tuple = (
        (0.55, 0.27, 0.14, 0.04),      # low, medium, high, critical
        (0.33, 0.30, 0.25, 0.12),
        (0.15, 0.25, 0.35, 0.25),
    )
    secret_by_history: tuple = (0.02, 0.06, 0.12)
    score_range: tuple = ((0, 39), (20, 64), (35, 95), (40, 100))   # by severity
    blast_pct: tuple = ((0, 0.15), (19, 0.10), (31, 0.15), (45, 0.20), (67, 0.20), (100, 0.20))
    branch_mix: tuple = (0.60, 0.20, 0.20)                           # feature, main, hotfix/release
    start_history: tuple = (0.55, 0.30, 0.15)

    # --- is the finding real? ---
    real_by_severity: tuple = (0.04, 0.30, 0.62, 0.88)
    real_per_risk_band: float = 0.04          # added per risk band above "medium"

    # --- does the action remove a real problem? ---
    alert_fixes: float = 0.85
    autofix_by_severity: tuple = (0.92, 0.85, 0.50, 0.15)            # 0 for a secret
    suggest_by_branch: tuple = (0.60, 0.45, 0.35)
    suggest_less_per_history: float = 0.15    # repeat offenders ignore suggestions

    # --- if it ships, does it become an incident? ---
    exploit_by_branch: tuple = (0.45, 0.85, 0.70)
    canary_damage: tuple = (0.15, 0.15, 0.25, 0.60)   # share of the cost a staged rollout lets through, by severity
    canary_rollback: float = 0.70             # friction of the rollback when the canary trips

    # --- what things cost and earn ---
    incident_by_severity: tuple = (1.0, 3.0, 7.0, 16.0)
    incident_secret: float = 16.0
    blast_multiplier: tuple = (0.6, 1.0, 1.4, 2.0)
    urgency_by_branch: tuple = (1.0, 1.2, 2.0)      # how much a delay hurts
    value: tuple = (1.0, 1.0, 1.0, 0.7, 1.0, 0.0)   # of the change delivered, by action
    friction: tuple = (0.0, 0.07, 0.10, 0.30, 0.06, 0.60)   # by action; alert, staged and block scale with urgency

    # --- how the author's history moves ---
    history_fades: float = 0.04               # per push, whatever happens
    stopped_teaches: float = 0.70             # block or alert on a real issue
    suggestion_teaches: float = 0.40          # a suggested fix that was applied
    unnoticed_repeats: float = 0.70           # a real issue passed or staged
    ignored_repeats: float = 0.50             # a suggested or automatic fix that did not land
    silent_fix_repeats: float = 0.30          # an automatic fix that worked: nobody learned

    def as_dict(self) -> dict:
        return asdict(self)


DEFAULT_MODEL = Model()
_SCALED_BY_URGENCY = (A_ALERT, A_STAGED, A_BLOCK)


@dataclass
class Tables:
    """The model worked out per state and action, for fast sampling and for
    exact dynamic programming."""

    model: Model
    p_real: list[float]                         # [s]
    p_fix: list[list[float]]                    # [s][a]  P(removed | real)
    p_exploit: list[float]                      # [s]     P(incident | real, shipped)
    cost: list[float]                           # [s]     cost of an incident
    damage: list[list[float]]                   # [s][a]  what an incident costs under action a
    base: list[list[float]]                     # [s][a]  value - friction
    reward: list[list[float]]                   # [s][a]  expected immediate reward
    p_incident: list[list[float]]               # [s][a]  probability of an incident
    p_down: list[list[float]]                   # [s][a]  history band falls by one
    p_up: list[list[float]]                     # [s][a]  history band rises by one
    push: list[list[tuple[int, float]]]         # [history band] -> [(state, probability)]
    push_states: list[list[int]] = field(default_factory=list)
    push_cum: list[list[float]] = field(default_factory=list)
    rule_policy: list[list[float]] = field(default_factory=list)   # [s][a] the decision matrix
    prior_policy: list[list[float]] = field(default_factory=list)  # [s][a] matrix + expert examples
    prior_action: list[int] = field(default_factory=list)          # [s] most likely prior action
    reachable: list[bool] = field(default_factory=list)            # [s] can this state occur?


def _fix_probability(m: Model, a: int, sev: int, sec: int, blm: int, brt: int) -> float:
    if a == A_BLOCK:
        return 1.0
    if a == A_ALERT:
        return m.alert_fixes
    if a == A_AUTOFIX:
        return 0.0 if sec else m.autofix_by_severity[sev]     # a leaked key needs rotating, not patching
    if a == A_SUGGEST:
        return max(0.05, m.suggest_by_branch[brt] - m.suggest_less_per_history * blm)
    return 0.0                                                # pass, staged: nothing is fixed


@lru_cache(maxsize=4)
def build(model: Model = DEFAULT_MODEL) -> Tables:
    m = model
    p_real: list[float] = [0.0] * N_STATES
    p_exploit: list[float] = [0.0] * N_STATES
    cost: list[float] = [0.0] * N_STATES
    p_fix = [[0.0] * N_ACTIONS for _ in range(N_STATES)]
    base = [[0.0] * N_ACTIONS for _ in range(N_STATES)]
    damage = [[0.0] * N_ACTIONS for _ in range(N_STATES)]
    reward = [[0.0] * N_ACTIONS for _ in range(N_STATES)]
    p_incident = [[0.0] * N_ACTIONS for _ in range(N_STATES)]
    p_down = [[0.0] * N_ACTIONS for _ in range(N_STATES)]
    p_up = [[0.0] * N_ACTIONS for _ in range(N_STATES)]

    for s in range(N_STATES):
        rb, sev, bb, sec, blm, brt = decode(s)
        real = 1.0 if sec else min(0.97, max(0.02, m.real_by_severity[sev] + m.real_per_risk_band * (rb - 1)))
        p_real[s] = real
        p_exploit[s] = m.exploit_by_branch[brt]
        cost[s] = (m.incident_secret if sec else m.incident_by_severity[sev]) * m.blast_multiplier[bb]
        urgency = m.urgency_by_branch[brt]
        for a in range(N_ACTIONS):
            fix = _fix_probability(m, a, sev, sec, blm, brt)
            p_fix[s][a] = fix
            base[s][a] = m.value[a] - m.friction[a] * (urgency if a in _SCALED_BY_URGENCY else 1.0)
            incident = real * (1.0 - fix) * p_exploit[s]
            p_incident[s][a] = incident
            if a == A_STAGED:      # contained by the canary, then rolled back
                damage[s][a] = cost[s] * m.canary_damage[3 if sec else sev] + m.canary_rollback * urgency
            else:
                damage[s][a] = cost[s]
            reward[s][a] = base[s][a] - incident * damage[s][a]

            # history: one step down, one step up, or unchanged
            if a in (A_BLOCK, A_ALERT):
                taught, habit = m.stopped_teaches, 0.0
            elif a == A_SUGGEST:
                taught, habit = fix * m.suggestion_teaches, (1.0 - fix) * m.ignored_repeats
            elif a == A_AUTOFIX:
                taught, habit = 0.0, (1.0 - fix) * m.ignored_repeats + fix * m.silent_fix_repeats
            else:
                taught, habit = 0.0, m.unnoticed_repeats
            down = real * taught + (1.0 - real * (taught + habit)) * m.history_fades
            p_down[s][a] = down
            p_up[s][a] = real * habit

    # what an author with a given history pushes, and what the decision matrix
    # would do with it. The matrix reads the exact score, so within one banded
    # state it can give different answers: its policy is a distribution.
    push: list[dict[int, float]] = [dict() for _ in range(N_BLAME)]
    rule_mass = [[0.0] * N_ACTIONS for _ in range(N_STATES)]
    weights = {0: (0,), 1: (4, 8), 2: (12,)}
    for blm in range(N_BLAME):
        for sev, p_sev in enumerate(m.severity_by_history[blm]):
            lo, hi = m.score_range[sev]
            for sec in (0, 1):
                p_sec = m.secret_by_history[blm] if sec else 1.0 - m.secret_by_history[blm]
                sev_seen = max(sev, 2) if sec else sev           # a leaked secret is at least "high"
                for score in range(lo, hi + 1):
                    shown = min(100, score + 50) if sec else score
                    for pct, p_pct in ((100, 1.0),) if sec else m.blast_pct:
                        for weight in weights[blm]:
                            for brt, p_brt in enumerate(m.branch_mix):
                                p = p_sev * p_sec / (hi - lo + 1) * p_pct / len(weights[blm]) * p_brt
                                s = encode(_risk_band(shown), sev_seen, _blast_band(pct), sec, blm, brt)
                                push[blm][s] = push[blm].get(s, 0.0) + p
                                action = rl_agent.rule_action(
                                    {"risk_score": shown, "severity": SEVERITIES[sev_seen], "exposed_secrets": bool(sec)},
                                    {"user_impact_pct": pct}, {"weight": weight},
                                )
                                rule_mass[s][ACTIONS.index(action)] += p

    reachable = [False] * N_STATES
    rule_policy = [[0.0] * N_ACTIONS for _ in range(N_STATES)]
    prior_policy = [[0.0] * N_ACTIONS for _ in range(N_STATES)]
    prior_action = [A_PASS] * N_STATES
    for s in range(N_STATES):
        total = sum(rule_mass[s])
        if total > 0:
            reachable[s] = True
            rule_policy[s] = [x / total for x in rule_mass[s]]
        else:
            rule_policy[s][A_PASS] = 1.0
        seeded = rl_agent._SEED_ACTION.get(state_key(s))
        if seeded is not None:
            prior_policy[s][seeded] = 1.0
        else:
            prior_policy[s] = list(rule_policy[s])
        prior_action[s] = max(range(N_ACTIONS), key=lambda a: prior_policy[s][a])

    tables = Tables(
        model=m, p_real=p_real, p_fix=p_fix, p_exploit=p_exploit, cost=cost, damage=damage, base=base,
        reward=reward, p_incident=p_incident, p_down=p_down, p_up=p_up,
        push=[sorted(d.items()) for d in push],
        rule_policy=rule_policy, prior_policy=prior_policy, prior_action=prior_action,
        reachable=reachable,
    )
    for dist in tables.push:
        states, cum, acc = [], [], 0.0
        for s, p in dist:
            acc += p
            states.append(s)
            cum.append(acc)
        cum[-1] = 1.0                      # guard against rounding at the top
        tables.push_states.append(states)
        tables.push_cum.append(cum)
    return tables


# ----------------------------------------------------------------- sampling

def first_state(t: Tables, rng: random.Random) -> int:
    """The first push of a sprint: an author with a randomly drawn history."""
    x = rng.random()
    blm = 0 if x < t.model.start_history[0] else (1 if x < t.model.start_history[0] + t.model.start_history[1] else 2)
    return next_push(t, rng, blm)


def next_push(t: Tables, rng: random.Random, blm: int) -> int:
    return t.push_states[blm][bisect.bisect_left(t.push_cum[blm], rng.random())]


def step(t: Tables, rng: random.Random, s: int, a: int) -> tuple[float, int, dict]:
    """Play action `a` in state `s`: (reward, next state, what happened)."""
    m = t.model
    blm = (s // N_BRANCH) % N_BLAME
    real = rng.random() < t.p_real[s]
    fixed = real and rng.random() < t.p_fix[s][a]
    incident = real and not fixed and rng.random() < t.p_exploit[s]
    reward = t.base[s][a]
    if incident:
        reward -= t.damage[s][a]

    # the author's history
    move = 0
    if real:
        if a in (A_BLOCK, A_ALERT):
            move = -1 if rng.random() < m.stopped_teaches else 0
        elif a == A_SUGGEST:
            if fixed:
                move = -1 if rng.random() < m.suggestion_teaches else 0
            else:
                move = 1 if rng.random() < m.ignored_repeats else 0
        elif a == A_AUTOFIX:
            move = 1 if rng.random() < (m.silent_fix_repeats if fixed else m.ignored_repeats) else 0
        else:
            move = 1 if rng.random() < m.unnoticed_repeats else 0
    if move == 0 and rng.random() < m.history_fades:
        move = -1
    nxt = next_push(t, rng, min(N_BLAME - 1, max(0, blm + move)))
    return reward, nxt, {"real": real, "fixed": fixed, "incident": incident}


# ------------------------------------------------- exact dynamic programming
#
# The next push depends on the present only through the author's history band.
# So the future is carried by three numbers, W[band] = the expected value of
# the push that follows, and everything below works on those.

Policy = list  # list[int] (one action per state) or list[list[float]] (probabilities)


def _history_value(t: Tables, w: list[float], s: int, a: int) -> float:
    """Expected W of the next push after action a in state s."""
    blm = (s // N_BRANCH) % N_BLAME
    down, up = t.p_down[s][a], t.p_up[s][a]
    return (
        down * w[blm - 1 if blm else 0]
        + up * w[blm + 1 if blm < N_BLAME - 1 else blm]
        + (1.0 - down - up) * w[blm]
    )


def _under(policy: Policy, s: int, values: list[float]) -> float:
    """Expected value of values[a] when the action follows `policy` in s."""
    choice = policy[s]
    if isinstance(choice, int):
        return values[choice]
    return sum(p * v for p, v in zip(choice, values) if p)


def _band_summary(t: Tables, policy: Policy) -> list[dict[str, float]]:
    """Per history band, what one push earns and does under `policy`."""
    out = []
    for blm in range(N_BLAME):
        acc = dict.fromkeys(("reward", "delivered", "incident", "blocked", "safe_blocked", "down", "up"), 0.0)
        for s, p in t.push[blm]:
            choice = policy[s]
            block = (1.0 if choice == A_BLOCK else 0.0) if isinstance(choice, int) else choice[A_BLOCK]
            acc["reward"] += p * _under(policy, s, t.reward[s])
            acc["delivered"] += p * _under(policy, s, t.base[s])
            acc["incident"] += p * _under(policy, s, t.p_incident[s])
            acc["blocked"] += p * block
            acc["safe_blocked"] += p * block * (1.0 - t.p_real[s])
            acc["down"] += p * _under(policy, s, t.p_down[s])
            acc["up"] += p * _under(policy, s, t.p_up[s])
        out.append(acc)
    return out


def solve(t: Tables, gamma: float) -> list[list[float]]:
    """Optimal action values Q*(s, a) for discount `gamma`, by policy iteration.

    Evaluate the current policy (a three-number fixed point), make it greedy
    with respect to the result, and repeat until no state changes its action.
    This is planning with the model in hand: the learners in rl_train never
    see the model, and are measured against this answer.
    """
    gamma = max(0.0, min(0.999, float(gamma)))
    policy = [max(range(N_ACTIONS), key=t.reward[s].__getitem__) for s in range(N_STATES)]
    w = [0.0] * N_BLAME
    for _ in range(200):
        summary = _band_summary(t, policy)
        for _ in range(20000):                       # W = b + gamma * M W, three numbers
            new = []
            for blm, row in enumerate(summary):
                stay = 1.0 - row["down"] - row["up"]
                future = (
                    row["down"] * w[blm - 1 if blm else 0]
                    + row["up"] * w[blm + 1 if blm < N_BLAME - 1 else blm]
                    + stay * w[blm]
                )
                new.append(row["reward"] + gamma * future)
            gap = max(abs(x - y) for x, y in zip(new, w))
            w = new
            if gap < 1e-12:
                break
        changed = False
        for dist in t.push:
            for s, _p in dist:
                values = [t.reward[s][a] + gamma * _history_value(t, w, s, a) for a in range(N_ACTIONS)]
                best = max(range(N_ACTIONS), key=values.__getitem__)
                if values[best] > values[policy[s]] + 1e-12:
                    policy[s] = best
                    changed = True
        if not changed:
            break
    return [
        [t.reward[s][a] + gamma * _history_value(t, w, s, a) for a in range(N_ACTIONS)]
        for s in range(N_STATES)
    ]


def greedy(q: list[list[float]]) -> list[int]:
    return [max(range(N_ACTIONS), key=row.__getitem__) for row in q]


def evaluate(t: Tables, policy: Policy, horizon: int = HORIZON) -> dict:
    """Exactly what `policy` earns over one sprint of `horizon` pushes: the
    mean reward per push, split into what was delivered and what incidents
    cost, and per 100 pushes how many end in an incident, how many changes
    get blocked, and how many of those were safe."""
    summary = _band_summary(t, policy)
    totals = dict.fromkeys(("reward", "delivered", "incident", "blocked", "safe_blocked"), 0.0)
    occupancy = list(t.model.start_history)          # P(history band) at this push
    for _ in range(horizon):
        nxt = [0.0] * N_BLAME
        for blm, row in enumerate(summary):
            mass = occupancy[blm]
            for key in totals:
                totals[key] += mass * row[key]
            nxt[blm - 1 if blm else 0] += mass * row["down"]
            nxt[blm + 1 if blm < N_BLAME - 1 else blm] += mass * row["up"]
            nxt[blm] += mass * (1.0 - row["down"] - row["up"])
        occupancy = nxt
    return {
        "reward_per_push": totals["reward"] / horizon,
        # reward = what the changes delivered (value minus friction) - what incidents cost
        "delivered_per_push": totals["delivered"] / horizon,
        "incident_cost_per_push": (totals["delivered"] - totals["reward"]) / horizon,
        "incidents_per_100": 100.0 * totals["incident"] / horizon,
        "blocked_per_100": 100.0 * totals["blocked"] / horizon,
        "safe_blocked_per_100": 100.0 * totals["safe_blocked"] / horizon,
        "end_history": [round(x, 4) for x in occupancy],
    }


def state_weights(t: Tables, policy: Policy, horizon: int = HORIZON) -> list[float]:
    """How often each state is met during a sprint under `policy` (sums to 1)."""
    summary = _band_summary(t, policy)
    share = [0.0] * N_BLAME                          # time spent in each history band
    occupancy = list(t.model.start_history)
    for _ in range(horizon):
        nxt = [0.0] * N_BLAME
        for blm, row in enumerate(summary):
            mass = occupancy[blm]
            share[blm] += mass / horizon
            nxt[blm - 1 if blm else 0] += mass * row["down"]
            nxt[blm + 1 if blm < N_BLAME - 1 else blm] += mass * row["up"]
            nxt[blm] += mass * (1.0 - row["down"] - row["up"])
        occupancy = nxt
    weights = [0.0] * N_STATES
    for blm, dist in enumerate(t.push):
        for s, p in dist:
            weights[s] = share[blm] * p
    return weights


def best_possible(t: Tables, horizon: int = HORIZON) -> float:
    """The most reward per push any policy can earn over one sprint.

    Backward induction over the pushes that remain. The policy that earns it
    may act differently on the last push than on the first (nothing is left
    to protect at the end), so it is not one of the stationary policies the
    learners produce: this is the ceiling they are compared with.
    """
    w = [0.0] * N_BLAME                              # value of the pushes after this one
    for _ in range(horizon):
        new = []
        for dist in t.push:
            total = 0.0
            for s, p in dist:
                total += p * max(t.reward[s][a] + _history_value(t, w, s, a) for a in range(N_ACTIONS))
            new.append(total)
        w = new
    return sum(p * v for p, v in zip(t.model.start_history, w)) / horizon


def fixed_policy(action: int) -> list[int]:
    return [action] * N_STATES


def random_policy() -> list[list[float]]:
    return [[1.0 / N_ACTIONS] * N_ACTIONS for _ in range(N_STATES)]


def describe(model: Model = DEFAULT_MODEL) -> dict:
    """The environment in a shape the RL lab can show."""
    t = build(model)
    return {
        "states": N_STATES,
        "reachable_states": sum(t.reachable),
        "actions": list(ACTIONS),
        "horizon": HORIZON,
        "features": [
            {"name": "Risk score", "values": list(rl_agent._BAND_LABELS["risk"])},
            {"name": "Severity", "values": list(rl_agent._BAND_LABELS["severity"])},
            {"name": "Blast radius", "values": list(rl_agent._BAND_LABELS["blast"])},
            {"name": "Secret", "values": list(rl_agent._BAND_LABELS["secrets"])},
            {"name": "Author history", "values": list(rl_agent._BAND_LABELS["blame"])},
            {"name": "Branch", "values": list(rl_agent._BAND_LABELS["branch"])},
        ],
        "model": model.as_dict(),
    }
