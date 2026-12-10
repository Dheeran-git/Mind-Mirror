# MindMirror

> **The autonomous CI/CD decision engine.** Every scanner flags a risk and waits for a human. MindMirror decides — and shows you why.

A working prototype built by **Team Resolute Resolvers** (S Dheeran · Sandesh S
Patrot · Roshan George · Revanth Vishnu Reddy C B).

A code push goes in. Out comes one action (block, alert, suggest a fix, apply
the fix, stage the rollout, pass) together with everything needed to review
it: what the scanner found, how the risk flows through the code, what breaks
if it ships, what a reinforcement-learning agent and an LLM agent each decided
and why, how their disagreement was settled, what the deadline changes, and
the rollback plan.

Full documentation: [PROJECT.md](PROJECT.md). Deployment: [DEPLOY.md](DEPLOY.md).

## Quick start

**You need:** Node 18 or newer, Python 3.10 or newer (3.10 to 3.14 are tested).
The commands are the same on Windows, macOS and Linux.

```bash
npm run setup       # virtualenv + backend and frontend dependencies + a .env to fill in
npm run preflight   # checks everything, including one real Claude request
npm run dev         # backend on :8000, app on http://localhost:5173
```

Open **http://localhost:5173** and click **Open the analyzer**: it starts in the
Playground, which needs no sign-in.

`npm run setup` creates `.env` from `.env.example` if there is none. Two
settings matter, and both are optional:

| Setting | What it turns on | Without it |
|---|---|---|
| `ANTHROPIC_API_KEY` | The LLM agent is a real Claude model that reads the pushed code | A built-in rule simulator answers, and every card says so |
| `GITHUB_CLIENT_ID` | "Sign in with GitHub" and the repository tabs | The Playground and the demo scenarios still work |

`npm run preflight` tells you in plain words what is set, what is missing and
what the app will do about it. It never prints a key.

## What to try

**Playground** (no sign-in). Paste any code, or pick one of nine examples
(Flask, Express, leaked secrets, obfuscated execution, weak crypto, SSRF and
path traversal, vulnerable dependencies, Kubernetes, clean code), set the
author, branch and time to deadline, and press *Analyze push*. The result
shows every stage of the pipeline. It also accepts a SARIF report from another
scanner instead of code.

**The five demo scenarios**, on the landing page and in the Playground:

| Scenario | Final action | Decided by | What it shows |
|---|---|---|---|
| 1. AWS key on `main` | `BLOCK_BUILD` | safety rule | A leaked secret is blocked whatever anyone says |
| 2. SQL injection, senior dev, feature branch | `SUGGEST_FIX` | the agents | RL says alert, the LLM reads the context, the arbiter sides with the LLM |
| 3. Obfuscated dynamic execution | `BLOCK_BUILD` | the agents | The LLM answer here is **scripted** to say "pass", to show the arbiter refusing to be talked down on a critical finding |
| 4. 15 minutes to the deadline | `AUTO_FIX` | the deadline | A one-line fix is applied instead of blocking the release |
| 5. 16 hours to the deadline | `STAGED_DEPLOY` | the deadline | A canary rollout at 02:00, 5% → 25% → 100% |

**The RL agent.** *What the RL agent has learned* lists its Q-table row by row,
and *Watch the RL agent learn* runs 20,000 synthetic pushes in a sandbox and
plots three agents: the fixed rules, the rules plus Q-learning, and Q-learning
from scratch.

**Your own repositories** (after signing in with GitHub): pick a repository in
the top bar. MindMirror analyses the latest commit and scans the default
branch.

| Tab | What it shows |
|---|---|
| Overview | Issue counts and a per-folder breakdown |
| Flow graph | The architecture map: files grouped by folder, coloured by risk; point at a file to trace its imports |
| Analysis | The full decision for each file of the latest commit |
| Deployment | Deployment window, canary plan, rollback plan, real GitHub deployments |
| History | Every decision made, and each author's recurring patterns |
| Security report | Code findings, infrastructure findings, secrets, vulnerable dependencies, the package list |
| Code quality | Cyclomatic complexity, documentation, antipatterns, duplicated code, maintainability grade |
| Auto AI suggestions | A proposed fix per finding, and a button that opens a real pull request |
| AI exploitation | Ask the LLM a security question about the scanned repository |

