"""The live RL agent: the rules until a trained table is deployed, then the
table where it has evidence, with people's verdicts on top and two safety
rules above everything."""
from __future__ import annotations

import itertools
import json

import pytest

from backend.engines import rl_agent

SCENARIO_3 = dict(score=64, severity="critical", blast=100, branch="hotfix/data-utils")


def _decide(score, severity, *, blast=10, weight=0, secrets=False, branch="feature/x") -> dict:
    return rl_agent.decide(
        {"risk_score": score, "severity": severity, "exposed_secrets": secrets},
        {"user_impact_pct": blast},
        {"weight": weight},
        branch=branch,
    )


def _action(*args, **kwargs) -> str:
    return _decide(*args, **kwargs)["action"]


def _fresh_table() -> None:
    rl_agent.Q_TABLE_PATH.unlink(missing_ok=True)
    rl_agent.reset()


def _saved_table() -> dict:
    return json.loads(rl_agent.Q_TABLE_PATH.read_text(encoding="utf-8"))


# What the decision matrix returns for inputs whose state has no expert seed.
# With nothing deployed the agent has to return the same.
@pytest.mark.parametrize(
    "score, severity, blast, weight, expected",
    [
        (64, "critical", 100, 0, "BLOCK_BUILD"),  # scenario 3
        (70, "critical", 10, 0, "BLOCK_BUILD"),
        (55, "critical", 10, 0, "ALERT_TEAM"),    # severity floor
        (55, "critical", 80, 0, "BLOCK_BUILD"),   # alert escalated by blast radius
        (82, "high", 10, 0, "BLOCK_BUILD"),
        (76, "high", 10, 0, "ALERT_TEAM"),
        (45, "high", 10, 0, "ALERT_TEAM"),
        (30, "high", 10, 0, "SUGGEST_FIX"),       # severity floor
        (36, "high", 10, 4, "ALERT_TEAM"),        # blame weight lifts it past 40
        (90, "medium", 10, 0, "BLOCK_BUILD"),     # suggestion escalated at 85+
        (80, "medium", 10, 0, "SUGGEST_FIX"),
        (60, "low", 10, 0, "PASS"),
    ],
)
def test_fresh_table_matches_the_decision_matrix(score, severity, blast, weight, expected):
    assert _action(score, severity, blast=blast, weight=weight) == expected


def test_expert_seeds_still_take_precedence():
    # Medium severity on a hotfix branch is seeded AUTO_FIX; the matrix alone
    # would say SUGGEST_FIX.
    assert _action(30, "medium", branch="hotfix/x") == "AUTO_FIX"


def test_every_never_visited_state_returns_its_prior():
    seeded = dict(rl_agent._SEED)
    for score, severity, blast, weight, secrets, branch in itertools.product(
        range(101),
        ("low", "medium", "high", "critical"),
        (10, 30, 60, 90),
        (0, 4, 8, 12),
        (False, True),
        ("feature/x", "main", "hotfix/x"),
    ):
        risk = {"risk_score": score, "severity": severity, "exposed_secrets": secrets}
        blast_report, blame = {"user_impact_pct": blast}, {"weight": weight}
        state = rl_agent._state_key(risk, blast_report, blame, branch)
        if state in seeded:
            expected = rl_agent.ACTIONS[seeded[state]]
        else:
            expected = rl_agent.rule_action(risk, blast_report, blame)

        rl_agent.reset()
        got = rl_agent.decide(risk, blast_report, blame, branch=branch)["action"]
        assert got == expected, (score, severity, blast, weight, secrets, branch)


def test_inputs_in_one_band_do_not_share_a_starting_action():
    # Scores 55 and 70 fall in the same risk band, but the matrix alerts on one
    # and blocks the other. Whichever arrives first must not decide the other.
    assert _action(55, "critical") == "ALERT_TEAM"
    assert _action(70, "critical") == "BLOCK_BUILD"
    assert _action(55, "critical") == "ALERT_TEAM"


