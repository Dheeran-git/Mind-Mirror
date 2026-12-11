import { useMemo, useState } from "react";

import type { RlEnv, RlRun } from "@/lib/types";
import { cx } from "@/lib/format";
import { ACTION_CODE, ACTION_NAME, RL_ACTIONS, fmt, pct } from "./shared";

type View = "learned" | "rules" | "optimal";

/** One look per action; the letter in the tile carries the meaning too. */
const TILE: Record<string, string> = {
  PASS: "bg-success-soft text-[color:var(--dds-success-ink)]",
  SUGGEST_FIX: "bg-accent-soft text-amber-700 dark:text-amber-300",
  AUTO_FIX: "bg-accent text-accent-fg",
  ALERT_TEAM: "bg-warning-soft text-[color:var(--dds-warning-ink)]",
  STAGED_DEPLOY: "bg-info-soft text-[color:var(--dds-info-ink)]",
  BLOCK_BUILD: "bg-danger-soft text-[color:var(--dds-danger-ink)]",
};

const SEVERITY = ["Low", "Medium", "High", "Critical"];

function Segmented<T extends string | number>({
  label,
  value,
  options,
  onChange,
}: {
  label: string;
  value: T;
  options: { value: T; label: string }[];
  onChange: (v: T) => void;
}) {
  return (
    <div className="flex items-center gap-2">
      <span className="text-[12px] text-ink-3">{label}</span>
      <div className="inline-flex rounded-md border border-border-strong overflow-hidden" role="group" aria-label={label}>
        {options.map((o) => (
          <button
            key={String(o.value)}
            type="button"
            aria-pressed={o.value === value}
            onClick={() => onChange(o.value)}
            className={cx(
              "px-2.5 h-7 text-[12px] transition-colors duration-[140ms] border-l border-border-strong first:border-l-0",
              o.value === value ? "bg-accent-soft text-ink-1 font-medium" : "bg-surface text-ink-3 hover:text-ink-1"
            )}
          >
            {o.label}
          </button>
        ))}
      </div>
    </div>
  );
}

/**
 * The policy as a map: severity down, blast radius across, and inside each
 * cell one tile per risk band that can occur there.
 */
