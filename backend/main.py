"""MindMirror FastAPI server."""
from __future__ import annotations

import asyncio
import json
import logging
import threading
import time
import uuid
from datetime import datetime, timedelta
from pathlib import Path

from fastapi import Body, FastAPI, Header, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from . import config
from .engines import (
    arbiter,
    ast_parser,
    blame_intel,
    blast_radius,
    debt_tracker,
    deploy_window,
    github as github_engine,
    github_visualize,
    llm_agent,
    risk_engine,
    rl_agent,
    rl_env,
    rl_train,
    rollback,
    sarif_ingest,
)
from .schemas import (
    AIExploitationRequest,
    AnalyzeRequest,
    GithubAnalyzeCommitRequest,
    GithubAutofixPRRequest,
    GithubPollRequest,
    HistoryEntry,
    SarifAnalyzeRequest,
)
from .engines.clock import utcnow
from .engines.source_text import normalize_source

log = logging.getLogger("mindmirror.api")

app = FastAPI(title="MindMirror", version="1.0.0", description="Autonomous CI/CD decision engine")

_wildcard = config.ALLOWED_ORIGINS == ["*"]
app.add_middleware(
    CORSMiddleware,
    allow_origins=config.ALLOWED_ORIGINS,
    # CORS spec forbids credentials with a wildcard origin; only enable them
    # when we've enumerated specific origins (the dev case).
    allow_credentials=not _wildcard,
    allow_methods=["*"],
    allow_headers=["*"],
)


DEBT_START = 28

# history.json is read and written from both the event loop and the worker
# threads FastAPI uses for plain `def` endpoints.
_HISTORY_LOCK = threading.RLock()


def _ensure_data_seeded() -> None:
    """Create the runtime state files a fresh clone doesn't have yet. Files
    that already exist are left alone."""
    if not config.HISTORY_PATH.exists():
        config.HISTORY_PATH.write_text('{"entries": []}', encoding="utf-8")
    if not config.BLAME_PATH.exists():
        blame_intel.seed(config.BLAME_PATH)
    if not config.DEBT_PATH.exists():
        debt_tracker.reset(config.DEBT_PATH, to=DEBT_START)


_ensure_data_seeded()


def _load_scenarios() -> list[dict]:
    if not config.SCENARIOS_PATH.exists():
        return []
    return json.loads(config.SCENARIOS_PATH.read_text(encoding="utf-8")).get("scenarios", [])


def _load_history() -> list[dict]:
    with _HISTORY_LOCK:
        if not config.HISTORY_PATH.exists():
            return []
        try:
            return json.loads(config.HISTORY_PATH.read_text(encoding="utf-8")).get("entries", [])
        except Exception:
            return []


def _save_history(entries: list[dict]) -> None:
    with _HISTORY_LOCK:
        config.HISTORY_PATH.write_text(
            json.dumps({"entries": entries[-100:]}, indent=2), encoding="utf-8"
        )


def _append_history(entry: dict) -> None:
    with _HISTORY_LOCK:
        entries = _load_history()
        entries.append(entry)
        _save_history(entries)


# A staged rollout needs this much room before the deadline to be worth offering.
STAGED_ROLLOUT_MIN_HOURS = 14


def _time_left(hours: float) -> str:
    if hours < 1:
        minutes = max(0, round(hours * 60))
        return f"{minutes} minute{'' if minutes == 1 else 's'}"
    value = f"{hours:.1f}".rstrip("0").rstrip(".")
    return f"{value} hour{'' if value == '1' else 's'}"


