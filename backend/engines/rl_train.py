"""Training the gate's policy: temporal-difference control on the release-gate
MDP of rl_env.

The learners here never look inside the environment. They only do what an
agent in the field could do: see a state, choose an action, receive a reward
and the next state, and update a table of action values Q(s, a) from that one
transition.

    Q-learning          target = r + gamma * max_a' Q(s', a')            off-policy
    SARSA               target = r + gamma * Q(s', a')   a' really taken  on-policy
    Expected SARSA      target = r + gamma * sum_a' pi(a'|s') Q(s', a')   on-policy, lower variance
    Double Q-learning   two tables; one picks a', the other values it     removes the max's upward bias

    Q(s, a) <- Q(s, a) + step * (target - Q(s, a))

Exploration is epsilon-greedy: with probability epsilon a random action,
otherwise the best known one. Epsilon falls linearly from `epsilon_start` to
`epsilon_end` over the first `explore_fraction` of training.

The step size falls with experience: alpha / n^alpha_decay, where n counts
the updates of that state-action pair (alpha = 1, alpha_decay = 1 is the
plain average of everything seen so far). Rewards here are very noisy: most
pushes are uneventful, a few are expensive incidents. A constant step size
would let the last few samples decide the policy.

Reading a policy off the table takes the same care. A risky action looks
excellent until its first incident, so a value built on three samples is not
evidence. The policy therefore only considers actions with at least
`min_evidence` samples in that state, and until one has them it keeps the
baseline action: the rules' action, or PASS when starting from nothing. When
learning starts from the rules, the rules' action must itself have that many
samples before anything may replace it. `min_evidence = 0` is the plain
greedy policy.

A sprint ends after HORIZON pushes because the simulation stops there, not
because anything ended: the author's next push still happens. So the last
update of an episode bootstraps from the next state like every other one.
Treating that cut-off as a terminal state would teach the agent that the
future is worthless on the tenth push.

How a run is scored
-------------------
At each checkpoint the policy read off the current table is evaluated
*exactly* (rl_env.evaluate), not by sampling, and compared with

    the hand-written rules     the decision matrix plus expert examples
    the exact optimum          rl_env.solve, planning with the model in hand
    the ceiling                rl_env.best_possible, the best any policy can do

so a learning curve shows real progress, without evaluation noise, and how
far from optimal the learner still is.
"""
from __future__ import annotations

import random
import time
import uuid
from dataclasses import dataclass

from . import rl_env as E
from .rl_agent import ACTIONS, describe_state
from .rl_env import HORIZON, N_ACTIONS, N_STATES

ALGORITHMS: dict[str, str] = {
    "q_learning": "Q-learning",
    "sarsa": "SARSA",
    "expected_sarsa": "Expected SARSA",
    "double_q": "Double Q-learning",
}
# Where the action values start:
#   rules       at the level the hand-written rules earn, with a head start for
#               the action the rules choose, so learning begins from the rules
#   zeros       nothing known: every value is 0 and the baseline action is PASS
#   optimistic  every value above anything achievable, which makes the agent
#               try each action in each state before it settles
INITS: dict[str, str] = {
    "rules": "From the rules",
    "zeros": "From nothing",
    "optimistic": "Optimistic",
}

DEFAULTS = {
    "algorithm": "q_learning",
    "episodes": 60000,
    "gamma": 0.9,
    "alpha": 0.5,
    "alpha_decay": 0.6,
    "epsilon_start": 1.0,
    "epsilon_end": 0.05,
    "explore_fraction": 0.8,
    "min_evidence": 10,
    "init": "rules",
    "seed": 7,
}
LIMITS = {
    "episodes": (200, 200_000),
    "gamma": (0.0, 0.99),
    "alpha": (0.01, 1.0),
    "alpha_decay": (0.0, 1.0),
    "epsilon_start": (0.0, 1.0),
    "epsilon_end": (0.0, 1.0),
    "explore_fraction": (0.05, 1.0),
    "min_evidence": (0, 1000),
    "seed": (0, 2_000_000_000),
}