export function PolicyMap({ run, env }: { run: RlRun; env: RlEnv }) {
  const [view, setView] = useState<View>("learned");
  const [branch, setBranch] = useState(0);
  const [history, setHistory] = useState(0);
  const [hover, setHover] = useState<string | null>(null);

  const byKey = useMemo(() => new Map((run.policy?.rows ?? []).map((r) => [r[0], r])), [run]);
  const riskLabels = env.features[0]?.values ?? [];
  const blastLabels = env.features[2]?.values ?? [];
  const col = view === "rules" ? 2 : view === "learned" ? 3 : 4;
  const focus = hover ? byKey.get(hover) : null;

  return (
    <div>
      <div className="flex flex-wrap items-center gap-x-5 gap-y-2 mb-3">
        <Segmented
          label="Show"
          value={view}
          onChange={setView}
          options={[
            { value: "learned", label: "Learned" },
            { value: "rules", label: "Rules" },
            { value: "optimal", label: "Exact optimum" },
          ]}
        />
        <Segmented
          label="Branch"
          value={branch}
          onChange={setBranch}
          options={[
            { value: 0, label: "Feature" },
            { value: 1, label: "Main" },
            { value: 2, label: "Hotfix" },
          ]}
        />
        <Segmented
          label="Author history"
          value={history}
          onChange={setHistory}
          options={[
            { value: 0, label: "None" },
            { value: 1, label: "Light" },
            { value: 2, label: "Heavy" },
          ]}
        />
      </div>

      <div className="overflow-x-auto scroll-tame">
        <table className="border-separate border-spacing-0 text-[12px]">
          <thead>
            <tr>
              <th className="text-left font-medium text-ink-3 pr-3 pb-1.5 align-bottom">
                Severity <span className="text-ink-4">\</span> blast radius
              </th>
              {blastLabels.map((b) => (
                <th key={b} className="font-medium text-ink-3 px-2 pb-1.5 text-left whitespace-nowrap">
                  {b}
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {[3, 2, 1, 0].map((sev) => (
              <tr key={sev}>
                <th className="text-left font-medium text-ink-2 pr-3 py-1 whitespace-nowrap">{SEVERITY[sev]}</th>
                {blastLabels.map((_b, bb) => (
                  <td key={bb} className="px-2 py-1 border-t border-border">
                    <div className="flex gap-1 min-w-[108px]">
                      {[0, 1, 2, 3].map((rb) => {
                        const key = `${rb},${sev},${bb},0,${history},${branch}`;
                        const row = byKey.get(key);
                        if (!row) {
                          return <span key={rb} className="w-6 h-6 rounded-[4px] bg-surface-2 opacity-60" />;
                        }
                        const action = RL_ACTIONS[row[col]];
                        const differs = view === "learned" && row[3] !== row[2];
                        return (
                          <button
                            key={rb}
                            type="button"
                            onMouseEnter={() => setHover(key)}
                            onFocus={() => setHover(key)}
                            onMouseLeave={() => setHover((h) => (h === key ? null : h))}
                            onBlur={() => setHover((h) => (h === key ? null : h))}
                            aria-label={`Risk ${riskLabels[rb]}, severity ${SEVERITY[sev]}, blast ${blastLabels[bb]}: ${ACTION_NAME[action]}`}
                            className={cx(
                              "w-6 h-6 rounded-[4px] grid place-items-center text-[11px] font-semibold font-mono cursor-default",
                              TILE[action],
                              differs && "ring-2 ring-[color:var(--dds-ink-1)] ring-offset-1 ring-offset-[color:var(--dds-surface)]",
                              hover === key && "outline outline-2 outline-[color:var(--dds-viz-1)]"
                            )}
                          >
                            {ACTION_CODE[action]}
                          </button>
                        );
                      })}
                    </div>
                  </td>
                ))}
              </tr>
            ))}
          </tbody>
        </table>
      </div>

      <div className="mt-3 flex flex-wrap items-center gap-x-4 gap-y-1.5 text-[12px] text-ink-2">
        {RL_ACTIONS.map((a) => (
          <span key={a} className="inline-flex items-center gap-1.5">
            <span className={cx("w-5 h-5 rounded-[4px] grid place-items-center text-[10px] font-semibold font-mono", TILE[a])}>
              {ACTION_CODE[a]}
            </span>
            {ACTION_NAME[a]}
          </span>
        ))}
      </div>
      <p className="mt-2 text-[11px] text-ink-4 leading-[1.5]">
        Each cell holds one tile per risk-score band, low to critical from left to right; a grey tile is a
        combination that does not occur.{" "}
        {view === "learned" && "A ring marks a state where the learned action differs from the rules. "}
        States with an exposed secret are left out: they always block.
      </p>

      <div className="mt-3 rounded-md border border-border bg-surface-2 px-3 py-2.5 text-[12px] leading-[1.6] min-h-[76px]">
        {focus ? (
          <>
            <div className="text-ink-1 font-medium">
              Risk {riskLabels[Number(focus[0].split(",")[0])]} · severity {SEVERITY[Number(focus[0].split(",")[1])]} ·
              blast {blastLabels[Number(focus[0].split(",")[2])]}{" "}
              <span className="font-mono text-ink-4 font-normal">({focus[0]})</span>
            </div>
            <div className="text-ink-2">
              Rules: {ACTION_NAME[RL_ACTIONS[focus[2]]]} · learned: {ACTION_NAME[RL_ACTIONS[focus[3]]]} · exact
              optimum: {ACTION_NAME[RL_ACTIONS[focus[4]]]} · {pct(focus[1], 2)} of pushes ·{" "}
              {focus[5].toLocaleString()} training visits
            </div>
            <div className="mt-1 grid grid-cols-[auto_repeat(6,minmax(0,1fr))] gap-x-3 font-mono tabular text-[11px] text-ink-3">
              <span />
              {RL_ACTIONS.map((a) => (
                <span key={a} className="text-right">
                  {ACTION_CODE[a]}
                </span>
              ))}
              <span className="font-sans">learned value</span>
              {focus[6].map((v, i) => (
                <span key={i} className={cx("text-right", i === focus[3] && "text-ink-1 font-semibold")}>
                  {fmt(v, 2)}
                </span>
              ))}
              <span className="font-sans">exact value</span>
              {focus[7].map((v, i) => (
                <span key={i} className={cx("text-right", i === focus[4] && "text-ink-1 font-semibold")}>
                  {fmt(v, 2)}
                </span>
              ))}
              <span className="font-sans">samples</span>
              {focus[8].map((v, i) => (
                <span key={i} className="text-right">
                  {v}
                </span>
              ))}
            </div>
          </>
        ) : (
          <span className="text-ink-3">
            Point at a tile to see that state: what the rules, the learner and the exact optimum choose, the
            learned and exact value of every action, and how many samples each rests on.
          </span>
        )}
      </div>
    </div>
  );
}
