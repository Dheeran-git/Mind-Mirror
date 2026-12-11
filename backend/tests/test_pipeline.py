"""The decision pipeline around the agents: branch classification, the arbiter,
the final reconciliation with the deadline, first-run seed data and the
endpoints that expose and reset runtime state."""
from __future__ import annotations

import asyncio

from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient

from backend import config
from backend.engines import arbiter, blame_intel, llm_agent, rl_agent
from backend.engines.branches import FEATURE, MAIN, RELEASE, branch_kind
from backend.main import DEBT_START, _pick_final_action, app, final_decision


# ---------------------------------------------------------------- branches

@pytest.mark.parametrize("branch,kind", [
    ("main", MAIN), ("master", MAIN), ("origin/main", MAIN), ("prod", MAIN),
    ("production", MAIN), ("release/2.1", RELEASE), ("hotfix/auth-patch", RELEASE),
    ("rc1", RELEASE), ("v2-rc", RELEASE),
    ("feature/login-v2", FEATURE), ("dev", FEATURE), ("", FEATURE),
    # whole words only: these contain "main" / "rc" / "prod" as substrings
    ("feature/maintenance", FEATURE), ("feature/search", FEATURE),
    ("feature/product-page", FEATURE), ("bugfix/domain-check", FEATURE),
])
def test_branch_kind(branch, kind):
    assert branch_kind(branch) == kind


# ----------------------------------------------------------------- arbiter

def _agent(action: str, confidence: float = 0.8) -> dict:
    return {"action": action, "confidence": confidence, "reasoning": f"says {action}"}


def _risk(severity="high", secrets=False, score=50) -> dict:
    return {"severity": severity, "exposed_secrets": secrets, "risk_score": score,
            "vuln_type": "x", "vulnerabilities": []}


def test_arbiter_consensus():
    d = arbiter.arbitrate(_agent("ALERT_TEAM", 0.7), _agent("ALERT_TEAM", 0.9),
                          _risk(), {"user_impact_pct": 10}, "feature/x", "dev")
    assert (d["conflict"], d["winner"], d["agent_action"]) == (False, "CONSENSUS", "ALERT_TEAM")
    assert d["final_confidence"] == 0.9
    assert len(d["transcript"]) == 3


@pytest.mark.parametrize("risk,blast,branch", [
    (_risk(secrets=True), 10, "feature/x"),
    (_risk(severity="critical"), 10, "feature/x"),
    (_risk(), 10, "main"),
    (_risk(), 90, "feature/x"),
])
def test_high_stakes_the_more_cautious_agent_wins_either_way(risk, blast, branch):
    b = {"user_impact_pct": blast}
    # RL is the cautious one
    d = arbiter.arbitrate(_agent("BLOCK_BUILD"), _agent("PASS"), risk, b, branch, "dev")
    assert (d["winner"], d["agent_action"], d["rule"]) == ("RL", "BLOCK_BUILD", "cautious-wins")
    # the LLM is the cautious one: the RL agent must not talk it down
    d = arbiter.arbitrate(_agent("PASS"), _agent("BLOCK_BUILD"), risk, b, branch, "dev")
    assert (d["winner"], d["agent_action"], d["rule"]) == ("LLM", "BLOCK_BUILD", "cautious-wins")
    assert "Agents' verdict: BLOCK_BUILD." in d["transcript"][2]["argument"]


def test_ordinary_push_the_llm_decides_either_way():
    risk, blast = _risk(severity="high"), {"user_impact_pct": 40}
    lighter = arbiter.arbitrate(_agent("ALERT_TEAM"), _agent("SUGGEST_FIX"), risk, blast, "feature/x", "dev")
    assert (lighter["winner"], lighter["agent_action"], lighter["rule"]) == ("LLM", "SUGGEST_FIX", "context-wins")
    assert "lighter than" in lighter["transcript"][2]["argument"]
    stricter = arbiter.arbitrate(_agent("PASS"), _agent("ALERT_TEAM"), risk, blast, "feature/x", "dev")
    assert (stricter["winner"], stricter["agent_action"]) == ("LLM", "ALERT_TEAM")
    assert "stricter than" in stricter["transcript"][2]["argument"]


