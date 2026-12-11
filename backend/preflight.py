"""Check that everything MindMirror needs is in place, before a demo.

Run from the project root:

    python -m backend.preflight            # every check
    python -m backend.preflight --no-llm   # skip the one paid Claude request
    python -m backend.preflight --offline  # skip everything that needs the network
    python -m backend.preflight --reset    # also put the demo state back to first-run

It never prints a key or token, and it leaves the app's saved state (decision
history, risk debt, author history, RL table) untouched unless --reset is given:
the scenario run uses a temporary directory.

Exit code 0 means nothing failed. Warnings do not fail the run: the app is
built to keep working without a Claude key, without GitHub sign-in and without
network access, and a warning says which of those it will be working without.
"""
from __future__ import annotations

import argparse
import asyncio
import importlib
import json
import os
import socket
import sys
import tempfile
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

OK, WARN, FAIL = "ok", "warn", "FAIL"
_counts = {OK: 0, WARN: 0, FAIL: 0}


def say(status: str, what: str, detail: str = "") -> None:
    _counts[status] += 1
    line = f"  [{status:>4}] {what}"
    if detail:
        line += f"\n         {detail}"
    print(line)


def section(title: str) -> None:
    print(f"\n{title}")


# ---------------------------------------------------------------- checks

def check_python() -> bool:
    section("Python")
    v = sys.version_info
    if v < (3, 10):
        say(FAIL, f"Python {v.major}.{v.minor} is too old", "Install Python 3.10 or newer.")
        return False
    say(OK, f"Python {v.major}.{v.minor}.{v.micro}")
    missing = []
    for module, package in (
        ("fastapi", "fastapi"), ("uvicorn", "uvicorn"), ("pydantic", "pydantic"),
        ("httpx", "httpx"), ("dotenv", "python-dotenv"), ("anthropic", "anthropic"),
    ):
        try:
            mod = importlib.import_module(module)
            say(OK, f"{package} {getattr(mod, '__version__', '')}".rstrip())
        except Exception as e:  # noqa: BLE001
            missing.append(package)
            say(FAIL, f"{package} is not installed", f"{type(e).__name__}: {e}")
    if missing:
        print("\n  Fix: pip install -r backend/requirements.txt")
        return False
    return True


# Settings from the providers this project used before Claude. They are ignored
# now; finding them usually means .env still needs its Anthropic key.
_OLD_SETTINGS = ("GROQ_API_KEY", "GROQ_MODEL", "NEBIUS_API_KEY", "NEBIUS_BASE_URL", "NEBIUS_MODEL")


def check_config() -> None:
    from backend import config

    section("Configuration (.env)")
    root = config.PROJECT_DIR
    in_file: dict[str, str] = {}
    for path in config.ENV_FILES:
        in_file.update(config.read_env_file(path))
    if config.ENV_FILES:
        say(OK, ".env file found")
    else:
        # Windows hides file extensions, so a .env made in Notepad is often really ".env.txt".
        misnamed = [n for n in (".env.txt", "env", "env.txt", ".env.example.txt") if (root / n).is_file()]
        if misnamed:
            say(FAIL, f"Found \"{misnamed[0]}\" but no file named exactly \".env\"",
                f"Rename it to .env (in a terminal: {'ren' if os.name == 'nt' else 'mv'} {misnamed[0]} .env).")
        else:
            say(WARN, "No .env file", "Copy .env.example to .env and fill it in. Without it the app runs on the simulator, without GitHub sign-in.")

    key = os.getenv("ANTHROPIC_API_KEY", "").strip()
    has_key = bool(key or os.getenv("ANTHROPIC_AUTH_TOKEN", "").strip())
    old = [name for name in _OLD_SETTINGS if in_file.get(name, "").strip()]
    if config.LLM_ENABLED:
        say(OK, f"LLM agent: Claude ({config.LLM_MODEL}, effort {config.LLM_EFFORT})",
            "API key: set" if has_key else "No key in the environment; relying on a saved `ant auth login` profile.")
        if key and not key.startswith("sk-ant-"):
            say(WARN, "ANTHROPIC_API_KEY does not look like an Anthropic key (they start with sk-ant-)",
                "Copy the key again from https://console.anthropic.com/settings/keys, with no quotes or spaces around it.")
        if "claude" not in config.LLM_MODEL.lower():
            say(WARN, f"LLM_MODEL is \"{config.LLM_MODEL}\", which is not a Claude model",
                f"Delete the LLM_MODEL line from .env to use the default ({config.DEFAULT_LLM_MODEL}).")
        say(OK, "The LLM reads the pushed code" if config.LLM_SEND_CODE
            else "The LLM sees the scan report only (LLM_SEND_CODE=false)")
    elif has_key:
        say(WARN, "An API key is set but the LLM is turned off (LLM_ENABLED=false)",
            "Remove LLM_ENABLED from .env, or set it to true, to use Claude.")
    else:
        say(WARN, "No ANTHROPIC_API_KEY: the LLM agent will be the built-in simulator",
            "Add ANTHROPIC_API_KEY=... to .env for the real model. Everything else works without it.")
    if old:
        say(WARN, f"Settings from an earlier LLM provider are ignored: {', '.join(old)}",
            "The LLM agent is Claude now and reads ANTHROPIC_API_KEY only. Those lines can be deleted.")
    if config.LLM_TIMEOUT_REQUESTED < config.LLM_TIMEOUT_MIN_SEC:
        say(OK, f"LLM_TIMEOUT_SEC={config.LLM_TIMEOUT_REQUESTED:g} is too short for Claude; using {config.LLM_TIMEOUT_SEC:g} s",
            "Delete the LLM_TIMEOUT_SEC line from .env to use the default (30).")
    say(OK, f"Demo scenarios: {'simulator for all five' if config.SCENARIO_LLM == 'simulate' else 'live LLM, except scripted scenario 3'}")

    if config.GITHUB_ENABLED:
        say(OK, "GitHub sign-in: client id set")
    else:
        say(WARN, "No GITHUB_CLIENT_ID: GitHub sign-in is off",
            "The Playground and the demo scenarios work without it. README.md explains the one-time OAuth app setup.")