## How a decision is made

```
code + author + branch + deadline
  → scanner            findings and a 0–100 risk score
  → flow graph         how untrusted input reaches a dangerous call
  → blast radius       which services and how many sessions are exposed
  → author history     has this author shipped this kind of bug recently
  → RL agent           Q-learning over the scanner's numbers        (about 1 ms)
    LLM agent          Claude, reading the code and the context     (one API call)
  → arbiter            agree → done; disagree → one rule decides
  → deployment window  tight (< 2 h) or comfortable; fix or canary plan
  → final action       the agents' verdict reconciled with the deadline
  → rollback plan, risk debt, history
```

Three rules settle everything, and the result names which one applied:

1. **Safety.** An exposed secret is blocked, always.
2. **The arbiter.** On a high-stakes push (secret, critical finding, production
   branch, or more than 75% of sessions exposed) the more cautious agent wins.
   On any other push the LLM wins, because it has read the code.
3. **The deadline.** With under two hours left, a mechanical one-line fix is
   applied rather than blocking; with fourteen or more hours and nothing
   critical, the change ships as a staged rollout. A deadline never waves
   through a change the agents flagged: the stricter verdict stands.

## What is real and what is illustrative

Real, computed from the input every time:

- **Scanner.** 53 text rules, 13 JavaScript/TypeScript rules and 20 checks on
  the Python syntax tree that follow request data to the call that uses it.
  Secrets, injection, code execution, deserialization, XSS, path traversal,
  SSRF, weak crypto, infrastructure files (Docker, Kubernetes, Terraform) and
  vulnerable dependencies.