def test_substring_branch_names_are_not_production():
    d = arbiter.arbitrate(_agent("BLOCK_BUILD"), _agent("PASS"), _risk(),
                          {"user_impact_pct": 10}, "feature/maintenance", "dev")
    assert d["winner"] == "LLM"          # ordinary push, not "main"


def test_every_agent_action_has_a_caution_level():
    for action in set(rl_agent.ACTIONS) | set(llm_agent.ACTIONS) | {"NEGOTIATE_WINDOW"}:
        assert action in arbiter.CAUTION
    # no two actions one agent can take share a level
    for actions in (rl_agent.ACTIONS, llm_agent.ACTIONS):
        levels = [arbiter.CAUTION[a] for a in actions]
        assert len(levels) == len(set(levels))


# --------------------------------------------------------- final decision

def _window(mode, action, hours, reasoning="window says so") -> dict:
    return {"mode": mode, "action": action, "hours_available": hours, "reasoning": reasoning}


@pytest.mark.parametrize("agent,window,risk,expected,source", [
    # a secret always blocks
    ("PASS", _window("comfortable", "PASS", 20), _risk(secrets=True), "BLOCK_BUILD", "safety"),
    ("PASS", _window("tight", "AUTO_FIX", 0.2), _risk(secrets=True), "BLOCK_BUILD", "safety"),
    # tight deadline
    ("SUGGEST_FIX", _window("tight", "BLOCK_BUILD", 0.5), _risk(), "BLOCK_BUILD", "window"),
    ("BLOCK_BUILD", _window("tight", "PASS", 0.5), _risk(severity="critical", score=30), "BLOCK_BUILD", "agents"),
    ("BLOCK_BUILD", _window("tight", "AUTO_FIX", 0.25), _risk(severity="critical"), "BLOCK_BUILD", "agents"),
    ("BLOCK_BUILD", _window("tight", "AUTO_FIX", 0.25), _risk(severity="high"), "AUTO_FIX", "window"),
    ("SUGGEST_FIX", _window("tight", "AUTO_FIX", 0.25), _risk(severity="high"), "AUTO_FIX", "window"),
    ("ALERT_TEAM", _window("tight", "PASS", 1.0), _risk(severity="medium", score=30), "ALERT_TEAM", "agents"),
    ("PASS", _window("tight", "ALERT_TEAM", 1.0), _risk(score=65), "ALERT_TEAM", "window"),
    ("PASS", _window("tight", "PASS", 1.0), _risk(severity="low", score=5), "PASS", "window"),
    # comfortable deadline
    ("BLOCK_BUILD", _window("comfortable", "STAGED_DEPLOY", 20), _risk(), "BLOCK_BUILD", "agents"),
    ("SUGGEST_FIX", _window("comfortable", "BLOCK_BUILD", 20), _risk(score=85), "BLOCK_BUILD", "window"),
    ("SUGGEST_FIX", _window("comfortable", "STAGED_DEPLOY", 16), _risk(), "STAGED_DEPLOY", "window"),
    ("ALERT_TEAM", _window("comfortable", "NEGOTIATE_WINDOW", 14), _risk(), "NEGOTIATE_WINDOW", "window"),
    ("ALERT_TEAM", _window("comfortable", "STAGED_DEPLOY", 16), _risk(severity="critical"), "ALERT_TEAM", "agents"),
    ("SUGGEST_FIX", _window("comfortable", "STAGED_DEPLOY", 12), _risk(), "SUGGEST_FIX", "agents"),
    ("SUGGEST_FIX", _window("comfortable", "PASS", 20), _risk(), "SUGGEST_FIX", "agents"),
])
def test_final_decision(agent, window, risk, expected, source):
    d = final_decision(agent, window, risk)
    assert (d["action"], d["source"]) == (expected, source)
    assert d["reason"].strip() and d["reason"][0].isupper()
    assert _pick_final_action(agent, window, risk) == expected