def final_decision(agent_action: str, window: dict, risk: dict) -> dict:
    """Reconcile the agents' verdict with the deployment window.

    Returns {"action", "source", "reason"}: what finally happens, which part of
    the system decided it ("safety", "window" or "agents"), and why in plain
    words. Rules, first match wins:

    1. A secret is exposed → BLOCK, always.
    2. Tight deadline (under 2 hours):
       a. the window blocks → BLOCK;
       b. the agents block a critical finding → BLOCK (no deadline excuses it);
       c. the window found a mechanical one-line fix → AUTO_FIX, even over an
          agents' block, because applying the fix removes the risk;
       d. otherwise the stricter of the window's action and the agents' verdict.
    3. Comfortable deadline:
       a. the agents block, or the window blocks → BLOCK;
       b. 14+ hours left, the window offers a staged rollout and the finding
          is not critical → ship through the window;
       c. otherwise the agents' verdict.
    """
    win_action = window["action"]
    hours = float(window.get("hours_available", 0) or 0)
    left = _time_left(hours)
    score = risk["risk_score"]

    def out(action: str, source: str, reason: str) -> dict:
        return {"action": action, "source": source, "reason": reason}

    if risk["exposed_secrets"]:
        return out(
            "BLOCK_BUILD", "safety",
            "A secret is exposed in this code, so the build is blocked whatever "
            "the agents or the deadline say. Rotate the secret before retrying.",
        )

    if window["mode"] == "tight":
        if win_action == "BLOCK_BUILD":
            return out("BLOCK_BUILD", "window", f"Only {left} to the deadline. {window['reasoning']}")
        if agent_action == "BLOCK_BUILD" and risk["severity"] == "critical":
            return out(
                "BLOCK_BUILD", "agents",
                f"The agents block this critical finding. With {left} to the deadline "
                "there is no time to verify a fix, so it does not ship.",
            )
        if win_action == "AUTO_FIX":
            reason = (
                f"Only {left} to the deadline and the fix is a known one-line change, "
                "so it is applied automatically and the push goes ahead."
            )
            if agent_action == "BLOCK_BUILD":
                reason += " Applying the fix removes the risk the agents wanted to block."
            return out("AUTO_FIX", "window", reason)
        if arbiter.caution(agent_action) > arbiter.caution(win_action):
            return out(
                agent_action, "agents",
                f"Only {left} to the deadline. The deadline rule alone would allow {win_action}, "
                f"but the agents' verdict ({agent_action}) is stricter, so it stands.",
            )
        return out(win_action, "window", f"Only {left} to the deadline. {window['reasoning']}")

    if agent_action == "BLOCK_BUILD":
        return out(
            "BLOCK_BUILD", "agents",
            "The agents' verdict is to block. A deployment window is never offered "
            "for a change the agents block.",
        )
    if win_action == "BLOCK_BUILD":
        return out(
            "BLOCK_BUILD", "window",
            f"Risk score {score}/100 is too high to schedule a release, so the build is blocked.",
        )
    if (
        win_action in {"STAGED_DEPLOY", "NEGOTIATE_WINDOW"}
        and hours >= STAGED_ROLLOUT_MIN_HOURS
        and risk["severity"] != "critical"
    ):
        reason = f"There are {left} before the deadline. {window['reasoning']}"
        if agent_action != "PASS":
            reason += f" The agents' verdict ({agent_action}) stays attached as a recommendation."
        return out(win_action, "window", reason)

    reason = "The agents' verdict stands."
    if win_action in {"STAGED_DEPLOY", "NEGOTIATE_WINDOW"}:
        if risk["severity"] == "critical":
            reason += " A staged rollout is not offered for a critical finding."
        else:
            reason += (
                f" With {left} to the deadline there is not enough buffer "
                f"({STAGED_ROLLOUT_MIN_HOURS} hours) for a staged rollout."
            )
    return out(agent_action, "agents", reason)


def _pick_final_action(agent_action: str, window: dict, risk: dict) -> str:
    """The final action alone (see `final_decision`)."""
    return final_decision(agent_action, window, risk)["action"]


@app.get("/api/health")
def health() -> dict:
    return {
        "status": "ok",
        "llm_enabled": config.LLM_ENABLED,
        "llm_provider": f"anthropic/{config.LLM_MODEL}" if config.LLM_ENABLED else "simulation",
        "llm_reads_code": config.LLM_ENABLED and config.LLM_SEND_CODE,
        "scenario_llm": config.SCENARIO_LLM,
        "github_enabled": config.GITHUB_ENABLED,
        "rl_policy": rl_agent.policy_info()["source"],
        "time": utcnow().isoformat() + "Z",
    }


@app.get("/api/scenarios")
def list_scenarios() -> dict:
    return {"scenarios": _load_scenarios()}


@app.get("/api/debt")
def get_debt() -> dict:
    return debt_tracker.read(config.DEBT_PATH)


@app.post("/api/debt/reset")
def reset_debt(body: dict = Body(default={})) -> dict:
    to = DEBT_START
    try:
        to = int(body.get("to", DEBT_START))
    except (TypeError, ValueError):
        pass
    to = max(0, min(100, to))
    return debt_tracker.reset(config.DEBT_PATH, to=to)