def test_deciding_draws_no_random_numbers_and_learns_nothing_by_itself():
    assert not hasattr(rl_agent, "random")
    first = _decide(**SCENARIO_3)
    for _ in range(25):
        again = _decide(**SCENARIO_3)
        assert again["action"] == first["action"] == "BLOCK_BUILD"
        assert again["q_values"] == first["q_values"]
    assert "reward" not in again and again["preferences"] is None
    assert _saved_table()["prefs"] == {} and _saved_table()["policy"] is None


def test_a_decision_shows_what_it_rests_on():
    d = _decide(62, "high", blast=31, weight=4)
    assert d["state"]["key"] == "2,2,1,0,1,0"
    assert d["policy"]["source"] == "prior" and d["model"] == "rl/rules-prior@v3"
    assert d["prior"] == {"action": "ALERT_TEAM", "source": "rule"}
    assert d["q_values"][d["action"]] == rl_agent.PRIOR_Q
    assert sum(d["q_values"].values()) == rl_agent.PRIOR_Q          # every other action starts at 0
    assert d["trusted"] is None and d["samples"] is None and not d["hard_rule"]
    assert "No trained policy is deployed" in d["reasoning"]
    assert 0.5 <= d["confidence"] <= 0.80                           # the rules alone are never very sure
    secret = _decide(90, "critical", secrets=True)
    assert secret["hard_rule"] and secret["confidence"] == 0.97


def test_counts_survive_a_restart():
    for _ in range(10):                       # saved every 10 decisions
        _action(**SCENARIO_3)
    assert _saved_table()["format"] == rl_agent.TABLE_FORMAT == 3

    rl_agent.reset()                          # as if the process restarted
    decision = _decide(**SCENARIO_3)
    assert decision["action"] == "BLOCK_BUILD"
    assert decision["visits"] == 11 and decision["row_visits"] == 11


@pytest.mark.parametrize("content", [
    # format 1: rows from an agent that acted at random at first
    json.dumps({"q": {"2,3,3,0,0,2": [0, 0.045, 0, 0, 0, 0]}, "visits": 7}),
    # format 2: rows shaped by an automatic hand-written reward
    json.dumps({"format": 2, "q": {"2,3,3,0,0,2|5": [9, 0, 0, 0, 0, -9]}, "visits": 40, "n": {}}),
    "{ not json",
    "[1, 2, 3]",
    json.dumps({"format": 3, "policy": {"q": "nonsense"}, "prefs": {"bad key": [1]}, "seen": 5}),
])
def test_tables_it_cannot_use_are_ignored(content):
    rl_agent.Q_TABLE_PATH.write_text(content, encoding="utf-8")
    rl_agent.reset()
    decision = _decide(**SCENARIO_3)
    assert decision["action"] == "BLOCK_BUILD"
    assert decision["visits"] == 1 and decision["policy"]["source"] == "prior"


# ------------------------------------------------------- a deployed table

MEDIUM = dict(score=30, severity="medium")            # state 1,1,0,0,0,0, seeded SUGGEST_FIX
MEDIUM_KEY = "1,1,0,0,0,0"


def _deploy(rows: dict[str, tuple[list[float], list[int], str]], **meta) -> dict:
    return rl_agent.deploy(
        {k: v[0] for k, v in rows.items()},
        {k: v[1] for k, v in rows.items()},
        {k: rl_agent.ACTION_IDX[v[2]] for k, v in rows.items()},
        {"algorithm": "q_learning", "algorithm_name": "Q-learning", "episodes": 5000, **meta},
    )


#                 PASS  SUGGEST AUTO  ALERT STAGED BLOCK
LEARNED_AUTOFIX = [5.0,  5.4,   5.9,  5.1,  5.3,   4.0]
PLENTY = [50] * 6