def test_a_tight_deadline_never_waves_a_flagged_change_through():
    """The old rule let the deadline alone decide, so a critical finding with a
    low score shipped as PASS when the deadline was close."""
    for agent in ("BLOCK_BUILD", "QUARANTINE", "ALERT_TEAM", "SUGGEST_FIX"):
        d = final_decision(agent, _window("tight", "PASS", 0.5), _risk(severity="critical", score=30))
        assert d["action"] == agent


# ----------------------------------------------------------- the endpoint

def _post(client, code, *, branch="feature/x", author="dev", minutes=480, scenario_id=None) -> dict:
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    r = client.post("/api/analyze", json={
        "code": code, "author": author, "branch": branch,
        "push_time": now.isoformat(), "deadline": (now + timedelta(minutes=minutes)).isoformat(),
        "scenario_id": scenario_id,
    })
    r.raise_for_status()
    return r.json()


SQLI = "def get(user_id):\n    q = 'SELECT * FROM users WHERE id=' + str(user_id)\n    return cursor.execute(q)\n"
OBFUSCATED = "import base64\ndef run(p):\n    decoded = base64.b64decode(p)\n    " + "ex" + "ec(decoded)\n"


def test_response_explains_the_final_action():
    client = TestClient(app)
    tight = _post(client, SQLI, branch="hotfix/x", minutes=15)
    assert tight["final_action"] == "AUTO_FIX" and tight["final_source"] == "window"
    assert "15 minutes to the deadline" in tight["final_reason"]
    # the banner text can no longer contradict the action shown above it
    assert "BLOCK_BUILD" not in tight["final_reason"]
    assert tight["agent_action"] == tight["debate"]["agent_action"]
    assert tight["debate"]["final_action"] == tight["final_action"]

    roomy = _post(client, SQLI + "# lodash==4.17.19\n", minutes=16 * 60)
    assert roomy["final_action"] == "STAGED_DEPLOY" and roomy["final_source"] == "window"
    assert "16 hours before the deadline" in roomy["final_reason"]


def test_a_tight_deadline_does_not_pass_obfuscated_execution():
    client = TestClient(app)
    r = _post(client, OBFUSCATED, branch="hotfix/x", minutes=20)
    assert r["risk"]["severity"] == "critical"
    assert r["final_action"] == "BLOCK_BUILD"


def test_rl_decision_can_be_inspected():
    client = TestClient(app)
    r = _post(client, SQLI)["rl"]
    assert set(r["q_values"]) == set(rl_agent.ACTIONS)
    assert r["state"]["key"].count(",") == 5
    assert set(r["state"]["features"]) == {"risk", "severity", "blast", "secrets", "blame", "branch"}
    assert r["prior"]["action"] in rl_agent.ACTIONS and r["prior"]["source"] in {"seed", "rule"}
    assert r["policy"]["source"] == "prior" and r["model"] == "rl/rules-prior@v3"
    assert r["row_visits"] == 1 and r["visits"] == 1


def test_repeated_visits_are_counted_and_change_nothing_by_themselves():
    risk = {"risk_score": 64, "severity": "high", "exposed_secrets": False}
    blast, blame = {"user_impact_pct": 40}, {"weight": 0}
    first = rl_agent.decide(risk, blast, blame, branch="feature/x")
    second = rl_agent.decide(risk, blast, blame, branch="feature/x")
    assert (first["row_visits"], second["row_visits"]) == (1, 2)
    assert second["action"] == first["action"]
    assert second["q_values"] == first["q_values"]         # no automatic reward, so no drift
    # an author with history lands in a different state
    third = rl_agent.decide(risk, blast, {"weight": 12}, branch="feature/x")
    assert third["row_visits"] == 1 and third["state"]["key"] != first["state"]["key"]


def test_rl_table_endpoint_and_reset():
    client = TestClient(app)
    for i in range(3):                     # three authors with no history: one state
        _post(client, SQLI, author=f"dev{i}")
    table = client.get("/api/rl/table").json()
    assert table["visits"] == 3 and table["rows_seen"] == 1
    row = table["rows"][0]
    assert row["visits"] == 3 and row["best"] in rl_agent.ACTIONS
    assert table["state_space"] == 1152
    cleared = client.post("/api/rl/reset").json()
    assert cleared["visits"] == 0 and cleared["rows_seen"] == 0
    assert not rl_agent.Q_TABLE_PATH.exists()