@app.post("/api/demo/reset")
def reset_demo() -> dict:
    """Put every piece of runtime state back to its first-run value: empty
    decision history, risk debt at its starting score, the demo author
    history, and an RL agent with no trained policy and no verdicts."""
    _save_history([])
    blame_intel.seed(config.BLAME_PATH)
    debt = debt_tracker.reset(config.DEBT_PATH, to=DEBT_START)
    rl_agent.forget()
    return {
        "ok": True,
        "debt": debt,
        "authors": blame_intel.all_authors(config.BLAME_PATH),
        "rl": rl_agent.snapshot(limit=0),
    }


@app.get("/api/rl/table")
def rl_table(limit: int = 60) -> dict:
    """What the live RL agent holds: the states it has met, and its policy."""
    return rl_agent.snapshot(limit=max(0, min(500, limit)))


@app.post("/api/rl/reset")
def rl_reset() -> dict:
    """Back to the hand-written rules: no trained policy, no verdicts."""
    rl_agent.forget()
    return rl_agent.snapshot(limit=0)


@app.get("/api/rl/env")
def rl_environment() -> dict:
    """The simulated release gate the agent is trained in, its exact
    reference values, and the settings a training run accepts."""
    return {
        **rl_env.describe(),
        "references": _rl_references(),
        "defaults": rl_train.DEFAULTS,
        "limits": {k: list(v) for k, v in rl_train.LIMITS.items()},
        "algorithms": rl_train.ALGORITHMS,
        "inits": rl_train.INITS,
        "sweeps": rl_train.describe_sweeps(),
        "policy": rl_agent.policy_info(),
    }


_RL_REFERENCES: dict | None = None


def _rl_references() -> dict:
    global _RL_REFERENCES
    if _RL_REFERENCES is None:
        _RL_REFERENCES = rl_train.references(gamma=rl_train.DEFAULTS["gamma"])
    return _RL_REFERENCES


# Training is CPU-bound and takes seconds. One run at a time keeps a burst of
# requests from occupying every core; the others wait their turn briefly.
_RL_TRAINING = threading.Lock()


def _training_slot() -> None:
    if not _RL_TRAINING.acquire(timeout=45):
        raise HTTPException(
            status_code=429,
            detail="Another training run is still in progress on this server. Try again in a moment.",
        )


@app.post("/api/rl/train")
def rl_train_run(body: dict = Body(default={})) -> dict:
    """Train an agent in the simulated gate and return its learning curve.
    A sandbox: the live agent changes only when the run is deployed."""
    _training_slot()
    try:
        run = rl_train.train(body, detail=body.get("detail", True) is not False)
    finally:
        _RL_TRAINING.release()
    rl_train.remember(run)
    return run.report


@app.post("/api/rl/deploy")
def rl_deploy(body: dict = Body(default={})) -> dict:
    """Make a finished training run the live agent's policy."""
    run = rl_train.recall(str(body.get("run_id", "")))
    if run is None:
        raise HTTPException(
            status_code=409,
            detail="That training run is no longer in memory (the server restarted, or it is too old). "
                   "Train again, then deploy.",
        )
    return {"policy": rl_train.deploy(run), "table": rl_agent.snapshot(limit=0)}


@app.post("/api/rl/undeploy")
def rl_undeploy() -> dict:
    """Go back to the hand-written rules; verdicts from people are kept."""
    return {"policy": rl_agent.undeploy(), "table": rl_agent.snapshot(limit=0)}


@app.post("/api/rl/feedback")
def rl_feedback(body: dict = Body(default={})) -> dict:
    """A person's verdict on a decision the RL agent made."""
    try:
        return rl_agent.feedback(
            str(body.get("state", "")), str(body.get("action", "")),
            str(body.get("verdict", "")), prior=str(body.get("prior") or "") or None,
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=f"Cannot record that verdict: {exc}.") from exc