- **Dependency vulnerabilities.** Looked up live in [OSV.dev](https://osv.dev);
  when it cannot be reached, a bundled snapshot of 282 advisories for 184
  packages is used and the report says so.
- **Code quality.** Exact cyclomatic complexity for Python (from the syntax
  tree), estimated for other languages; documentation coverage, antipatterns,
  duplicated blocks.
- **The RL agent.** Tabular Q-learning over 1,152 states that starts from a
  decision matrix and 37 expert examples, updates on every decision, and is
  never random.
- **The LLM agent.** One Claude request per decision, with the code in the
  prompt. Each answer is labelled with the model that gave it.
- **GitHub.** Sign-in, repository list, commit analysis, repository scan, and
  pull requests opened on your repository.

Illustrative, and labelled as such in [PROJECT.md §24](PROJECT.md#24-limits--honest-caveats):
the blast radius (a fixed nine-service map), deployment windows and rollback
plans (generated plans; nothing is deployed), risk debt, the seeded author
history, the RL agent's hand-written reward, and scenario 3's scripted LLM
answer.

## Commands

| Command | What it does |
|---|---|
| `npm run setup` | One-time install. Safe to run again |
| `npm run preflight` | Checks Python, packages, `.env`, ports, Claude, the five scenarios, OSV and GitHub |
| `npm run dev` | Backend (auto-reload) and frontend dev server |
| `npm run build` then `npm run start` | Production build served by the backend alone on http://localhost:8000 |
| `npm test` | The backend test suite (479 tests, no network or key needed) |
| `npm run test:scenarios` | The five scenarios against the running backend |
| `npm run reset-demo` | Empty history, starting risk debt, seeded authors, untrained RL agent |
| `npm run typecheck` | TypeScript check of the frontend |

## Configuration

Everything lives in `.env` (see `.env.example` for the full list).

| Setting | Default | Meaning |
|---|---|---|
| `ANTHROPIC_API_KEY` | none | Claude key. The app never logs or returns it |
| `LLM_MODEL` | `claude-opus-5-5` | Claude model id. `claude-sonnet-5-5` and `claude-haiku-5-5` answer faster and cost less |
| `LLM_EFFORT` | `low` | How much the model thinks: low, medium, high, xhigh, max |
| `LLM_TIMEOUT_SEC` | `30` | After this the simulator answers and the card says so (minimum 20) |
| `LLM_SEND_CODE` | `true` | `false`: the LLM sees the scan report only and the code never leaves the machine |
| `SCENARIO_LLM` | `live` | `simulate`: the five scenarios always use the simulator, so every run is identical |
| `SCA_ONLINE` | `true` | `false`: dependency lookups use the bundled snapshot only |
| `RL_EXPLORE` | `false` | `true`: the RL agent also learns about actions it did not take |
| `GITHUB_CLIENT_ID` | none | Client ID of a GitHub OAuth app with Device Flow enabled |

### GitHub sign-in (one-time)

1. [github.com/settings/developers](https://github.com/settings/developers) → **New OAuth App**.
2. Any name; Homepage and Callback URL `http://localhost:5173` (Device Flow
   ignores the callback, but GitHub requires a value).
3. Open the app and tick **Enable Device Flow**.
4. Put the **Client ID** in `.env` as `GITHUB_CLIENT_ID=...`. No client secret
   is needed.
5. Restart the backend.

Signing in shows an 8-character code to enter at `github.com/login/device`.
The token stays in the browser and is sent with each request; the server does
not store it.

## If something goes wrong

Run `npm run preflight` first: it names the problem and the fix.

| Symptom | Cause and fix |
|---|---|
| The LLM card says *Built-in simulator* | No key, or Claude did not answer. The card gives the reason; preflight tests the key. After a failure Claude is retried automatically within two minutes |
| Answers from Claude feel slow | Set `LLM_MODEL=claude-sonnet-5-5` or `claude-haiku-5-5` in `.env` (faster, cheaper) and restart |
| `Port 8000 is already in use` | An old backend is still running. Windows: `netstat -ano \| findstr :8000`, then `taskkill /F /PID <number>` |
| Preflight says it found `.env.txt` | Notepad added `.txt`. Rename the file to exactly `.env` |
| The Security report says *offline snapshot* | OSV.dev could not be reached. Results come from the bundled advisories |
| "Cannot reach the MindMirror backend" in the app | The backend stopped. Look at the terminal running `npm run dev` |
| GitHub sign-in is missing | `GITHUB_CLIENT_ID` is not set, or Device Flow is not enabled on the OAuth app |

## Tests and evaluation

`npm test` runs 479 tests: the scanner on some 130 vulnerable and benign
snippets, the decision rules, the RL agent, the request shapes sent to Claude,
dependency lookups, code quality, the HTTP surface and settings handling.

`eval/` holds an evaluation kit for measuring decisions on 160 real
vulnerable/fixed Python functions from the CleanVul dataset, a labelling page
for human gold labels, and a study of whether a misleading docstring fools the
LLM. See [eval/README.md](eval/README.md). The scanner-only baselines are in
`eval/results/`; the LLM runs need an API key and have not been run yet.

## Project layout

```
backend/
  main.py                 routes, the pipeline, the final-decision rule
  preflight.py            `npm run preflight`
  config.py · schemas.py  settings · request and response models
  engines/
    risk_engine.py        scanner: rules, scoring
    py_scan.py            Python syntax-tree checks (taint from request data)
    sca.py · advisory_db.py   dependency vulnerabilities: OSV.dev + bundled snapshot
    code_quality.py       complexity, documentation, antipatterns, duplicates
    ast_parser.py         the layered risk-flow graph of one file
    blast_radius.py       service map and impact
    rl_agent.py           Q-learning agent, its table, the training run
    llm_agent.py          Claude agent, simulator, request-shape fallback
    arbiter.py            settles a disagreement between the agents
    deploy_window.py · rollback.py · debt_tracker.py · blame_intel.py
    sarif_ingest.py       findings from another scanner's SARIF report
    github.py · github_visualize.py   GitHub API, repository scan, import graph
  data/scenarios.json     the five demo scenarios
  tests/                  479 tests
frontend/src/
  pages/                  landing page · analyzer and its ten tabs
  components/analyzer/    decision banner, flow graph, agents, debate, RL table, …
  lib/                    API clients, types, examples, auth
eval/                     evaluation kit (dataset, runner, labelling page, results)
scripts/                  cross-platform launchers behind the npm commands
```

## Design

The look follows the **Dheeran Design System**: warm off-white canvas, one
amber accent, Geist typography, pill buttons, soft cards. Tokens live in
`frontend/src/styles/tokens.css`; dark mode is the toggle in the top bar.

## License

MIT — do what you like with it. Credit Team Resolute Resolvers if you ship.
