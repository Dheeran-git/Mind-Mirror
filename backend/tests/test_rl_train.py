"""Training: the learners improve on the rules, approach the exact optimum,
are reproducible, and what they learn can be deployed to the live agent."""
from __future__ import annotations

import pytest

from backend.engines import rl_agent, rl_env as E, rl_train as T

TABLES = E.build()
RULES = E.evaluate(TABLES, TABLES.prior_policy)["reward_per_push"]
OPTIMUM = E.evaluate(TABLES, E.greedy(E.solve(TABLES, 0.9)))["reward_per_push"]


def _strip(report: dict) -> dict:
    return {k: v for k, v in report.items() if k not in ("took_ms", "run_id")}


def inputs_for(state_key: str) -> tuple[dict, dict, dict, str]:
    """A push that the live agent files under `state_key`."""
    rb, sev, bb, sec, blm, brt = (int(x) for x in state_key.split(","))
    risk = {
        "risk_score": (12, 37, 62, 87)[rb],
        "severity": ("low", "medium", "high", "critical")[sev],
        "exposed_secrets": bool(sec),
    }
    blast = {"user_impact_pct": (10, 40, 60, 90)[bb]}
    blame = {"weight": (0, 4, 12)[blm]}
    branch = ("feature/x", "main", "hotfix/x")[brt]
    assert rl_agent._state_key(risk, blast, blame, branch) == state_key
    return risk, blast, blame, branch


# -------------------------------------------------------------- settings

def test_settings_are_cleaned_before_use():
    assert T.clean_params(None) == T.DEFAULTS
    p = T.clean_params({
        "algorithm": "Double-Q", "episodes": "many", "gamma": 5, "alpha": -1, "alpha_decay": float("nan"),
        "epsilon_start": 0.2, "epsilon_end": 0.9, "init": "magic", "seed": -4, "min_evidence": 10**9,
        "something_else": 1,
    })
    assert p["algorithm"] == "double_q" and p["init"] == "rules"
    assert p["episodes"] == T.DEFAULTS["episodes"]
    assert p["gamma"] == 0.99 and p["alpha"] == 0.01 and p["alpha_decay"] == T.DEFAULTS["alpha_decay"]
    assert p["epsilon_end"] == p["epsilon_start"] == 0.2          # never rises during training
    assert p["seed"] == 0 and p["min_evidence"] == 1000
    assert "something_else" not in p
    assert T.clean_params({"episodes": 1})["episodes"] == 200
    assert T.clean_params({"episodes": 10**12})["episodes"] == 200_000
    assert T.clean_params({"algorithm": "sarsa"})["algorithm"] == "sarsa"


def test_reading_a_policy_needs_evidence():
    n_states = E.N_STATES
    q = [[0.0] * 6 for _ in range(n_states)]
    counts = [[0] * 6 for _ in range(n_states)]
    baseline = [E.A_SUGGEST] * n_states
    q[0] = [9.0, 5.0, 7.0, 1.0, 1.0, 1.0]
    q[1] = list(q[0])
    q[2] = list(q[0])
    counts[0] = [3, 50, 50, 50, 50, 50]        # PASS looks best on 3 samples
    counts[1] = [50, 4, 50, 50, 50, 50]        # the baseline itself is barely sampled
    counts[2] = [50, 50, 50, 50, 50, 50]

    assert T.read_policy(q, counts, baseline, 0)[:3] == [E.A_PASS] * 3           # plain greedy
    careful = T.read_policy(q, counts, baseline, 10)
    assert careful[0] == E.A_AUTOFIX           # best among the actions with enough samples
    assert careful[1] == E.A_SUGGEST           # the rules stay until they have been sampled too
    assert careful[2] == E.A_PASS
    assert careful[3] == E.A_SUGGEST           # never visited: the baseline
    # starting from nothing there is no baseline worth protecting
    assert T.read_policy(q, counts, baseline, 10, protect_baseline=False)[1] == E.A_PASS


# ---------------------------------------------------------------- learning

@pytest.fixture(scope="module")
def run() -> T.Run:
    return T.train({"episodes": 30000, "seed": 7})