@app.post("/api/rl/experiment")
def rl_experiment(body: dict = Body(default={})) -> dict:
    """Vary one training setting and compare. With "arm" only that one value
    is trained, so a page can fill a chart in as the results arrive."""
    kind = str(body.get("kind", "gamma"))
    if kind not in rl_train.SWEEPS:
        raise HTTPException(status_code=422, detail=f"Unknown experiment '{kind}'.")
    params = body.get("params") if isinstance(body.get("params"), dict) else {}
    # An experiment trains many agents: keep each one short.
    params = {**params, "episodes": min(_as_int(params.get("episodes"), 30000), 60000)}
    seeds = max(1, min(3, _as_int(body.get("seeds"), 3)))
    whole = body.get("arm") is None
    arm = -1 if whole else _as_int(body.get("arm"), -1)
    if not whole and not 0 <= arm < len(rl_train.SWEEPS[kind]["arms"]):
        raise HTTPException(status_code=422, detail="That experiment has no such arm.")
    if whole:                                   # every arm in one request: shorter runs still
        params["episodes"] = min(params["episodes"], 20000)
    _training_slot()
    try:
        return rl_train.experiment(kind, params, seeds) if whole else rl_train.run_arm(kind, arm, params, seeds)
    finally:
        _RL_TRAINING.release()


def _as_int(value: object, default: int) -> int:
    try:
        return int(value)  # type: ignore[arg-type]
    except (TypeError, ValueError, OverflowError):
        return default


@app.get("/api/blame")
def get_blame() -> dict:
    return {"authors": blame_intel.all_authors(config.BLAME_PATH)}


@app.get("/api/history")
def get_history() -> dict:
    return {"entries": list(reversed(_load_history()))[:25]}


@app.post("/api/history/clear")
def clear_history() -> dict:
    _save_history([])
    return {"ok": True}


async def _decide(
    risk_result: "risk_engine.RiskResult",
    context_code: str,
    *,
    author: str,
    branch: str,
    push_time: datetime,
    deadline: datetime,
    t0: float,
    scenario_id: str | None = None,
    extra: dict | None = None,
) -> dict:
    """Run the post-scan decision pipeline shared by /api/analyze and
    /api/analyze/sarif. `risk_result` is the already-built RiskResult;
    `context_code` is the source (or a SARIF-synthesized context) that
    blast_radius / ast_parser / llm_agent need.
    """
    risk = risk_result.to_dict()

    # 1. parallel inputs (cheap — run sequentially)
    blast = blast_radius.calculate(context_code, risk["exposed_secrets"], risk["severity"])
    blame = blame_intel.lookup(config.BLAME_PATH, author, risk["vuln_type"])
    graph = ast_parser.build_graph(context_code, risk_result)

    # 2. agents
    rl = rl_agent.decide(risk, blast, blame, branch=branch)
    llm = await llm_agent.decide(
        risk, blast, blame, graph, branch, author, context_code,
        scenario_id=scenario_id,
    )

    # 3. arbiter
    debate = arbiter.arbitrate(rl, llm, risk, blast, branch, author)
    agent_action = debate["agent_action"]

    # 4. deployment window
    window = deploy_window.evaluate(risk, push_time, deadline, blast)

    # 5. final action — the agents' verdict reconciled with the deadline
    final = final_decision(agent_action, window, risk)
    final_action = final["action"]
    debate["final_action"] = final_action

    # 6. rollback plan
    rb = rollback.generate(blast, branch)

    # 7. debt update — AUTO_FIX counts as "fixed"
    was_fixed = final_action == "AUTO_FIX"
    debt = debt_tracker.update(config.DEBT_PATH, final_action, was_fixed=was_fixed)

    # 8. blame log
    blame_intel.record(config.BLAME_PATH, author, branch, risk["vuln_type"], final_action)

    # 9. history entry
    entry = {
        "timestamp": utcnow().isoformat(),
        "action": final_action,
        "author": author,
        "branch": branch,
        "risk_score": risk["risk_score"],
        "scenario_id": scenario_id,
        "summary": risk["summary"],
    }
    _append_history(entry)

    took = int((time.perf_counter() - t0) * 1000)

    resp = {
        "id": str(uuid.uuid4()),
        "risk": risk,
        "graph": graph,
        "blast": blast,
        "blame": blame,
        "rl": rl,
        "llm": llm,
        "debate": debate,
        "agent_action": agent_action,
        "final_action": final_action,
        "final_source": final["source"],
        "final_reason": final["reason"],
        "window": window,
        "rollback": rb,
        "debt": debt,
        "history_entry": entry,
        "took_ms": took,
        "llm_provider": llm.get("model", "simulation"),
    }
    if extra:
        resp.update(extra)
    return resp


