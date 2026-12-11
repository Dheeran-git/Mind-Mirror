import { useCallback, useEffect, useRef, useState } from "react";
import { motion } from "framer-motion";
import {
  AlertTriangle,
  Boxes,
  FlaskConical,
  GraduationCap,
  Map as MapIcon,
  Play,
  Rocket,
  RotateCcw,
  Square,
} from "lucide-react";

import { api } from "@/lib/api";
import type { RlArm, RlEnv, RlEval, RlParams, RlPolicyInfo, RlRun } from "@/lib/types";
import { cx } from "@/lib/format";
import { Card, CardBody, CardHeader } from "@/components/ui/Card";
import { Chip } from "@/components/ui/Chip";
import { Button } from "@/components/ui/Button";
import { FieldLabel, SelectInput, TextInput } from "@/components/ui/Input";
import { Tabs } from "@/components/ui/Tabs";
import { useToast } from "@/components/ui/Toast";
import { ArmPlot, Diagnostics, LearningCurve } from "@/components/rl/charts";
import { PolicyMap } from "@/components/rl/PolicyMap";
import {
  ACTION_EFFECT,
  ACTION_NAME,
  RL_ACTIONS,
  describeFeatures,
  fmt,
  pct,
  signed,
} from "@/components/rl/shared";

const EPISODE_CHOICES = [20000, 60000, 200000];
const GAMMA_CHOICES = [0, 0.5, 0.8, 0.9, 0.95, 0.99];

/** What each experiment shows, in a sentence that the numbers on screen back up. */
const SWEEP_NOTE: Record<string, string> = {
  gamma:
    "With a discount factor of 0 the agent only weighs the push in front of it, so it ships serious findings behind a canary because that is cheapest now. An agent that values the future holds them for the team instead: that costs more today, and authors who are stopped push safer code afterwards. Close to 1 the values get large and take longer to learn.",
  algorithm:
    "Q-learning learns the value of the best policy while it explores. SARSA and Expected SARSA learn the value of the policy they are following, random moves included, which holds them back while exploration is high. Double Q-learning splits its samples over two tables.",
  init:
    "Started from the rules, the policy is never much worse than the rules. Started from nothing, it ends close behind after spending thousands of sprints far below them: fine in a simulator, not something to do on a live gate. Optimistic values make the agent try every action everywhere first, which uses up most of a short run.",
  step:
    "A constant step size never settles, because the last few noisy samples keep moving the values. The plain average (1 / n) earns as much as the default, but look at its value error: it never forgets its early, wrong targets, so its values stay far from the exact ones. The default step shrinks more slowly and gets both the policy and the values right.",
  explore:
    "Exploring costs reward while learning and buys a better policy afterwards. With epsilon fixed at 0.02 the agent earns the most while it trains and ends with the worst policy, because it rarely tries anything but what it already prefers. Exploring heavily finds the better policy; in a simulator the cost of that is free.",
  evidence:
    "By the end of a run it matters little whether small samples are trusted: 0 and 10 finish level. The requirement protects the early part of training, when one lucky streak can make a risky action look best, and the rare states. Asking for 100 samples leaves the rules in charge of all but the commonest states.",
};

const METRICS: { key: keyof RlEval; label: string; digits: number; hint: string }[] = [
  { key: "reward_per_push", label: "Reward per push", digits: 3, hint: "Value delivered minus what incidents cost." },
  { key: "delivered_per_push", label: "Value delivered per push", digits: 3, hint: "Value of shipped changes minus the friction of the gate's actions." },
  { key: "incident_cost_per_push", label: "Incident cost per push", digits: 3, hint: "Expected cost of the incidents that get through." },
  { key: "incidents_per_100", label: "Incidents per 100 pushes", digits: 2, hint: "How many pushes end in an incident." },
  { key: "blocked_per_100", label: "Blocked per 100 pushes", digits: 2, hint: "How many pushes the gate stops outright." },
  { key: "safe_blocked_per_100", label: "Safe changes blocked per 100", digits: 2, hint: "Blocks of changes that had no real problem." },
];

function ErrorNote({ text }: { text: string }) {
  return (
    <div
      role="alert"
      className="rounded-md border border-[color:rgba(208,52,44,0.3)] bg-danger-soft px-3 py-2 text-[13px] text-[color:var(--dds-danger-ink)] flex items-start gap-2"
    >
      <AlertTriangle className="w-4 h-4 mt-0.5 shrink-0" strokeWidth={1.75} />
      <div>{text}</div>
    </div>
  );
}

