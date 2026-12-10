import { useState } from "react";
import {
  CartesianGrid,
  Legend,
  Line,
  LineChart,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";
import { GraduationCap, Play } from "lucide-react";

import { api } from "@/lib/api";
import type { RlTraining, RlTrainingChange } from "@/lib/types";
import { Card, CardBody, CardHeader } from "@/components/ui/Card";
import { Chip } from "@/components/ui/Chip";
import { Button } from "@/components/ui/Button";
import { SelectInput } from "@/components/ui/Input";

const RUNS = [
  { episodes: 5000, label: "5,000 pushes" },
  { episodes: 20000, label: "20,000 pushes" },
  { episodes: 60000, label: "60,000 pushes" },
];

const pct = (x: number) => `${Math.round(x * 100)}%`;

function describe(c: RlTrainingChange): string {
  const f = c.features;
  return [`risk ${f.risk}`, `severity ${f.severity}`, `blast ${f.blast}`, f.branch]
    .filter(Boolean)
    .join(" · ");
}

/** Runs Q-learning on synthetic pushes in a sandbox and charts how often
 *  each agent picks the action the reward function rates best. */
export function RlTrainingCard() {
  const [episodes, setEpisodes] = useState(20000);
  const [run, setRun] = useState<RlTraining | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const train = async () => {
    setBusy(true);
    setError(null);
    try {
      setRun(await api.rlTrain(episodes));
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setBusy(false);
    }
  };

  const data = run?.curve.map((p) => ({
    episode: p.episode,
    learning: Math.round(p.optimal_rate * 1000) / 10,
    baseline: Math.round(p.baseline_optimal_rate * 1000) / 10,
    scratch: Math.round(p.scratch_optimal_rate * 1000) / 10,
  }));

  return (
    <Card>
      <CardHeader
        icon={<GraduationCap className="w-4 h-4" strokeWidth={1.75} />}
        title="Watch the RL agent learn"
        subtitle="A training run on synthetic pushes, in a sandbox: the live agent above is not touched. Three agents see the same pushes."
        right={
          <div className="flex items-center gap-2">
            <SelectInput
              value={episodes}
              onChange={(e) => setEpisodes(Number(e.target.value))}
              className="!h-8 !text-[13px] w-[150px]"
              aria-label="Number of synthetic pushes"
            >
              {RUNS.map((r) => (
                <option key={r.episodes} value={r.episodes}>
                  {r.label}
                </option>
              ))}
            </SelectInput>
            <Button size="sm" onClick={train} loading={busy} disabled={busy} className="whitespace-nowrap shrink-0">
              <Play className="w-3.5 h-3.5" strokeWidth={1.75} />
              Run training
            </Button>
          </div>
        }
      />
      <CardBody className="pt-1">
        {error && <div className="text-[13px] text-[color:var(--dds-danger-ink)] mb-3">{error}</div>}

        {!run ? (
          <ul className="text-[13px] text-ink-3 leading-[1.6] list-none p-0 m-0 flex flex-col gap-1.5">
            <li>
              <span className="text-ink-1 font-medium">Priors only</span> never learns: every decision is the
              rule matrix or an expert example.
            </li>
            <li>
              <span className="text-ink-1 font-medium">Priors + Q-learning</span> is what runs in this app: it
              starts from the priors and updates its values from the reward after every decision.
            </li>
            <li>
              <span className="text-ink-1 font-medium">Q-learning from scratch</span> has no priors: it starts by
              passing everything and has only the reward to go on.
            </li>
          </ul>
        ) : (
          <>
            <div className="flex flex-wrap gap-2 mb-3">
              <Chip tone="neutral" outline>
                priors only · {pct(run.baseline.optimal_rate)} optimal
              </Chip>
              <Chip tone="amber" dot>
                priors + learning · {pct(run.learning.start)} → {pct(run.learning.end)}
              </Chip>
              <Chip tone="info" dot>
                from scratch · {pct(run.scratch.start)} → {pct(run.scratch.end)}
              </Chip>
              <Chip tone="neutral" outline>
                {run.states_seen} of {run.state_space.toLocaleString()} states visited
              </Chip>
              <Chip tone="neutral" outline>{run.took_ms} ms</Chip>
            </div>

            <div className="h-[260px]">
              <ResponsiveContainer width="100%" height="100%">
                <LineChart data={data} margin={{ top: 6, right: 12, bottom: 2, left: -8 }}>
                  <CartesianGrid stroke="var(--dds-border)" strokeDasharray="3 3" vertical={false} />
                  <XAxis
                    dataKey="episode"
                    stroke="var(--dds-ink-3)"
                    tick={{ fontSize: 11 }}
                    interval={Math.max(0, Math.ceil((data?.length ?? 8) / 8) - 1)}
                    tickFormatter={(v: number) =>
                      v < 1000 ? String(v) : v % 1000 === 0 ? `${v / 1000}k` : `${(v / 1000).toFixed(1)}k`
                    }
                  />
                  <YAxis
                    stroke="var(--dds-ink-3)"
                    tick={{ fontSize: 11 }}
                    domain={[(min: number) => Math.max(0, Math.floor(min / 10) * 10), 100]}
                    tickFormatter={(v: number) => `${v}%`}
                  />
                  <Tooltip
                    formatter={(v: number, name: string) => [`${v}%`, name]}
                    labelFormatter={(v: number) => `after ${Number(v).toLocaleString()} pushes`}
                    contentStyle={{
                      background: "var(--dds-surface)",
                      border: "1px solid var(--dds-border)",
                      borderRadius: 8,
                      fontSize: 12,
                    }}
                  />
                  <Legend wrapperStyle={{ fontSize: 12 }} />
                  <Line
                    type="monotone"
                    dataKey="baseline"
                    name="Priors only"
                    stroke="var(--dds-ink-4)"
                    strokeDasharray="5 4"
                    dot={false}
                    strokeWidth={1.5}
                  />
                  <Line
                    type="monotone"
                    dataKey="learning"
                    name="Priors + Q-learning"
                    stroke="var(--dds-accent)"
                    dot={false}
                    strokeWidth={2.25}
                  />
                  <Line
                    type="monotone"
                    dataKey="scratch"
                    name="Q-learning from scratch"
                    stroke="var(--dds-info)"
                    dot={false}
                    strokeWidth={1.75}
                  />
                </LineChart>
              </ResponsiveContainer>
            </div>
            <p className="mt-2 text-[12px] text-ink-3 leading-[1.55]">
              Share of decisions, in each window of {Math.round(run.episodes / run.curve.length).toLocaleString()}{" "}
              pushes, where the agent took an action the reward function rates best. The priors make the
              deployed agent right from its first decision; learning then lifts it above the fixed rules, and
              the agent without priors needs thousands of pushes to catch up.
            </p>

            {run.changes.length > 0 && (
              <div className="mt-4">
                <div className="text-[11px] uppercase tracking-wider text-ink-3 font-medium mb-2">
                  What it learned beyond its priors · {run.rows_changed} state{run.rows_changed === 1 ? "" : "s"}
                </div>
                <div className="overflow-x-auto scroll-tame">
                  <table className="w-full text-[12px] border-collapse">
                    <thead>
                      <tr className="text-left text-[11px] uppercase tracking-wider text-ink-3">
                        <th className="font-medium py-1.5 pr-3">State</th>
                        <th className="font-medium py-1.5 pr-3">Prior</th>
                        <th className="font-medium py-1.5 pr-3">Learned</th>
                        <th className="font-medium py-1.5 pr-3 text-right">Reward</th>
                        <th className="font-medium py-1.5 text-right">Visits</th>
                      </tr>
                    </thead>
                    <tbody>
                      {run.changes.slice(0, 6).map((c) => (
                        <tr key={`${c.state}|${c.prior}`} className="border-t border-border align-top">
                          <td className="py-2 pr-3 text-ink-2">{describe(c)}</td>
                          <td className="py-2 pr-3 font-mono text-ink-3 whitespace-nowrap">{c.prior}</td>
                          <td className="py-2 pr-3 whitespace-nowrap">
                            <span className="font-mono text-ink-1">{c.learned}</span>
                            <div className="text-[11px] text-ink-4">
                              {c.more_cautious ? "more cautious" : "less cautious"}
                            </div>
                          </td>
                          <td className="py-2 pr-3 text-right font-mono tabular text-ink-2 whitespace-nowrap">
                            {c.prior_reward.toFixed(1)} → {c.learned_reward.toFixed(1)}
                          </td>
                          <td className="py-2 text-right font-mono tabular text-ink-2">{c.visits}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              </div>
            )}
            <p className="mt-3 text-[11px] text-ink-4 leading-[1.55]">
              "Best" is measured against the agent's reward function, which is hand-written and stands in for
              real outcome feedback such as incidents and reverts. Exploration rate {run.explore_rate}, learning
              rate α {run.hyperparameters.alpha}, seed {run.seed}.
            </p>
          </>
        )}
      </CardBody>
    </Card>
  );
}
