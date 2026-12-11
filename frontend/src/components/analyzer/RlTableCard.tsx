import { Brain, GraduationCap, RotateCcw } from "lucide-react";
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

/** The live RL agent: which policy it follows, the states it has met while
 *  running, and what it chooses in each. */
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
  const policy = table?.policy;
  const trained = policy?.source === "trained";
  return (
    <Card>
      <CardHeader
        icon={<Brain className="w-4 h-4" strokeWidth={1.75} />}
        title="The RL agent on this gate"
        subtitle={
          trained
            ? "Follows a policy trained in the RL lab wherever training gave it enough samples, and the hand-written rules elsewhere."
            : "No trained policy is deployed, so it returns the hand-written rules. Train one in the RL lab and deploy it."
        }
      />
      <CardBody className="pt-1">
        {!table ? (
          <div className="text-[13px] text-ink-3">Loading…</div>
        ) : (
          <>
            <div className="flex flex-wrap gap-2 mb-3">
              <Chip tone={trained ? "success" : "neutral"} dot>
                {trained ? policy?.label : "hand-written rules"}
              </Chip>
              {trained && policy?.reward_per_push != null && (
                <Chip tone="neutral" outline>
                  {policy.reward_per_push.toFixed(3)} per push in simulation · rules{" "}
                  {policy.rules_reward_per_push?.toFixed(3)}
                </Chip>
              )}
              <Chip tone="neutral" outline>
                {table.visits} decision{table.visits === 1 ? "" : "s"} · {table.rows_seen} of{" "}
                {table.state_space.toLocaleString()} states met
              </Chip>
              <Chip tone={table.feedback > 0 ? "amber" : "neutral"} outline>
                {table.feedback} verdict{table.feedback === 1 ? "" : "s"} from people
              </Chip>
            </div>

            {rows.length === 0 ? (
              <div className="text-[13px] text-ink-3">
                Nothing met yet. Analyze a push and its state appears here.
              </div>
            ) : (
              <div className="overflow-x-auto scroll-tame">
                <table className="w-full text-[12px] border-collapse">
                  <thead>
                    <tr className="text-left text-[11px] uppercase tracking-wider text-ink-3">
                      <th className="font-medium py-1.5 pr-3">State</th>
                      <th className="font-medium py-1.5 pr-3">Rules say</th>
                      <th className="font-medium py-1.5 pr-3">Agent chooses</th>
                      <th className="font-medium py-1.5 pr-3">Decided by</th>
                      <th className="font-medium py-1.5 text-right">Met</th>
                    </tr>
                  </thead>
                  <tbody>
                    {rows.map((r) => (
                      <tr key={r.state} className="border-t border-border align-top">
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
                        </td>
                        <td className="py-2 pr-3 text-ink-2 whitespace-nowrap">
                          {r.source === "trained" ? "trained policy" : "rules"}
                          {r.verdicts > 0 && (
                            <div className="text-[11px] text-amber-700 dark:text-amber-300">
                              + {r.verdicts} verdict{r.verdicts === 1 ? "" : "s"}
                            </div>
                          )}
                        </td>
                        <td className="py-2 text-right font-mono tabular text-ink-2">{r.visits}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}

            <div className="mt-3 flex items-center gap-2 flex-wrap">
              <Button size="sm" variant="secondary" onClick={() => (window.location.hash = "#rl")}>
                <GraduationCap className="w-3.5 h-3.5" strokeWidth={1.75} />
                Open the RL lab
              </Button>
              {onReset && (
                <Button size="sm" variant="ghost" className="ml-auto" onClick={onReset} disabled={busy}>
                  <RotateCcw className="w-3.5 h-3.5" strokeWidth={1.75} />
                  Back to the rules, forget verdicts
                </Button>
              )}
            </div>
          </>
        )}
      </CardBody>
    </Card>
  );
}