@app.post("/api/analyze")
async def analyze(req: AnalyzeRequest) -> dict:
    t0 = time.perf_counter()
    code = normalize_source(req.code or "")
    push_time = req.push_time or utcnow()
    deadline = req.deadline or (push_time + timedelta(hours=8))

    risk_result = risk_engine.scan(code, path=req.path)
    return await _decide(
        risk_result, code,
        author=req.author, branch=req.branch,
        push_time=push_time, deadline=deadline,
        t0=t0, scenario_id=req.scenario_id,
    )


@app.post("/api/analyze/sarif")
async def analyze_sarif(req: SarifAnalyzeRequest) -> dict:
    """Ingest SARIF scanner output, triage it (dedup + drop suppressed), and
    run the survivors through the same dual-agent decision pipeline."""
    t0 = time.perf_counter()
    push_time = req.push_time or utcnow()
    deadline = req.deadline or (push_time + timedelta(hours=8))

    try:
        risk_result, triage, context = sarif_ingest.ingest(req.sarif_json)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))

    return await _decide(
        risk_result, context,
        author=req.author, branch=req.branch,
        push_time=push_time, deadline=deadline,
        t0=t0, extra={"triage": triage},
    )


# ---------------- GitHub integration ----------------


def _require_github() -> None:
    if not config.GITHUB_ENABLED:
        raise HTTPException(
            status_code=503,
            detail={
                "error": "github_not_configured",
                "message": (
                    "GitHub sign-in is not configured. Set GITHUB_CLIENT_ID in "
                    ".env (from an OAuth App with Device Flow enabled) and "
                    "restart the backend."
                ),
            },
        )


def _bearer(authorization: str | None) -> str:
    if not authorization or not authorization.lower().startswith("bearer "):
        raise HTTPException(status_code=401, detail="missing GitHub bearer token")
    return authorization.split(" ", 1)[1].strip()


def _github_error_to_http(e: github_engine.GithubError) -> HTTPException:
    # Translate GitHub errors into friendlier HTTP responses.
    if e.status == 401:
        return HTTPException(status_code=401, detail="github token invalid or revoked")
    if e.status == 403:
        return HTTPException(status_code=403, detail=e.payload)
    if e.status == 404:
        return HTTPException(status_code=404, detail=e.payload)
    return HTTPException(status_code=502, detail={"github_status": e.status, "body": e.payload})


@app.post("/api/github/device-code")
async def github_device_code() -> dict:
    _require_github()
    try:
        return await github_engine.start_device_flow(config.GITHUB_CLIENT_ID)
    except github_engine.GithubError as e:
        raise _github_error_to_http(e)


@app.post("/api/github/poll-token")
async def github_poll_token(body: GithubPollRequest) -> dict:
    _require_github()
    return await github_engine.poll_access_token(config.GITHUB_CLIENT_ID, body.device_code)


@app.get("/api/github/user")
async def github_user(authorization: str | None = Header(default=None)) -> dict:
    _require_github()
    token = _bearer(authorization)
    try:
        return await github_engine.fetch_user(token)
    except github_engine.GithubError as e:
        raise _github_error_to_http(e)


@app.get("/api/github/repos")
async def github_repos(authorization: str | None = Header(default=None)) -> dict:
    _require_github()
    token = _bearer(authorization)
    try:
        repos = await github_engine.fetch_repos(token)
    except github_engine.GithubError as e:
        raise _github_error_to_http(e)
    return {"repos": repos}


