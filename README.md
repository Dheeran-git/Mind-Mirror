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

**The RL lab** (sidebar, no sign-in) is where the gate's RL agent is trained:

1. *The problem* describes the release gate as a Markov decision process:
   state, actions, reward, and how an author's history moves with the way
   they are treated.
2. *Train* runs Q-learning (or SARSA, Expected SARSA, Double Q-learning) for
   60,000 simulated sprints in about a second and draws the learning curve
   against two exact reference lines: the hand-written rules (0.460 reward per
   push) and the provable optimum (0.581). The default run ends at 0.563.
3. *What it learned* shows the policy as a map, next to the rules and the
   exact optimum, and the states where it departs from the rules.
4. *Experiments* vary one setting (discount factor, algorithm, step size,
   exploration, starting point) over several seeds.
5. *Deploy to the gate* makes the trained policy the one that judges real
   pushes. Each RL decision in the Playground then shows its learned values,
   with four buttons to tell the agent whether it was right.

Until a policy is deployed, the RL agent returns the hand-written rules, so
the five scenarios above behave the same on every fresh start.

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
  → RL agent           a trained policy over the scanner's numbers  (about 1 ms)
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
- **The RL agent's learning.** Tabular temporal-difference learning over
  1,152 states, implemented from scratch, warm-started from a decision matrix
  and 37 expert examples, and checked against the exact optimum of its
  environment. The environment itself is a simulation with stated
  assumptions, not incident data ([PROJECT.md §7](PROJECT.md#7-the-rl-agent--how-it-works)).
- **The LLM agent.** One Claude request per decision, with the code in the
  prompt. Each answer is labelled with the model that gave it.
- **GitHub.** Sign-in, repository list, commit analysis, repository scan, and
  pull requests opened on your repository.

Illustrative, and labelled as such in [PROJECT.md §24](PROJECT.md#24-limits--honest-caveats):
the blast radius (a fixed nine-service map), deployment windows and rollback
plans (generated plans; nothing is deployed), risk debt, the seeded author
history, the simulated release gate the RL agent is trained in (its
probabilities and costs are stated assumptions), and scenario 3's scripted
LLM answer.

## Commands

| Command | What it does |
|---|---|
| `npm run setup` | One-time install. Safe to run again |
| `npm run preflight` | Checks Python, packages, `.env`, ports, Claude, the five scenarios, RL training, OSV and GitHub |
| `npm run dev` | Backend (auto-reload) and frontend dev server |
| `npm run build` then `npm run start` | Production build served by the backend alone on http://localhost:8000 |
| `npm test` | The backend test suite (542 tests, no network or key needed) |
| `npm run test:scenarios` | The five scenarios against the running backend |
| `npm run reset-demo` | Empty history, starting risk debt, seeded authors, RL agent back on the rules |
| `npm run rl-report` | Every RL result as tables: reference values, a training run, all experiments |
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
| RL lab: *That training run is no longer in memory* | The backend restarted since the run (in `npm run dev` it restarts whenever a backend file is saved). Press *Train* again, then *Deploy to the gate* |
| RL lab: training or an experiment feels slow | Choose 20,000 sprints, and for experiments 10,000 sprints per run or fewer seeds. Preflight reports how long training takes on this machine |
| The RL agent's answers changed after a deploy | That is the trained policy at work. *Back to the rules* in the RL lab, or `npm run reset-demo`, restores the hand-written rules |

## Tests and evaluation

`npm test` runs 542 tests: the scanner on some 130 vulnerable and benign
snippets, the decision rules, the RL environment (its bookkeeping, its exact
solution, sampling against the exact evaluation), the learners, the RL agent
in the gate (deploying, evidence, safety rules, verdicts), the request shapes
sent to Claude, dependency lookups, code quality, the HTTP surface and
settings handling.

**Continuous integration.** Every push to `main` and every pull request that
changes more than documentation runs
[`.github/workflows/ci.yml`](.github/workflows/ci.yml) on Windows and Linux:
`npm run setup`, the test suite, the TypeScript check and production build,
the preflight, live checks against OSV.dev and the GitHub API, and a probe of
the running server that analyses a push, then trains, deploys, gives a
verdict to and resets the RL agent over HTTP.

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
  rl_report.py            `npm run rl-report`: every RL result as tables
  config.py · schemas.py  settings · request and response models
  engines/
    risk_engine.py        scanner: rules, scoring
    py_scan.py            Python syntax-tree checks (taint from request data)
    sca.py · advisory_db.py   dependency vulnerabilities: OSV.dev + bundled snapshot
    code_quality.py       complexity, documentation, antipatterns, duplicates
    ast_parser.py         the layered risk-flow graph of one file
    blast_radius.py       service map and impact
    rl_env.py             the release gate as a Markov decision process, solved exactly
    rl_train.py           Q-learning, SARSA, Expected SARSA, Double Q-learning; experiments
    rl_agent.py           the RL agent in the gate: rules, deployed policy, people's verdicts
    llm_agent.py          Claude agent, simulator, request-shape fallback
    arbiter.py            settles a disagreement between the agents
    deploy_window.py · rollback.py · debt_tracker.py · blame_intel.py
    sarif_ingest.py       findings from another scanner's SARIF report
    github.py · github_visualize.py   GitHub API, repository scan, import graph
  data/scenarios.json     the five demo scenarios
  tests/                  542 tests
frontend/src/
  pages/                  landing page · analyzer and its eleven tabs
  components/analyzer/    decision banner, flow graph, agents, debate, RL agent card, …
  components/rl/          the RL lab's learning curve, experiment plot and policy map
  lib/                    API clients, types, examples, auth
eval/                     evaluation kit (dataset, runner, labelling page, results)
scripts/                  cross-platform launchers behind the npm commands; the CI checks
.github/workflows/ci.yml  the same checks on Windows and Linux for every code push
```

## Design

The look follows the **Dheeran Design System**: warm off-white canvas, one
amber accent, Geist typography, pill buttons, soft cards. Tokens live in
`frontend/src/styles/tokens.css`; dark mode is the toggle in the top bar.

## License

MIT — do what you like with it. Credit Team Resolute Resolvers if you ship.
