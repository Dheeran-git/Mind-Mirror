"""The simulated release gate: its bookkeeping, its exact solution, and the
claims the RL lab makes about it."""
from __future__ import annotations

import random

import pytest

from backend.engines import rl_agent, rl_env as E

T = E.build()
ACTIONS = rl_agent.ACTIONS


def _reachable() -> list[int]:
    return [s for s in range(E.N_STATES) if T.reachable[s]]


# ------------------------------------------------------------ bookkeeping

def test_states_encode_and_decode():
    for s in range(E.N_STATES):
        assert E.encode(*E.decode(s)) == s
        assert E.index_of_key(E.state_key(s)) == s
    assert E.N_STATES == 1152 and len(ACTIONS) == E.N_ACTIONS == 6


def test_environment_and_live_agent_agree_on_what_a_state_is():
    # The table is trained on the environment's states and used on the live
    # agent's: the two must name a push the same way.
    key = rl_agent._state_key(
        {"risk_score": 62, "severity": "high", "exposed_secrets": False},
        {"user_impact_pct": 31}, {"weight": 4}, "main",
    )
    assert key == "2,2,1,0,1,1"
    assert E.decode(E.index_of_key(key)) == (2, 2, 1, 0, 1, 1)
    assert set(rl_agent.describe_state(key)) == {"risk", "severity", "blast", "secrets", "blame", "branch"}


def test_every_distribution_adds_up():
    for band in range(E.N_BLAME):
        assert sum(p for _s, p in T.push[band]) == pytest.approx(1.0)
        assert all(E.decode(s)[4] == band for s, _p in T.push[band])     # the push carries its author's band
        assert T.push_cum[band][-1] == 1.0
    for s in range(E.N_STATES):
        assert sum(T.rule_policy[s]) == pytest.approx(1.0)
        assert sum(T.prior_policy[s]) == pytest.approx(1.0)
        assert 0.0 <= T.p_real[s] <= 1.0
        for a in range(E.N_ACTIONS):
            assert 0.0 <= T.p_fix[s][a] <= 1.0
            assert 0.0 <= T.p_incident[s][a] <= 1.0
            assert T.p_down[s][a] >= 0.0 and T.p_up[s][a] >= 0.0
            assert T.p_down[s][a] + T.p_up[s][a] <= 1.0 + 1e-12
    assert 300 < sum(T.reachable) < 700


def test_the_model_is_one_cached_frozen_object():
    assert E.build() is T
    with pytest.raises(Exception):
        E.DEFAULT_MODEL.alert_fixes = 0.1          # type: ignore[misc]
    described = E.describe()
    assert described["states"] == 1152 and described["horizon"] == E.HORIZON
    assert described["model"]["incident_by_severity"] == list(E.DEFAULT_MODEL.incident_by_severity) or \
        tuple(described["model"]["incident_by_severity"]) == E.DEFAULT_MODEL.incident_by_severity


def test_what_the_actions_do():
    s = E.index_of_key("2,2,1,0,0,0")          # high severity, feature branch, no secret
    assert T.p_fix[s][E.A_BLOCK] == 1.0 and T.p_incident[s][E.A_BLOCK] == 0.0
    assert T.p_fix[s][E.A_PASS] == 0.0 == T.p_fix[s][E.A_STAGED]
    assert T.p_incident[s][E.A_PASS] > T.p_incident[s][E.A_SUGGEST] > T.p_incident[s][E.A_ALERT] > 0
    # a staged rollout lets the same share of real problems out but contains the damage...
    assert T.p_incident[s][E.A_STAGED] == T.p_incident[s][E.A_PASS]
    assert T.reward[s][E.A_STAGED] > T.reward[s][E.A_PASS]
    assert T.damage[s][E.A_STAGED] < T.damage[s][E.A_PASS] == T.cost[s]
    # ...less of it the more serious the problem is: a canary does not contain a breach
    contained = [T.damage[E.index_of_key(f"2,{sev},1,0,0,0")][E.A_STAGED] / T.cost[E.index_of_key(f"2,{sev},1,0,0,0")]
                 for sev in (2, 3)]
    assert contained[0] < contained[1] < 1.0
    # a leaked key cannot be patched away, and is always real
    leaked = E.index_of_key("3,2,3,1,0,0")
    assert T.p_real[leaked] == 1.0 and T.p_fix[leaked][E.A_AUTOFIX] == 0.0


