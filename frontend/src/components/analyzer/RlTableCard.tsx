import { Brain, RotateCcw } from "lucide-react";
import { Card, CardBody, CardHeader } from "@/components/ui/Card";
import { Chip } from "@/components/ui/Chip";
import { Button } from "@/components/ui/Button";
import type { RlTable, RlTableRow } from "@/lib/types";
import { actionCopy, type Tone } from "@/lib/format";

const MAX_ROWS = 8;

function describe(row: RlTableRow): string {
  const f = row.features;
  const parts = [`risk ${f.risk ?? "?"}`, `severity ${f.severity ?? "?"}`, `blast ${f.blast ?? "?"}`, f.branch ?? ""];
  if (f.secrets === "exposed") parts.push("secrets exposed");
  if (f.blame && f.blame !== "no history") parts.push(`history ${f.blame}`);
  return parts.filter(Boolean).join(" · ");
}

/** The Q-table as it stands: which states the agent has met, what it started
 *  from in each, and what it prefers now. */
export function RlTableCard({
  table,
  onReset,
  busy,
}: {
  table: RlTable | null;
  onReset?: () => void;
  busy?: boolean;
}) {
  const rows = table?.rows.slice(0, MAX_ROWS) ?? [];
  const hp = table?.hyperparameters;
  return (
    <Card>
      <CardHeader
        icon={<Brain className="w-4 h-4" strokeWidth={1.75} />}
        title="What the RL agent has learned"
        subtitle="Tabular Q-learning. Each state starts from a rule-based prior; every decision nudges the value of the action taken toward the reward it earned."
      />
      <CardBody className="pt-1">
        {!table ? (
          <div className="text-[13px] text-ink-3">Loading the table…</div>
        ) : (
          <>
            <div className="flex flex-wrap gap-2 mb-3">
              <Chip tone="neutral" outline>
                {table.visits} decision{table.visits === 1 ? "" : "s"} learned from
              </Chip>
              <Chip tone="neutral" outline>
                {table.rows_seen} of {table.state_space.toLocaleString()} states visited
              </Chip>
              <Chip tone={table.rows_changed > 0 ? "amber" : "neutral"} outline>
                {table.rows_changed} moved off their prior
              </Chip>
              <Chip tone={table.exploring ? "info" : "neutral"} outline>
                exploration {table.exploring ? "on" : "off"}
              </Chip>
            </div>

            {rows.length === 0 ? (
              <div className="text-[13px] text-ink-3">
                Nothing learned yet. Analyze a push and its state appears here.
              </div>
            ) : (
              <div className="overflow-x-auto scroll-tame">
                <table className="w-full text-[12px] border-collapse">
                  <thead>
                    <tr className="text-left text-[11px] uppercase tracking-wider text-ink-3">
                      <th className="font-medium py-1.5 pr-3">State</th>
                      <th className="font-medium py-1.5 pr-3">Started from</th>
                      <th className="font-medium py-1.5 pr-3">Prefers now</th>
                      <th className="font-medium py-1.5 pr-3 text-right">Value</th>
                      <th className="font-medium py-1.5 text-right">Visits</th>
                    </tr>
                  </thead>
                  <tbody>
                    {rows.map((r) => (
                      <tr key={`${r.state}|${r.prior}`} className="border-t border-border align-top">
                        <td className="py-2 pr-3 text-ink-2">
                          <div>{describe(r)}</div>
                          <div className="font-mono text-[11px] text-ink-4">({r.state})</div>
                        </td>
                        <td className="py-2 pr-3 whitespace-nowrap">
                          <span className="font-mono text-ink-2">{r.prior}</span>
                          <div className="text-[11px] text-ink-4">
                            {r.prior_source === "seed" ? "expert example" : "decision matrix"}
                          </div>
                        </td>
                        <td className="py-2 pr-3 whitespace-nowrap">
                          <Chip tone={(actionCopy[r.best]?.tone as Tone) ?? "neutral"} dot>
                            {r.best}
                          </Chip>
                          {r.changed && <div className="text-[11px] text-amber-700 mt-0.5">learned</div>}
                        </td>
                        <td className="py-2 pr-3 text-right font-mono tabular text-ink-2">
                          {(r.q_values[r.best] ?? 0).toFixed(2)}
                        </td>
                        <td className="py-2 text-right font-mono tabular text-ink-2">{r.visits}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}

            <div className="mt-3 flex items-center gap-3 flex-wrap">
              {hp && (
                <span className="text-[11px] text-ink-4 font-mono">
                  learning rate α {hp.alpha} · discount γ {hp.gamma} · prior head start {hp.prior_q}
                </span>
              )}
              {onReset && (
                <Button size="sm" variant="ghost" className="ml-auto" onClick={onReset} disabled={busy}>
                  <RotateCcw className="w-3.5 h-3.5" strokeWidth={1.75} />
                  Forget what it learned
                </Button>
              )}
            </div>
          </>
        )}
      </CardBody>
    </Card>
  );
}