def test_row_visits_survive_a_restart():
    client = TestClient(app)
    for i in range(10):                    # the table is saved every 10 visits
        _post(client, SQLI, author=f"dev{i}")
    rl_agent.reset()
    assert _post(client, SQLI, author="dev10")["rl"]["row_visits"] == 11


# ------------------------------------------- training, deploying, verdicts

def test_the_rl_environment_is_described():
    env = TestClient(app).get("/api/rl/env").json()
    assert env["states"] == 1152 and env["actions"] == rl_agent.ACTIONS and env["horizon"] == 10
    assert [f["name"] for f in env["features"]] == [
        "Risk score", "Severity", "Blast radius", "Secret", "Author history", "Branch"]
    assert env["defaults"]["algorithm"] == "q_learning" and "double_q" in env["algorithms"]
    assert env["limits"]["gamma"] == [0.0, 0.99]
    assert {s["kind"] for s in env["sweeps"]} >= {"gamma", "algorithm", "init"}
    ref = env["references"]
    assert ref["ceiling"] >= ref["optimal"]["reward_per_push"] > ref["rules"]["reward_per_push"]
    assert env["policy"]["source"] == "prior"
    assert env["model"]["incident_by_severity"] == [1.0, 3.0, 7.0, 16.0]


def test_training_is_a_sandbox_until_it_is_deployed():
    client = TestClient(app)
    first = _post(client, SQLI, author="dev_a")["rl"]       # a new author each time: same state
    before = client.get("/api/rl/table").json()
    out = client.post("/api/rl/train", json={"episodes": 12000, "seed": 3}).json()
    assert client.get("/api/rl/table").json() == before          # nothing live has changed
    assert client.get("/api/health").json()["rl_policy"] == "prior"

    assert out["episodes"] == 12000 and len(out["curve"]) == 41
    assert out["final"]["reward_per_push"] > out["references"]["rules"]["reward_per_push"]
    assert out["final"]["reward_per_push"] <= out["references"]["ceiling"]
    assert out["policy"]["rows"] and out["changes"] and out["run_id"]

    deployed = client.post("/api/rl/deploy", json={"run_id": out["run_id"]}).json()
    assert deployed["policy"]["source"] == "trained" and deployed["policy"]["episodes"] == 12000
    assert deployed["table"]["policy"]["run_id"] == out["run_id"]
    assert client.get("/api/health").json()["rl_policy"] == "trained"
    assert client.get("/api/rl/env").json()["policy"]["source"] == "trained"

    # the same push is now judged by the learned table (or by the rules where it has no evidence)
    again = _post(client, SQLI, author="dev_b")["rl"]
    assert again["state"]["key"] == first["state"]["key"]
    assert again["policy"]["source"] in {"trained", "prior"}
    if again["policy"]["source"] == "trained":
        assert again["model"] == "rl/q_learning@v3" and again["samples"]

    assert client.post("/api/rl/undeploy").json()["policy"]["source"] == "prior"
    assert _post(client, SQLI, author="dev_c")["rl"]["action"] == first["action"]


def test_training_request_is_cleaned_and_can_skip_the_detail():
    client = TestClient(app)
    out = client.post("/api/rl/train", json={
        "episodes": "lots", "algorithm": "nope", "gamma": 12, "detail": False, "seed": 1,
    }).json()
    assert out["params"]["algorithm"] == "q_learning" and out["params"]["gamma"] == 0.99
    assert out["params"]["episodes"] == 60000 and "policy" not in out
    assert client.post("/api/rl/train", json={"episodes": 200}).status_code == 200
    assert client.post("/api/rl/train").json()["episodes"] == 60000      # an empty body trains with the defaults


def test_deploying_an_unknown_run_is_refused():
    client = TestClient(app)
    r = client.post("/api/rl/deploy", json={"run_id": "does-not-exist"})
    assert r.status_code == 409 and "Train again" in r.json()["detail"]
    assert client.post("/api/rl/deploy").status_code == 409
    assert client.get("/api/health").json()["rl_policy"] == "prior"