def test_context_changes_what_an_action_is_worth():
    feature, main, hotfix = (E.index_of_key(f"2,2,1,0,0,{b}") for b in (0, 1, 2))
    # the same finding is more likely to be exploited in production...
    assert T.reward[main][E.A_PASS] < T.reward[feature][E.A_PASS]
    # ...and holding a hotfix back costs more than holding a feature branch back
    assert T.reward[hotfix][E.A_BLOCK] < T.reward[feature][E.A_BLOCK]
    small, wide = E.index_of_key("2,2,0,0,0,0"), E.index_of_key("2,2,3,0,0,0")
    assert T.reward[wide][E.A_PASS] < T.reward[small][E.A_PASS]
    # being stopped teaches; shipping a real problem unnoticed builds the habit
    assert T.p_down[feature][E.A_ALERT] > T.p_down[feature][E.A_PASS]
    assert T.p_up[feature][E.A_PASS] > T.p_up[feature][E.A_AUTOFIX] > T.p_up[feature][E.A_ALERT] == 0.0


# --------------------------------------------------------- exact solution

@pytest.mark.parametrize("gamma", [0.0, 0.5, 0.9, 0.99])
def test_solve_returns_a_fixed_point_of_the_bellman_equation(gamma):
    q = E.solve(T, gamma)
    w = [sum(p * max(q[s]) for s, p in T.push[band]) for band in range(E.N_BLAME)]
    for s in _reachable():
        for a in range(E.N_ACTIONS):
            assert q[s][a] == pytest.approx(T.reward[s][a] + gamma * E._history_value(T, w, s, a), abs=1e-7)


def test_with_no_discounting_of_the_future_the_optimum_is_the_best_immediate_reward():
    assert E.greedy(E.solve(T, 0.0)) == [
        max(range(E.N_ACTIONS), key=T.reward[s].__getitem__) for s in range(E.N_STATES)
    ]


def test_evaluation_splits_reward_into_delivered_and_lost():
    for policy in (T.prior_policy, E.greedy(E.solve(T, 0.9)), E.random_policy(), E.fixed_policy(E.A_PASS)):
        ev = E.evaluate(T, policy)
        assert ev["reward_per_push"] == pytest.approx(ev["delivered_per_push"] - ev["incident_cost_per_push"])
        assert ev["incident_cost_per_push"] >= 0 and 0 <= ev["blocked_per_100"] <= 100
        assert ev["safe_blocked_per_100"] <= ev["blocked_per_100"]
        assert sum(ev["end_history"]) == pytest.approx(1.0, abs=1e-3)
        assert sum(E.state_weights(T, policy)) == pytest.approx(1.0)
    assert E.evaluate(T, E.fixed_policy(E.A_BLOCK))["incidents_per_100"] == 0.0
    assert E.evaluate(T, E.fixed_policy(E.A_PASS))["blocked_per_100"] == 0.0


def test_a_policy_can_be_given_as_actions_or_as_probabilities():
    actions = E.greedy(E.solve(T, 0.9))
    one_hot = [[1.0 if a == chosen else 0.0 for a in range(E.N_ACTIONS)] for chosen in actions]
    a, b = E.evaluate(T, actions), E.evaluate(T, one_hot)
    assert a["reward_per_push"] == pytest.approx(b["reward_per_push"])
    assert a["blocked_per_100"] == pytest.approx(b["blocked_per_100"])