def test_learning_from_the_rules_improves_on_them(run):
    report = run.report
    curve = report["curve"]
    assert len(curve) == 41 and curve[0]["episode"] == 0 and curve[-1]["episode"] == 30000
    assert [c["episode"] for c in curve] == sorted(c["episode"] for c in curve)
    # it starts as the rules...
    assert curve[0]["reward"] == pytest.approx(
        E.evaluate(TABLES, TABLES.prior_action)["reward_per_push"], abs=1e-4)
    # ...never falls far below them, because a value needs evidence before it counts...
    assert min(c["reward"] for c in curve) > RULES - 0.03
    # ...and ends well above, most of the way to the exact optimum
    final = report["final"]
    assert final["reward_per_push"] > RULES + 0.08
    assert final["of_optimum"] > 0.94 and final["gap_closed"] > 0.7
    assert final["reward_per_push"] <= report["references"]["ceiling"]
    assert final["optimal_actions"] > 0.7
    assert final["reward_per_push"] == pytest.approx(
        final["delivered_per_push"] - final["incident_cost_per_push"], abs=2e-4)
    # it blocks fewer safe changes than the rules while losing less to incidents
    rules = report["references"]["rules"]
    assert final["safe_blocked_per_100"] < rules["safe_blocked_per_100"]
    assert final["incident_cost_per_push"] < rules["incident_cost_per_push"]


def test_the_run_reports_how_learning_went(run):
    report = run.report
    curve = report["curve"]
    assert curve[0]["epsilon"] == 1.0 and curve[-1]["epsilon"] == pytest.approx(0.05, abs=1e-6)
    assert curve[0]["td_error"] is None and curve[-1]["td_error"] > 0
    assert curve[-1]["value_error"] < curve[0]["value_error"]
    assert curve[-1]["optimal_actions"] > curve[0]["optimal_actions"]
    assert curve[-1]["states_seen"] >= 0.95 * report["states"]["reachable"]
    # exploring is expensive: what training itself earned is far below the policy it produced
    assert report["while_training"]["reward_per_push"] < report["final"]["reward_per_push"] - 0.2
    assert report["steps"] == 30000 * E.HORIZON and report["warmup_episodes"] == T.WARMUP_EPISODES
    # the values start near what the rules earn, discounted
    assert report["start_level"] == pytest.approx(RULES / (1 - 0.9), rel=0.25)

    assert set(report["mix"]) == {"learned", "rules", "optimal"}
    for mix in report["mix"].values():
        assert sum(mix.values()) == pytest.approx(1.0, abs=1e-3)
    rows = report["policy"]["rows"]
    assert len(rows) == report["states"]["reachable"]
    assert sum(r[1] for r in rows) == pytest.approx(1.0, abs=1e-3)
    assert report["changes"] and report["states"]["changed"] >= len(report["changes"])
    for change in report["changes"]:
        assert change["rules"] != change["learned"]
        assert min(change["samples"]) >= 10                     # both sides of every switch have evidence
        assert set(change["features"]) == {"risk", "severity", "blast", "secrets", "blame", "branch"}
    # most of what it changed is a change for the better according to the exact model
    assert sum(c["exact_gain"] > -0.05 for c in report["changes"]) >= len(report["changes"]) - 2


def test_training_is_reproducible():
    a = T.train({"episodes": 3000, "seed": 21})
    b = T.train({"episodes": 3000, "seed": 21})
    assert _strip(a.report) == _strip(b.report)
    assert a.q == b.q and a.counts == b.counts and a.id != b.id
    c = T.train({"episodes": 3000, "seed": 22})
    assert c.q != a.q


def test_learning_from_nothing_gets_there_the_hard_way():
    report = T.train({"episodes": 30000, "init": "zeros", "seed": 5}, detail=False).report
    curve = report["curve"]
    assert curve[0]["reward"] < -2                      # knowing nothing, it passes everything
    assert report["final"]["reward_per_push"] > RULES + 0.04
    assert report["warmup_episodes"] == 0 and report["start_level"] == 0.0
    assert "policy" not in report and "changes" not in report


@pytest.mark.parametrize("algorithm", list(T.ALGORITHMS))
def test_every_algorithm_learns(algorithm):
    report = T.train({"episodes": 15000, "algorithm": algorithm, "seed": 3}, detail=False).report
    assert report["algorithm_name"] == T.ALGORITHMS[algorithm]
    assert report["final"]["reward_per_push"] > RULES + 0.01
    assert min(c["reward"] for c in report["curve"]) > RULES - 0.08


def test_a_learner_that_values_the_future_ends_up_better():
    myopic = T.run_arm("gamma", 0, {"episodes": 20000}, seeds=2)
    farsighted = T.run_arm("gamma", 3, {"episodes": 20000}, seeds=2)
    assert myopic["set"] == {"gamma": 0.0} and farsighted["set"] == {"gamma": 0.9}
    assert farsighted["reward_min"] > myopic["reward_max"] + 0.01
    assert farsighted["incidents"] < myopic["incidents"]
    assert farsighted["exact_optimum"] > myopic["exact_optimum"]
    assert len(farsighted["curve"]) == 21 and farsighted["seeds"] == 2


def test_a_constant_step_size_does_worse_than_a_decaying_one():
    constant = T.run_arm("step", 0, {"episodes": 20000}, seeds=2)
    average = T.run_arm("step", 3, {"episodes": 20000}, seeds=2)
    assert constant["set"] == {"alpha": 0.1, "alpha_decay": 0.0}
    assert average["reward"] > constant["reward"] + 0.01