def test_a_verdict_changes_the_next_decision():
    client = TestClient(app)
    rl = _post(client, SQLI, author="dev_a")["rl"]
    body = {"state": rl["state"]["key"], "action": rl["action"], "prior": rl["prior"]["action"],
            "verdict": "too_strict"}
    replies = [client.post("/api/rl/feedback", json=body).json() for _ in range(3)]
    assert all(r["applied"] for r in replies)
    assert [r["changed"] for r in replies] == [False, False, True]
    after = _post(client, SQLI, author="dev_b")["rl"]
    assert after["action"] == replies[-1]["after"] != rl["action"]
    assert after["verdicts"] == 3 and after["learned_override"]
    table = client.get("/api/rl/table").json()
    assert table["feedback"] == 3 and table["rows"][0]["verdicts"] == 3 and table["rows_changed"] == 1

    assert client.post("/api/rl/feedback", json={**body, "verdict": "shrug"}).status_code == 422
    assert client.post("/api/rl/feedback", json={**body, "state": "1,2"}).status_code == 422
    assert client.post("/api/rl/feedback", json={}).status_code == 422
    # forgetting everything brings the rules back
    client.post("/api/rl/reset")
    assert _post(client, SQLI, author="dev_c")["rl"]["action"] == rl["action"]


def test_experiments_run_one_arm_or_all():
    client = TestClient(app)
    arm = client.post("/api/rl/experiment", json={
        "kind": "gamma", "arm": 0, "seeds": 1, "params": {"episodes": 400}}).json()
    assert arm["label"].startswith("0") and arm["set"] == {"gamma": 0.0} and arm["seeds"] == 1
    assert len(arm["curve"]) == 21
    whole = client.post("/api/rl/experiment", json={
        "kind": "init", "seeds": 1, "params": {"episodes": 300}}).json()
    assert whole["kind"] == "init" and len(whole["arms"]) == 3 and whole["base"]["episodes"] == 300
    # an experiment trains many agents, so each one is kept short
    capped = client.post("/api/rl/experiment", json={
        "kind": "evidence", "arm": 0, "seeds": 9, "params": {"episodes": 10**9}}).json()
    assert capped["seeds"] == 3
    assert client.post("/api/rl/experiment", json={"kind": "zzz"}).status_code == 422
    assert client.post("/api/rl/experiment", json={"kind": "gamma", "arm": 99}).status_code == 422
    assert client.post("/api/rl/experiment", json={"kind": "gamma", "arm": "x"}).status_code == 422


# ------------------------------------------------------------- seed data

def test_seeded_history_gives_the_documented_weights():
    blame_intel.seed(config.BLAME_PATH)
    titles = {e["author"]: e["vuln_type"] for e in blame_intel.seed_entries()}
    aws = blame_intel.lookup(config.BLAME_PATH, "junior_dev", "AWS access key committed")
    assert (aws["occurrences"], aws["weight"]) == (3, 12)
    dyn = blame_intel.lookup(config.BLAME_PATH, "dev_team", titles["dev_team"])
    assert dyn["weight"] in (4, 8)         # one or two matching incidents in the window
    senior = blame_intel.lookup(config.BLAME_PATH, "senior_dev", "String-concatenated SQL query")
    assert senior["weight"] == 0 and senior["history"]        # old incidents: shown, not counted
    assert {a["author"] for a in blame_intel.all_authors(config.BLAME_PATH)} >= {"junior_dev", "dev_team"}


def test_seed_dates_are_relative_to_now():
    now = datetime(2030, 6, 1)
    entries = blame_intel.seed_entries(now)
    stamps = [datetime.fromisoformat(e["ts"]) for e in entries]
    assert stamps == sorted(stamps) and max(stamps) < now
    assert all(e["seed"] for e in entries)