HEAD_START = 0.5          # what the rules' own action starts ahead by, with init="rules"
WARMUP_EPISODES = 200     # sprints played by the rules to find the level their values start at
NEAR_TIE = 0.02           # two actions this close in exact value count as equally good
CHECKPOINTS = 40


@dataclass
class Run:
    """One finished training run: the report for the screen, and the table
    itself, kept so that it can be deployed to the live agent."""

    id: str
    params: dict
    report: dict
    q: list[list[float]]              # [state][action] learned values
    counts: list[list[int]]           # [state][action] samples behind each value
    policy: list[int]                 # [state] the action read off the table
    baseline: list[int]               # [state] the action kept until there is evidence


def clean_params(raw: dict | None) -> dict:
    """Fill in defaults and pull every number into its allowed range."""
    raw = raw or {}
    out = dict(DEFAULTS)
    algorithm = str(raw.get("algorithm", out["algorithm"])).lower().replace("-", "_")
    out["algorithm"] = algorithm if algorithm in ALGORITHMS else DEFAULTS["algorithm"]
    init = str(raw.get("init", out["init"])).lower()
    out["init"] = init if init in INITS else DEFAULTS["init"]
    for key, (lo, hi) in LIMITS.items():
        kind = int if isinstance(DEFAULTS[key], int) else float
        try:
            value = kind(raw.get(key, DEFAULTS[key]))
        except (TypeError, ValueError, OverflowError):
            value = DEFAULTS[key]
        if value != value:                                   # NaN
            value = DEFAULTS[key]
        out[key] = max(lo, min(hi, value))
    out["epsilon_end"] = min(out["epsilon_end"], out["epsilon_start"])
    return out


def _argmax(row: list[float]) -> int:
    return row.index(max(row))


def read_policy(q: list[list[float]], counts: list[list[int]], baseline: list[int],
                min_evidence: int, protect_baseline: bool = True) -> list[int]:
    """The action per state that the table supports with enough samples.

    With `protect_baseline` the baseline action stays until it has
    `min_evidence` samples itself; without, it only stands in until some
    action has them.
    """
    if min_evidence <= 0:
        return [_argmax(row) for row in q]
    policy = []
    for s in range(N_STATES):
        keep, row, seen = baseline[s], q[s], counts[s]
        known = seen[keep] >= min_evidence
        if known or not protect_baseline:
            best = row[keep] if known else float("-inf")
            for a in range(N_ACTIONS):
                if seen[a] >= min_evidence and row[a] > best:
                    keep, best = a, row[a]
        policy.append(keep)
    return policy


def _round_eval(ev: dict) -> dict:
    return {
        "reward_per_push": round(ev["reward_per_push"], 4),
        "delivered_per_push": round(ev["delivered_per_push"], 4),
        "incident_cost_per_push": round(ev["incident_cost_per_push"], 4),
        "incidents_per_100": round(ev["incidents_per_100"], 2),
        "blocked_per_100": round(ev["blocked_per_100"], 2),
        "safe_blocked_per_100": round(ev["safe_blocked_per_100"], 2),
    }


def action_mix(t: E.Tables, policy: E.Policy) -> dict[str, float]:
    """Share of pushes that get each action under `policy`."""
    weights = E.state_weights(t, policy)
    mix = [0.0] * N_ACTIONS
    for s, w in enumerate(weights):
        if not w:
            continue
        choice = policy[s]
        if isinstance(choice, int):
            mix[choice] += w
        else:
            for a, p in enumerate(choice):
                mix[a] += w * p
    return {ACTIONS[a]: round(mix[a], 4) for a in range(N_ACTIONS)}


