import {
  CartesianGrid,
  Line,
  LineChart,
  ReferenceLine,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";

import type { RlArm, RlCurvePoint, RlRun } from "@/lib/types";
import { cx } from "@/lib/format";
import { compact, fmt, pct } from "./shared";

const AXIS = { stroke: "var(--dds-border-strong)", tick: { fontSize: 11, fill: "var(--dds-ink-3)" } };
const TOOLTIP_BOX =
  "rounded-md border border-border bg-surface shadow-md px-3 py-2 text-[12px] leading-[1.55] text-ink-2";

/** Reference lines carry their name and number at the right end. */
function refLabel(text: string, position: "insideTopRight" | "insideBottomRight") {
  return { value: text, position, fill: "var(--dds-ink-3)", fontSize: 11 } as const;
}

/**
 * How good the policy read off the table is, checkpoint by checkpoint.
 * Every point is an exact expected value, not a sample, so the curve has no
 * evaluation noise: what moves is the policy.
 */
export function LearningCurve({ run }: { run: RlRun }) {
  const rules = run.references.rules.reward_per_push;
  const best = run.references.optimal.reward_per_push;
  const values = run.curve.map((p) => p.reward);
  // A run that starts from nothing begins far below the rules. Keep the part
  // of the chart where the comparison happens readable, and say what was cut.
  const floor = Math.min(rules, ...values.filter((v) => v > rules - 0.4)) - 0.03;
  const clipped = values.some((v) => v < floor);
  const lo = Math.floor(floor * 20) / 20;
  const hi = Math.ceil((Math.max(best, ...values) + 0.015) * 50) / 50;

  return (
    <figure className="m-0">
      <div className="h-[280px]" role="img" aria-label="Learning curve: reward per push of the learned policy over training">
        <ResponsiveContainer width="100%" height="100%">
          <LineChart data={run.curve} margin={{ top: 8, right: 16, bottom: 4, left: 0 }}>
            <CartesianGrid stroke="var(--dds-border)" vertical={false} />
            <XAxis
              dataKey="episode"
              type="number"
              domain={[0, run.episodes]}
              tickCount={7}
              tickFormatter={(v: number) => compact(v)}
              {...AXIS}
            />
            <YAxis
              domain={[lo, hi]}
              allowDataOverflow
              tickCount={6}
              tickFormatter={(v: number) => v.toFixed(2)}
              width={44}
              {...AXIS}
            />
            <Tooltip
              cursor={{ stroke: "var(--dds-ink-4)", strokeWidth: 1 }}
              content={({ active, payload }) => {
                const p = active && payload?.[0] ? (payload[0].payload as RlCurvePoint) : null;
                if (!p) return null;
                return (
                  <div className={TOOLTIP_BOX}>
                    <div className="text-ink-1 font-medium">After {p.episode.toLocaleString()} sprints</div>
                    <div>
                      The policy earns <span className="font-mono text-ink-1">{fmt(p.reward)}</span> per push
                    </div>
                    <div>{fmt(p.incidents, 1)} incidents and {fmt(p.blocked, 1)} blocks per 100 pushes</div>
                    <div>{pct(p.optimal_actions)} of its decisions match the exact optimum</div>
                    <div className="text-ink-3">exploring {pct(p.epsilon)} of the time</div>
                  </div>
                );
              }}
            />
            <ReferenceLine
              y={best}
              stroke="var(--dds-ink-3)"
              strokeWidth={1.5}
              strokeDasharray="6 4"
              label={refLabel(`Exact optimum ${fmt(best)}`, "insideTopRight")}
            />
            <ReferenceLine
              y={rules}
              stroke="var(--dds-ink-3)"
              strokeWidth={1.5}
              strokeDasharray="6 4"
              label={refLabel(`Hand-written rules ${fmt(rules)}`, "insideBottomRight")}
            />
            <Line
              type="monotone"
              dataKey="reward"
              stroke="var(--dds-viz-1)"
              strokeWidth={2}
              dot={false}
              activeDot={{ r: 4, stroke: "var(--dds-surface)", strokeWidth: 2 }}
              isAnimationActive={false}
            />
          </LineChart>
        </ResponsiveContainer>
      </div>
      <figcaption className="mt-1 text-[12px] text-ink-3 leading-[1.55]">
        Reward per push of the policy read off the table, against the number of simulated sprints it has
        trained on. Each point is computed exactly from the model, so the curve has no evaluation noise.
        {clipped && (
          <>
            {" "}
            The run starts at {fmt(values[0], 2)}, below the bottom of this chart.
          </>
        )}
      </figcaption>
    </figure>
  );
}

/** One small chart per measure, each on its own scale. */
export function Diagnostics({ run }: { run: RlRun }) {
  const charts: { title: string; note: string; key: keyof RlCurvePoint; show: (v: number) => string }[] = [
    {
      title: "Exploration rate",
      note: "Share of actions chosen at random (epsilon).",
      key: "epsilon",
      show: (v) => pct(v),
    },
    {
      title: "Size of the updates",
      note: "Mean absolute temporal-difference error.",
      key: "td_error",
      show: (v) => fmt(v, 2),
    },
    {
      title: "Decisions matching the optimum",
      note: "Weighted by how often each state occurs.",
      key: "optimal_actions",
      show: (v) => pct(v),
    },
    {
      title: "Distance from the exact values",
      note: "Mean gap between learned and exact value of the chosen action.",
      key: "value_error",
      show: (v) => fmt(v, 2),
    },
  ];
  return (
    <div className="grid grid-cols-2 xl:grid-cols-4 gap-4">
      {charts.map((c) => {
        const data = run.curve.filter((p) => p[c.key] != null);
        const last = data[data.length - 1]?.[c.key] as number | undefined;
        return (
          <div key={c.key} className="rounded-md border border-border p-3">
            <div className="flex items-baseline justify-between gap-2">
              <div className="text-[12px] font-medium text-ink-1">{c.title}</div>
              <div className="text-[12px] font-mono tabular text-ink-2">{last == null ? "–" : c.show(last)}</div>
            </div>
            <div className="h-[84px] mt-1" role="img" aria-label={`${c.title} over training`}>
              <ResponsiveContainer width="100%" height="100%">
                <LineChart data={data} margin={{ top: 6, right: 6, bottom: 0, left: 0 }}>
                  <XAxis dataKey="episode" type="number" domain={[0, run.episodes]} hide />
                  <YAxis domain={["auto", "auto"]} hide />
                  <Tooltip
                    cursor={{ stroke: "var(--dds-ink-4)", strokeWidth: 1 }}
                    content={({ active, payload }) => {
                      const p = active && payload?.[0] ? (payload[0].payload as RlCurvePoint) : null;
                      if (!p) return null;
                      return (
                        <div className={TOOLTIP_BOX}>
                          <span className="font-mono text-ink-1">{c.show(p[c.key] as number)}</span> after{" "}
                          {compact(p.episode)} sprints
                        </div>
                      );
                    }}
                  />
                  <Line
                    type="monotone"
                    dataKey={c.key}
                    stroke="var(--dds-viz-1)"
                    strokeWidth={2}
                    dot={false}
                    activeDot={{ r: 3.5, stroke: "var(--dds-surface)", strokeWidth: 2 }}
                    isAnimationActive={false}
                  />
                </LineChart>
              </ResponsiveContainer>
            </div>
            <div className="mt-1 text-[11px] text-ink-4 leading-[1.45]">{c.note}</div>
          </div>
        );
      })}
    </div>
  );
}

/** A tiny learning curve for one arm of an experiment. */
function Spark({ points, lo, hi }: { points: { episode: number; reward: number }[]; lo: number; hi: number }) {
  if (points.length < 2) return null;
  const w = 96;
  const h = 26;
  const last = points[points.length - 1].episode || 1;
  const y = (v: number) => h - 2 - ((Math.min(hi, Math.max(lo, v)) - lo) / (hi - lo || 1)) * (h - 4);
  const d = points.map((p, i) => `${i ? "L" : "M"}${((p.episode / last) * w).toFixed(1)},${y(p.reward).toFixed(1)}`).join(" ");
  return (
    <svg width={w} height={h} viewBox={`0 0 ${w} ${h}`} aria-hidden="true" className="block">
      <path d={d} fill="none" stroke="var(--dds-viz-1)" strokeWidth={1.5} strokeLinejoin="round" strokeLinecap="round" />
    </svg>
  );
}

/**
 * One row per value of the setting that was varied: the mean final reward as
 * a dot, the spread over the seeds as a whisker, all on one shared scale with
 * the rules and the best possible marked.
 */
export function ArmPlot({
  arms,
  labels,
  rules,
  ceiling,
  running,
}: {
  arms: (RlArm | null)[];
  labels: string[];
  rules: number;
  ceiling: number;
  running: number | null;
}) {
  const done = arms.filter((a): a is RlArm => a != null);
  const lo = Math.min(rules, ...done.map((a) => a.reward_min)) - 0.012;
  const hi = Math.max(ceiling, ...done.map((a) => a.reward_max)) + 0.012;
  const x = (v: number) => `${(((v - lo) / (hi - lo)) * 100).toFixed(2)}%`;
  const sparkLo = Math.min(rules - 0.05, lo);

  const marker = (value: number, name: string, align: "left" | "right") => (
    <div className="absolute top-0 bottom-0" style={{ left: x(value) }}>
      <div
        className={cx(
          "absolute -top-0.5 whitespace-nowrap text-[11px] text-ink-3",
          align === "left" ? "left-1.5" : "right-1.5"
        )}
      >
        {name} {fmt(value)}
      </div>
    </div>
  );

  return (
    <div className="text-[12px]">
      <div className="grid grid-cols-[150px_minmax(0,1fr)_150px_104px] gap-x-4 items-end pb-1">
        <div className="text-[11px] uppercase tracking-wider text-ink-3 font-medium">Setting</div>
        <div className="relative h-5">
          {marker(rules, "Rules", "left")}
          {marker(ceiling, "Best possible", "right")}
        </div>
        <div className="text-[11px] uppercase tracking-wider text-ink-3 font-medium text-right">
          Reward per push
        </div>
        <div className="text-[11px] uppercase tracking-wider text-ink-3 font-medium">Learning curve</div>
      </div>
      {labels.map((label, i) => {
        const arm = arms[i];
        return (
          <div
            key={label}
            className="grid grid-cols-[150px_minmax(0,1fr)_150px_104px] gap-x-4 items-center border-t border-border min-h-[40px]"
          >
            <div className="text-ink-1 py-2">{label}</div>
            <div
              className="relative h-10"
              title={
                arm
                  ? `${label}: ${fmt(arm.reward)} per push on average over ${arm.seeds} seeds (${fmt(arm.reward_min)} to ${fmt(arm.reward_max)}). Exact optimum for this setting: ${fmt(arm.exact_optimum)}.`
                  : undefined
              }
            >
              {[rules, ceiling].map((v) => (
                <div
                  key={v}
                  className="absolute top-0 bottom-0 border-l-[1.5px] border-dashed border-[color:var(--dds-ink-4)]"
                  style={{ left: x(v) }}
                />
              ))}
              {arm && (
                <>
                  <div
                    className="absolute top-1/2 h-[2px] -translate-y-1/2 bg-[color:var(--dds-viz-1)] opacity-50"
                    style={{ left: x(arm.reward_min), width: `calc(${x(arm.reward_max)} - ${x(arm.reward_min)})` }}
                  />
                  <div
                    className="absolute top-1/2 w-[2px] h-3 -translate-x-1/2 -translate-y-1/2 bg-[color:var(--dds-ink-2)]"
                    style={{ left: x(arm.exact_optimum) }}
                  />
                  <div
                    className="absolute top-1/2 w-3 h-3 -translate-x-1/2 -translate-y-1/2 rounded-pill bg-[color:var(--dds-viz-1)] ring-2 ring-[color:var(--dds-surface)]"
                    style={{ left: x(arm.reward) }}
                  />
                </>
              )}
              {!arm && running === i && (
                <div className="absolute inset-y-0 left-0 flex items-center text-ink-3">training…</div>
              )}
            </div>
            <div className="text-right font-mono tabular text-ink-1">
              {arm ? (
                <>
                  {fmt(arm.reward)}
                  <span className="text-ink-4">
                    {" "}
                    {fmt(arm.reward_min)}–{fmt(arm.reward_max)}
                  </span>
                </>
              ) : (
                <span className="text-ink-4">–</span>
              )}
            </div>
            <div>{arm && <Spark points={arm.curve} lo={sparkLo} hi={hi} />}</div>
          </div>
        );
      })}
      <div className="mt-2 flex flex-wrap items-center gap-x-5 gap-y-1 text-[11px] text-ink-3">
        <span className="inline-flex items-center gap-1.5">
          <span className="inline-block w-2.5 h-2.5 rounded-pill bg-[color:var(--dds-viz-1)]" /> mean over the seeds
        </span>
        <span className="inline-flex items-center gap-1.5">
          <span className="inline-block w-5 h-[2px] bg-[color:var(--dds-viz-1)] opacity-50" /> lowest to highest seed
        </span>
        <span className="inline-flex items-center gap-1.5">
          <span className="inline-block w-[2px] h-3 bg-[color:var(--dds-ink-2)]" /> exact optimum for that setting
        </span>
      </div>
    </div>
  );
}