def test_demo_reset_restores_first_run_state():
    client = TestClient(app)
    for _ in range(3):
        _post(client, SQLI, author="someone_new")
    assert client.get("/api/history").json()["entries"]
    body = client.post("/api/demo/reset").json()
    assert body["ok"] and body["debt"]["score"] == DEBT_START
    assert client.get("/api/history").json()["entries"] == []
    assert client.get("/api/rl/table").json()["visits"] == 0
    assert body["rl"]["policy"]["source"] == "prior"
    authors = {a["author"] for a in client.get("/api/blame").json()["authors"]}
    assert "junior_dev" in authors and "someone_new" not in authors


# -------------------------------------------------------- LLM simulator

def test_simulator_blocks_critical_findings_unless_scripted():
    risk = {"risk_score": 64, "exposed_secrets": False, "severity": "critical",
            "vuln_type": "dynamic execution", "vulnerabilities": []}
    blast = {"user_impact_pct": 100}
    plain = llm_agent._simulate(risk, blast, {}, {}, "hotfix/x", "dev_team", OBFUSCATED)
    assert plain["action"] == "BLOCK_BUILD"
    scripted = llm_agent._simulate(risk, blast, {}, {}, "hotfix/x", "dev_team", OBFUSCATED, scripted=True)
    assert scripted["action"] == "PASS"


def test_llm_result_says_who_answered_and_why():
    client = TestClient(app)
    off = _post(client, SQLI)["llm"]
    assert off["model"] == llm_agent.SIMULATOR and "simulator" in off["note"]
    assert off["read_code"] is False
    s3 = _post(client, OBFUSCATED, branch="hotfix/data-utils", scenario_id=llm_agent.SCRIPTED_SCENARIO_ID)["llm"]
    assert s3["model"] == llm_agent.SCRIPTED and "Scripted" in s3["note"]
    assert s3["action"] == "PASS"
    # the same code outside the scripted scenario is not waved through
    assert _post(client, OBFUSCATED, branch="hotfix/data-utils")["llm"]["action"] == "BLOCK_BUILD"


def test_code_excerpt_is_capped(monkeypatch):
    monkeypatch.setattr(config, "LLM_CODE_MAX_CHARS", 50)
    risk = {"risk_score": 0, "exposed_secrets": False, "severity": "low", "vulnerabilities": []}
    blast = {"user_impact_pct": 0, "affected_services": [], "recovery_minutes": 0}
    prompt = llm_agent._build_user_prompt(risk, blast, {}, {}, "main", "dev", "x" * 500)
    assert "x" * 50 in prompt and "x" * 51 not in prompt
    assert "truncated: first 50 of 500 characters" in prompt
    assert "SOURCE CODE" not in llm_agent._build_user_prompt(risk, blast, {}, {}, "main", "dev", None)


# ------------------------------------------- request shapes Claude accepts

class _Usage:
    input_tokens, output_tokens, iterations = 11, 7, None


class _Reply:
    stop_reason, model, usage = "end_turn", "claude-test", _Usage()

    def __init__(self, text):
        self.content = [type("Block", (), {"type": "text", "text": text})()]


def _fake_client(calls: list, reject: set, text='{"action":"PASS","reasoning":"ok","confidence":0.9}'):
    import anthropic
    import httpx

    def bad_request():
        resp = httpx.Response(400, request=httpx.Request("POST", "https://api.anthropic.com/v1/messages"))
        return anthropic.BadRequestError("unsupported parameter", response=resp, body=None)

    class Messages:
        def __init__(self, beta):
            self.beta = beta

        async def create(self, **kw):
            if self.beta:
                shape = "fallback+structured"
            elif "output_config" not in kw:
                shape = "plain"
            else:
                shape = "structured+effort" if "effort" in kw["output_config"] else "structured"
            calls.append((shape, kw))
            if shape in reject:
                raise bad_request()
            return _Reply(text)

    class Client:
        def __init__(self, **_):
            self.messages = Messages(False)
            self.beta = type("Beta", (), {"messages": Messages(True)})()

        async def __aenter__(self):
            return self

        async def __aexit__(self, *exc):
            return False

    return Client


@pytest.fixture
def fresh_variant(monkeypatch):
    monkeypatch.setattr(llm_agent, "_variant_start", 0)


async def _ask():
    return await llm_agent.ask_json("system", "user", llm_agent._DECISION_SCHEMA)


