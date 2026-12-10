"""Probe a MindMirror server that was just started in production mode on
port 8000: the page, the API, one full analysis, and the paths that must not
serve the project's own files. Prints one line per check; non-zero on failure."""
from __future__ import annotations

import json
import sys
import time
import urllib.error
import urllib.request

BASE = "http://127.0.0.1:8000"
failed = 0


def say(ok: bool, what: str) -> None:
    global failed
    failed += not ok
    print(f"  [{'  ok' if ok else 'FAIL'}] {what}", flush=True)


def get(path: str, timeout: float = 10.0) -> tuple[int, str, str]:
    req = urllib.request.Request(BASE + path)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, r.headers.get("content-type", ""), r.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as e:
        return e.code, e.headers.get("content-type", ""), e.read().decode("utf-8", "replace")


def post(path: str, body: dict, timeout: float = 30.0) -> tuple[int, dict]:
    req = urllib.request.Request(
        BASE + path, data=json.dumps(body).encode("utf-8"), headers={"Content-Type": "application/json"}
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, json.loads(r.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        return e.code, {}


def main() -> int:
    print(f"Server probe ({sys.platform})")
    for _ in range(90):
        try:
            if get("/api/health", 2.0)[0] == 200:
                break
        except OSError:
            pass
        time.sleep(1)
    else:
        say(False, "the server did not answer /api/health within 90 seconds")
        print("RESULT failed")
        return 1

    status, ctype, body = get("/")
    say(status == 200 and "text/html" in ctype and 'id="root"' in body, f"GET / serves the built app (HTTP {status})")
    status, ctype, body = get("/app")
    say(status == 200 and "text/html" in ctype, f"GET /app falls back to the app page (HTTP {status})")

    # AWS's documented example secret, in pieces so this file is not itself a finding.
    example_secret = "wJalrXUtnFEMI" + "/K7MDENG/" + "bPxRfiCYEXAMPLEKEY"
    status, data = post("/api/analyze", {
        "code": f"import os\nAWS_SECRET_ACCESS_KEY = '{example_secret}'\n",
        "author": "ci", "branch": "main",
    })
    say(status == 200 and data.get("final_action") == "BLOCK_BUILD" and data.get("final_source") == "safety",
        f"POST /api/analyze blocks a leaked key (HTTP {status}, {data.get('final_action')}, decided by {data.get('final_source')})")

    status, scenarios = 0, []
    try:
        status, _, raw = get("/api/scenarios")
        scenarios = json.loads(raw).get("scenarios", [])
    except (OSError, ValueError):
        pass
    say(status == 200 and len(scenarios) == 5, f"GET /api/scenarios lists {len(scenarios)} scenarios")

    status, data = post("/api/rl/train", {"episodes": 2000})
    say(status == 200 and bool(data.get("curve")), f"POST /api/rl/train returns a learning curve (HTTP {status})")

    for path in ("/..%2f..%2f.env.example", "/%2e%2e/%2e%2e/backend/config.py", "/assets/..%2f..%2f..%2fbackend/config.py"):
        status, ctype, body = get(path)
        leaked = "ANTHROPIC_API_KEY" in body or "Runtime configuration for MindMirror" in body
        say(not leaked and status in (200, 404), f"GET {path} does not serve project files (HTTP {status})")

    status, ctype, _ = get("/api/does-not-exist")
    say(status == 404 and "json" in ctype, f"an unknown API path is a JSON 404 (HTTP {status})")

    print(f"RESULT {'failed' if failed else 'passed'}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
