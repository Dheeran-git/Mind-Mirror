import { motion } from "framer-motion";
import { Brain, Gauge, Info, Zap } from "lucide-react";
import { Card, CardBody, CardHeader } from "@/components/ui/Card";
import { Chip } from "@/components/ui/Chip";
import type { AgentDecision, Action } from "@/lib/types";
import { actionCopy, cx, toneClasses, type Tone } from "@/lib/format";
import { fadeUp, stagger } from "@/lib/motion";

const SIMULATOR = "simulation/rules@v1";
const SCRIPTED = "simulation/scripted-scenario";

/** Who answered as the LLM agent, in words a viewer can check. */
export function llmLabel(model: string | null | undefined): string {
  const m = model ?? "";
  if (m.startsWith("anthropic/")) return `Claude · ${m.slice("anthropic/".length)}`;
  if (m === SCRIPTED) return "Scripted for this demo scenario";
  return "Built-in simulator (no API call)";
}

export function AgentPanel({ rl, llm, provider }: { rl: AgentDecision; llm: AgentDecision; provider: string }) {
  const model = llm.model ?? provider;
  const live = model.startsWith("anthropic/");
  return (
    <motion.div
      initial="hidden"
      animate="visible"
      variants={stagger(0.08)}
      className="grid grid-cols-1 md:grid-cols-2 gap-4"
    >
      <motion.div variants={fadeUp}>
        <AgentCard
          title="RL agent"
          subtitle="Q-learning · sees the scanner's numbers only"
          icon={<Zap className="w-4 h-4" strokeWidth={1.75} />}
          decision={rl}
          flavour="rl"
        >
          <QValues decision={rl} />
        </AgentCard>
      </motion.div>
      <motion.div variants={fadeUp}>
        <AgentCard
          title="LLM agent"
          subtitle={llmLabel(model)}
          icon={<Brain className="w-4 h-4" strokeWidth={1.75} />}
          decision={llm}
          flavour="llm"
        >
          <div className="mt-3 flex flex-wrap gap-1.5">
            <Chip tone={live ? "info" : "neutral"} outline>
              {live ? "live model" : model === SCRIPTED ? "scripted" : "simulated"}
            </Chip>
            {live && (
              <Chip tone="neutral" outline>
                {llm.read_code ? "read the source code" : "saw the scan report only"}
              </Chip>
            )}
          </div>
          {llm.note && (
            <div className="mt-3 flex items-start gap-2 rounded-md border border-border bg-surface-2 px-3 py-2 text-[12px] leading-[1.5] text-ink-3">
              <Info className="w-3.5 h-3.5 mt-0.5 shrink-0" strokeWidth={1.75} />
              <span>{llm.note}</span>
            </div>
          )}
        </AgentCard>
      </motion.div>
    </motion.div>
  );
}

function AgentCard({
  title,
  subtitle,
  icon,
  decision,
  flavour,
  children,
}: {
  title: string;
  subtitle: string;
  icon: React.ReactNode;
  decision: AgentDecision;
  flavour: "rl" | "llm";
  children?: React.ReactNode;
}) {
  const copy = actionCopy[decision.action as Action];
  const tone = copy?.tone ?? "neutral";
  const t = toneClasses[tone as Tone];
  return (
    <Card className="h-full">
      <CardHeader
        icon={icon}
        title={title}
        subtitle={subtitle}
        right={<Chip tone="neutral" outline>{decision.time_ms} ms</Chip>}
      />
      <CardBody className="pt-1">
        <div
          className={cx(
            "rounded-md border p-4 flex items-center gap-3",
            t.bg,
            t.border
          )}
        >
          <div className={cx("w-9 h-9 rounded-md grid place-items-center shrink-0 bg-surface")}>
            <span className={cx("w-2 h-2 rounded-pill", t.dot)} />
          </div>
          <div className="min-w-0">
            <div className={cx("text-[15px] font-semibold", t.ink)}>{copy?.label ?? decision.action}</div>
            <div className="text-[12px] text-ink-3 font-mono truncate">{decision.action}</div>
          </div>
        </div>
        <p className="mt-3 text-[13px] leading-[1.6] text-ink-2 text-pretty">{decision.reasoning}</p>
        <div className="mt-3 flex items-center gap-2 text-[12px] text-ink-3">
          <Gauge className="w-3.5 h-3.5" strokeWidth={1.75} />
          <span>confidence</span>
          <div className="flex-1 h-1 rounded-pill bg-surface-3 overflow-hidden">
            <div
              className={`h-full ${flavour === "rl" ? "bg-accent" : "bg-info"}`}
              style={{ width: `${Math.round(decision.confidence * 100)}%` }}
            />
          </div>
          <span className="font-mono text-ink-2 tabular">{Math.round(decision.confidence * 100)}%</span>
        </div>
        {children}
      </CardBody>
    </Card>
  );
}

/** The row of the Q-table this decision came from: one bar per action. */
export function QValues({ decision }: { decision: AgentDecision }) {
  const q = decision.q_values;
  if (!q) return null;
  const entries = Object.entries(q);
  const span = Math.max(0.5, ...entries.map(([, v]) => Math.abs(v)));
  const prior = decision.prior?.action;
  return (
    <div className="mt-4 rounded-md border border-border bg-surface-2 p-3">
      <div className="flex items-center justify-between gap-2 mb-2">
        <span className="text-[11px] uppercase tracking-wider text-ink-3 font-medium">
          Learned values for this state
        </span>
        {decision.state && (
          <span className="font-mono text-[11px] text-ink-4" title="risk, severity, blast, secrets, blame, branch">
            s = ({decision.state.key})
          </span>
        )}
      </div>
      <ul className="flex flex-col gap-1 list-none p-0 m-0">
        {entries.map(([action, value]) => {
          const chosen = action === decision.action;
          const width = `${Math.round((Math.abs(value) / span) * 100)}%`;
          return (
            <li key={action} className="grid grid-cols-[100px_1fr_40px_34px] items-center gap-2 text-[11px]">
              <span className={cx("font-mono truncate", chosen ? "text-ink-1 font-semibold" : "text-ink-3")}>
                {action}
              </span>
              <span className="h-1.5 rounded-pill bg-surface-3 overflow-hidden">
                <span
                  className={cx(
                    "block h-full rounded-pill",
                    value < 0 ? "bg-danger" : chosen ? "bg-accent" : "bg-ink-4"
                  )}
                  style={{ width }}
                />
              </span>
              <span className={cx("font-mono tabular text-right", chosen ? "text-ink-1" : "text-ink-3")}>
                {value.toFixed(2)}
              </span>
              <span className="text-[10px] text-ink-4" title="The action this state started from">
                {action === prior ? "prior" : ""}
              </span>
            </li>
          );
        })}
      </ul>
      <div className="mt-2 text-[11px] text-ink-4 leading-[1.5]">
        {decision.row_visits != null && (
          <>
            Visit {decision.row_visits} to this state · {decision.visits} decision
            {decision.visits === 1 ? "" : "s"} learned from in total
          </>
        )}
        {decision.reward != null && (
          <>
            {" "}
            · reward for this action {decision.reward > 0 ? "+" : ""}
            {decision.reward.toFixed(1)}
          </>
        )}
        {decision.exploring ? " · exploration on" : ""}
      </div>
    </div>
  );
}