@pytest.mark.anyio
async def test_richest_request_shape_is_used_when_accepted(monkeypatch, fresh_variant):
    import anthropic
    calls: list = []
    monkeypatch.setattr(anthropic, "AsyncAnthropic", _fake_client(calls, set()))
    out = await _ask()
    assert [c[0] for c in calls] == ["fallback+structured"]
    assert out["data"]["action"] == "PASS" and out["variant"] == "fallback+structured"
    kw = calls[0][1]
    assert kw["betas"] == [llm_agent._FALLBACK_BETA] and kw["fallbacks"] == "default"
    assert kw["output_config"]["format"]["type"] == "json_schema"


@pytest.mark.anyio
async def test_falls_back_to_simpler_shapes_and_remembers(monkeypatch, fresh_variant):
    import anthropic
    calls: list = []
    wrapped = 'Here you go:\n```json\n{"action":"SUGGEST_FIX","reasoning":"r","confidence":0.5}\n```'
    monkeypatch.setattr(
        anthropic, "AsyncAnthropic",
        _fake_client(calls, {"fallback+structured", "structured+effort", "structured"}, text=wrapped),
    )
    out = await _ask()
    assert [c[0] for c in calls] == ["fallback+structured", "structured+effort", "structured", "plain"]
    assert out["data"]["action"] == "SUGGEST_FIX" and out["variant"] == "plain"
    assert "single JSON object" in calls[-1][1]["system"]
    # the next call goes straight to the shape that worked
    calls.clear()
    await _ask()
    assert [c[0] for c in calls] == ["plain"]


@pytest.mark.anyio
async def test_all_shapes_rejected_raises_and_decide_simulates(monkeypatch, fresh_variant):
    import anthropic
    calls: list = []
    monkeypatch.setattr(anthropic, "AsyncAnthropic", _fake_client(calls, set(llm_agent._VARIANTS)))
    with pytest.raises(anthropic.BadRequestError):
        await _ask()
    monkeypatch.setattr(config, "LLM_ENABLED", True)
    risk = {"risk_score": 0, "exposed_secrets": False, "severity": "low", "vulnerabilities": []}
    blast = {"user_impact_pct": 0, "affected_services": [], "recovery_minutes": 0}
    d = await llm_agent.decide(risk, blast, {}, {}, "feature/x", "dev", "x = 1\n")
    assert d["model"] == llm_agent.SIMULATOR
    assert "rejected the request" in d["note"]


@pytest.mark.anyio
async def test_live_answer_is_labelled_and_reads_code(monkeypatch, fresh_variant):
    import anthropic
    calls: list = []
    monkeypatch.setattr(anthropic, "AsyncAnthropic", _fake_client(calls, set()))
    monkeypatch.setattr(config, "LLM_ENABLED", True)
    risk = {"risk_score": 0, "exposed_secrets": False, "severity": "low", "vulnerabilities": []}
    blast = {"user_impact_pct": 0, "affected_services": [], "recovery_minutes": 0}
    d = await llm_agent.decide(risk, blast, {}, {}, "feature/x", "dev", "secret_marker = 1\n")
    assert d["model"] == "anthropic/claude-test" and d["note"] is None and d["read_code"] is True
    assert "secret_marker = 1" in calls[0][1]["messages"][0]["content"]
    # demo scenarios can be pinned to the simulator
    monkeypatch.setattr(config, "SCENARIO_LLM", "simulate")
    calls.clear()
    d = await llm_agent.decide(risk, blast, {}, {}, "feature/x", "dev", "x = 1\n", scenario_id="s2-sql-injection")
    assert d["model"] == llm_agent.SIMULATOR and not calls
    # ...and turning code off keeps it out of the request
    monkeypatch.setattr(config, "SCENARIO_LLM", "live")
    monkeypatch.setattr(config, "LLM_SEND_CODE", False)
    d = await llm_agent.decide(risk, blast, {}, {}, "feature/x", "dev", "secret_marker = 1\n")
    assert d["read_code"] is False
    assert "secret_marker" not in calls[-1][1]["messages"][0]["content"]


