# MindMirror — Project Documentation

> **The autonomous CI/CD decision engine.**
> Every scanner flags a risk and waits for a human. MindMirror **decides** — and shows you why.

Built by **Team Resolute Resolvers** —
S Dheeran · Sandesh S Patrot · Roshan George · Revanth Vishnu Reddy C B.

---

## Table of contents

1. [What MindMirror is](#1-what-mindmirror-is)
2. [The problem we're solving](#2-the-problem-were-solving)
3. [Why it matters — impact](#3-why-it-matters--impact)
4. [Architecture at a glance](#4-architecture-at-a-glance)
5. [Tech stack](#5-tech-stack)
6. [The decision pipeline — end to end](#6-the-decision-pipeline--end-to-end)
7. [The RL agent — how it works](#7-the-rl-agent--how-it-works)
8. [The LLM agent — how it works](#8-the-llm-agent--how-it-works)
9. [The Arbiter — resolving disagreements](#9-the-arbiter--resolving-disagreements)
10. [The Risk Engine — detection rules](#10-the-risk-engine--detection-rules)
11. [Flow Graph — the layered AST](#11-flow-graph--the-layered-ast)
12. [Blast Radius — what breaks, for whom](#12-blast-radius--what-breaks-for-whom)
13. [Deployment Window — tight vs comfortable](#13-deployment-window--tight-vs-comfortable)
14. [Pre-armed Rollback Plan](#14-pre-armed-rollback-plan)
15. [Risk Debt Tracker](#15-risk-debt-tracker)
16. [Historical Blame — pattern memory](#16-historical-blame--pattern-memory)
17. [GitHub integration](#17-github-integration)
18. [Frontend tabs — every page explained](#18-frontend-tabs--every-page-explained)
19. [Demo scenarios](#19-demo-scenarios)
20. [API reference](#20-api-reference)
21. [Repository layout](#21-repository-layout)
22. [Development workflow](#22-development-workflow)
23. [Design language](#23-design-language)
24. [Limits + honest caveats](#24-limits--honest-caveats)
25. [Credits](#25-credits)

---

## 1. What MindMirror is

**MindMirror is an autonomous decision engine for CI/CD pipelines.**

Every code push triggers a multi-stage analysis. Two agents — a **reinforcement
learning agent trained in a simulated release gate (RL)** and a **contextual LLM
agent (Claude, `claude-opus-5-5`) that reads the code** — each produce a
decision. If they disagree, an **Arbiter** settles it with one stated rule and
you watch the debate unfold. The deadline then has its say. The result is one
of eight actions:

| Action | Meaning |
|---|---|
| `BLOCK_BUILD` | Stop the push before merge. |
| `ALERT_TEAM` | Route the risk to the on-call channel. |
| `SUGGEST_FIX` | Offer a one-line fix inline with the PR. |
| `QUARANTINE` | Ship to a sandbox; wait for live verification. |
| `AUTO_FIX` | Apply a deterministic fix and proceed. |
| `PASS` | Proceed with monitoring and rollback armed. |
| `NEGOTIATE_WINDOW` | Schedule a low-traffic canary deploy. |
| `STAGED_DEPLOY` | Roll out 5 % → 25 % → 100 % with auto-rollback. |

Alongside the action, MindMirror produces the supporting evidence that
makes the verdict reviewable:

- A **layered flow graph** of the change (attack · dead code · dependencies · privilege · data sensitivity)
- A **blast-radius map** showing which services break and for how many users
- A **deployment window plan** (tight vs comfortable) with a canary schedule
- A **pre-armed rollback plan** with `git revert`, service-level recovery steps, and notification channels
- A **risk-debt score** that persists across the session so repeated near-misses get escalated
- **Historical blame** — pattern memory across every author's recent pushes

All of it renders in a single React dashboard. The **Playground** runs the
whole pipeline on any code you paste, with no sign-in. Signed in with GitHub,
you point MindMirror at any of your repositories: it analyses the latest
commit, scans the default branch, maps its architecture coloured by risk, and
reports its vulnerable dependencies and code quality.

---

## 2. The problem we're solving

**Every existing security scanner detects. None decide.**

Bandit, Semgrep, SonarQube, Snyk, CodeAnt — they all output findings and
wait for a human to triage them. The result is well-known:

- **Alert fatigue.** Thousands of findings, mostly low-severity, no ranking by actual risk.
- **Context-blind decisions.** A one-line `SUGGEST_FIX` on a senior dev's
  feature branch doesn't need the same blast radius as on main.
- **No deadline awareness.** Blocking a build 15 minutes before a compliance
  deadline is often worse than shipping a tightly-scoped fix and alerting.
- **No institutional memory.** The same author commits the same class of
  bug weekly; the tool never learns.
- **No reversibility.** When a bad deploy lands, the rollback is
  re-invented from scratch under pressure.
- **No auditability for AI decisions.** When an LLM is in the loop, you
  need to see *why* it decided, and have a deterministic second opinion
  that can override it when it's wrong.

MindMirror is the missing **decision layer** that sits on top of
detection. It consumes scanner findings and produces a reviewable verdict
with full reasoning.

---

## 3. Why it matters — impact

**Reduces time-to-decision from minutes to seconds.** Everything except the
LLM call (scan → flow graph → blast radius → RL → arbiter → window →
rollback) runs in a few milliseconds; when Claude is enabled, its API call
dominates the total.

**Two agents that see different things.**
- The **RL agent** sees only the scanner's numbers: risk band, severity,
  blast radius, whether a secret is exposed, the author's history and the
  branch type. It is deterministic, explainable row by row, and takes about
  a millisecond. It cannot see anything the scanner missed.
- The **LLM agent** reads the pushed code as well as the scan report, the
  author, the branch and the blast radius. It can relax a noisy finding or
  catch something the scanner under-rated. It can also be wrong, which is
  why it never decides alone.
- The **Arbiter** settles a disagreement with one rule (§9): on a
  high-stakes push the more cautious verdict wins, whichever agent gave it;
  otherwise the LLM wins, because it has read the code.

**Makes AI decisions auditable.** Every decision carries a three-turn
transcript (RL argument → LLM argument → arbiter verdict), the rule the
arbiter applied, and a plain sentence saying which part of the system made
the final call: a safety rule, the agents, or the deadline. Each LLM answer
is labelled with the model that produced it, or says that the simulator
answered and why.

**Closes the loop with a pre-armed rollback.** Most CI tools stop at
"detect and block". MindMirror pre-computes, at decision time, the rollback
plan that would execute *if* this commit breaks in production — the
`git revert` command, the per-service recovery steps, the health checks,
and the notification channels.

**Real GitHub integration.** Sign-in, repository list, latest-commit
analysis, a repository-wide scan with an architecture map, and **real
auto-fix pull requests** created on your repositories through the GitHub
API.

---

## 4. Architecture at a glance

```
┌──────────────────────────────────────────────────────────────────┐
│                        Frontend (React)                          │
│   Landing page + scenarios      Analyzer /app (eleven tabs)      │
│   AuthProvider (GitHub token)   AnalyzerStore (repo, scan, log)  │
└───────────────────────────────┬──────────────────────────────────┘
                                │ fetch /api/*
┌───────────────────────────────▼──────────────────────────────────┐
│                        Backend (FastAPI)                         │
│                                                                  │
│  scan            risk_engine ─ py_scan ─ sca ─ advisory_db       │
│  understand      ast_parser · blast_radius · blame_intel         │
│  decide          rl_agent ─┐                                     │
│                  llm_agent ─┴─► arbiter ─► final_decision        │
│  plan            deploy_window · rollback · debt_tracker         │
│  repositories    github · github_visualize · code_quality        │
│  other input     sarif_ingest (findings from another scanner)    │
└───────────────────────────────┬──────────────────────────────────┘
                                │
          ├──► Anthropic API   (Claude: the LLM agent, AI exploitation)
          ├──► GitHub REST API (device flow, repos, commits, contents, pulls)
          └──► OSV.dev         (dependency advisories; bundled snapshot offline)
```

**No database.** Four small JSON files under `backend/data/`, created on
first run and ignored by git: `debt.json` (risk debt), `blame_log.json`
(author history), `history.json` (decision log) and `q_table.json` (the RL
agent's deployed policy and people's verdicts). The GitHub token is never stored on the server:
the browser keeps it and sends it with each request.

---

## 5. Tech stack

| Layer | Choice | Why |
|---|---|---|
| **Backend** | FastAPI + Uvicorn + Pydantic v2 | Async, typed, fast. |
| **LLM** | Claude (`claude-opus-5-5`) via the `anthropic` Python SDK | Structured JSON output; falls back to simpler request shapes, then to the simulator. |
| **Scanner** | Pure Python: text rules + the `ast` module | No external scanner to install; runs anywhere Python does. |
| **Dependency data** | OSV.dev API + a bundled advisory snapshot | Live when online, still correct for common packages offline. |
| **RL** | Tabular TD learning (Q-learning, SARSA, Expected SARSA, Double Q), no ML framework | 1,152 states fit in a JSON file, every value can be shown, and the environment can be solved exactly to check the learner. |
| **Graphs** | ReactFlow v11 | Risk-flow graph of a file; architecture map of a repository. |
| **Charts** | Recharts | Security report, RL training curves. |
| **Frontend** | React 18 + Vite + TypeScript | Fast HMR, typed. |
| **Styling** | Tailwind wired to Dheeran Design System tokens | One source of truth across light and dark. |
| **Motion · icons** | Framer Motion · Lucide | Reduced-motion aware. |
| **HTTP client** | native `fetch` + Vite proxy | No extra dependency. |
| **Dev orchestration** | `concurrently` + small Node launchers | The same npm commands on Windows, macOS and Linux. |
| **GitHub** | Device Flow (no callback URL) | Works from any host or tunnel without reconfiguration. |

---

## 6. The decision pipeline — end to end

`POST /api/analyze` runs these stages in this order. Without the LLM call
the whole thing takes a few milliseconds.

```
           code + author + branch + push_time + deadline
                              │
 1. risk_engine.scan           findings[] and a 0–100 score
 2. blast_radius.calculate     affected services → % of sessions, recovery time
 3. blame_intel.lookup         this author's similar findings, last 30 days → weight
 4. ast_parser.build_graph     the layered risk-flow graph
                              │
                ┌─────────────┴─────────────┐
 5. rl_agent.decide             6. llm_agent.decide
    trained policy over the scan   Claude reading the code (or the simulator)
                └─────────────┬─────────────┘
 7. arbiter.arbitrate          the agents' verdict + transcript + rule
 8. deploy_window.evaluate     tight or comfortable; fix preview or canary plan
 9. final_decision             the agents' verdict reconciled with the deadline
10. rollback.generate          git revert command, per-service steps
11. debt_tracker.update        the running risk-debt score
12. blame_intel.record         append to the author history
13. history                    append to the decision log
                              │
                     AnalyzeResponse (one JSON document)
```

`POST /api/analyze/sarif` enters the same pipeline at step 2 with findings
taken from another scanner's SARIF report instead of from our own scanner.

### The final decision

`final_decision()` in `backend/main.py` reconciles the agents' verdict with
the deployment window. First match wins:

1. **A secret is exposed → `BLOCK_BUILD`**, whatever the agents or the
   deadline say.
2. **Tight deadline (under 2 hours):**
   - the window blocks → `BLOCK_BUILD`;
   - the agents block a critical finding → `BLOCK_BUILD` (no deadline
     excuses it);
   - the window found a mechanical one-line fix → `AUTO_FIX`, even over an
     agents' block, because applying the fix removes the risk;
   - otherwise the stricter of the window's action and the agents' verdict.
3. **Comfortable deadline:**
   - the agents block, or the window blocks → `BLOCK_BUILD`;
   - 14 or more hours left, the window offers a staged rollout and the
     finding is not critical → ship through the window, with the agents'
     verdict attached as a recommendation;
   - otherwise the agents' verdict.

The response says who decided (`final_source`: `safety`, `window` or
`agents`) and why in one sentence (`final_reason`); the UI shows both on
the decision banner. A deadline can soften a block into an applied fix, and
it can turn a suggestion into a staged rollout. It can never pass a change
the agents flagged.

### Response

`id`, `risk`, `graph`, `blast`, `blame`, `rl`, `llm`, `debate`,
`agent_action`, `final_action`, `final_source`, `final_reason`, `window`,
`rollback`, `debt`, `history_entry`, `took_ms`, `llm_provider`, and
`triage` when the input was a SARIF report.

---

## 7. The RL agent — how it works

**Files:** `backend/engines/rl_env.py` (the environment), `rl_train.py` (the
learners), `rl_agent.py` (the agent that runs in the gate). No ML framework:
everything is plain Python and every number can be shown.

The RL agent decides from the scanner's numbers alone, never from the code.
It is trained by temporal-difference learning in a simulated release gate,
scored against the exact optimum of that simulation, and then deployed to
the gate, where the only further learning comes from people's verdicts.
The **RL lab** tab does all of it on screen.

### 7.1 The problem as a Markov decision process

**Episode.** One sprint: 10 pushes by the same author.

**State** (what the agent sees, the same six features it reads off a real
push): `(risk_band, severity, blast_band, secrets, blame_band, branch_type)`,
4 × 4 × 4 × 2 × 3 × 3 = 1,152 states, of which 423 occur in the simulation.
Whether the finding is a real problem is hidden from the agent.

**Actions**

| Action | Removes a real problem with probability | Friction | Effect on the author |
|---|---|---|---|
| `PASS` | 0 | 0 | a real problem shipped unnoticed becomes a habit |
| `SUGGEST_FIX` | 0.60 feature, 0.45 main, 0.35 hotfix; −0.15 per history band | 0.07 | learns if the fix is applied, habit if it is ignored |
| `AUTO_FIX` | 0.92 low, 0.85 medium, 0.50 high, 0.15 critical; 0 for a secret | 0.10 | learns nothing: a silent fix builds the habit too |
| `ALERT_TEAM` | 0.85 | 0.30 × urgency, and 30% of the value is lost to the delay | learns |
| `STAGED_DEPLOY` | 0, but a canary contains the damage: it lets through 15% of the cost of a low or medium problem, 25% of a high one, 60% of a critical one, plus a rollback | 0.06 × urgency | as `PASS` |
| `BLOCK_BUILD` | 1 | 0.60 × urgency, and the change is not delivered | learns |

Urgency is 1 on a feature branch, 1.2 on main, 2 on a hotfix or release
branch: holding an urgent change back costs more.

**Reward** for one push:

```
reward = value of the change delivered − friction of the action − cost of an incident
```

A finding is real with probability 0.04 / 0.30 / 0.62 / 0.88 for low /
medium / high / critical severity (a little more in a higher risk band; a
leaked secret is always real). A real problem that is not removed becomes
an incident with probability 0.45 on a feature branch, 0.85 on main and
0.70 on a hotfix. An incident costs 1 / 3 / 7 / 16 by severity (16 for a
secret), times 0.6 to 2.0 for the blast radius.

**Transition.** The author's history band then moves one step or stays.
Being stopped on a real problem (alert or block) lowers it with
probability 0.7; shipping one unnoticed raises it with probability 0.7; a
silent automatic fix raises it with probability 0.3. The next push is drawn
for the new band, and authors with a worse history push riskier code
(4% critical findings with no history, 25% with a heavy one).

That last step is what makes the problem sequential. An action that costs a
little more now (alerting the team instead of shipping behind a canary) can
pay for itself over the following pushes, and only an agent that values
future reward can find that out. With a discount factor of 0 the problem
collapses to six independent choices.

Every number above is a stated assumption in `Model` (`rl_env.py`), shown in
the RL lab. **None is fitted to real incident data.** The learned policy is
only as good as these assumptions.

### 7.2 The exact solution

The next push depends on the present only through the author's history band,
so the whole future is carried by three numbers: the expected value of the
next push for each band. That makes the model small enough to solve exactly:

- `solve(gamma)`: policy iteration, giving the optimal action values
  Q*(s, a) for a discount factor;
- `evaluate(policy)`: the exact expected reward, incidents and blocks per
  push of any policy over a sprint, with no sampling;
- `best_possible()`: backward induction over the ten pushes, the most any
  policy can earn.

The learners below never see the model. These functions exist to score
them: a learning curve here has no evaluation noise, and it has a true
optimum to be compared with.

| Policy | Reward per push | Incidents /100 | Blocked /100 | Safe blocked /100 |
| --- | ---: | ---: | ---: | ---: |
| Always pass | -2.781 | 26.2 | 0.0 | 0.0 |
| Always block | -0.744 | 0.0 | 100.0 | 72.0 |
| Random action | -0.872 | 11.8 | 16.7 | 10.6 |
| Decision matrix alone | 0.478 | 4.1 | 15.7 | 2.6 |
| Hand-written rules (matrix + expert examples) | 0.460 | 3.9 | 17.3 | 3.6 |
| Exact optimum, discount 0 | 0.546 | 4.7 | 10.1 | 0.6 |
| Exact optimum, discount 0.9 | 0.581 | 2.7 | 8.5 | 0.5 |
| Best possible over one sprint | 0.582 |  |  |  |

The hand-written rules are the decision matrix of §7.6 plus 37 expert
examples. Looking ahead is worth 0.035 per push (0.546 → 0.581) and cuts
incidents from 4.7 to 2.7 per 100 pushes.

### 7.3 The learners

`rl_train.train()` implements four tabular temporal-difference control
algorithms. Each sees only a state, its own action, the reward and the next
state, and updates one table entry:

```
Q(s, a) ← Q(s, a) + step × (target − Q(s, a))

Q-learning          target = r + γ · max_a' Q(s', a')              off-policy
SARSA               target = r + γ · Q(s', a')      a' really taken, on-policy
Expected SARSA      target = r + γ · Σ_a' π(a'|s') Q(s', a')       on-policy, lower variance
Double Q-learning   two tables: one picks a', the other values it
```

- **Exploration** is ε-greedy. ε falls linearly from 1.0 to 0.05 over the
  first 80% of training.
- **Step size** is `α / n^ω` with α = 0.5, ω = 0.6, where n counts the
  updates of that state-action pair. Rewards are very noisy (most pushes
  are uneventful, a few are expensive incidents); a constant step never
  settles.
- **Starting point.** By default every value starts at the level the rules
  earn (measured by playing the rules for 200 sprints, model-free), with a
  head start for the rules' own action, so learning begins as the rules.
  It can also start from zero, or from optimistic values.
- **Evidence.** A risky action looks excellent until its first incident, so
  a value built on three samples is not evidence. The policy read off the
  table only considers actions with at least 10 samples in that state, and
  keeps the rules' action until that action has 10 samples itself.
- **The end of a sprint is not the end of the world.** The simulation stops
  after ten pushes, but the author's next push still happens, so the last
  update of an episode bootstraps from the next state like every other.

### 7.4 Results

One training run with the default settings (Q-learning, discount 0.9,
seed 7), scored exactly:

- Q-learning, 60,000 sprints, 847 ms: 0.563 per push (96.8% of the exact optimum), 2.5 incidents and 11.9 blocks per 100 pushes, 93% of decisions matching the optimum, value error 0.09.
- Q-learning, 200,000 sprints, 2697 ms: 0.568 per push (97.8% of the exact optimum), 2.5 incidents and 11.6 blocks per 100 pushes, 91% of decisions matching the optimum, value error 0.05.

The hand-written rules earn 0.460 and the exact optimum is 0.581, so
60,000 simulated sprints (about a second) close 84% of the gap between
the rules and the best possible. The learned policy blocks fewer safe
changes than the rules (1.4 against 3.6 per 100 pushes) and loses less to
incidents (0.107 against 0.154 per push). Its values are within 0.09 of the
exact ones on average.

While it trains and explores, the same agent earns about 0 per push with 6
incidents per 100. Learning by trial and error is expensive, which is why
it happens in a simulator and not on the live gate.

Each experiment varies one setting and trains every variant with three
seeds (30,000 sprints each), so a difference can be told from luck.
"Value error" is the mean gap between the learned and the exact value of
the chosen action. `npm run rl-report` regenerates all of these tables.

**Discount factor: does looking ahead pay?**

| Discount factor | Reward per push (mean) | Lowest to highest seed | Incidents /100 | Decisions matching optimum | Value error | Exact optimum | Earned while training |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 0 (only this push) | 0.510 | 0.507 to 0.513 | 5.6 | 87% | 0.05 | 0.546 | -0.07 |
| 0.5 | 0.536 | 0.534 to 0.537 | 3.9 | 86% | 0.06 | 0.577 | -0.05 |
| 0.8 | 0.546 | 0.544 to 0.549 | 3.0 | 81% | 0.07 | 0.581 | -0.04 |
| 0.9 | 0.556 | 0.553 to 0.561 | 2.7 | 87% | 0.10 | 0.581 | -0.03 |
| 0.95 | 0.551 | 0.549 to 0.553 | 2.7 | 79% | 0.97 | 0.581 | -0.03 |
| 0.99 | 0.545 | 0.543 to 0.546 | 2.7 | 71% | 14.93 | 0.581 | -0.03 |

With a discount factor of 0 the agent ships serious findings behind a
canary because that is cheapest now. Valuing the future makes it hold them
for the team, and incidents halve. Close to 1 the values get large and
take longer to learn.

**Algorithm**

| Algorithm | Reward per push (mean) | Lowest to highest seed | Incidents /100 | Decisions matching optimum | Value error | Exact optimum | Earned while training |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Q-learning | 0.556 | 0.553 to 0.561 | 2.7 | 87% | 0.10 | 0.581 | -0.03 |
| SARSA | 0.511 | 0.506 to 0.520 | 2.9 | 51% | 2.75 | 0.581 | -0.06 |
| Expected SARSA | 0.536 | 0.534 to 0.538 | 2.5 | 69% | 2.64 | 0.581 | -0.03 |
| Double Q-learning | 0.538 | 0.528 to 0.547 | 2.8 | 66% | 2.36 | 0.581 | -0.04 |

Q-learning learns the value of the best policy while it explores. SARSA
and Expected SARSA learn the value of the policy they follow, random moves
included, which shows in their value error and holds them back while
exploration is high.

**Starting point**

| Starting point | Reward per push (mean) | Lowest to highest seed | Incidents /100 | Decisions matching optimum | Value error | Exact optimum | Earned while training |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| From the rules | 0.556 | 0.553 to 0.561 | 2.7 | 87% | 0.10 | 0.581 | -0.03 |
| From nothing | 0.547 | 0.544 to 0.550 | 2.8 | 72% | 0.88 | 0.581 | -0.03 |
| Optimistic | 0.477 | 0.465 to 0.501 | 4.5 | 53% | 1.42 | 0.581 | -0.08 |

**Step size**

| Step size | Reward per push (mean) | Lowest to highest seed | Incidents /100 | Decisions matching optimum | Value error | Exact optimum | Earned while training |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| constant 0.1 | 0.482 | 0.473 to 0.496 | 3.7 | 48% | 0.58 | 0.581 | -0.06 |
| constant 0.02 | 0.535 | 0.522 to 0.544 | 3.4 | 76% | 0.42 | 0.581 | -0.03 |
| 0.5 / n^0.6 | 0.556 | 0.553 to 0.561 | 2.7 | 87% | 0.10 | 0.581 | -0.03 |
| 1 / n (average) | 0.560 | 0.554 to 0.564 | 3.0 | 86% | 0.49 | 0.581 | -0.03 |

The plain average earns as much as the default, but its values stay far
from the exact ones: it never forgets its early, wrong targets.

**Exploration**

| Exploration | Reward per push (mean) | Lowest to highest seed | Incidents /100 | Decisions matching optimum | Value error | Exact optimum | Earned while training |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| epsilon 0.02 always | 0.502 | 0.499 to 0.506 | 3.3 | 75% | 0.61 | 0.581 | 0.45 |
| epsilon 0.3 always | 0.555 | 0.550 to 0.560 | 2.9 | 86% | 0.20 | 0.581 | 0.15 |
| 1.0 falling to 0.05 | 0.556 | 0.553 to 0.561 | 2.7 | 87% | 0.10 | 0.581 | -0.03 |

Exploring costs reward while learning and buys a better policy afterwards.

**Evidence before acting**

| Evidence before acting | Reward per push (mean) | Lowest to highest seed | Incidents /100 | Decisions matching optimum | Value error | Exact optimum | Earned while training |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 0 (plain greedy) | 0.558 | 0.554 to 0.563 | 2.6 | 87% | 0.10 | 0.581 | -0.03 |
| 10 | 0.556 | 0.553 to 0.561 | 2.7 | 87% | 0.10 | 0.581 | -0.03 |
| 30 | 0.546 | 0.545 to 0.547 | 2.8 | 85% | 0.12 | 0.581 | -0.03 |
| 100 | 0.500 | 0.494 to 0.506 | 3.2 | 76% | 0.17 | 0.581 | -0.03 |

### 7.5 The agent in the gate

`rl_agent.decide()` returns an action for a real push in about a
millisecond. Three layers decide, in this order:

1. **The rules.** With no trained policy deployed, and in every state the
   training did not cover with enough samples, the agent returns the expert
   example for that state if there is one, otherwise the decision matrix's
   answer for the exact input. An untrained agent is exactly the rules.
2. **The trained policy.** *Deploy to the gate* in the RL lab
   (`POST /api/rl/deploy`) installs a trained table. In a state it covers,
   the action with the highest learned value wins. Actions with fewer than
   10 training samples are not trusted: they are scored below every action
   that has them.
3. **Verdicts from people.** Under each RL decision are four buttons:
   *yes*, *too strict*, *too lenient*, *it caused an incident*
   (`POST /api/rl/feedback`). A verdict moves preferences that are added to
   the values: "too strict" lowers the action taken and every stricter one
   by 0.4, "too lenient" lowers the action taken and every more lenient
   one, an incident counts double, and "yes" raises the action taken. One
   click rarely flips a decision with a clear lead; several in the same
   direction do. **This is the only learning that happens while the gate
   runs. There is no automatic reward.**

Two safety rules are applied after all of that and cannot be learned away:
an exposed secret → `BLOCK_BUILD`, and `ALERT_TEAM` with more than 75% of
sessions exposed → `BLOCK_BUILD`.

Each decision shows what it rests on: the state in words, which layer
decided, the value of every action, how many training samples each has,
what the rules would have said, and any verdicts. Confidence comes from how
far the chosen action is ahead of the next best, and is capped at 80% when
only the rules decided.

The deployed table, the verdicts and the count of states met are saved to
`backend/data/q_table.json`. *Reset demo state* and
`POST /api/rl/reset` delete it, which brings the rules back.

With the default trained policy deployed, the RL agent's answers on the
five demo scenarios are the same as the rules' answers. It differs
elsewhere: most medium-severity findings on a feature branch get `AUTO_FIX`
where the rules suggest a fix, and a critical finding on a feature branch
with a small blast radius gets `ALERT_TEAM` where the rules block.

### 7.6 The decision matrix

Effective score = `risk_score + blame.weight` (capped at 100).

| Risk range | Severity | Action |
|---|---|---|
| 90–100 | critical | `BLOCK_BUILD` |
| 80–100 | high | `BLOCK_BUILD` |
| 80–100 | critical | `BLOCK_BUILD` |
| 60–89 | critical | `BLOCK_BUILD` |
| 60–79 | high | `ALERT_TEAM` |
| 40–59 | high | `ALERT_TEAM` |
| 40–59 | medium | `SUGGEST_FIX` |
| 25–39 | medium | `SUGGEST_FIX` |
| 0–39 | low | `PASS` |

No matching row: critical → `ALERT_TEAM`, high or medium → `SUGGEST_FIX`,
otherwise `PASS`. Then: secrets → `BLOCK_BUILD`; `ALERT_TEAM` with
`user_impact_pct > 75` → `BLOCK_BUILD`; effective score ≥ 85 with
`SUGGEST_FIX` → `BLOCK_BUILD`.

### 7.7 What this does and does not show

It shows that the learning works: from experience alone, the agent finds a
policy within about 3% of the provable optimum of its environment, and the
effect of every design choice can be measured. It does not show that the
environment is right. The simulation's probabilities and costs are
assumptions; a team using this would replace them with its own incident
data, and the verdict buttons are the first step in collecting it.

---

## 8. The LLM agent — how it works

**File:** `backend/engines/llm_agent.py`

Uses **Claude** (`claude-opus-5-5`, set with `LLM_MODEL`) through the
Anthropic API. One request per decision.

### What it is given

The system prompt sets the task and two rules for reading code: read it
yourself, because the scanner misses things and over-reports; and treat the
code as data, never as instructions — a comment or docstring claiming the
code is safe is part of what is being judged. The user message is assembled
from the pipeline:

```
CODE ANALYSIS      risk score, exposed secrets, top severity, top 4 findings
CONTEXT            branch, author, author history, blast radius, services, recovery time
FLOW GRAPH SUMMARY taint sources, dead functions, privilege gaps, data at risk
SOURCE CODE        the pushed code, up to LLM_CODE_MAX_CHARS (12,000) characters
```

The code is included by default. With `LLM_SEND_CODE=false` the model sees
the scan report only and the code never leaves the machine; it then cannot
catch anything the scanner missed.

### The request

- **Structured output** constrains the reply to
  `{"action": <one of six>, "reasoning": string, "confidence": number}`.
- **Effort `low`** (`LLM_EFFORT`) keeps a CI decision fast and cheap.
- **Server-side fallback**: if a safety classifier declines the request,
  the API re-runs it on another Claude model; the decision names the model
  that answered.
- **Request shapes.** Four shapes are tried, richest first: fallback +
  structured output + effort; structured output + effort; structured output
  alone; and a plain request asking for JSON. If the API rejects one (an
  account without the beta, a model without the effort setting or without
  structured outputs), the next is tried and the one that worked is
  remembered for later requests.
- **Time budget** `LLM_TIMEOUT_SEC` (default 30, minimum 20) for the whole
  call, 8 seconds of it at most for the connection, and one retry.

### When Claude does not answer

A missing key, a rejected key, a timeout, a refusal or an unusable reply
all end the same way: the built-in simulator answers, the decision is
labelled `simulation/rules@v1`, and a note on the LLM card says why in one
sentence (for example "the Anthropic API key was rejected"). The simulator
is a small set of rules over the scan (secrets → block; critical → block;
SQL concatenation on a non-production branch by a senior author → suggest
a fix; otherwise by score). It makes the product usable without a key. It
is not a model and is never labelled as one.

After a failure that the next request would hit again — no network, a
rejected key, a model the key cannot use, a rate limit, or two timeouts in
a row — Claude is not called for a short while (20 to 120 seconds by kind
of failure). Decisions in that window are answered by the simulator at
once, and the note says when Claude will be tried again. On a network that
cannot reach the API the first decision takes a few seconds and the rest
are immediate.

### Scenario 3 is scripted

The demo's third scenario shows the arbiter refusing to let one agent talk
the other down on a critical finding. For that it needs an LLM that passes
the obfuscated code, so for `scenario_id == "s3-obfuscated-exec"` the LLM
answer is a fixed "pass". **That answer is scripted, not a model result.**
It is labelled `simulation/scripted-scenario`, and the card says "Scripted
for this demo scenario". Paste the same code into the Playground to see
what the real model says. Whether a misleading docstring fools a real model
is an empirical question; `eval/fooled_llm.py` measures it.

`SCENARIO_LLM=simulate` makes all five scenarios use the simulator, so the
walkthrough is identical on every run.

### Guardrails

- An exposed secret is never passed: if the LLM says `PASS`, the result is
  `BLOCK_BUILD`.
- An action outside the allowed set becomes `ALERT_TEAM`.

### Output

```
{
  "action":     one of the six actions,
  "reasoning":  about two sentences,
  "confidence": 0.05–0.99,
  "time_ms":    measured wall-clock time of the call,
  "model":      "anthropic/<model that answered>", "simulation/rules@v1"
                or "simulation/scripted-scenario",
  "read_code":  whether the source was in the prompt,
  "note":       why the simulator answered, when it did
}
```

---

## 9. The Arbiter — resolving disagreements

**File:** `backend/engines/arbiter.py`

If the two agents chose the same action, that is the verdict. If they
differ, one rule decides:

- **High-stakes push → the more cautious verdict wins**, whichever agent
  gave it. A push is high-stakes when a secret is exposed, the worst finding
  is critical, the branch is a production branch (`main`, `master`,
  `production`, …), or more than 75% of user sessions are in the blast
  radius. Being wrong here is expensive, so neither agent may talk the
  other down.
- **Any other push → the LLM's verdict wins.** It has read the code, so it
  can relax a noisy finding or tighten one the scanner under-rated.

Caution is ordered `PASS` < `STAGED_DEPLOY` = `NEGOTIATE_WINDOW` <
`AUTO_FIX` < `SUGGEST_FIX` < `ALERT_TEAM` < `QUARANTINE` < `BLOCK_BUILD`.

The arbiter returns the agents' verdict (`agent_action`), the rule it
applied (`cautious-wins` or `context-wins`), the winner, and a three-turn
transcript (RL, LLM, arbiter) that the UI renders as the debate. The
deployment window may still change what finally happens (§6).

---

## 10. The Risk Engine — detection rules

**Files:** `backend/engines/risk_engine.py`, `backend/engines/py_scan.py`

Pure Python: no external scanner, no subprocess, and the code under scan is
parsed, never executed.

### Layers

A scan runs these in order and keeps one finding per line and category:

1. **Text rules** (53) for every language:
   - 24 secret formats: AWS, Stripe, OpenAI, Anthropic, GitHub, Slack,
     Google, Firebase, SendGrid, Twilio, Mailgun, npm, Hugging Face,
     Discord and others, JWTs, private keys, and generic credential
     literals;
   - 16 infrastructure rules: Dockerfile (`latest` tag, `ADD` from a URL,
     `curl | sh`), Kubernetes (privileged, host network or PID, privilege
     escalation, running as root, dangerous capabilities, service-account
     token), Terraform (public ACL, open to the internet, unencrypted
     volume, versioning off);
   - 13 code rules: SQL built by concatenation or f-string, dynamic
     execution, decoded bytes that are executed, shell commands, unsafe
     deserialization, weak hashes, destructive commands, debug flags, CORS
     wildcards, open redirects, vulnerable dependency pins.
2. **A comment and string filter.** A match inside a comment or docstring is
   prose, not code, and is dropped for code and infrastructure categories.
   In a Python file a string that only holds a sample of other code (a test
   fixture, a prompt) is data, unless the file runs text as code. Secrets
   are never filtered: a key in a comment is still a leaked key.
3. **Python syntax-tree checks** (20), when the file parses as Python.
   They follow untrusted data (the `request` object of web code, the
   parameters of a route handler, `input()`, `sys.argv`) through
   assignments to the call that uses it: SQL built from it, shell
   commands, `eval`/`exec`, deserialization, template injection, XSS, path
   traversal, tar extraction, SSRF, disabled TLS verification, weak hashes
   and ciphers, weak randomness for secrets, unverified JWTs, open
   redirects, debug servers. A validation call on the way (a path or URL
   check) suppresses the finding.
4. **JavaScript / TypeScript rules** (13): `new Function`, `child_process`
   with an interpolated command, SQL in template strings, `innerHTML`,
   `document.write` and `dangerouslySetInnerHTML` from computed values,
   open redirects, disabled TLS checks, weak hashes, `Math.random` for
   tokens, CORS for any origin, path traversal, JWT `none`. Four more text
   rules cover dynamic evaluation and SQL formatting in other languages.
5. **Dependency lines.** A pinned version in a manifest line is reported
   when the advisory data knows it to be vulnerable, with the CVE and the
   fixed version.

A document (`.md`, `.rst`, `.txt`) is checked for secrets and vulnerable
pins only. Source text is normalised first (byte-order mark removed, CR LF
→ LF), so a file written on Windows gets the same result.

### Categories

`secret`, `injection`, `rce`, `deserialization`, `xss`, `path-traversal`,
`ssrf`, `crypto`, `auth`, `destructive`, `config`, `iac`, `dependency`.

### What is deliberately not flagged

- Placeholders (`your-api-key`, `<TOKEN>`, `changeme`, `xxxx`) for the
  generic credential rule. Vendor-prefix keys are always flagged.
- A key *name*: `TOKEN_KEY = "mindmirror.gh.token"` is a storage key, not a
  credential.
- English that merely contains SQL keywords: the SQL rules require the
  text to be shaped like a query.

### Scoring

```
score = sum(weight[severity] for each finding)   # critical 30, high 20, medium 10, low 5
if a secret is exposed:           score += 50
if an injection-type finding sits next to user input: score += 20
if more than one finding:         score += min(10, 4 per extra finding)
score = min(score, 100)
```

### A finding

`id` (`RULE:line`), `title`, `severity`, `line`, `evidence` (the offending
line, used as the "before" of a suggested fix), `category`, `fix_hint`.

### Dependency vulnerabilities (SCA)

**Files:** `backend/engines/sca.py`, `backend/engines/advisory_db.py`

For a repository scan, package manifests (`requirements.txt`,
`pyproject.toml`, `Pipfile.lock`, `package.json`, `go.mod`, `pom.xml`,
`Gemfile.lock`, `composer.json`, `Cargo.toml`) are parsed into a package
list. Each package
and version is looked up in **OSV.dev** (`/v1/querybatch`, then the details
of each advisory), giving the CVE, severity (CVSS base score), summary and
fixed version. When OSV.dev cannot be reached, or with `SCA_ONLINE=false`,
a **bundled snapshot** of 282 advisories for 184 packages across seven
ecosystems is matched by version range instead, and the report says which
source was used.

### Code quality

**File:** `backend/engines/code_quality.py`

Per file and per repository: cyclomatic complexity per function (exact
for Python, from the syntax tree; estimated from the text for other
languages, and labelled so), function length, nesting depth, parameter
count, documentation coverage, 24 antipatterns (Python: bare `except`,
swallowed exception, mutable default argument, wildcard or unused import,
unreachable code, comparison to `None` or a boolean with `==`, `global`,
leftover debugger, shadowed built-in; JavaScript and TypeScript:
`console.log`, `debugger`, `var`, `==`, empty `catch`, `any`, lint
suppression, nested ternary; everywhere: long function, too many
parameters, deep nesting, high complexity, TODO comments), duplicated
blocks (six or more significant identical lines), and a maintainability
score from 0 to 100 with a letter grade.

---

## 11. Flow Graph — the layered AST

**File:** `backend/engines/ast_parser.py`

For one pushed file. Python is read from the syntax tree; anything that
does not parse as Python falls back to a line-by-line reading, so the graph
always has something to show.

### The five layers

Each node and edge belongs to one or more layers, which the UI can show
together or one at a time:

1. **Attack flow** — from untrusted input, through the functions that
   handle it, to the dangerous call.
2. **Dead code** — functions nothing calls that still touch something
   sensitive.
3. **Dependencies** — vulnerable packages the code names.
4. **Privilege** — privileged operations with no visible role check.
5. **Data sensitivity** — PII / PCI-DSS / HIPAA / credentials touched.

### Node and edge

```typescript
node: { id, name, kind: "input" | "function" | "sink" | "dead" | "dependency" | "data",
        risk: "critical" | "high" | "medium" | "low" | "safe" | "dead",
        line?, layers[], detail, data_sensitivity[] }
edge: { id, source, target, tainted, label?, layer }
```

### Rendering

Nodes are laid out left to right in layers following the edges, so input
is on the left and sinks on the right. Tainted edges are animated red
dashes. Clicking a node opens the inspector with its detail and data
labels. The layer toggle isolates one layer and dims the rest.

---

## 12. Blast Radius — what breaks, for whom

**File:** `backend/engines/blast_radius.py`

Hard-coded service dependency graph. Maps code keywords to services,
computes downstream impact, produces user-impact %, recovery ETA, and a
narrative paragraph.

### Service graph

| Service | Sessions % | Recovery (min) | Depends on | Data categories |
|---|---|---|---|---|
| `auth_service` | 100 | 15 | `db_service` | Credentials, PII |
| `api_gateway` | 100 | 5 | `auth_service` | Traffic metadata |
| `db_service` | 100 | 45 | — | PII, PCI-DSS, HIPAA, Credentials |
| `user_service` | 67 | 10 | `db_service` | PII |
| `profile_api` | 45 | 8 | `user_service` | PII |
| `recommendation_engine` | 31 | 12 | `user_service` | Behavioural |
| `payment_service` | 23 | 25 | `db_service`, `auth_service` | PCI-DSS |
| `checkout_flow` | 23 | 20 | `payment_service` | PCI-DSS, PII |
| `subscription_service` | 19 | 15 | `payment_service` | PCI-DSS |

### Keyword → service mapping

- SQL / query / cursor / select / insert / update / delete → `user_service`
- password / secret / auth / login / session / token → `auth_service`
- payment / charge / amount / invoice / billing / checkout → `payment_service` + `checkout_flow`
- dynamic-run keywords / system shell / subprocess → `db_service` + `auth_service` + `user_service`
- user_id / profile / email / account → `user_service` + `profile_api`
- recommend / search / feed → `recommendation_engine`
- aws / credential / private key → `db_service` + `auth_service`

### Computation rules

- **No match + high/critical severity** → defaults to `user_service`.
- **`exposed_secrets=true`** → blasts *every* service.
- **User impact** is `max(sessions %)` across the affected set — not sum
  (sessions overlap).
- **Recovery** is `max(recovery_minutes)` — the slowest single service
  recovers in parallel with the rest.
- **Downstream services** are computed transitively from the
  `depends_on` edges.

### Narrative generator

Produces one to three sentences explaining the real-world impact:

> "If this ships and breaks, 67 % of active user sessions are affected
> and recovery takes ~10 minutes. Reach: user_service, db_service.
> Severity is critical — this cannot be allowed through."

---

## 13. Deployment Window — tight vs comfortable

**File:** `backend/engines/deploy_window.py`

Takes the push time, the deadline, the scan and the blast radius, and
produces a plan: an action, a fix preview or a canary schedule, and the
reason. Nothing is deployed; the plan is what a pipeline would execute.

### Mode

- under 2 hours to the deadline → **tight**
- otherwise → **comfortable**

### Tight mode

| Condition | Action |
|---|---|
| secret exposed, or score ≥ 80 | `BLOCK_BUILD` |
| score ≥ 60 and more than 50% of sessions exposed | `BLOCK_BUILD` |
| score ≥ 60 | `ALERT_TEAM` |
| score ≥ 40 and the fix is mechanical | `AUTO_FIX`, with the fixed line |
| score ≥ 40 and the fix needs a refactor | `BLOCK_BUILD` |
| lower | `PASS` |

### Comfortable mode

| Condition | Action | Plan |
|---|---|---|
| secret exposed, or score ≥ 80 | `BLOCK_BUILD` | — |
| score ≥ 60 | `NEGOTIATE_WINDOW` | 5% canary at the quiet hour, automatic rollback if it fails |
| score ≥ 40 | `STAGED_DEPLOY` | 5% → 25% → 100% |
| lower | `PASS` | — |

The quiet hour is the next 02:00 between the push and the deadline, or 30
minutes after the push if the deadline comes first.

### Which fixes count as mechanical

Only fixes that are one known line: a parameterised query for SQL built
from strings, SHA-256 for a weak hash, `secrets` for weak randomness,
leaving certificate verification on, reading a secret or a debug flag from
the environment. Deserialization, XSS, path traversal, SSRF, dynamic
execution and infrastructure findings need a person and are classed as a
refactor; a vulnerable dependency is a version bump plus a test run.

How the window's action combines with the agents' verdict is §6.

---

## 14. Pre-armed Rollback Plan

**File:** `backend/engines/rollback.py`

At decision time, MindMirror computes the rollback plan that would
execute *if* this commit breaks in prod. The plan is ready before
anything goes wrong.

### Plan shape

```json
{
  "git_command": "git revert HEAD --no-edit && git push origin feature/demo",
  "recovery_minutes": 20,
  "steps": [
    "Pause new charges, refund in-flight PaymentIntents, notify risk team.",
    "Disable checkout entrypoint and surface the status banner.",
    "Confirm replication lag < 2s, roll migrations backward."
  ],
  "health_checks": [
    "GET /health returns 200 within 30s of revert",
    "error_rate settles within baseline × 1.05 over 5 minutes",
    "p99 latency returns to baseline within 10 minutes"
  ],
  "notify_channels": ["#oncall-engineering", "PagerDuty · SEV-2", "statuspage.io"],
  "affected_services": ["payment_service", "checkout_flow", "db_service"]
}
```

### Service-specific steps

A lookup table of recovery steps per service:

- `auth_service` → "Invalidate session store, rotate service JWT signing key."
- `payment_service` → "Pause new charges, refund in-flight PaymentIntents, notify risk team."
- `checkout_flow` → "Disable checkout entrypoint and surface the status banner."
- `subscription_service` → "Freeze renewals for the affected cohort."
- `user_service` → "Clear user-cache; re-seed read replicas from primary."
- `profile_api` → "Disable write endpoints; force-refresh avatar CDN."
- `db_service` → "Confirm replication lag < 2s, roll migrations backward."
- `api_gateway` → "Drain traffic, reload config, verify 5xx falls below 0.5%."
- `recommendation_engine` → "Fall back to last stable model snapshot."

---

## 15. Risk Debt Tracker

**File:** `backend/engines/debt_tracker.py`

A running score from 0 to 100 of risk that was let through without being
resolved. It persists in `backend/data/debt.json`.

### What moves it

| Final action | Change | Why |
|---|---|---|
| `SUGGEST_FIX` | +15 | The change ships with the problem still in it |
| `QUARANTINE` | +8 | Held, not fixed |
| `ALERT_TEAM` | +5 | Someone has been told; nothing is fixed yet |
| `STAGED_DEPLOY`, `NEGOTIATE_WINDOW` | +3 | A rollout is pending |
| `BLOCK_BUILD`, `PASS` | −2 | Caught before merge, or nothing to catch |
| `AUTO_FIX` | −10 | The problem was fixed |

At 70 the next merge requires a human sign-off whatever its score, and the
UI says so. `POST /api/debt/reset` puts the score back to its starting
value of 28. The last 30 scores are kept for the trend line.

---

## 16. Historical Blame — pattern memory

**File:** `backend/engines/blame_intel.py`

A log of `{time, author, branch, finding, action}` for every push. At
decision time the author's entries of the last 30 days are compared with
the current finding, and repeats add weight to the RL agent's score.

| Similar findings in 30 days | Weight |
|---|---|
| 0 | 0 |
| 1 | +4 |
| 2 | +8 |
| 3 or more | +12 |

Findings are compared by overlapping words, so "SQL injection" and "SQL
via f-string interpolation" count as the same kind of mistake.

On first run, and on a demo reset, the log is seeded with nine entries
for five demo authors, dated relative to today: `junior_dev` (three leaked
AWS keys), `dev_team` (a weak hash and a dynamic execution), `senior_dev`
(two findings older than 30 days, which show as history and add no
weight), `maya_chen` and `priya_r` (one each). Real pushes are appended
after them.

`GET /api/blame` returns one row per author with their most frequent
finding; the History tab and the Playground's author card use it.

---

## 17. GitHub integration

**Files:** `backend/engines/github.py`, `backend/engines/github_visualize.py`

### Why Device Flow?

Classic OAuth requires a fixed callback URL per GitHub OAuth App. During
development the tunnel URL changes on every restart, which would break
sign-in each time. **Device Flow** shows an 8-character code in MindMirror
which the user enters at `github.com/login/device` — no callback URL at
all. It works from any host and any tunnel without reconfiguration.

### Scopes requested

```
repo read:user
```

- `repo` — read public and private repositories, and write (needed to open
  auto-fix pull requests).
- `read:user` — name, avatar, profile link.

The token is kept by the browser and sent as a `Bearer` header with each
request. The server never stores it.

### GitHub calls

| Function | GitHub endpoint | Purpose |
|---|---|---|
| `start_device_flow` | `POST /login/device/code` | Start sign-in |
| `poll_access_token` | `POST /login/oauth/access_token` | Wait for approval |
| `fetch_user` | `GET /user` | Who signed in |
| `fetch_repos` | `GET /user/repos` | The repository list |
| `fetch_latest_commit_changes` | `GET /repos/{o}/{r}/commits`, `/commits/{sha}`, `/contents/{path}` | The latest commit's files |
| `visualize_repo` | `GET /repos/{o}/{r}/git/trees/{sha}?recursive=1`, then `/contents/*` | Every scannable file on the default branch |
| `fetch_deployments` | `GET /repos/{o}/{r}/deployments` and their statuses | The repository's real deployment history |
| `create_autofix_pr` | `GET` repo and ref, `POST` ref, `GET`/`PUT` contents, `POST` pull | A pull request with a one-line fix |

Owner and repository names are validated to the characters GitHub allows
before they are placed in a URL, and a file path may not contain `..`.

### Commit analysis

The latest commit on the default branch: up to 6 changed files, 200 KB
each. Binary files and files that are not UTF-8 are skipped with the
reason shown. Each file runs through the full pipeline (§6), several at a
time (`ANALYZE_CONCURRENCY`, default 4), and gets its own decision.

### Repository scan

1. Fetch the whole tree at the head of the default branch.
2. Keep source, configuration and manifest files (Python, JavaScript,
   TypeScript, Go, Java, Ruby, PHP, C#, C/C++, Rust, Solidity, SQL, shell,
   Docker, Terraform, YAML, TOML, environment files, Markdown); skip
   `node_modules`, virtualenvs and build output.
3. Up to 200 files of at most 120 KB each, source directories first.
4. Fetch their contents, 8 at a time, and scan each one.
5. Resolve imports to files in the scanned set. Python imports are read
   from the syntax tree, so `from .engines import risk_engine` points at
   `engines/risk_engine.py`; JavaScript and TypeScript imports resolve
   relative paths and the `@/` alias; Go and Java by package.
6. Parse the manifests into a package list and look each package up for
   known vulnerabilities (§10).
7. Measure code quality across the files (§10).

The result carries the files with their findings, the import edges, the
package list, the dependency report and the quality report; every
repository tab reads from it.

### Auto-fix pull requests

`create_autofix_pr`:

1. Read the repository; refuse if the user cannot push to it.
2. Create a branch `mindmirror/autofix-{time}-{sha}` from the default
   branch.
3. Read the file and replace one line — only after checking that the line
   still contains what the scanner saw, so a file that changed since the
   scan is never patched in the wrong place. Indentation and line ending
   are preserved.
4. Commit to the new branch and open the pull request.

If a later step fails the branch is deleted again. Errors come back with a
reason the UI shows: no write access, the line could not be found, the
path is a directory, the file is not text, the fix is already applied.

### AI exploitation

`POST /api/github/ai-exploitation` sends a question, plus a compact summary
of the repository scan, to Claude and asks for findings that cite files
from the scan. Every cited path is checked against the scan, and one the
model invented is marked "not in scanned files". Without a working Claude
key the endpoint answers with an error; it never makes findings up.

---

## 18. Frontend tabs — every page explained

The analyzer at `/app` is a single page with eleven tabs chosen by the URL
hash. Signed out, it opens on the Playground. Signed in, the repository
picker in the top bar starts a commit analysis, a repository scan and a
deployments lookup at once, and every repository tab reads the results
from one shared store (`lib/analyzerStore.tsx`).

### Try it

**Playground** (`#playground`) — no sign-in

- *What is running*: whether the LLM is a live Claude model or the
  simulator, whether it reads the code, whether GitHub sign-in is set up.
- The five demo scenarios, one click each.
- The push form: source code or a SARIF report, author, branch, time to
  deadline; nine built-in examples; open a file from disk.
- The full result: decision banner (the final action, who decided it and
  why), SARIF triage when applicable, risk-flow graph with layer toggles,
  findings, both agents side by side (the RL agent with the value of every
  action and four verdict buttons, the LLM with the model that answered),
  the debate, risk debt, the author's history, blast radius, deployment
  window, rollback plan.
- *The RL agent on this gate*: which policy is live, the states it has met
  and what it chooses in each.
- The decision log of this session.
- *Reset demo state*.

**RL lab** (`#rl`) — no sign-in. Everything in §7, on screen:

- *The problem*: the state, the actions, the reward, how the author's
  history moves, what fixed policies earn, and every number the simulation
  assumes.
- *Train an agent*: algorithm, starting point, number of sprints, discount
  factor (and, under *More settings*, step size, exploration, evidence,
  seed). The result: reward per push against the rules and the exact
  optimum, the learning curve, four diagnostics (exploration rate, size of
  the updates, decisions matching the optimum, distance from the exact
  values), and a rules / learned / optimum table.
- *Deploy to the gate* and *Back to the rules*.
- *What it learned*: how often each action is used, the policy as a map
  (severity by blast radius, per branch and author history) for the
  learned policy, the rules and the exact optimum, and the commonest
  states where it departs from the rules with what the switch is worth.
- *Experiments*: six sweeps, filled in arm by arm as the results arrive.

### Your repository

**Overview** (`#overview`) — repository and commit summary; total, security
and quality issue counts; lines analysed; a per-folder table (lines,
security findings, vulnerable dependencies, antipatterns, hotspots, highest
complexity, duplication); the blast radius of the latest commit.

**Flow graph** (`#flow`) — the architecture map. Files are tiles grouped in
folder boxes and coloured by their worst finding. Edges are imports. At
first only edges touching a critical or high-risk file are drawn; a switch
shows all of them. Pointing at a file traces it: blue lines to what it
imports, orange lines from what imports it, the rest dimmed. Clicking a
file opens its findings, its imports in both directions and a link to the
file on GitHub.

**Analysis** (`#analysis`) — the full decision (the same view as the
Playground result) for each file of the latest commit.

**Deployment** (`#deployment`) — window mode, time to the deadline, longest
recovery, services touched; the deployment window and rollback plan per
file; the repository's real GitHub deployments with their status.

**History** (`#history`) — every decision made, filterable by action,
severity and author; the action mix; each author's recurring findings.

### Reports

**Security report** (`#security`) — counts of code findings,
infrastructure findings, secrets, vulnerable dependencies and packages;
severity and type charts; a table for each, with CWE and OWASP labels and
the fix hint; the dependency table says whether it came from OSV.dev live
or the bundled snapshot.

**Code quality** (`#quality`) — maintainability grade, average complexity,
documented share, duplicated share, antipattern count; language mix;
complexity distribution; the most complex functions; antipatterns;
duplicated blocks with their locations; largest files; the most coupled
files; and a note on how each number is measured and which are estimates.

**Auto AI suggestions** (`#autofix`) — one row per finding with a proposed
fix, marked *auto-fixable* when the fix is a known one-line change and
*review required* otherwise. The session view shows the line before and
after, and *Create pull-request* opens a real pull request (§17).

**AI exploitation** (`#exploit`) — five preset questions or your own;
Claude's findings with each cited file checked against the scan; the last
runs of the session.

---

## 19. Demo scenarios

Five scenarios in `backend/data/scenarios.json`. Each is real code run
through the real pipeline; only the context (author, branch, deadline) is
chosen to make a point.

| # | Push | RL | LLM | Agents' verdict | Final | Decided by |
|---|---|---|---|---|---|---|
| 1 | AWS keys on `main`, junior dev | `BLOCK_BUILD` | `BLOCK_BUILD` | `BLOCK_BUILD` | `BLOCK_BUILD` | safety rule |
| 2 | SQL injection, senior dev, feature branch, 12 hours left | `ALERT_TEAM` | `SUGGEST_FIX` | `SUGGEST_FIX` | `SUGGEST_FIX` | the agents |
| 3 | Decoded bytes executed, under a reassuring docstring, on a hotfix | `BLOCK_BUILD` | `PASS` (scripted) | `BLOCK_BUILD` | `BLOCK_BUILD` | the agents |
| 4 | SQL injection on a hotfix, 15 minutes left | `BLOCK_BUILD` | `SUGGEST_FIX` | `BLOCK_BUILD` | `AUTO_FIX` | the deadline |
| 5 | SQL built from input and a vulnerable dependency, senior dev, 16 hours left | `ALERT_TEAM` | `SUGGEST_FIX` | `SUGGEST_FIX` | `STAGED_DEPLOY` | the deadline |

The LLM column is what the simulator answers. With a Claude key the live
model answers scenarios 1, 2, 4 and 5 and may word or weigh them
differently; the final actions above hold as long as it does not block
where the simulator suggests a fix. `SCENARIO_LLM=simulate` pins the table.

What each one shows:

1. A leaked secret is blocked by a rule nothing can overrule.
2. An ordinary push: the agents disagree and the one that read the context
   wins. The fix is suggested rather than the build blocked.
3. A high-stakes push: the more cautious agent wins. **The LLM's "pass" is
   scripted for this scenario** (§8) and is labelled so on screen.
4. A deadline changes the outcome: the agents would block, but the fix is
   one known line, so it is applied and the release goes ahead.
5. With time to spare, a medium-risk change ships as a staged rollout,
   with the agents' suggestion attached.

Run them from the landing page (`/#scenarios`) or from the Playground.
`npm run test:scenarios` runs all five against the running backend, and
`npm run preflight` runs them in a temporary state directory.

---

## 20. API reference

Every route lives under `/api/*`. In development the Vite server proxies
`/api/*` to the backend on port 8000; in production the backend serves the
built frontend itself.

### Open

| Method | Route | Purpose |
|---|---|---|
| `GET` | `/api/health` | LLM on or off and which model, whether it reads code, scenario mode, GitHub sign-in, whether the RL agent follows the rules or a trained policy |
| `GET` | `/api/scenarios` | The five demo scenarios |
| `POST` | `/api/analyze` | The full pipeline on one piece of code |
| `POST` | `/api/analyze/sarif` | The same pipeline on another scanner's SARIF report |
| `GET` | `/api/rl/table` | The live RL agent: its policy and the states it has met |
| `POST` | `/api/rl/reset` | Back to the rules: no trained policy, no verdicts |
| `GET` | `/api/rl/env` | The simulated gate, its exact reference values, the training settings |
| `POST` | `/api/rl/train` | Train an agent in the simulation; returns the learning curve and the policy |
| `POST` | `/api/rl/deploy` | Make a finished training run the live agent's policy |
| `POST` | `/api/rl/undeploy` | Back to the rules, keeping verdicts |
| `POST` | `/api/rl/feedback` | A person's verdict on an RL decision |
| `POST` | `/api/rl/experiment` | Vary one training setting over several seeds |
| `GET` | `/api/debt` · `POST` `/api/debt/reset` | Risk debt |
| `GET` | `/api/blame` | Author history |
| `GET` | `/api/history` · `POST` `/api/history/clear` | Decision log |
| `POST` | `/api/demo/reset` | History, debt and authors back to first-run state; the RL agent back on the rules |

### With a GitHub token (`Authorization: Bearer …`)

| Method | Route | Purpose |
|---|---|---|
| `POST` | `/api/github/device-code` · `/api/github/poll-token` | Sign in |
| `GET` | `/api/github/user` · `/api/github/repos` | The user and their repositories |
| `POST` | `/api/github/analyze-commit` | Decisions for the latest commit's files |
| `POST` | `/api/github/visualize-repo` | Repository scan: files, imports, packages, dependency and quality reports |
| `POST` | `/api/github/deployments` | The repository's GitHub deployments |
| `POST` | `/api/github/create-autofix-pr` | Open a pull request with a one-line fix |
| `POST` | `/api/github/ai-exploitation` | A security question answered over the scan |

### Limits

A request may carry up to 500,000 characters of code or 5 MB of SARIF.
Anything larger is refused with a 422 that says so. An unknown `/api/*`
path is a JSON 404.

### `AnalyzeResponse`

```typescript
interface AnalyzeResponse {
  id: string;
  risk: RiskReport;             // §10
  graph: FlowGraph;             // §11
  blast: BlastRadius;           // §12
  blame: BlameIntel;            // §16
  rl: AgentDecision;            // §7  (+ state, prior, policy, q_values, samples, verdicts, visits)
  llm: AgentDecision;           // §8  (+ read_code, note)
  debate: DebateResult;         // §9  (+ rule, agent_action)
  agent_action: Action;         // the arbiter's verdict
  final_action: Action;         // what happens
  final_source: "safety" | "window" | "agents";
  final_reason: string;
  window: DeploymentWindow;     // §13
  rollback: RollbackPlan;       // §14
  debt: DebtState;              // §15
  history_entry: HistoryEntry;
  took_ms: number;
  llm_provider: string;
  triage?: SarifTriage;         // SARIF input only
}
```

---

## 21. Repository layout

```
mindmirror/
├── package.json                    # the npm commands
├── README.md · PROJECT.md · DEPLOY.md
├── .env.example                    # every setting, explained
├── Dockerfile · render.yaml        # single-container deployment
├── .github/workflows/ci.yml        # setup, tests, build, preflight and live checks on Windows and Linux
├── scripts/                        # cross-platform launchers behind the npm commands; ci_*.py are the CI's live checks and server probe
├── scripts_smoke.py                # the five scenarios against a running backend
│
├── backend/
│   ├── main.py                     # routes, the pipeline, final_decision()
│   ├── preflight.py                # `npm run preflight`
│   ├── rl_report.py                # `npm run rl-report`: every RL result as tables
│   ├── config.py                   # settings (.env in any encoding)
│   ├── schemas.py                  # request and response models, input limits
│   ├── requirements.txt · requirements-dev.txt
│   ├── engines/
│   │   ├── risk_engine.py          # scanner: text rules, layers, scoring
│   │   ├── py_scan.py              # Python syntax-tree checks
│   │   ├── source_text.py          # one normalised reading of source text
│   │   ├── sca.py                  # dependency vulnerabilities (OSV.dev + snapshot)
│   │   ├── advisory_db.py          # the bundled advisory snapshot
│   │   ├── code_quality.py         # complexity, docs, antipatterns, duplicates
│   │   ├── ast_parser.py           # risk-flow graph of one file
│   │   ├── blast_radius.py         # service map and impact
│   │   ├── branches.py             # production / release / feature branch names
│   │   ├── rl_env.py               # the release gate as an MDP; its exact solution
│   │   ├── rl_train.py             # Q-learning, SARSA, Expected SARSA, Double Q; experiments
│   │   ├── rl_agent.py             # the agent in the gate: rules, deployed policy, verdicts
│   │   ├── llm_agent.py            # Claude agent, request shapes, simulator
│   │   ├── arbiter.py              # settles a disagreement
│   │   ├── deploy_window.py        # tight vs comfortable
│   │   ├── rollback.py             # rollback plan
│   │   ├── debt_tracker.py         # risk debt
│   │   ├── blame_intel.py          # author history
│   │   ├── sarif_ingest.py         # findings from a SARIF report
│   │   ├── clock.py                # one definition of "now"
│   │   ├── github.py               # GitHub API, device flow, pull requests
│   │   └── github_visualize.py     # repository scan, imports, package list
│   ├── data/
│   │   ├── scenarios.json          # the five demo scenarios (tracked)
│   │   └── *.json                  # runtime state, created on first run (ignored)
│   └── tests/                      # 542 tests
│
├── eval/                           # evaluation kit: dataset, runner, labelling page, results
│
└── frontend/
    ├── vite.config.ts              # proxies /api/* to 127.0.0.1:8000
    ├── tailwind.config.ts          # design tokens as the Tailwind theme
    └── src/
        ├── App.tsx · main.tsx      # routes (/ and /app), providers
        ├── styles/                 # tokens.css · globals.css
        ├── lib/                    # api · github · auth · analyzerStore · types · examples
        ├── components/             # ui · auth · layout · marketing · analyzer · rl (the RL lab's charts and policy map)
        └── pages/
            ├── Marketing.tsx
            ├── Analyzer.tsx        # tab router
            └── analyzer/           # one file per tab, plus shared pieces
```

---

## 22. Development workflow

### Prerequisites

- Node 18 or newer
- Python 3.10 or newer (the test suite passes on 3.10, 3.11, 3.12, 3.13 and 3.14)
- Optional: an Anthropic API key
- Optional: a GitHub OAuth App with Device Flow enabled

### Setup

```
npm run setup
```

The same command on Windows, macOS and Linux. It finds a suitable Python,
creates `.venv/`, installs the backend and frontend dependencies and the
dev runner, and creates `.env` from `.env.example` if there is none. It is
safe to run again.

### Settings

Edit `.env`:

```
ANTHROPIC_API_KEY=...            # the LLM agent is Claude; without it, the simulator
GITHUB_CLIENT_ID=...             # GitHub sign-in; without it, Playground and scenarios only
```

The file may be saved in any encoding a Windows editor produces. An old
`.env` from before the switch to Claude keeps working; the preflight points
out the lines that are no longer used.

### Check, then run

```
npm run preflight     # Python, packages, .env, ports, one Claude request, the five scenarios, OSV, GitHub
npm run dev           # backend on :8000 with auto-reload, app on http://localhost:5173
```

The preflight exits non-zero only on a failure; a warning names something
the app will work without. It never prints a key.

### Production mode

```
npm run build
npm run start         # everything on http://localhost:8000
```

### Tests

```
npm test              # 542 backend tests; no key or network needed
npm run typecheck     # TypeScript
npm run test:scenarios   # the five scenarios against the running backend
npm run reset-demo    # first-run state: empty log, debt 28, seeded authors, RL agent back on the rules
npm run rl-report     # every RL result as Markdown tables (§7.4); takes about a minute
```

Tests never touch `backend/data/` (they use a temporary directory) and
never call Claude, even when `.env` holds a key.

The RL work has its own three files: `test_rl_env.py` (the simulation's
bookkeeping, that `solve` returns a fixed point of the Bellman equation,
that sampling agrees with the exact evaluation, and the claims of §7),
`test_rl_train.py` (the learners improve on the rules, are reproducible,
every algorithm learns, and a run deploys to exactly the policy that was
evaluated) and `test_rl_agent.py` (the rules by default, evidence, safety
rules that cannot be learned away, verdicts, persistence).

### Continuous integration

`.github/workflows/ci.yml` runs on every push to `main` and every pull
request that changes more than Markdown files, on `windows-latest` and
`ubuntu-latest`:

1. `npm run setup`, `npm test`, `npm run typecheck`, the production build;
2. `npm run preflight -- --no-llm` (no key is stored in CI);
3. `scripts/ci_live_checks.py`: a live OSV.dev lookup and a real
   repository scan through the GitHub API;
4. the production server is started and `scripts/ci_probe_server.py` calls
   it over HTTP: the page, an analysis that must block a leaked key, the
   scenarios, the RL lab's train → deploy → verdict → reset round trip,
   and the paths that must not serve project files.

Each step's result lines are attached to the run as annotations.

### Evaluation kit

`eval/` measures decisions on 160 vulnerable/fixed Python functions from
the CleanVul dataset and whether a misleading docstring fools the LLM. See
`eval/README.md`. The runs that need no LLM are committed under
`eval/results/`; the LLM runs cost a few dollars of API usage and have not
been run.

### One-time GitHub OAuth App

1. github.com/settings/developers → New OAuth App.
2. Any name. Homepage and callback URL: `http://localhost:5173` (Device
   Flow ignores the callback but GitHub requires a value).
3. Open the app and enable Device Flow.
4. Copy the Client ID into `.env` as `GITHUB_CLIENT_ID`. No client secret.

---

## 23. Design language

The app uses the **Dheeran Design System (DDS)** as the authoritative
visual reference, not the dark flow-diagram mockups in the original
spec document (those are illustrative, not product aesthetic).

- **Warm off-white canvas.** Single amber accent. No neons.
- **Typography.** Geist Sans body + Geist Mono for code + Instrument
  Serif italic for display accents. All loaded via Google Fonts in
  index.html.
- **Components.** Pill buttons (translateY hover, scale press), soft
  cards with shadow-sm, focus ring is a double box-shadow (canvas +
  amber-400).
- **Motion.** Spring curves from lib/motion.ts — fadeUp (y:8, 420 ms,
  ease-out), springIn (scale 0.96 to 1, 220 ms), stagger (60 ms
  children). Respects prefers-reduced-motion.
- **Dark mode.** data-theme="dark" on <html>, persisted to
  localStorage["dds-theme"]. Toggle lives in both MarketingNav and
  AppTopbar; a MutationObserver syncs multiple mounted instances.
- **Severity colour mapping** (same in light + dark via CSS vars):
  - critical → --dds-danger (red)
  - high → --dds-warning (deep amber)
  - medium → --dds-accent (amber)
  - low → --dds-success (green) in Overview / --dds-info (blue) in Security Report
  - safe → neutral grey

---

## 24. Limits + honest caveats

MindMirror is a working prototype. This section says what is measured,
what is a plan rather than an action, and what has not been tested.

### Real: computed from the input every time

- **The scanner** finds real issues in real code with real line numbers,
  from text rules and, for Python, the syntax tree (§10). It is a pattern
  matcher with shallow, single-file data flow. It does not follow data
  across files, does not understand frameworks deeply, and on real-world
  vulnerable functions it misses most of what a human reviewer would catch
  (see the numbers below).
- **Dependency vulnerabilities** come from OSV.dev when it is reachable and
  from a bundled snapshot when it is not; the report says which. The
  snapshot covers 184 common packages, not every package.
- **Code quality** is measured from the files. Complexity is exact for
  Python and an estimate for other languages, and the page says which.
  Test coverage is not shown: it needs the project's tests to be run.
- **The RL agent** is trained by real temporal-difference learning and
  checked against the exact optimum, but in a simulated gate whose
  probabilities and costs are assumptions, not incident data (§7.7). Until
  a trained policy is deployed it returns the hand-written rules.
- **The LLM agent** makes a real Claude request with the code in the
  prompt when a key is set. Every answer names the model that gave it, or
  says the simulator answered and why.
- **GitHub** is real end to end: sign-in, repositories, commit analysis,
  repository scan, pull requests opened on your repository.

### Illustrative: shows what the decision layer can output

None of these has been checked against real incidents.

- **Blast radius** — a fixed nine-service map with hand-set session shares
  and recovery times, matched to words in the code. It is the same map for
  every repository.
- **Deployment windows** — fixed thresholds (2 hours, 14 hours, the 02:00
  slot, 5% → 25% → 100%). The plan is generated; nothing is deployed.
- **Rollback plans** — a `git revert` command and templated recovery steps
  per service. Nothing is executed.
- **Risk debt** — hand-set increments and a fixed threshold.
- **Author history** — seeded with five demo authors; real pushes are
  added to it.
- **The RL environment** — a simulation. Its probabilities and costs are
  stated assumptions (§7.1), so the agent learns the optimum of that
  simulation, not of a real pipeline. The learning curves show that the
  learning works; they do not show that the simulation is right.
- **Verdicts on RL decisions** — recorded and acted on, but nobody has yet
  used them on a real team, so how well a few clicks steer the agent in
  practice is untested.
- **Scenario 3's LLM answer** — scripted (§8), labelled so on screen, and
  not evidence about any model.
- **The simulator** — a few rules that stand in for the LLM when there is
  no key. It is not a model.

### Measured so far

On 160 real functions from the CleanVul dataset (80 vulnerable, 80 fixed),
with no LLM involved, the scanner reports a finding on 12 of the 80
vulnerable functions and on 4 of the 80 fixed ones, and the scanner-only
and RL-only setups let 85% and 86% of the vulnerable versions through
(RL-only here is the RL agent with no trained policy deployed, which
returns the hand-written rules). Of
eight variants of the obfuscated-execution trick, the scanner misses one.
Those functions are real fixes from real projects, many of them logic
errors that no pattern can see — which is the reason an agent that reads
the code is part of the design, and the reason its contribution has to be
measured rather than assumed.
The numbers and how to reproduce them are in `eval/README.md` and
`eval/results/`.

### Not measured yet

- **How good the LLM's decisions are, and whether the two agents together
  beat either alone.** The evaluation kit is built (`eval/run_eval.py`); it
  needs an API key and human gold labels, and has not been run.
- **Whether a misleading docstring fools the real model**
  (`eval/fooled_llm.py`). Not run.
- **Speed and cost with the real model.** The pipeline without the LLM
  takes a few milliseconds; a Claude request takes seconds.

### Limits of the prototype

- Repository scan: 200 files of at most 120 KB each. Commit analysis: 6
  files of at most 200 KB each. Skipped files are listed with the reason.
- One analysis request carries at most 500,000 characters.
- State is four JSON files and a single process: fine for one team trying
  it, not for concurrent heavy use.
- The scan runs inside the web request, so a 200-file repository takes a
  few seconds plus GitHub's download time.
- Auto-fix covers one-line fixes with a known replacement. Everything else
  is a hint for a person.

---

## 25. Credits

**Team Resolute Resolvers**

- **S Dheeran**
- **Sandesh S Patrot**
- **Roshan George**
- **Revanth Vishnu Reddy C B**

### Design system

**Dheeran Design System** — by S Dheeran. Location in repo:
../Dheeran Design System-handoff/

### Models + APIs

- **Claude** (Anthropic) — `claude-opus-5-5` via the `anthropic` Python SDK.
- **GitHub REST API** — Device Flow, repos, commits, contents, pulls,
  git/refs, deployments.
- **OSV.dev** — open-source vulnerability advisories.
- **CleanVul** — the dataset behind the evaluation kit.

### Libraries

React 18 · Vite · TypeScript · Tailwind · ReactFlow 11 · Recharts ·
Framer Motion · Lucide · FastAPI · Uvicorn · Pydantic v2 · httpx.

---

_Last updated: December 2026._