@app.post("/api/github/analyze-commit")
async def github_analyze_commit(
    body: GithubAnalyzeCommitRequest,
    authorization: str | None = Header(default=None),
) -> dict:
    _require_github()
    token = _bearer(authorization)
    log.info("github.analyze-commit owner=%s repo=%s", body.owner, body.repo)
    try:
        commit = await github_engine.fetch_latest_commit_changes(token, body.owner, body.repo)
    except github_engine.GithubError as e:
        log.warning("github.analyze-commit github-error status=%s body=%s", e.status, e.payload)
        raise _github_error_to_http(e)

    author = commit.get("author_login") or commit.get("author") or "github_user"
    branch = commit.get("branch") or "main"
    repo_slug = commit.get("repo") or f"{body.owner}/{body.repo}"
    log.info(
        "github.analyze-commit sha=%s branch=%s files=%d author=%s",
        commit.get("short_sha"), branch, len(commit["files"]), author,
    )

    # Each file runs the whole pipeline, and the LLM call dominates the time,
    # so the files are analysed side by side (bounded, to respect rate limits).
    gate = asyncio.Semaphore(config.ANALYZE_CONCURRENCY)

    async def _analyze_file(f: dict) -> dict:
        payload = {
            "path": f["path"],
            "status": f["status"],
            "additions": f["additions"],
            "deletions": f["deletions"],
            "analysis": None,
            "skipped_reason": f.get("skipped_reason"),
        }
        if f.get("content") is None or f.get("skipped_reason") is not None:
            log.info(
                "github.analyze-commit file=%s SKIPPED reason=%s",
                f["path"], f.get("skipped_reason"),
            )
            return payload
        req = AnalyzeRequest(
            code=f["content"],
            author=author,
            branch=branch,
            repo=repo_slug,
            scenario_id=None,
            language="auto",
            path=f["path"],
        )
        async with gate:
            res = await analyze(req)
        payload["analysis"] = res
        log.info(
            "github.analyze-commit file=%s risk=%s action=%s",
            f["path"], res["risk"]["risk_score"], res["final_action"],
        )
        return payload

    files_out: list[dict] = list(await asyncio.gather(*[_analyze_file(f) for f in commit["files"]]))

    return {
        "repo": repo_slug,
        "branch": branch,
        "sha": commit["sha"],
        "short_sha": commit["short_sha"],
        "message": commit["message"],
        "author": commit["author"],
        "author_login": commit.get("author_login"),
        "committed_at": commit.get("committed_at"),
        "html_url": commit["html_url"],
        "files": files_out,
    }


@app.post("/api/github/visualize-repo")
async def github_visualize_repo(
    body: GithubAnalyzeCommitRequest,
    authorization: str | None = Header(default=None),
) -> dict:
    _require_github()
    token = _bearer(authorization)
    log.info("github.visualize-repo owner=%s repo=%s", body.owner, body.repo)
    try:
        viz = await github_visualize.visualize_repo(token, body.owner, body.repo)
    except github_engine.GithubError as e:
        log.warning("github.visualize-repo error status=%s body=%s", e.status, e.payload)
        raise _github_error_to_http(e)
    log.info(
        "github.visualize-repo done scanned=%d edges=%d summary=%s",
        viz["scanned_files"], len(viz["edges"]), viz["summary"],
    )
    return viz


@app.post("/api/github/deployments")
async def github_deployments(
    body: GithubAnalyzeCommitRequest,
    authorization: str | None = Header(default=None),
) -> dict:
    """Return the real GitHub Deployments list for a repo.

    Distinct from MindMirror's predicted deploy-window plan: this is a
    passthrough of the GitHub Deployments API (+ latest status per row)
    so the Deployment tab can show deployment *history*, not just the
    next-step prediction.
    """
    _require_github()
    token = _bearer(authorization)
    log.info("github.deployments owner=%s repo=%s", body.owner, body.repo)
    try:
        deployments = await github_engine.fetch_deployments(
            token, body.owner, body.repo
        )
    except github_engine.GithubError as e:
        log.warning(
            "github.deployments failed status=%s payload=%s", e.status, e.payload
        )
        raise _github_error_to_http(e)
    return {"deployments": deployments, "total": len(deployments)}


@app.post("/api/github/create-autofix-pr")
async def github_create_autofix_pr(
    body: GithubAutofixPRRequest,
    authorization: str | None = Header(default=None),
) -> dict:
    """Open a real pull-request applying a one-line patch.

    Uses the caller's OAuth token (device-flow `repo` scope) to create a
    branch, commit the patch against the real file, and open a PR. Errors
    from any step surface with the GitHub status code + a short detail
    object so the UI can show something useful.
    """
    _require_github()
    token = _bearer(authorization)
    log.info(
        "github.create-autofix-pr owner=%s repo=%s file=%s line=%s title=%r",
        body.owner, body.repo, body.file, body.line, body.title,
    )
    try:
        return await github_engine.create_autofix_pr(
            token=token,
            owner=body.owner,
            repo=body.repo,
            file=body.file,
            old_line=body.old_line,
            new_line=body.new_line,
            line=body.line,
            title=body.title,
            body=body.body,
        )
    except github_engine.GithubError as e:
        log.warning(
            "github.create-autofix-pr failed status=%s payload=%s", e.status, e.payload
        )
        raise _github_error_to_http(e)