def check_frontend() -> None:
    from backend import config

    section("Frontend")
    front = config.PROJECT_DIR / "frontend"
    if (front / "node_modules").is_dir():
        say(OK, "frontend/node_modules present")
    else:
        say(FAIL, "frontend dependencies are not installed", "Fix: npm run setup   (or: npm --prefix frontend install)")
    if (front / "dist" / "index.html").exists():
        say(OK, "Production build present (frontend/dist): `npm run start` serves everything on port 8000")
    else:
        say(OK, "No production build (fine for `npm run dev`; `npm run build` makes one)")


def check_ports() -> None:
    section("Ports")
    for port, what in ((8000, "backend"), (5173, "frontend dev server")):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            s.settimeout(0.5)
            busy = s.connect_ex(("127.0.0.1", port)) == 0
        if busy:
            free = (f"netstat -ano | findstr :{port}   then   taskkill /F /PID <the last number>"
                    if os.name == "nt" else f"lsof -ti:{port} | xargs kill")
            say(WARN, f"Port {port} is already in use",
                f"If that is MindMirror's {what} already running, fine. Otherwise free it:\n         {free}")
        else:
            say(OK, f"Port {port} is free ({what})")


async def check_claude() -> None:
    from backend import config
    from backend.engines import ast_parser, blast_radius, llm_agent, risk_engine

    section("Claude (one small live request)")
    if not config.LLM_ENABLED:
        say(WARN, "Skipped: the LLM is off, so the simulator will answer")
        return
    code = "def get(user_id):\n    q = 'SELECT * FROM users WHERE id=' + str(user_id)\n    return cursor.execute(q)\n"
    rr = risk_engine.scan(code)
    risk = rr.to_dict()
    blast = blast_radius.calculate(code, risk["exposed_secrets"], risk["severity"])
    graph = ast_parser.build_graph(code, rr)
    blame = {"occurrences": 0, "weight": 0, "pattern": risk["vuln_type"], "history": []}
    t0 = time.perf_counter()
    try:
        answer = await asyncio.wait_for(
            llm_agent.call_claude(risk, blast, blame, graph, "feature/preflight", "preflight",
                                  code if config.LLM_SEND_CODE else None),
            timeout=max(config.LLM_TIMEOUT_SEC, 45),
        )
    except Exception as e:  # noqa: BLE001
        say(FAIL, f"Claude did not answer: {llm_agent.explain_failure(e)}",
            f"{type(e).__name__}: {' '.join(str(e).split())[:300]}\n"
            "         The app will fall back to the simulator and say so on the LLM card.")
        return
    took = time.perf_counter() - t0
    d = answer["decision"]
    action = d.get("action")
    say(OK if action in llm_agent.ACTIONS else WARN,
        f"Claude answered in {took:.1f} s: {action}",
        f"model {answer['served_by']}, request shape '{llm_agent._VARIANTS[llm_agent._variant_start]}', "
        f"{answer['input_tokens']} tokens in / {answer['output_tokens']} out\n"
        f"         \"{str(d.get('reasoning', ''))[:220]}\"")
    if took > config.LLM_TIMEOUT_SEC * 0.7:
        say(WARN, f"That was close to the {config.LLM_TIMEOUT_SEC:g} s timeout",
            "On a slow network raise LLM_TIMEOUT_SEC in .env (for example 45).")