def test_a_deployed_table_decides_where_it_has_evidence():
    assert _action(**MEDIUM) == "SUGGEST_FIX"
    info = _deploy({MEDIUM_KEY: (LEARNED_AUTOFIX, PLENTY, "SUGGEST_FIX")})
    assert info["source"] == "trained" and info["states"] == 1
    assert info["label"] == "Q-learning, 5,000 simulated sprints"

    d = _decide(**MEDIUM)
    assert d["action"] == "AUTO_FIX" and d["learned_override"]
    assert d["policy"]["source"] == "trained" and d["model"] == "rl/q_learning@v3"
    assert d["prior"]["action"] == "SUGGEST_FIX"
    assert d["q_values"]["AUTO_FIX"] == 5.9 and all(d["trusted"].values())
    assert "Trained policy" in d["reasoning"] and "would say SUGGEST_FIX" in d["reasoning"]
    # a state the table does not hold is still decided by the rules
    other = _decide(**SCENARIO_3)
    assert other["action"] == "BLOCK_BUILD" and other["policy"]["source"] == "prior"


def test_actions_without_enough_samples_are_not_trusted():
    # PASS has the highest value, on three samples: one lucky streak
    lucky = [9.0, 5.4, 5.9, 5.1, 5.3, 4.0]
    _deploy({MEDIUM_KEY: (lucky, [3, 50, 50, 50, 50, 50], "SUGGEST_FIX")})
    d = _decide(**MEDIUM)
    assert d["action"] == "AUTO_FIX"
    assert d["trusted"]["PASS"] is False and d["samples"]["PASS"] == 3
    assert d["q_values"]["PASS"] < min(v for a, v in d["q_values"].items() if a != "PASS")


def test_a_state_whose_baseline_was_barely_sampled_stays_with_the_rules():
    _deploy({MEDIUM_KEY: (LEARNED_AUTOFIX, [50, 4, 50, 50, 50, 50], "SUGGEST_FIX")})
    d = _decide(**MEDIUM)
    assert d["action"] == "SUGGEST_FIX" and d["policy"]["source"] == "prior"
    assert "too few samples" in d["reasoning"]
    assert rl_agent.policy_info()["states"] == 0


def test_the_training_runs_own_evidence_threshold_is_respected():
    samples = [20] * 6
    _deploy({MEDIUM_KEY: (LEARNED_AUTOFIX, samples, "SUGGEST_FIX")})
    assert _action(**MEDIUM) == "AUTO_FIX"
    _deploy({MEDIUM_KEY: (LEARNED_AUTOFIX, samples, "SUGGEST_FIX")}, min_evidence=30)
    assert _action(**MEDIUM) == "SUGGEST_FIX"
    _deploy({MEDIUM_KEY: (LEARNED_AUTOFIX, samples, "SUGGEST_FIX")}, min_evidence=1)   # never below the floor
    assert rl_agent._min_evidence(rl_agent._POLICY) == rl_agent.MIN_EVIDENCE


def test_safety_rules_cannot_be_learned_away():
    wants_pass = [9.0, 1.0, 1.0, 1.0, 1.0, 0.0]
    wants_alert = [1.0, 1.0, 1.0, 9.0, 1.0, 0.0]
    _deploy({
        "3,3,3,1,0,1": (wants_pass, PLENTY, "BLOCK_BUILD"),       # a leaked key on main
        "2,2,3,0,0,0": (wants_alert, PLENTY, "BLOCK_BUILD"),      # high severity, 90% of sessions
        "2,2,1,0,0,0": (wants_alert, PLENTY, "ALERT_TEAM"),       # the same with 40% of sessions
    })
    leaked = _decide(90, "critical", blast=100, secrets=True, branch="main")
    assert leaked["action"] == "BLOCK_BUILD" and leaked["hard_rule"]
    assert leaked["learned_action"] == "PASS"                     # what the table said is still shown
    wide = _decide(62, "high", blast=90)
    assert wide["action"] == "BLOCK_BUILD" and wide["hard_rule"] and "Hard rule" in wide["reasoning"]
    narrow = _decide(62, "high", blast=40)
    assert narrow["action"] == "ALERT_TEAM" and not narrow["hard_rule"]