_AI_EXPLOIT_SYSTEM_PROMPT = (
    "You are MindMirror's offensive-security analyst. You receive a "
    "repository name, a user prompt, and a compact scan context with the "
    "real files MindMirror's risk engine already analysed — including each "
    "file's top findings, category, severity, and line. Ground every "
    "finding you emit in that scan context: cite specific file paths from "
    "the list whenever possible, and never invent files that don't appear "
    "in the context. Set a finding's file to null when it isn't tied to "
    "one file. "
    "Max 6 findings. One sentence per detail. If the context is empty or "
    "nothing meaningful jumps out, emit fewer findings — don't pad."
)

# Structured outputs constrain the exploitation reply to this shape.
_AI_EXPLOIT_SCHEMA = {
    "type": "object",
    "properties": {
        "summary": {"type": "string"},
        "findings": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "title": {"type": "string"},
                    "severity": {
                        "type": "string",
                        "enum": ["critical", "high", "medium", "low", "info"],
                    },
                    "file": {"anyOf": [{"type": "string"}, {"type": "null"}]},
                    "detail": {"type": "string"},
                },
                "required": ["title", "severity", "file", "detail"],
                "additionalProperties": False,
            },
        },
    },
    "required": ["summary", "findings"],
    "additionalProperties": False,
}


def _build_exploit_prompt(body: "AIExploitationRequest") -> str:
    """Lay out the user's prompt + the real scan context as a single message
    the LLM can reason over. Truncates aggressively to stay well under the
    model's context window on large repos."""
    preset_hint = ""
    preset = (body.preset or "").lower()
    if preset == "security":
        preset_hint = (
            "Prioritise authentication, authorisation, injection, secrets handling, "
            "insecure deserialisation, and PII exposure."
        )
    elif preset == "auth":
        preset_hint = "Focus on authentication + authorisation surface area."
    elif preset == "crypto":
        preset_hint = "Focus on cryptographic primitives and randomness."
    elif preset == "logging":
        preset_hint = "Focus on sensitive data being written to logs."
    elif preset == "deps":
        preset_hint = "Focus on outdated dependencies and CVE-adjacent risk."

    ctx = body.scan_context
    ctx_block = "No scan context was provided."
    if ctx is not None:
        # Compact representation: only files with findings or a severity
        # above "safe" — keeps the prompt short on noisy repos.
        interesting: list[dict] = []
        for f in (ctx.files or [])[:60]:
            has_signal = bool(f.findings) or f.exposed_secrets or (
                (f.severity or "safe") not in ("safe", "low")
            )
            if not has_signal:
                continue
            entry = {
                "path": f.path,
                "lang": f.lang,
                "severity": f.severity,
                "exposed_secrets": f.exposed_secrets,
                "findings": [
                    {
                        "title": ff.title[:120],
                        "category": ff.category,
                        "severity": ff.severity,
                        "line": ff.line,
                    }
                    for ff in (f.findings or [])[:4]
                ],
            }
            interesting.append(entry)
            if len(interesting) >= 30:
                break

        summary_line = (
            f"{ctx.scanned_files} of {ctx.total_files} files scanned"
            if ctx.scanned_files is not None and ctx.total_files is not None
            else ""
        )
        ctx_block = (
            f"Scan summary: {json.dumps(ctx.summary or {})}\n"
            f"{summary_line}\n"
            f"Interesting files (up to 30):\n"
            f"{json.dumps(interesting, indent=None)}"
        )

    return (
        f"Repository: {body.owner}/{body.repo}\n"
        f"Preset: {body.preset or 'custom'}\n"
        f"Preset hint: {preset_hint or '(none)'}\n"
        f"User prompt: {body.prompt}\n\n"
        f"=== SCAN CONTEXT ===\n{ctx_block}"
    )