def test_sweeps_are_described_for_the_screen():
    described = T.describe_sweeps()
    assert [d["kind"] for d in described] == list(T.SWEEPS)
    for d in described:
        assert d["title"] and d["question"] and len(d["arms"]) >= 3
    small = T.experiment("init", {"episodes": 400}, seeds=1)
    assert small["kind"] == "init" and [a["label"] for a in small["arms"]] == list(T.INITS.values())
    assert small["rules"] == pytest.approx(RULES, abs=1e-4) and small["ceiling"] > OPTIMUM
    assert T.experiment("no-such-thing", {"episodes": 200}, seeds=1)["kind"] == "gamma"


def test_references_are_the_exact_yardsticks():
    ref = T.references()
    assert ref["rules"]["reward_per_push"] == pytest.approx(RULES, abs=1e-4)
    assert ref["optimal"]["reward_per_push"] == pytest.approx(OPTIMUM, abs=1e-4)
    assert ref["ceiling"] >= ref["optimal"]["reward_per_push"] > ref["myopic"]["reward_per_push"]
    assert ref["rules"]["reward_per_push"] > ref["random"]["reward_per_push"]
    assert ref["always_block"]["incidents_per_100"] == 0


# --------------------------------------------------------------- deploying

def test_a_run_can_be_deployed_to_the_live_agent(run):
    q, counts, baseline, policy = T.deployable(run)
    # with the default evidence rule, what is deployed is what was evaluated
    assert E.evaluate(TABLES, policy)["reward_per_push"] == pytest.approx(
        run.report["final"]["reward_per_push"], abs=2e-4)
    assert set(q) == set(counts) == set(baseline) and len(q) > 300

    info = T.deploy(run)
    assert info["source"] == "trained" and info["algorithm"] == "q_learning"
    assert info["episodes"] == 30000 and info["states"] > 300
    assert info["reward_per_push"] > info["rules_reward_per_push"]
    assert rl_agent.Q_TABLE_PATH.exists()

    # in a state where it learned something else, the live agent now does that
    change = next(c for c in run.report["changes"] if c["state"].split(",")[2] != "3")
    risk, blast, blame, branch = inputs_for(change["state"])
    decision = rl_agent.decide(risk, blast, blame, branch=branch)
    assert decision["action"] == change["learned"]
    assert decision["policy"]["source"] == "trained" and decision["model"] == "rl/q_learning@v3"
    assert decision["q_values"][change["learned"]] == max(decision["q_values"].values())
    assert decision["samples"][change["learned"]] >= 10

    # the whole deployed policy, state by state, is what the live agent does
    checked = 0
    for s in range(E.N_STATES):
        if not isinstance(policy[s], int) or E.decode(s)[3]:
            continue
        risk, blast, blame, branch = inputs_for(E.state_key(s))
        got = rl_agent.decide(risk, blast, blame, branch=branch)
        expected = rl_agent._enforce_overrides(rl_agent.ACTIONS[policy[s]], risk, blast)
        assert got["action"] == expected, E.state_key(s)
        checked += 1
    assert checked > 300

    # a secret is blocked whatever was learned, and going back is one call
    leaked = rl_agent.decide({"risk_score": 100, "severity": "critical", "exposed_secrets": True},
                             {"user_impact_pct": 100}, {"weight": 0}, branch="main")
    assert leaked["action"] == "BLOCK_BUILD" and leaked["hard_rule"]
    assert rl_agent.undeploy()["source"] == "prior"


def test_a_greedy_run_is_deployed_with_the_evidence_rule_anyway():
    run = T.train({"episodes": 2000, "min_evidence": 0, "init": "zeros", "seed": 2}, detail=False)
    q, counts, baseline, policy = T.deployable(run)
    covered = [s for s in range(E.N_STATES) if isinstance(policy[s], int)]
    assert covered
    for s in covered:
        assert counts[E.state_key(s)][policy[s]] >= rl_agent.MIN_EVIDENCE
    info = T.deploy(run)
    assert info["min_evidence"] == rl_agent.MIN_EVIDENCE
    # so even a run that barely trained cannot make the live gate worse than chance:
    # what it has not sampled enough falls back to the rules
    assert info["reward_per_push"] > E.evaluate(TABLES, E.random_policy())["reward_per_push"]


def test_runs_are_kept_for_deploying_and_old_ones_dropped():
    runs = [T.train({"episodes": 200, "seed": i}, detail=False) for i in range(T._KEEP + 2)]
    for r in runs:
        T.remember(r)
    assert T.recall(runs[-1].id) is runs[-1]
    assert T.recall(runs[0].id) is None and T.recall("nope") is None