@pytest.fixture
def anyio_backend():
    return "asyncio"


@pytest.mark.anyio
async def test_without_the_fallback_beta_the_effort_setting_is_kept(monkeypatch, fresh_variant):
    """An account without the beta must not silently run at the model's default
    effort: the second shape drops only the fallback."""
    import anthropic
    calls: list = []
    monkeypatch.setattr(anthropic, "AsyncAnthropic", _fake_client(calls, {"fallback+structured"}))
    out = await _ask()
    assert [c[0] for c in calls] == ["fallback+structured", "structured+effort"]
    assert out["variant"] == "structured+effort"
    kw = calls[-1][1]
    assert kw["output_config"]["effort"] == config.LLM_EFFORT
    assert "fallbacks" not in kw and "betas" not in kw


# ------------------------------------------- when Claude cannot be reached

_RISK = {"risk_score": 0, "exposed_secrets": False, "severity": "low", "vulnerabilities": []}
_BLAST = {"user_impact_pct": 0, "affected_services": [], "recovery_minutes": 0}


async def _llm_decide():
    return await llm_agent.decide(_RISK, _BLAST, {"weight": 0}, {}, "feature/x", "dev", "x = 1\n")


def _failing_claude(monkeypatch, make_error, calls: list):
    async def call(*_a, **_k):
        calls.append(1)
        raise make_error()
    monkeypatch.setattr(llm_agent, "call_claude", call)
    monkeypatch.setattr(config, "LLM_ENABLED", True)


def _error_named(name: str):
    return type(name, (Exception,), {})("boom")


@pytest.mark.anyio
@pytest.mark.parametrize("name,words", [
    ("APIConnectionError", "could not be reached"),
    ("AuthenticationError", "key was rejected"),
    ("NotFoundError", "cannot use the model"),
    ("RateLimitError", "rate limit"),
])
async def test_after_a_failure_that_will_repeat_claude_is_not_asked_again_for_a_while(monkeypatch, name, words):
    calls: list = []
    _failing_claude(monkeypatch, lambda: _error_named(name), calls)
    first = await _llm_decide()
    assert first["model"] == llm_agent.SIMULATOR and words in first["note"]
    second = await _llm_decide()
    third = await _llm_decide()
    assert len(calls) == 1                                  # no second wait for the same failure
    assert second["model"] == third["model"] == llm_agent.SIMULATOR
    assert words in second["note"] and "tried again in" in second["note"]
    assert second["time_ms"] < 500


@pytest.mark.anyio
async def test_claude_is_asked_again_once_the_pause_is_over(monkeypatch):
    calls: list = []
    _failing_claude(monkeypatch, lambda: _error_named("APIConnectionError"), calls)
    await _llm_decide()
    assert llm_agent._paused_until > 0
    monkeypatch.setattr(llm_agent, "_paused_until", 0.0)    # the pause has run out

    async def working(*_a, **_k):
        calls.append(1)
        return {"decision": {"action": "PASS", "reasoning": "fine", "confidence": 0.9}, "served_by": "claude-opus-5-5"}
    monkeypatch.setattr(llm_agent, "call_claude", working)
    out = await _llm_decide()
    assert len(calls) == 2 and out["model"] == "anthropic/claude-opus-5-5" and out["note"] is None


@pytest.mark.anyio
async def test_one_slow_answer_is_not_an_outage_but_two_in_a_row_are(monkeypatch):
    calls: list = []
    _failing_claude(monkeypatch, lambda: asyncio.TimeoutError(), calls)
    await _llm_decide()
    assert llm_agent._paused_until == 0.0                   # still trying
    await _llm_decide()
    assert len(calls) == 2 and llm_agent._paused_until > 0  # now pausing
    await _llm_decide()
    assert len(calls) == 2


@pytest.mark.anyio
async def test_a_failure_about_one_request_does_not_pause_the_next(monkeypatch):
    calls: list = []
    _failing_claude(monkeypatch, lambda: llm_agent.LLMUnavailable("bad_json", "x"), calls)
    await _llm_decide()
    await _llm_decide()
    assert len(calls) == 2 and llm_agent._paused_until == 0.0