def test_the_ceiling_bounds_every_policy():
    best = E.best_possible(T)
    for gamma in (0.0, 0.5, 0.8, 0.9, 0.95, 0.99):
        assert E.evaluate(T, E.greedy(E.solve(T, gamma)))["reward_per_push"] <= best + 1e-9
    assert E.evaluate(T, T.prior_policy)["reward_per_push"] < best
    # with one push left there is no future: the ceiling is the myopic optimum
    myopic = E.greedy(E.solve(T, 0.0))
    assert E.best_possible(T, 1) == pytest.approx(E.evaluate(T, myopic, horizon=1)["reward_per_push"])


# ---------------------------------------------------- what the lab claims

def test_the_optimum_beats_the_rules_and_the_rules_beat_doing_nothing_clever():
    value = lambda policy: E.evaluate(T, policy)["reward_per_push"]   # noqa: E731
    optimum, rules = value(E.greedy(E.solve(T, 0.9))), value(T.prior_policy)
    assert optimum > rules + 0.08
    assert rules > value(E.random_policy()) + 0.5
    assert rules > value(E.fixed_policy(E.A_BLOCK)) + 0.5
    assert value(E.fixed_policy(E.A_BLOCK)) > value(E.fixed_policy(E.A_PASS))


def test_looking_ahead_pays():
    myopic = E.evaluate(T, E.greedy(E.solve(T, 0.0)))
    farsighted = E.evaluate(T, E.greedy(E.solve(T, 0.9)))
    assert farsighted["reward_per_push"] > myopic["reward_per_push"] + 0.03
    assert farsighted["incidents_per_100"] < myopic["incidents_per_100"] * 0.7
    # because the far-sighted gate leaves authors with a better history
    assert farsighted["end_history"][0] > myopic["end_history"][0]


def test_an_exposed_secret_is_always_blocked_by_the_optimal_policy():
    optimal = E.greedy(E.solve(T, 0.9))
    secrets = [s for s in _reachable() if E.decode(s)[3] == 1]
    assert secrets
    assert all(optimal[s] == E.A_BLOCK for s in secrets)


def test_every_action_has_a_use_somewhere():
    # for some discount factor, each action is the best one in some state that occurs
    used: set[int] = set()
    for gamma in (0.0, 0.9):
        optimal = E.greedy(E.solve(T, gamma))
        used |= {optimal[s] for s in _reachable()}
    assert used == set(range(E.N_ACTIONS))


# ---------------------------------------------------------------- sampling

@pytest.mark.parametrize("name", ["rules", "optimal"])
def test_sampling_agrees_with_the_exact_evaluation(name):
    policy = T.prior_action if name == "rules" else E.greedy(E.solve(T, 0.9))
    exact = E.evaluate(T, policy)
    rng = random.Random(11)
    sprints = 30000
    reward, incidents, blocked = 0.0, 0, 0
    for _ in range(sprints):
        s = E.first_state(T, rng)
        for _ in range(E.HORIZON):
            a = policy[s]
            r, s, info = E.step(T, rng, s, a)
            reward += r
            incidents += info["incident"]
            blocked += a == E.A_BLOCK
    steps = sprints * E.HORIZON
    assert reward / steps == pytest.approx(exact["reward_per_push"], abs=0.03)
    assert 100 * incidents / steps == pytest.approx(exact["incidents_per_100"], abs=0.25)
    assert 100 * blocked / steps == pytest.approx(exact["blocked_per_100"], abs=0.5)


def test_a_step_reports_what_happened():
    rng = random.Random(3)
    s = E.index_of_key("2,2,1,0,0,0")
    seen = {"real": 0, "fixed": 0, "incident": 0}
    for _ in range(4000):
        r, nxt, info = E.step(T, rng, s, E.A_BLOCK)
        assert T.reachable[nxt]
        assert not info["incident"] and info["fixed"] == info["real"]     # a block removes every real problem
        assert r == T.base[s][E.A_BLOCK]
        for key in seen:
            seen[key] += info[key]
    assert seen["real"] / 4000 == pytest.approx(T.p_real[s], abs=0.03)