@app.post("/api/github/ai-exploitation")
async def github_ai_exploitation(
    body: AIExploitationRequest,
    authorization: str | None = Header(default=None),
) -> dict:
    """Run a user-supplied security prompt against real scan context.

    The caller passes a compact view of the repo's MindMirror scan (the
    same data that drives the Security Report + Flow graph tabs). The LLM
    grounds its findings in that context rather than hallucinating about
    a repo it has never seen.

    If the LLM is disabled or errors out, we surface the failure rather
    than inventing fake findings.
    """
    _require_github()
    _bearer(authorization)
    t0 = time.perf_counter()
    log.info(
        "github.ai-exploitation owner=%s repo=%s preset=%s ctx_files=%s",
        body.owner,
        body.repo,
        body.preset,
        len(body.scan_context.files) if body.scan_context else 0,
    )

    if not config.LLM_ENABLED:
        raise HTTPException(
            status_code=503,
            detail={
                "error": "llm_not_configured",
                "detail": (
                    "MindMirror's LLM backend isn't configured. Add ANTHROPIC_API_KEY "
                    "to the backend .env (or sign in with `ant auth login` and set "
                    "LLM_ENABLED=true), then restart to enable AI exploitation."
                ),
            },
        )

    user_prompt = _build_exploit_prompt(body)
    result: dict | None = None
    model_label = f"anthropic/{config.LLM_MODEL}"

    try:
        answer = await asyncio.wait_for(
            llm_agent.ask_json(_AI_EXPLOIT_SYSTEM_PROMPT, user_prompt, _AI_EXPLOIT_SCHEMA),
            timeout=config.LLM_TIMEOUT_SEC,
        )
        result = answer["data"]
        model_label = f"anthropic/{answer['served_by']}"
    except Exception as e:  # noqa: BLE001
        log.warning("ai-exploitation claude failed: %s: %s", type(e).__name__, e)
        raise HTTPException(
            status_code=502,
            detail={
                "error": "llm_call_failed",
                "detail": (
                    f"The AI analysis could not run: {llm_agent.explain_failure(e)}. "
                    "Check the backend log, then retry."
                ),
            },
        )

    # Structured outputs guarantee an object; keep the check as a safety net.
    if not isinstance(result, dict):
        result = {}

    # Normalise and clamp the LLM's output. Also validate any file paths it
    # emits against the scan context so we don't display hallucinated files.
    real_paths: set[str] = set()
    if body.scan_context and body.scan_context.files:
        real_paths = {f.path for f in body.scan_context.files}

    took_ms = int((time.perf_counter() - t0) * 1000)
    summary = str(result.get("summary", ""))[:1200]
    findings_in = result.get("findings") or []
    findings_out: list[dict] = []
    for f in findings_in[:6]:
        if not isinstance(f, dict):
            continue
        sev = str(f.get("severity", "low")).lower()
        if sev not in {"critical", "high", "medium", "low", "info"}:
            sev = "low"
        raw_file = f.get("file")
        file_val: str | None = None
        file_exists: bool = False
        if raw_file:
            file_val = str(raw_file)[:240]
            # Strip a leading "./" or "/" for consistency, then check against
            # the real scan set.
            norm = file_val.lstrip("./").lstrip("/")
            if real_paths:
                file_exists = norm in real_paths or file_val in real_paths
            else:
                # No scan context provided — we can't verify; mark unknown.
                file_exists = False
        findings_out.append(
            {
                "title": str(f.get("title", "Finding"))[:160],
                "severity": sev,
                "file": file_val,
                "file_exists": file_exists,
                "detail": str(f.get("detail", ""))[:500],
            }
        )

    return {
        "summary": summary or "No summary produced.",
        "findings": findings_out,
        "model": model_label,
        "took_ms": took_ms,
        "context_files": len(real_paths) if real_paths else 0,
    }


# --- Serve built frontend in production (optional) ---
_FRONT_DIST = (Path(__file__).resolve().parent.parent / "frontend" / "dist").resolve()


def _front_file(full_path: str) -> Path | None:
    """The built file a URL path names, or None.

    The path comes from the request, so it is resolved and then required to
    still be inside the build folder: "/..%2f..%2f.env" must never be read
    from disk, whatever the encoding of the dots and slashes.
    """
    try:
        target = (_FRONT_DIST / full_path).resolve()
        inside = target.is_relative_to(_FRONT_DIST) and target.is_file()
    except (OSError, ValueError, RuntimeError):      # over-long names, NUL bytes, symlink loops
        return None
    return target if inside else None


if _FRONT_DIST.exists():
    app.mount("/assets", StaticFiles(directory=_FRONT_DIST / "assets"), name="assets")

    @app.get("/")
    def index() -> FileResponse:
        return FileResponse(_FRONT_DIST / "index.html")

    @app.get("/{full_path:path}")
    def spa_catch_all(full_path: str) -> FileResponse:
        # An API path that matched no route is an error, not a page.
        if full_path == "api" or full_path.startswith("api/"):
            raise HTTPException(status_code=404, detail="Not Found")
        return FileResponse(_front_file(full_path) or _FRONT_DIST / "index.html")