def test_a_deployed_table_survives_a_restart_and_can_be_withdrawn():
    _deploy({MEDIUM_KEY: (LEARNED_AUTOFIX, PLENTY, "SUGGEST_FIX")})
    rl_agent.reset()
    assert _action(**MEDIUM) == "AUTO_FIX"
    assert rl_agent.policy_info()["episodes"] == 5000

    assert rl_agent.undeploy()["source"] == "prior"
    assert _action(**MEDIUM) == "SUGGEST_FIX"
    rl_agent.reset()
    assert _action(**MEDIUM) == "SUGGEST_FIX"                     # the withdrawal was saved too

    _deploy({MEDIUM_KEY: (LEARNED_AUTOFIX, PLENTY, "SUGGEST_FIX")})
    rl_agent.forget()
    assert not rl_agent.Q_TABLE_PATH.exists()
    assert _action(**MEDIUM) == "SUGGEST_FIX"


@pytest.mark.parametrize("q, n, base", [
    ({}, {}, {}),
    ({"not a state": [1] * 6}, {"not a state": [9] * 6}, {"not a state": 0}),
    ({MEDIUM_KEY: [1, 2, 3]}, {MEDIUM_KEY: [9] * 6}, {MEDIUM_KEY: 0}),
    ({MEDIUM_KEY: [1] * 6}, {MEDIUM_KEY: [9] * 6}, {MEDIUM_KEY: 17}),
    ({MEDIUM_KEY: ["x"] * 6}, {MEDIUM_KEY: [9] * 6}, {MEDIUM_KEY: 0}),
])
def test_a_table_with_no_usable_rows_is_refused(q, n, base):
    with pytest.raises(ValueError):
        rl_agent.deploy(q, n, base, {})
    assert rl_agent.policy_info()["source"] == "prior"


def test_confidence_follows_the_lead_of_the_chosen_action():
    close = [5.0, 5.4, 5.45, 5.1, 5.3, 4.0]
    clear = [5.0, 5.4, 7.5, 5.1, 5.3, 4.0]
    _deploy({MEDIUM_KEY: (close, PLENTY, "SUGGEST_FIX")})
    unsure = _decide(**MEDIUM)
    _deploy({MEDIUM_KEY: (clear, PLENTY, "SUGGEST_FIX")})
    sure = _decide(**MEDIUM)
    assert unsure["action"] == sure["action"] == "AUTO_FIX"
    assert unsure["confidence"] < 0.65 < 0.9 < sure["confidence"] <= 0.95


# ------------------------------------------------------ people's verdicts

BLOCKED = dict(score=82, severity="high")              # the matrix blocks; no secret involved


def _verdict(decision: dict, verdict: str) -> dict:
    return rl_agent.feedback(decision["state"]["key"], decision["action"], verdict,
                             prior=decision["prior"]["action"])


def test_repeated_too_strict_verdicts_step_a_decision_down():
    first = _decide(**BLOCKED)
    assert first["action"] == "BLOCK_BUILD"
    one = _verdict(first, "too_strict")
    assert one["applied"] and not one["changed"] and one["after"] == "BLOCK_BUILD"
    assert "still leads" in one["message"]
    assert _action(**BLOCKED) == "BLOCK_BUILD"                    # one opinion is not enough
    _verdict(first, "too_strict")
    three = _verdict(first, "too_strict")
    assert three["changed"] and three["before"] == "BLOCK_BUILD" and three["after"] == "ALERT_TEAM"
    after = _decide(**BLOCKED)
    assert after["action"] == "ALERT_TEAM" and after["learned_override"]      # one notch, not all the way
    assert after["verdicts"] == 3 and after["preferences"] == {"BLOCK_BUILD": -1.2}
    assert "verdicts from people" in after["reasoning"]


def test_too_lenient_and_incident_verdicts_step_it_up():
    passed = _decide(10, "low")
    assert passed["action"] == "PASS"
    for _ in range(2):
        assert not _verdict(passed, "too_lenient")["changed"]
    assert _verdict(passed, "too_lenient")["after"] == "STAGED_DEPLOY"
    assert _action(10, "low") == "STAGED_DEPLOY"

    # an incident counts double, and speaks about every action at most as careful
    suggested = _decide(**MEDIUM)
    assert suggested["action"] == "SUGGEST_FIX"
    assert not _verdict(suggested, "incident")["changed"]
    out = _verdict(suggested, "incident")
    assert out["changed"] and out["after"] == "ALERT_TEAM"
    assert set(out["preferences"]) == {"PASS", "STAGED_DEPLOY", "AUTO_FIX", "SUGGEST_FIX"}
    assert _action(**MEDIUM) == "ALERT_TEAM"