function Tile({ label, value, note }: { label: string; value: string; note: React.ReactNode }) {
  return (
    <div className="rounded-md border border-border p-3.5">
      <div className="text-[12px] text-ink-3">{label}</div>
      <div className="mt-1 text-[24px] leading-none font-semibold text-ink-1">{value}</div>
      <div className="mt-1.5 text-[12px] text-ink-3 leading-[1.45]">{note}</div>
    </div>
  );
}

export function RlLabTab() {
  const toast = useToast();
  const [env, setEnv] = useState<RlEnv | null>(null);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [params, setParams] = useState<Partial<RlParams>>({});
  const [run, setRun] = useState<RlRun | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [live, setLive] = useState<RlPolicyInfo | null>(null);
  const [deploying, setDeploying] = useState(false);

  useEffect(() => {
    let mounted = true;
    api
      .rlEnv()
      .then((e) => {
        if (!mounted) return;
        setEnv(e);
        setParams(e.defaults);
        setLive(e.policy);
      })
      .catch((e) => mounted && setLoadError(e instanceof Error ? e.message : String(e)));
    return () => {
      mounted = false;
    };
  }, []);

  const set = <K extends keyof RlParams>(key: K, value: RlParams[K]) => setParams((p) => ({ ...p, [key]: value }));

  const train = useCallback(async () => {
    setBusy(true);
    setError(null);
    try {
      setRun(await api.rlTrain(params));
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setBusy(false);
    }
  }, [params]);

  const deploy = async () => {
    if (!run) return;
    setDeploying(true);
    try {
      const out = await api.rlDeploy(run.run_id);
      setLive(out.policy);
      toast.push("Deployed. The gate's RL agent now follows this policy.");
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setDeploying(false);
    }
  };

  const undeploy = async () => {
    setDeploying(true);
    try {
      setLive((await api.rlUndeploy()).policy);
      toast.push("The gate's RL agent is back on the hand-written rules.");
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setDeploying(false);
    }
  };

  if (loadError) {
    return <ErrorNote text={`The RL lab could not load: ${loadError}`} />;
  }
  if (!env) {
    return <div className="text-[13px] text-ink-3">Loading the RL lab…</div>;
  }

  const isLive = !!run && live?.source === "trained" && live.run_id === run.run_id;

  return (
    <motion.div
      initial={{ opacity: 0, y: 6 }}
      animate={{ opacity: 1, y: 0 }}
      transition={{ duration: 0.25 }}
      className="flex flex-col gap-6"
    >
      <header className="flex flex-col gap-2">
        <div className="flex items-center gap-3 flex-wrap">
          <h1 className="text-[26px] font-semibold tracking-tight text-ink-1 m-0">RL lab</h1>
          <Chip tone={live?.source === "trained" ? "success" : "neutral"} dot>
            Gate is running: {live?.source === "trained" ? live.label : "the hand-written rules"}
          </Chip>
        </div>
        <p className="text-[14px] leading-[1.6] text-ink-2 max-w-[860px] m-0">
          The gate's RL agent is trained here. A release gate is simulated as a Markov decision process, an
          agent learns a policy for it by temporal-difference learning, and because the simulation is small
          enough to solve exactly, every result on this page is compared with the true optimum. A trained
          policy can then be deployed to the agent that judges real pushes.
        </p>
      </header>

      <EnvironmentCard env={env} />

      <Card>
        <CardHeader
          icon={<GraduationCap className="w-4 h-4" strokeWidth={1.75} />}
          title="Train an agent"
          subtitle="Runs in a sandbox on the server. The gate changes only when you deploy the result."
        />
        <CardBody className="pt-1 flex flex-col gap-5">
          <div className="grid grid-cols-2 lg:grid-cols-[1.2fr_1.2fr_1fr_1fr_auto] gap-3 items-end">
            <div>
              <FieldLabel>Algorithm</FieldLabel>
              <SelectInput value={params.algorithm} onChange={(e) => set("algorithm", e.target.value)}>
                {Object.entries(env.algorithms).map(([key, name]) => (
                  <option key={key} value={key}>
                    {name}
                  </option>
                ))}
              </SelectInput>
            </div>
            <div>
              <FieldLabel>Starting point</FieldLabel>
              <SelectInput value={params.init} onChange={(e) => set("init", e.target.value)}>
                {Object.entries(env.inits).map(([key, name]) => (
                  <option key={key} value={key}>
                    {name}
                  </option>
                ))}
              </SelectInput>
            </div>
            <div>
              <FieldLabel>Simulated sprints</FieldLabel>
              <SelectInput value={params.episodes} onChange={(e) => set("episodes", Number(e.target.value))}>
                {EPISODE_CHOICES.map((n) => (
                  <option key={n} value={n}>
                    {n.toLocaleString()}
                  </option>
                ))}
              </SelectInput>
            </div>
            <div>
              <FieldLabel>Discount factor</FieldLabel>
              <SelectInput value={params.gamma} onChange={(e) => set("gamma", Number(e.target.value))}>
                {GAMMA_CHOICES.map((g) => (
                  <option key={g} value={g}>
                    {g}
                  </option>
                ))}
              </SelectInput>
            </div>
            <Button onClick={train} loading={busy} className="justify-center whitespace-nowrap col-span-2 lg:col-span-1">
              {!busy && <Play className="w-4 h-4" strokeWidth={1.75} />}
              {busy ? "Training" : run ? "Train again" : "Train"}
            </Button>
          </div>

          <details className="group rounded-md border border-border">
            <summary className="cursor-pointer select-none px-3 py-2 text-[13px] text-ink-2 hover:text-ink-1">
              More settings: step size, exploration, evidence, seed
            </summary>
            <div className="grid grid-cols-2 md:grid-cols-4 xl:grid-cols-7 gap-3 px-3 pb-3 pt-1">
              <NumberField label="Step size" hint="alpha" value={params.alpha} step={0.05} onChange={(v) => set("alpha", v)} />
              <NumberField label="Step decay" hint="alpha / n^decay" value={params.alpha_decay} step={0.1} onChange={(v) => set("alpha_decay", v)} />
              <NumberField label="Exploration at start" hint="epsilon" value={params.epsilon_start} step={0.05} onChange={(v) => set("epsilon_start", v)} />
              <NumberField label="Exploration at end" hint="epsilon" value={params.epsilon_end} step={0.01} onChange={(v) => set("epsilon_end", v)} />
              <NumberField label="Decays over" hint="share of the run" value={params.explore_fraction} step={0.1} onChange={(v) => set("explore_fraction", v)} />
              <NumberField label="Evidence" hint="samples" value={params.min_evidence} step={5} onChange={(v) => set("min_evidence", v)} />
              <NumberField label="Seed" value={params.seed} step={1} onChange={(v) => set("seed", v)} />
            </div>
          </details>

          {error && <ErrorNote text={error} />}

          {!run ? (
            <p className="text-[13px] text-ink-3 leading-[1.6] m-0 max-w-[860px]">
              The agent plays {(params.episodes ?? 0).toLocaleString()} sprints of {env.horizon} pushes each. It
              never sees the model: only the state, its own action, the reward and the next state. In this
              simulation the hand-written rules earn {fmt(env.references.rules.reward_per_push)} per push and
              the exact optimum is {fmt(env.references.optimal.reward_per_push)}; the question is how much of
              that gap learning closes.
            </p>
          ) : (
            <RunResult run={run} />
          )}

          {run && (
            <div className="rounded-md border border-border bg-surface-2 px-4 py-3 flex items-center gap-3 flex-wrap">
              <div className="min-w-0 flex-1 text-[13px] leading-[1.55] text-ink-2">
                {isLive ? (
                  <>
                    <span className="text-ink-1 font-medium">This policy is live.</span> It decides in{" "}
                    {live?.states} states where it has enough samples; everywhere else, and for the two safety
                    rules, the gate behaves as before. Analyze a push in the Playground to see it at work.
                  </>
                ) : (
                  <>
                    <span className="text-ink-1 font-medium">Deploy this policy to the gate?</span> The RL agent
                    that judges real pushes will follow it wherever training gave it enough samples. An exposed
                    secret still always blocks.
                  </>
                )}
              </div>
              {isLive ? (
                <Button size="sm" variant="secondary" onClick={() => (window.location.hash = "#playground")}>
                  Open the Playground
                </Button>
              ) : (
                <Button size="sm" onClick={deploy} loading={deploying}>
                  {!deploying && <Rocket className="w-3.5 h-3.5" strokeWidth={1.75} />}
                  Deploy to the gate
                </Button>
              )}
              {live?.source === "trained" && (
                <Button size="sm" variant="ghost" onClick={undeploy} disabled={deploying}>
                  <RotateCcw className="w-3.5 h-3.5" strokeWidth={1.75} />
                  Back to the rules
                </Button>
              )}
            </div>
          )}
        </CardBody>
      </Card>

      {run?.policy && (
        <Card>
          <CardHeader
            icon={<MapIcon className="w-4 h-4" strokeWidth={1.75} />}
            title="What it learned"
            subtitle={`The learned policy differs from the rules in ${run.states.changed} states, which together cover ${pct(run.states.changed_share)} of pushes.`}
          />
          <CardBody className="pt-1 flex flex-col gap-6">
            <ActionMix run={run} />
            <PolicyMap run={run} env={env} />
            <ChangesTable run={run} />
          </CardBody>
        </Card>
      )}

      <ExperimentCard env={env} params={params} />
    </motion.div>
  );
}