async def check_scenarios() -> None:
    """Run the five demo scenarios through the real pipeline, on throwaway state."""
    from backend import config
    from backend.engines import rl_agent
    from backend.main import _decide, _load_scenarios
    from backend.engines import risk_engine

    section("Demo scenarios")
    saved = {n: getattr(config, n) for n in ("DEBT_PATH", "BLAME_PATH", "HISTORY_PATH")}
    saved_q = rl_agent.Q_TABLE_PATH
    with tempfile.TemporaryDirectory(prefix="mindmirror-preflight-") as tmp:
        state = Path(tmp)
        try:
            for name, path in saved.items():
                setattr(config, name, state / path.name)
            rl_agent.Q_TABLE_PATH = state / "q_table.json"
            rl_agent.reset()
            for s in _load_scenarios():
                now = datetime.now(timezone.utc).replace(tzinfo=None)
                t0 = time.perf_counter()
                try:
                    r = await _decide(
                        risk_engine.scan(s["code"]), s["code"],
                        author=s["author"], branch=s["branch"],
                        push_time=now + timedelta(minutes=int(s.get("push_time_offset_min", 0))),
                        deadline=now + timedelta(minutes=int(s["deadline_offset_min"])),
                        t0=t0, scenario_id=s["id"],
                    )
                except Exception as e:  # noqa: BLE001
                    say(FAIL, f"{s['id']}: the pipeline raised {type(e).__name__}", str(e)[:300])
                    continue
                got, want = r["final_action"], s["expected_action"]
                llm = r["llm"]
                who = llm["model"].replace("anthropic/", "Claude ")
                detail = (
                    f"RL {r['rl']['action']}, LLM {llm['action']} ({who}), "
                    f"agents' verdict {r['agent_action']}, decided by {r['final_source']}, "
                    f"{int((time.perf_counter() - t0) * 1000)} ms"
                )
                fell_back = (
                    config.LLM_ENABLED and config.SCENARIO_LLM == "live"
                    and llm["model"] == "simulation/rules@v1"
                )
                if fell_back:
                    say(WARN, f"{s['id']}: {got}, but Claude did not answer",
                        detail + f"\n         {llm.get('note') or ''}")
                elif got == want:
                    say(OK, f"{s['id']}: {got}", detail)
                else:
                    say(WARN, f"{s['id']}: got {got}, the scenario card says {want}",
                        detail + "\n         A live model may judge a scenario differently from the script. "
                        "For an identical walkthrough every time, set SCENARIO_LLM=simulate in .env.")
        finally:
            for name, path in saved.items():
                setattr(config, name, path)
            rl_agent.Q_TABLE_PATH = saved_q
            rl_agent.reset()


def check_rl() -> None:
    """Train the RL agent briefly in its simulated gate, in a sandbox."""
    from backend.engines import rl_agent, rl_train

    section("RL agent")
    try:
        report = rl_train.train({"episodes": 20000}, detail=False).report
    except Exception as e:  # noqa: BLE001
        say(FAIL, f"Training raised {type(e).__name__}", str(e)[:300])
        return
    final, refs = report["final"], report["references"]
    learned, rules, best = final["reward_per_push"], refs["rules"]["reward_per_push"], refs["optimal"]["reward_per_push"]
    detail = (
        f"reward per push {learned:.3f}; the hand-written rules earn {rules:.3f}, "
        f"the exact optimum is {best:.3f}"
    )
    if learned <= rules:
        say(FAIL, "Training did not improve on the rules", detail)
    elif report["took_ms"] > 15000:
        say(WARN, f"Training works but is slow here: 20,000 sprints took {report['took_ms'] / 1000:.0f} s", detail
            + "\n         In the RL lab choose 20,000 sprints, and 10,000 per run for experiments.")
    else:
        say(OK, f"Training works: 20,000 simulated sprints in {report['took_ms']} ms", detail)
    info = rl_agent.policy_info()
    say(OK, "Gate is running: " + (info["label"] if info["source"] == "trained"
                                   else "the hand-written rules (no trained policy deployed)"),
        "Train and deploy a policy in the RL lab tab; `npm run reset-demo` brings the rules back."
        if info["source"] == "prior" else "`npm run reset-demo` brings the hand-written rules back.")