def test_a_correct_verdict_strengthens_the_decision():
    d = _decide(**BLOCKED)
    out = _verdict(d, "correct")
    assert out["applied"] and not out["changed"] and out["preferences"] == {"BLOCK_BUILD": 0.4}
    # it now takes one more complaint to move it
    for _ in range(3):
        _verdict(d, "too_strict")
    assert _action(**BLOCKED) == "BLOCK_BUILD"
    _verdict(d, "too_strict")
    assert _action(**BLOCKED) == "ALERT_TEAM"


def test_verdicts_move_a_trained_decision_by_its_lead():
    close = [5.0, 5.4, 5.6, 5.1, 5.3, 4.0]            # AUTO_FIX leads SUGGEST_FIX by 0.2 ...
    _deploy({MEDIUM_KEY: (close, PLENTY, "SUGGEST_FIX")})
    d = _decide(**MEDIUM)
    assert d["action"] == "AUTO_FIX"
    out = _verdict(d, "too_lenient")                  # ... so one verdict is enough
    assert out["changed"] and out["after"] == "SUGGEST_FIX" and out["source"] == "trained"
    again = _decide(**MEDIUM)
    assert again["action"] == "SUGGEST_FIX" and "1 verdict from people" in again["reasoning"]
    # verdicts are about the state, so they outlive the table they were given under
    rl_agent.undeploy()
    assert rl_agent.snapshot()["feedback"] == 1


def test_verdicts_cannot_touch_a_secret_and_bad_input_is_refused():
    secret = _decide(90, "critical", secrets=True)
    out = _verdict(secret, "too_strict")
    assert out["applied"] is False and "fixed safety rule" in out["message"]
    assert _action(90, "critical", secrets=True) == "BLOCK_BUILD"
    for state, action, verdict in (
        ("9,9,9,9,9,9", "PASS", "correct"), ("nonsense", "PASS", "correct"),
        (MEDIUM_KEY, "EXPLODE", "correct"), (MEDIUM_KEY, "PASS", "meh"),
    ):
        with pytest.raises(ValueError):
            rl_agent.feedback(state, action, verdict)
    assert rl_agent.snapshot()["feedback"] == 0


def test_verdicts_are_saved_at_once_and_capped():
    d = _decide(**BLOCKED)
    _verdict(d, "too_strict")
    rl_agent.reset()                                   # restart straight after one verdict
    assert rl_agent.snapshot()["feedback"] == 1
    for _ in range(40):
        _verdict(d, "too_strict")
    prefs = _saved_table()["prefs"][d["state"]["key"]]
    assert min(prefs) == -rl_agent.FEEDBACK_CAP


def test_snapshot_lists_what_the_agent_has_met():
    for _ in range(3):
        _decide(**MEDIUM)
    _decide(**BLOCKED)
    _deploy({MEDIUM_KEY: (LEARNED_AUTOFIX, PLENTY, "SUGGEST_FIX")})
    snap = rl_agent.snapshot()
    assert snap["visits"] == 4 and snap["rows_seen"] == 2 and snap["state_space"] == 1152
    assert snap["policy"]["source"] == "trained" and snap["rows_trained"] == 1 and snap["rows_changed"] == 1
    top = snap["rows"][0]
    assert top["state"] == MEDIUM_KEY and top["visits"] == 3
    assert (top["prior"], top["best"], top["source"], top["changed"]) == ("SUGGEST_FIX", "AUTO_FIX", "trained", True)
    assert snap["rows"][1]["source"] == "prior" and not snap["rows"][1]["changed"]
    assert rl_agent.snapshot(limit=0)["rows"] == [] and rl_agent.snapshot(limit=0)["rows_seen"] == 2