function NumberField({
  label,
  hint,
  value,
  step,
  onChange,
}: {
  label: string;
  hint?: string;
  value: number | undefined;
  step: number;
  onChange: (v: number) => void;
}) {
  return (
    <div>
      <FieldLabel hint={hint}>{label}</FieldLabel>
      <TextInput
        type="number"
        step={step}
        value={value ?? ""}
        onChange={(e) => onChange(Number(e.target.value))}
        className="!h-9 font-mono !text-[13px]"
      />
    </div>
  );
}

// ------------------------------------------------------------ environment

function EnvironmentCard({ env }: { env: RlEnv }) {
  const ref = env.references;
  const rows: { name: string; note: string; ev: RlEval | null; value?: number }[] = [
    { name: "Always pass", note: "no gate at all", ev: ref.always_pass },
    { name: "Always block", note: "nothing ships", ev: ref.always_block },
    { name: "Random action", note: "", ev: ref.random },
    { name: "Hand-written rules", note: "what the gate does untrained", ev: ref.rules },
    { name: "Exact optimum, discount 0", note: "weighs only the current push", ev: ref.myopic },
    { name: `Exact optimum, discount ${ref.gamma}`, note: "what the learner should converge to", ev: ref.optimal },
    { name: "Best possible", note: "any policy, over one sprint", ev: null, value: ref.ceiling },
  ];
  return (
    <Card>
      <CardHeader
        icon={<Boxes className="w-4 h-4" strokeWidth={1.75} />}
        title="The problem: a release gate as a Markov decision process"
        subtitle={`One episode is a sprint: ${env.horizon} pushes by the same author. ${env.states.toLocaleString()} states, ${env.reachable_states} of which occur; ${env.actions.length} actions.`}
      />
      <CardBody className="pt-1 flex flex-col gap-5">
        <div className="grid grid-cols-1 lg:grid-cols-2 gap-5">
          <div>
            <div className="text-[11px] uppercase tracking-wider text-ink-3 font-medium mb-2">
              State: what the agent sees
            </div>
            <table className="w-full text-[12px] border-collapse">
              <tbody>
                {env.features.map((f) => (
                  <tr key={f.name} className="border-t border-border align-top">
                    <td className="py-1.5 pr-3 text-ink-1 whitespace-nowrap">{f.name}</td>
                    <td className="py-1.5 text-ink-3">{f.values.join(" · ")}</td>
                  </tr>
                ))}
              </tbody>
            </table>
            <p className="mt-2 text-[12px] text-ink-3 leading-[1.55]">
              These are the same six features the gate's agent reads off a real push. Whether the finding is a
              real problem is hidden from the agent.
            </p>
          </div>
          <div>
            <div className="text-[11px] uppercase tracking-wider text-ink-3 font-medium mb-2">
              Actions: what it can do
            </div>
            <table className="w-full text-[12px] border-collapse">
              <tbody>
                {RL_ACTIONS.map((a) => (
                  <tr key={a} className="border-t border-border align-top">
                    <td className="py-1.5 pr-3 text-ink-1 whitespace-nowrap">{ACTION_NAME[a]}</td>
                    <td className="py-1.5 text-ink-3">{ACTION_EFFECT[a]}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>

        <div className="grid grid-cols-1 lg:grid-cols-2 gap-5">
          <div className="text-[13px] leading-[1.65] text-ink-2">
            <div className="text-[11px] uppercase tracking-wider text-ink-3 font-medium mb-2">
              Reward and what happens next
            </div>
            <p className="m-0">
              <span className="font-mono text-[12px] text-ink-1">
                reward = value of the change delivered − friction of the action − cost of an incident
              </span>
            </p>
            <p className="mt-2 mb-0">
              A finding is real with a probability that grows with its severity. A real problem that is not
              removed becomes an incident with a probability set by the branch, and costs more the more
              severe it is and the more sessions it reaches.
            </p>
            <p className="mt-2 mb-0">
              The author's history then moves. Being stopped on a real problem teaches; shipping one
              unnoticed, or having it patched silently, makes it a habit. Authors with a worse history push
              riskier code, so an action that costs a little now can pay off over the next pushes. That is
              what makes this a sequential problem and not six independent choices.
            </p>
          </div>
          <div>
            <div className="text-[11px] uppercase tracking-wider text-ink-3 font-medium mb-2">
              What fixed policies earn here, computed exactly
            </div>
            <table className="w-full text-[12px] border-collapse">
              <thead>
                <tr className="text-left text-[11px] text-ink-3">
                  <th className="font-medium py-1 pr-3">Policy</th>
                  <th className="font-medium py-1 pr-3 text-right">Reward per push</th>
                  <th className="font-medium py-1 pr-3 text-right">Incidents /100</th>
                  <th className="font-medium py-1 text-right">Blocked /100</th>
                </tr>
              </thead>
              <tbody>
                {rows.map((r) => (
                  <tr key={r.name} className="border-t border-border">
                    <td className="py-1.5 pr-3">
                      <span className="text-ink-1">{r.name}</span>
                      {r.note && <span className="text-ink-4"> · {r.note}</span>}
                    </td>
                    <td className="py-1.5 pr-3 text-right font-mono tabular text-ink-1">
                      {fmt(r.ev ? r.ev.reward_per_push : r.value)}
                    </td>
                    <td className="py-1.5 pr-3 text-right font-mono tabular text-ink-2">
                      {r.ev ? fmt(r.ev.incidents_per_100, 1) : ""}
                    </td>
                    <td className="py-1.5 text-right font-mono tabular text-ink-2">
                      {r.ev ? fmt(r.ev.blocked_per_100, 1) : ""}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>

        <details className="rounded-md border border-border">
          <summary className="cursor-pointer select-none px-3 py-2 text-[13px] text-ink-2 hover:text-ink-1">
            Every number the simulation assumes
          </summary>
          <div className="px-3 pb-3 pt-1">
            <p className="mt-0 mb-2 text-[12px] text-ink-3 leading-[1.55] max-w-[820px]">
              None of these is fitted to real incident data. They are stated assumptions, and the learned
              policy is only as good as they are: change them in{" "}
              <span className="font-mono">backend/engines/rl_env.py</span> and the optimum changes with them.
            </p>
            <dl className="grid grid-cols-1 md:grid-cols-2 gap-x-6 gap-y-1 text-[12px] m-0">
              {Object.entries(env.model).map(([key, value]) => (
                <div key={key} className="flex gap-3 border-t border-border py-1.5">
                  <dt className="font-mono text-ink-2 shrink-0 w-[190px] truncate" title={key}>
                    {key}
                  </dt>
                  <dd className="m-0 font-mono text-ink-3 break-words min-w-0">{JSON.stringify(value).replace(/,/g, ", ")}</dd>
                </div>
              ))}
            </dl>
          </div>
        </details>
      </CardBody>
    </Card>
  );
}

// ------------------------------------------------------------------ a run

function RunResult({ run }: { run: RlRun }) {
  const f = run.final;
  const rules = run.references.rules;
  const best = run.references.optimal;
  const gain = f.reward_per_push - rules.reward_per_push;
  return (
    <div className="flex flex-col gap-5">
      <div className="grid grid-cols-2 xl:grid-cols-4 gap-3">
        <Tile
          label="Reward per push"
          value={fmt(f.reward_per_push)}
          note={
            <>
              {signed(gain)} against the rules ({fmt(rules.reward_per_push)})
            </>
          }
        />
        <Tile
          label="Of the exact optimum"
          value={pct(f.of_optimum, 1)}
          note={
            <>
              optimum {fmt(best.reward_per_push)}; closes {pct(f.gap_closed)} of the gap from the rules to the
              best possible
            </>
          }
        />
        <Tile
          label="Incidents per 100 pushes"
          value={fmt(f.incidents_per_100, 1)}
          note={
            <>
              rules {fmt(rules.incidents_per_100, 1)}, optimum {fmt(best.incidents_per_100, 1)}
            </>
          }
        />
        <Tile
          label="Safe changes blocked per 100"
          value={fmt(f.safe_blocked_per_100, 1)}
          note={
            <>
              rules {fmt(rules.safe_blocked_per_100, 1)}, optimum {fmt(best.safe_blocked_per_100, 1)}
            </>
          }
        />
      </div>

      <LearningCurve run={run} />
      <Diagnostics run={run} />

      <div className="overflow-x-auto scroll-tame">
        <table className="w-full text-[12px] border-collapse">
          <thead>
            <tr className="text-left text-[11px] uppercase tracking-wider text-ink-3">
              <th className="font-medium py-1.5 pr-3">In the simulated gate</th>
              <th className="font-medium py-1.5 pr-3 text-right">Hand-written rules</th>
              <th className="font-medium py-1.5 pr-3 text-right">Learned policy</th>
              <th className="font-medium py-1.5 text-right">Exact optimum</th>
            </tr>
          </thead>
          <tbody>
            {METRICS.map((m) => (
              <tr key={m.key} className="border-t border-border" title={m.hint}>
                <td className="py-1.5 pr-3 text-ink-2">{m.label}</td>
                <td className="py-1.5 pr-3 text-right font-mono tabular text-ink-2">{fmt(rules[m.key], m.digits)}</td>
                <td className="py-1.5 pr-3 text-right font-mono tabular text-ink-1 font-semibold">
                  {fmt(f[m.key], m.digits)}
                </td>
                <td className="py-1.5 text-right font-mono tabular text-ink-2">{fmt(best[m.key], m.digits)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>

      <p className="text-[12px] text-ink-3 leading-[1.6] m-0 max-w-[900px]">
        {run.algorithm_name}, {run.episodes.toLocaleString()} sprints ({run.steps.toLocaleString()} pushes) in{" "}
        {run.took_ms.toLocaleString()} ms; discount factor {run.params.gamma}, step size {run.params.alpha} / n
        <sup>{run.params.alpha_decay}</sup>, exploration {run.params.epsilon_start} falling to{" "}
        {run.params.epsilon_end}, seed {run.params.seed}. It visited {run.states.visited} of the{" "}
        {run.states.reachable} states that occur. While it was training and exploring it earned only{" "}
        {fmt(run.while_training.reward_per_push, 2)} per push with{" "}
        {fmt(run.while_training.incidents_per_100, 1)} incidents per 100: learning by trial and error is
        expensive, which is why it happens in a simulator and not on the live gate.
      </p>
    </div>
  );
}

function ActionMix({ run }: { run: RlRun }) {
  if (!run.mix) return null;
  const cols: { key: "rules" | "learned" | "optimal"; label: string }[] = [
    { key: "rules", label: "Hand-written rules" },
    { key: "learned", label: "Learned policy" },
    { key: "optimal", label: "Exact optimum" },
  ];
  const top = Math.max(...cols.flatMap((c) => Object.values(run.mix![c.key])));
  return (
    <div>
      <div className="text-[11px] uppercase tracking-wider text-ink-3 font-medium mb-2">
        How often each action is used
      </div>
      <div className="grid grid-cols-[120px_repeat(3,minmax(0,1fr))] gap-x-5 text-[12px]">
        <div />
        {cols.map((c) => (
          <div key={c.key} className="text-[11px] text-ink-3 pb-1">
            {c.label}
          </div>
        ))}
        {RL_ACTIONS.map((a) => (
          <div key={a} className="contents">
            <div className="py-1.5 border-t border-border text-ink-1">{ACTION_NAME[a]}</div>
            {cols.map((c) => {
              const share = run.mix![c.key][a] ?? 0;
              return (
                <div key={c.key} className="py-1.5 border-t border-border flex items-center gap-2">
                  <div className="flex-1 h-2 rounded-pill bg-[color:var(--dds-viz-1-soft)] overflow-hidden">
                    <div
                      className="h-full rounded-pill bg-[color:var(--dds-viz-1)]"
                      style={{ width: `${(share / top) * 100}%` }}
                    />
                  </div>
                  <span className="w-10 text-right font-mono tabular text-ink-2">{pct(share)}</span>
                </div>
              );
            })}
          </div>
        ))}
      </div>
    </div>
  );
}

function ChangesTable({ run }: { run: RlRun }) {
  const changes = run.changes ?? [];
  if (!changes.length) {
    return <p className="text-[13px] text-ink-3 m-0">The learned policy is the same as the rules.</p>;
  }
  return (
    <div>
      <div className="text-[11px] uppercase tracking-wider text-ink-3 font-medium mb-2">
        Where it departs from the rules: the most common states
      </div>
      <div className="overflow-x-auto scroll-tame">
        <table className="w-full text-[12px] border-collapse">
          <thead>
            <tr className="text-left text-[11px] uppercase tracking-wider text-ink-3">
              <th className="font-medium py-1.5 pr-3">State</th>
              <th className="font-medium py-1.5 pr-3 text-right">Of pushes</th>
              <th className="font-medium py-1.5 pr-3">Rules</th>
              <th className="font-medium py-1.5 pr-3">Learned</th>
              <th className="font-medium py-1.5 pr-3">Exact optimum</th>
              <th className="font-medium py-1.5 pr-3 text-right" title="What the exact model says the switch is worth, per decision">
                Worth
              </th>
              <th className="font-medium py-1.5 text-right" title="Training samples of the learned action and of the rules' action">
                Samples
              </th>
            </tr>
          </thead>
          <tbody>
            {changes.slice(0, 8).map((c) => (
              <tr key={c.state} className="border-t border-border align-top">
                <td className="py-2 pr-3 text-ink-2">
                  {describeFeatures(c.features)}
                  <div className="font-mono text-[11px] text-ink-4">({c.state})</div>
                </td>
                <td className="py-2 pr-3 text-right font-mono tabular text-ink-2">{pct(c.share, 1)}</td>
                <td className="py-2 pr-3 text-ink-3 whitespace-nowrap">{ACTION_NAME[c.rules]}</td>
                <td className="py-2 pr-3 text-ink-1 font-medium whitespace-nowrap">{ACTION_NAME[c.learned]}</td>
                <td className="py-2 pr-3 whitespace-nowrap text-ink-2">
                  {c.matches_optimal ? "same, or as good" : ACTION_NAME[c.optimal]}
                </td>
                <td
                  className={cx(
                    "py-2 pr-3 text-right font-mono tabular",
                    c.exact_gain < 0 ? "text-[color:var(--dds-danger-ink)]" : "text-ink-2"
                  )}
                >
                  {signed(c.exact_gain, 2)}
                </td>
                <td className="py-2 text-right font-mono tabular text-ink-3 whitespace-nowrap">
                  {c.samples[0].toLocaleString()} / {c.samples[1].toLocaleString()}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <p className="mt-2 text-[11px] text-ink-4 leading-[1.5]">
        "Worth" is what the exact model says the switch gains per decision, in discounted reward. A negative
        number is a mistake the learner made from too few or unlucky samples.
      </p>
    </div>
  );
}

// ------------------------------------------------------------ experiments

function ExperimentCard({ env, params }: { env: RlEnv; params: Partial<RlParams> }) {
  const [kind, setKind] = useState(env.sweeps[0]?.kind ?? "gamma");
  const [results, setResults] = useState<Record<string, (RlArm | null)[]>>({});
  const [running, setRunning] = useState<{ kind: string; arm: number } | null>(null);
  const [episodes, setEpisodes] = useState(30000);
  const [seeds, setSeeds] = useState(3);
  const [error, setError] = useState<string | null>(null);
  const stop = useRef(false);

  const sweep = env.sweeps.find((s) => s.kind === kind) ?? env.sweeps[0];
  const arms = results[kind] ?? sweep.arms.map(() => null);
  const done = arms.filter((a): a is RlArm => a != null);
  const complete = done.length === sweep.arms.length;

  const runSweep = async () => {
    stop.current = false;
    setError(null);
    setResults((r) => ({ ...r, [kind]: sweep.arms.map(() => null) }));
    try {
      for (let i = 0; i < sweep.arms.length; i++) {
        if (stop.current) break;
        setRunning({ kind, arm: i });
        const arm = await api.rlArm(kind, i, { ...params, episodes }, seeds);
        setResults((r) => {
          const next = [...(r[kind] ?? sweep.arms.map(() => null))];
          next[i] = arm;
          return { ...r, [kind]: next };
        });
      }
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setRunning(null);
    }
  };

  const best = done.length ? done.reduce((a, b) => (b.reward > a.reward ? b : a)) : null;
  const worst = done.length ? done.reduce((a, b) => (b.reward < a.reward ? b : a)) : null;
  const busy = running != null;

  return (
    <Card>
      <CardHeader
        icon={<FlaskConical className="w-4 h-4" strokeWidth={1.75} />}
        title="Experiments"
        subtitle="Vary one setting, hold the rest at the values chosen above, and train each variant with several seeds so a difference can be told from luck."
      />
      <CardBody className="pt-1 flex flex-col gap-4">
        <Tabs
          value={kind}
          onChange={(v) => !busy && setKind(v)}
          items={env.sweeps.map((s) => ({ value: s.kind, label: s.title }))}
          className="overflow-x-auto scroll-tame"
        />
        <div className="flex items-end gap-3 flex-wrap">
          <div className="min-w-0 flex-1 basis-[320px]">
            <div className="text-[15px] font-medium text-ink-1">{sweep.question}</div>
            <div className="text-[12px] text-ink-3 mt-0.5">
              {sweep.arms.length} variants × {seeds} seed{seeds === 1 ? "" : "s"} ×{" "}
              {episodes.toLocaleString()} sprints
            </div>
          </div>
          <div className="w-[150px]">
            <FieldLabel>Sprints per run</FieldLabel>
            <SelectInput value={episodes} onChange={(e) => setEpisodes(Number(e.target.value))} className="!h-9 !text-[13px]">
              {[10000, 30000, 60000].map((n) => (
                <option key={n} value={n}>
                  {n.toLocaleString()}
                </option>
              ))}
            </SelectInput>
          </div>
          <div className="w-[110px]">
            <FieldLabel>Seeds</FieldLabel>
            <SelectInput value={seeds} onChange={(e) => setSeeds(Number(e.target.value))} className="!h-9 !text-[13px]">
              {[1, 2, 3].map((n) => (
                <option key={n} value={n}>
                  {n}
                </option>
              ))}
            </SelectInput>
          </div>
          {busy ? (
            <Button size="sm" variant="secondary" onClick={() => (stop.current = true)}>
              <Square className="w-3.5 h-3.5" strokeWidth={1.75} />
              Stop after this one
            </Button>
          ) : (
            <Button size="sm" onClick={runSweep}>
              <Play className="w-3.5 h-3.5" strokeWidth={1.75} />
              Run experiment
            </Button>
          )}
        </div>

        {error && <ErrorNote text={error} />}

        <ArmPlot
          arms={arms}
          labels={sweep.arms}
          rules={env.references.rules.reward_per_push}
          ceiling={env.references.ceiling}
          running={running?.kind === kind ? running.arm : null}
        />

        {done.length > 0 && (
          <div className="overflow-x-auto scroll-tame">
            <table className="w-full text-[12px] border-collapse">
              <thead>
                <tr className="text-left text-[11px] uppercase tracking-wider text-ink-3">
                  <th className="font-medium py-1.5 pr-3">{sweep.title}</th>
                  <th className="font-medium py-1.5 pr-3 text-right">Reward per push</th>
                  <th className="font-medium py-1.5 pr-3 text-right">Incidents /100</th>
                  <th className="font-medium py-1.5 pr-3 text-right">Blocked /100</th>
                  <th className="font-medium py-1.5 pr-3 text-right">Decisions matching optimum</th>
                  <th className="font-medium py-1.5 pr-3 text-right" title="Mean gap between the learned and the exact value of the chosen action">
                    Value error
                  </th>
                  <th className="font-medium py-1.5 pr-3 text-right">Exact optimum</th>
                  <th className="font-medium py-1.5 text-right">Earned while training</th>
                </tr>
              </thead>
              <tbody>
                {done.map((a) => (
                  <tr key={a.index} className="border-t border-border">
                    <td className="py-1.5 pr-3 text-ink-1">{a.label}</td>
                    <td className="py-1.5 pr-3 text-right font-mono tabular text-ink-1">{fmt(a.reward)}</td>
                    <td className="py-1.5 pr-3 text-right font-mono tabular text-ink-2">{fmt(a.incidents, 1)}</td>
                    <td className="py-1.5 pr-3 text-right font-mono tabular text-ink-2">{fmt(a.blocked, 1)}</td>
                    <td className="py-1.5 pr-3 text-right font-mono tabular text-ink-2">{pct(a.optimal_actions)}</td>
                    <td className="py-1.5 pr-3 text-right font-mono tabular text-ink-2">{fmt(a.value_error, 2)}</td>
                    <td className="py-1.5 pr-3 text-right font-mono tabular text-ink-3">{fmt(a.exact_optimum)}</td>
                    <td className="py-1.5 text-right font-mono tabular text-ink-3">{fmt(a.while_training, 2)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}

        <div className="text-[13px] leading-[1.6] text-ink-2 max-w-[900px]">
          {complete && best && worst && best.index !== worst.index && (
            <p className="mt-0 mb-1.5 text-ink-1">
              Best here: <span className="font-medium">{best.label}</span> at {fmt(best.reward)} per push. Worst:{" "}
              <span className="font-medium">{worst.label}</span> at {fmt(worst.reward)}, a difference of{" "}
              {fmt(best.reward - worst.reward)}.
            </p>
          )}
          <p className="m-0 text-ink-3">{SWEEP_NOTE[kind]}</p>
        </div>
      </CardBody>
    </Card>
  );
}