async def check_dependency_data() -> None:
    from backend.engines import sca

    section("Dependency vulnerability data")
    probe = [{"name": "lodash", "version": "4.17.15", "ecosystem": "npm", "source": "preflight"}]
    out = await sca.scan(probe)
    ids = {v["id"] for v in out["vulnerabilities"]} | {a for v in out["vulnerabilities"] for a in v["aliases"]}
    if out["online"]:
        if "CVE-2021-23337" in ids:
            say(OK, f"OSV.dev live database reachable ({len(out['vulnerabilities'])} advisories for the probe package, {out['took_ms']} ms)")
        else:
            say(WARN, "OSV.dev answered, but not with the advisory the probe expects",
                f"Got: {sorted(ids)[:6]}. The Security report will still show what OSV returns.")
    else:
        say(WARN, f"OSV.dev not used: {out['error']}",
            f"The Security report will use the {out['source_label'].lower()} instead.")
        if "CVE-2021-23337" not in ids:
            say(FAIL, "The bundled advisory snapshot did not match the probe package")


async def check_github() -> None:
    import httpx

    from backend import config

    section("GitHub")
    try:
        async with httpx.AsyncClient(timeout=httpx.Timeout(10.0, connect=5.0)) as client:
            r = await client.get("https://api.github.com/zen")
            if r.status_code >= 500:
                say(WARN, f"api.github.com answered HTTP {r.status_code}")
            else:
                say(OK, "api.github.com reachable")
            if not config.GITHUB_ENABLED:
                return
            r = await client.post(
                "https://github.com/login/device/code",
                data={"client_id": config.GITHUB_CLIENT_ID, "scope": "repo read:user"},
                headers={"Accept": "application/json"},
            )
            body = r.json() if r.headers.get("content-type", "").startswith("application/json") else {}
            if r.status_code == 200 and body.get("device_code"):
                say(OK, "GitHub accepted the client id and started a device sign-in (it simply expires unused)")
            else:
                reason = body.get("error_description") or body.get("error") or f"HTTP {r.status_code}"
                say(FAIL, f"GitHub rejected the client id: {reason}",
                    "Check GITHUB_CLIENT_ID in .env, and that \"Enable Device Flow\" is ticked on the OAuth app.")
    except Exception as e:  # noqa: BLE001
        say(WARN, f"GitHub could not be reached ({type(e).__name__})",
            "Sign-in and repository scans need the network. The Playground and scenarios do not.")


def reset_demo_state() -> None:
    from backend import config
    from backend.engines import blame_intel, debt_tracker, rl_agent
    from backend.main import DEBT_START, _save_history

    section("Reset")
    _save_history([])
    blame_intel.seed(config.BLAME_PATH)
    debt_tracker.reset(config.DEBT_PATH, to=DEBT_START)
    rl_agent.forget()
    say(OK, f"Decision history cleared, risk debt back to {DEBT_START}, author history re-seeded, RL table cleared")


# ------------------------------------------------------------------ main

async def _run(args: argparse.Namespace) -> None:
    if args.no_llm or args.offline:
        # No paid requests: the scenario run uses the simulator.
        from backend import config

        config.SCENARIO_LLM = "simulate"
    if not args.offline and not args.no_llm:
        await check_claude()
    await check_scenarios()
    check_rl()
    if not args.offline:
        await check_dependency_data()
        await check_github()


def main() -> int:
    parser = argparse.ArgumentParser(description="Check that MindMirror is ready to run.")
    parser.add_argument("--no-llm", action="store_true", help="skip the live Claude request")
    parser.add_argument("--offline", action="store_true", help="skip every check that needs the network")
    parser.add_argument("--reset", action="store_true", help="also reset the demo state to first-run")
    args = parser.parse_args()

    # A model's reply can hold characters the Windows console code page lacks;
    # print a "?" for those instead of stopping with an encoding error.
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(errors="replace")
        except (AttributeError, ValueError):
            pass

    print("MindMirror preflight")
    if check_python():
        import logging

        logging.disable(logging.WARNING)       # the checks report in their own words
        check_config()
        check_frontend()
        check_ports()
        asyncio.run(_run(args))
        if args.reset:
            reset_demo_state()

    print(f"\n{_counts[OK]} ok, {_counts[WARN]} warning(s), {_counts[FAIL]} failure(s)")
    if _counts[FAIL]:
        print("Fix the failures above, then run this again.")
    elif _counts[WARN]:
        print("Ready to run. Each warning above names something the app will work without.")
    else:
        print("Ready to run: npm run dev   then open http://localhost:5173")
    return 1 if _counts[FAIL] else 0


if __name__ == "__main__":
    sys.exit(main())