def references(model: E.Model = E.DEFAULT_MODEL, gamma: float = 0.9) -> dict:
    """The fixed points every run is compared with, all computed exactly."""
    t = E.build(model)
    optimal = E.greedy(E.solve(t, gamma))
    return {
        "gamma": gamma,
        "rules": _round_eval(E.evaluate(t, t.prior_policy)),
        "decision_matrix": _round_eval(E.evaluate(t, t.rule_policy)),
        "optimal": _round_eval(E.evaluate(t, optimal)),
        "myopic": _round_eval(E.evaluate(t, E.greedy(E.solve(t, 0.0)))),
        "always_pass": _round_eval(E.evaluate(t, E.fixed_policy(E.A_PASS))),
        "always_block": _round_eval(E.evaluate(t, E.fixed_policy(E.A_BLOCK))),
        "random": _round_eval(E.evaluate(t, E.random_policy())),
        "ceiling": round(E.best_possible(t), 4),
        "mix": {"rules": action_mix(t, t.prior_policy), "optimal": action_mix(t, optimal)},
    }


def train(params: dict | None = None, *, model: E.Model = E.DEFAULT_MODEL,
          detail: bool = True, checkpoints: int = CHECKPOINTS) -> Run:
    """Train one agent and report how it went. Deterministic for a given
    `seed`; reads and writes nothing outside its own tables."""
    p = clean_params(params)
    algorithm, gamma, init = p["algorithm"], p["gamma"], p["init"]
    episodes, min_evidence = p["episodes"], p["min_evidence"]
    alpha0, omega = p["alpha"], p["alpha_decay"]
    eps_start, eps_end = p["epsilon_start"], p["epsilon_end"]
    decay_over = max(1.0, p["explore_fraction"] * episodes)

    t = E.build(model)
    rng = random.Random(p["seed"])
    rand = rng.random
    randrange = rng.randrange
    step_env = E.step
    t0 = time.perf_counter()

    # ---- the yardsticks, exact ----
    q_star = E.solve(t, gamma)
    optimal = E.greedy(q_star)
    v_star = [max(row) for row in q_star]
    weight = E.state_weights(t, optimal)                 # how often each state occurs
    reachable = [s for s in range(N_STATES) if t.reachable[s]]
    optimum = E.evaluate(t, optimal)
    rules = E.evaluate(t, t.prior_policy)

    # ---- where the values start ----
    warmup = 0
    if init == "rules":
        # Play the rules for a while to learn what a push is worth under them;
        # that is the level every value starts at. Model-free like the rest.
        earned, warmup = 0.0, WARMUP_EPISODES
        for _ in range(warmup):
            s = E.first_state(t, rng)
            for _ in range(HORIZON):
                x, a = rand(), 0
                for a, pa in enumerate(t.prior_policy[s]):
                    x -= pa
                    if x < 0:
                        break
                r, s, _info = step_env(t, rng, s, a)
                earned += r
        level = earned / (warmup * HORIZON) / (1.0 - gamma)
        q = [[level] * N_ACTIONS for _ in range(N_STATES)]
        baseline = list(t.prior_action)
        for s in range(N_STATES):
            q[s][baseline[s]] += HEAD_START
    else:
        level = max(max(row) for row in t.base) / (1.0 - gamma) + 1.0 if init == "optimistic" else 0.0
        q = [[level] * N_ACTIONS for _ in range(N_STATES)]
        baseline = [E.A_PASS] * N_STATES

    protect = init == "rules"                                # the rules stay until there is evidence
    double = algorithm == "double_q"
    q2 = [list(row) for row in q] if double else None        # the second table
    counts = [[0] * N_ACTIONS for _ in range(N_STATES)]
    counts2 = [[0] * N_ACTIONS for _ in range(N_STATES)] if double else None
    state_visits = [0] * N_STATES

    def tables() -> tuple[list[list[float]], list[list[int]]]:
        """Values and sample counts the policy is read from (for Double Q:
        the mean of the two tables and the sum of their counts)."""
        if not double:
            return q, counts
        return (
            [[(x + y) / 2.0 for x, y in zip(q[s], q2[s])] for s in range(N_STATES)],
            [[x + y for x, y in zip(counts[s], counts2[s])] for s in range(N_STATES)],
        )

    curve: list[dict] = []
    win = {"reward": 0.0, "incidents": 0, "td": 0.0, "steps": 0}
    seen_states = 0

    def checkpoint(episode: int, epsilon: float) -> None:
        values, samples = tables()
        policy = read_policy(values, samples, baseline, min_evidence, protect)
        ev = E.evaluate(t, policy)
        agree = near = error = 0.0
        for s in reachable:
            w = weight[s]
            if not w:
                continue
            a = policy[s]
            if a == optimal[s]:
                agree += w
            if q_star[s][a] >= v_star[s] - NEAR_TIE:
                near += w
            error += w * abs(values[s][a] - v_star[s])
        steps = win["steps"]
        curve.append({
            "episode": episode,
            "reward": round(ev["reward_per_push"], 4),
            "incidents": round(ev["incidents_per_100"], 2),
            "blocked": round(ev["blocked_per_100"], 2),
            "epsilon": round(epsilon, 4),
            "train_reward": round(win["reward"] / steps, 4) if steps else None,
            "train_incidents": round(100.0 * win["incidents"] / steps, 2) if steps else None,
            "td_error": round(win["td"] / steps, 4) if steps else None,
            "optimal_actions": round(near, 4),
            "same_action": round(agree, 4),
            "value_error": round(error, 4),
            "states_seen": seen_states,
        })
        win.update(reward=0.0, incidents=0, td=0.0, steps=0)

    checkpoint(0, eps_start)
    every = max(1, episodes // max(1, checkpoints))
    total_reward, total_incidents = 0.0, 0

    for episode in range(1, episodes + 1):
        eps = eps_start + (eps_end - eps_start) * min(1.0, (episode - 1) / decay_over)
        s = E.first_state(t, rng)
        if rand() < eps:
            a = randrange(N_ACTIONS)
        elif double:
            a = _argmax([x + y for x, y in zip(q[s], q2[s])])
        else:
            a = _argmax(q[s])
        ep_reward, ep_incidents, ep_td = 0.0, 0, 0.0

        for _ in range(HORIZON):
            r, s2, info = step_env(t, rng, s, a)
            # the next action, chosen now because SARSA learns from it
            if rand() < eps:
                a2 = randrange(N_ACTIONS)
            elif double:
                a2 = _argmax([x + y for x, y in zip(q[s2], q2[s2])])
            else:
                a2 = _argmax(q[s2])

            if double:
                # update one table, valuing its own best next action with the other
                if rand() < 0.5:
                    mine, other, tally = q, q2, counts
                else:
                    mine, other, tally = q2, q, counts2
                future = other[s2][_argmax(mine[s2])]
            else:
                mine, tally = q, counts
                row2 = q[s2]
                if algorithm == "q_learning":
                    future = max(row2)
                elif algorithm == "sarsa":
                    future = row2[a2]
                else:                                          # expected SARSA
                    future = (1.0 - eps) * max(row2) + eps * sum(row2) / N_ACTIONS

            n = tally[s][a] + 1
            tally[s][a] = n
            row = mine[s]
            delta = r + gamma * future - row[a]
            row[a] += alpha0 / (n ** omega) * delta

            if not state_visits[s]:
                seen_states += 1
            state_visits[s] += 1
            ep_reward += r
            ep_td += delta if delta >= 0 else -delta
            if info["incident"]:
                ep_incidents += 1
            s, a = s2, a2

        win["reward"] += ep_reward
        win["incidents"] += ep_incidents
        win["td"] += ep_td
        win["steps"] += HORIZON
        total_reward += ep_reward
        total_incidents += ep_incidents
        if episode % every == 0 or episode == episodes:
            checkpoint(episode, eps)

    values, samples = tables()
    policy = read_policy(values, samples, baseline, min_evidence, protect)
    final = E.evaluate(t, policy)
    last = curve[-1]
    ceiling = E.best_possible(t)
    gap = ceiling - rules["reward_per_push"]
    changed = [s for s in reachable if policy[s] != t.prior_action[s] and weight[s]]

    report = {
        "params": p,
        "algorithm_name": ALGORITHMS[algorithm],
        "episodes": episodes,
        "steps": episodes * HORIZON,
        "warmup_episodes": warmup,
        "start_level": round(level, 3),
        "curve": curve,
        "final": {
            **_round_eval(final),
            "optimal_actions": last["optimal_actions"],
            "same_action": last["same_action"],
            "value_error": last["value_error"],
            # against the exact optimum for this discount factor: what the
            # learner converges to. A small discount factor's optimum is short-
            # sighted, so a noisy learner can land above it.
            "of_optimum": round(final["reward_per_push"] / optimum["reward_per_push"], 4)
            if optimum["reward_per_push"] > 1e-9 else None,
            # against the best any policy can do over a sprint
            "of_ceiling": round(final["reward_per_push"] / ceiling, 4) if ceiling > 1e-9 else None,
            # 0 = no better than the rules, 1 = the best any policy can do
            "gap_closed": round((final["reward_per_push"] - rules["reward_per_push"]) / gap, 4)
            if gap > 1e-9 else None,
        },
        "while_training": {
            "reward_per_push": round(total_reward / (episodes * HORIZON), 4),
            "incidents_per_100": round(100.0 * total_incidents / (episodes * HORIZON), 2),
        },
        "references": {
            "rules": _round_eval(rules),
            "optimal": _round_eval(optimum),
            "ceiling": round(ceiling, 4),
        },
        "states": {
            "visited": seen_states, "reachable": len(reachable), "total": N_STATES,
            "changed": len(changed),
            "changed_share": round(sum(weight[s] for s in changed), 4),
        },
        "took_ms": 0,
    }

    if detail:
        report["mix"] = {
            "learned": action_mix(t, policy),
            "rules": action_mix(t, t.prior_policy),
            "optimal": action_mix(t, optimal),
        }
        rows = [
            [
                E.state_key(s), round(weight[s], 6), t.prior_action[s], policy[s], optimal[s],
                state_visits[s], [round(x, 2) for x in values[s]], [round(x, 2) for x in q_star[s]],
                list(samples[s]),
            ]
            for s in sorted(reachable, key=lambda i: -weight[i])
        ]
        changes = []
        for s in sorted(changed, key=lambda i: -weight[i])[:12]:
            learned, prior = policy[s], t.prior_action[s]
            changes.append({
                "state": E.state_key(s),
                "features": describe_state(E.state_key(s)),
                "share": round(weight[s], 5),
                "rules": ACTIONS[prior],
                "learned": ACTIONS[learned],
                "optimal": ACTIONS[optimal[s]],
                "matches_optimal": q_star[s][learned] >= v_star[s] - NEAR_TIE,
                "learned_value": round(values[s][learned], 3),
                "rules_value": round(values[s][prior], 3),
                "samples": [samples[s][learned], samples[s][prior]],
                # what the exact model says the switch is worth, per push
                "exact_gain": round(q_star[s][learned] - q_star[s][prior], 3),
            })
        report["policy"] = {
            "columns": ["state", "share", "rules", "learned", "optimal", "visits", "q", "q_exact", "samples"],
            "rows": rows,
        }
        report["changes"] = changes

    report["took_ms"] = int((time.perf_counter() - t0) * 1000)
    run_id = uuid.uuid4().hex[:12]
    report["run_id"] = run_id
    return Run(id=run_id, params=p, report=report, q=values, counts=samples,
               policy=policy, baseline=baseline)


# ------------------------------------------------------------- experiments
#
# One setting is varied, everything else is held fixed, and each arm is
# trained with several seeds so that a difference can be told from luck.

SWEEPS: dict[str, dict] = {
    "gamma": {
        "title": "Discount factor",
        "question": "Does looking ahead pay?",
        "arms": [
            {"label": "0 (only this push)", "set": {"gamma": 0.0}},
            {"label": "0.5", "set": {"gamma": 0.5}},
            {"label": "0.8", "set": {"gamma": 0.8}},
            {"label": "0.9", "set": {"gamma": 0.9}},
            {"label": "0.95", "set": {"gamma": 0.95}},
            {"label": "0.99", "set": {"gamma": 0.99}},
        ],
    },
    "algorithm": {
        "title": "Algorithm",
        "question": "Which update rule learns best here?",
        "arms": [{"label": name, "set": {"algorithm": key}} for key, name in ALGORITHMS.items()],
    },
    "init": {
        "title": "Starting point",
        "question": "What are the hand-written rules worth as a starting point?",
        "arms": [{"label": name, "set": {"init": key}} for key, name in INITS.items()],
    },
    "step": {
        "title": "Step size",
        "question": "Constant or decaying step size?",
        "arms": [
            {"label": "constant 0.1", "set": {"alpha": 0.1, "alpha_decay": 0.0}},
            {"label": "constant 0.02", "set": {"alpha": 0.02, "alpha_decay": 0.0}},
            {"label": "0.5 / n^0.6", "set": {"alpha": 0.5, "alpha_decay": 0.6}},
            {"label": "1 / n (average)", "set": {"alpha": 1.0, "alpha_decay": 1.0}},
        ],
    },
    "explore": {
        "title": "Exploration",
        "question": "How much exploring is enough?",
        "arms": [
            {"label": "epsilon 0.02 always", "set": {"epsilon_start": 0.02, "epsilon_end": 0.02}},
            {"label": "epsilon 0.3 always", "set": {"epsilon_start": 0.3, "epsilon_end": 0.3}},
            {"label": "1.0 falling to 0.05", "set": {"epsilon_start": 1.0, "epsilon_end": 0.05}},
        ],
    },
    "evidence": {
        "title": "Evidence before acting",
        "question": "How many samples before a learned value is trusted?",
        "arms": [
            {"label": "0 (plain greedy)", "set": {"min_evidence": 0}},
            {"label": "10", "set": {"min_evidence": 10}},
            {"label": "30", "set": {"min_evidence": 30}},
            {"label": "100", "set": {"min_evidence": 100}},
        ],
    },
}


def run_arm(kind: str, index: int, base: dict | None = None, seeds: int = 3,
            model: E.Model = E.DEFAULT_MODEL) -> dict:
    """Train one arm of a sweep with `seeds` different seeds."""
    sweep = SWEEPS[kind]
    arm = sweep["arms"][index]
    seeds = max(1, min(5, int(seeds)))
    base = clean_params(base)
    t0 = time.perf_counter()
    runs = [
        train({**base, **arm["set"], "seed": base["seed"] + 101 * i},
              model=model, detail=False, checkpoints=20).report
        for i in range(seeds)
    ]
    finals = [r["final"]["reward_per_push"] for r in runs]
    return {
        "index": index,
        "label": arm["label"],
        "set": arm["set"],
        "seeds": seeds,
        "reward": round(sum(finals) / seeds, 4),
        "reward_min": round(min(finals), 4),
        "reward_max": round(max(finals), 4),
        "incidents": round(sum(r["final"]["incidents_per_100"] for r in runs) / seeds, 2),
        "blocked": round(sum(r["final"]["blocked_per_100"] for r in runs) / seeds, 2),
        "optimal_actions": round(sum(r["final"]["optimal_actions"] for r in runs) / seeds, 4),
        "value_error": round(sum(r["final"]["value_error"] for r in runs) / seeds, 4),
        "while_training": round(sum(r["while_training"]["reward_per_push"] for r in runs) / seeds, 4),
        # exact, for this arm's own discount factor
        "exact_optimum": runs[0]["references"]["optimal"]["reward_per_push"],
        "curve": [
            {
                "episode": points[0]["episode"],
                "reward": round(sum(pt["reward"] for pt in points) / seeds, 4),
            }
            for points in zip(*(r["curve"] for r in runs))
        ],
        "took_ms": int((time.perf_counter() - t0) * 1000),
    }


def experiment(kind: str, base: dict | None = None, seeds: int = 3,
               model: E.Model = E.DEFAULT_MODEL) -> dict:
    """A whole sweep: every arm of `kind`."""
    if kind not in SWEEPS:
        kind = "gamma"
    t = E.build(model)
    base = clean_params(base)
    arms = [run_arm(kind, i, base, seeds, model) for i in range(len(SWEEPS[kind]["arms"]))]
    return {
        "kind": kind,
        "title": SWEEPS[kind]["title"],
        "question": SWEEPS[kind]["question"],
        "base": base,
        "arms": arms,
        "rules": round(E.evaluate(t, t.prior_policy)["reward_per_push"], 4),
        "ceiling": round(E.best_possible(t), 4),
        "took_ms": sum(a["took_ms"] for a in arms),
    }


def describe_sweeps() -> list[dict]:
    return [
        {"kind": kind, "title": sweep["title"], "question": sweep["question"],
         "arms": [a["label"] for a in sweep["arms"]]}
        for kind, sweep in SWEEPS.items()
    ]


# ---------------------------------------------------- runs kept for deploying

_RUNS: dict[str, Run] = {}
_KEEP = 6


def remember(run: Run) -> None:
    _RUNS[run.id] = run
    while len(_RUNS) > _KEEP:
        _RUNS.pop(next(iter(_RUNS)))


def recall(run_id: str) -> Run | None:
    return _RUNS.get(str(run_id))


def deployable(run: Run, need: int | None = None) -> tuple[dict, dict, dict, E.Policy]:
    """A run in the shape the live agent stores, and the policy it will follow
    there: the learned action where the evidence is sufficient, the rules
    everywhere else."""
    from . import rl_agent

    t = E.build()
    need = max(rl_agent.MIN_EVIDENCE, int(run.params["min_evidence"])) if need is None else need
    q, counts, baseline = {}, {}, {}
    policy: list = []
    for s in range(N_STATES):
        seen = run.counts[s]
        if not sum(seen):
            policy.append(t.prior_policy[s])
            continue
        key = E.state_key(s)
        q[key] = [round(x, 4) for x in run.q[s]]
        counts[key] = list(seen)
        baseline[key] = run.baseline[s]
        if seen[run.baseline[s]] < need:
            policy.append(t.prior_policy[s])              # not covered: the rules decide
        else:
            policy.append(max((a for a in range(N_ACTIONS) if seen[a] >= need), key=run.q[s].__getitem__))
    return q, counts, baseline, policy


def deploy(run: Run) -> dict:
    """Make a finished run the live agent's policy."""
    from . import rl_agent

    t = E.build()
    q, counts, baseline, policy = deployable(run)
    live = E.evaluate(t, policy)
    refs = run.report["references"]
    p = run.params
    meta = {
        "run_id": run.id,
        "algorithm": p["algorithm"],
        "algorithm_name": ALGORITHMS[p["algorithm"]],
        "episodes": p["episodes"],
        "gamma": p["gamma"],
        "init": p["init"],
        "seed": p["seed"],
        "min_evidence": max(rl_agent.MIN_EVIDENCE, p["min_evidence"]),
        # exact, in the simulated gate
        "reward_per_push": round(live["reward_per_push"], 4),
        "incidents_per_100": round(live["incidents_per_100"], 2),
        "blocked_per_100": round(live["blocked_per_100"], 2),
        "rules_reward_per_push": refs["rules"]["reward_per_push"],
        "rules_incidents_per_100": refs["rules"]["incidents_per_100"],
        "optimal_reward_per_push": refs["optimal"]["reward_per_push"],
    }
    return rl_agent.deploy(q, counts, baseline, meta)
