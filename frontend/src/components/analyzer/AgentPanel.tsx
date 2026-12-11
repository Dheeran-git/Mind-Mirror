import { useEffect, useState } from "react";
import { motion } from "framer-motion";
import { Brain, Gauge, Info, Zap } from "lucide-react";
import { api } from "@/lib/api";
import { Card, CardBody, CardHeader } from "@/components/ui/Card";
import { Chip } from "@/components/ui/Chip";
import type { AgentDecision, Action, RlFeedback, RlVerdict } from "@/lib/types";
import { actionCopy, cx, toneClasses, type Tone } from "@/lib/format";
import { fadeUp, stagger } from "@/lib/motion";

/** Fired on `window` when a verdict has changed what the RL agent holds. */
export const RL_CHANGED = "mindmirror:rl-changed";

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
          subtitle={
            rl.policy?.source === "trained"
              ? `${rl.policy.label} · sees the scanner's numbers only`
              : "Hand-written rules, no trained policy deployed · sees the scanner's numbers only"
          }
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

/** What the RL agent weighed in this state: one bar per action, and a way
 *  for a person to say whether the decision was right. */
export function QValues({ decision }: { decision: AgentDecision }) {
  const [reply, setReply] = useState<RlFeedback | null>(null);
  const [sending, setSending] = useState(false);
  const [failed, setFailed] = useState<string | null>(null);
  const stateKey = decision.state?.key;
  useEffect(() => {
    setReply(null);
    setFailed(null);
  }, [stateKey, decision.action, decision.visits]);

  const q = reply?.q_values ?? decision.q_values;
  if (!q) return null;
  const entries = Object.entries(q);
  const values = entries.map(([, v]) => v);
  // Start the bars a little below the lowest value: the differences between
  // actions are what matters here, not their distance from zero.
  const top = Math.max(...values);
  const low = Math.min(...values) - 0.25 * Math.max(0.4, top - Math.min(...values));
  const span = top - low;
  const prior = decision.prior?.action;
  const trained = decision.policy?.source === "trained";
  const leading = reply?.after ?? decision.learned_action ?? decision.action;

  const send = async (verdict: RlVerdict) => {
    if (!stateKey) return;
    setSending(true);
    setFailed(null);
    try {
      setReply(await api.rlFeedback({ state: stateKey, action: decision.action, verdict, prior }));
      window.dispatchEvent(new Event(RL_CHANGED));       // anything showing the agent's state can refresh
    } catch (e) {
      setFailed(e instanceof Error ? e.message : String(e));
    } finally {
      setSending(false);
    }
  };

  return (
    <div className="mt-4 rounded-md border border-border bg-surface-2 p-3">
      <div className="flex items-center justify-between gap-2 mb-2">
        <span className="text-[11px] uppercase tracking-wider text-ink-3 font-medium">
          {trained ? "Learned values for this state" : "No learned values for this state: the rules decide"}
        </span>
        {decision.state && (
          <span className="font-mono text-[11px] text-ink-4" title="risk, severity, blast, secrets, blame, branch">
            s = ({decision.state.key})
          </span>
        )}
      </div>
      <ul className="flex flex-col gap-1 list-none p-0 m-0">
        {entries.map(([action, value]) => {
          const chosen = action === leading;
          const unsure = decision.trusted ? decision.trusted[action] === false : false;
          const width = `${Math.max(2, Math.round(((value - low) / span) * 100))}%`;
          return (
            <li key={action} className="grid grid-cols-[100px_1fr_40px_64px] items-center gap-2 text-[11px]">
              <span className={cx("font-mono truncate", chosen ? "text-ink-1 font-semibold" : "text-ink-3")}>
                {action}
              </span>
              <span className="h-1.5 rounded-pill bg-surface-3 overflow-hidden">
                <span
                  className={cx("block h-full rounded-pill", chosen ? "bg-accent" : "bg-ink-4", unsure && "opacity-40")}
                  style={{ width }}
                />
              </span>
              <span className={cx("font-mono tabular text-right", chosen ? "text-ink-1" : "text-ink-3")}>
                {value.toFixed(2)}
              </span>
              <span className="text-[10px] text-ink-4 truncate">
                {action === prior ? "rules" : unsure ? "few samples" : ""}
              </span>
            </li>
          );
        })}
      </ul>
      <div className="mt-2 text-[11px] text-ink-4 leading-[1.5]">
        {trained
          ? "Values are the discounted reward the trained table expects from each action, plus any verdicts from people."
          : "The rules' action starts at 1 and the others at 0; verdicts from people move them."}
        {decision.row_visits != null && (
          <>
            {" "}
            This state has been met {decision.row_visits} time{decision.row_visits === 1 ? "" : "s"}.
          </>
        )}
      </div>

      {stateKey && (
        <div className="mt-3 pt-3 border-t border-border">
          <div className="flex items-center gap-1.5 flex-wrap">
            <span className="text-[12px] text-ink-2 mr-1">Was {decision.action} the right call?</span>
            {(
              [
                ["correct", "Yes"],
                ["too_strict", "Too strict"],
                ["too_lenient", "Too lenient"],
                ["incident", "It caused an incident"],
              ] as [RlVerdict, string][]
            ).map(([verdict, label]) => (
              <button
                key={verdict}
                type="button"
                disabled={sending}
                onClick={() => send(verdict)}
                className="h-7 px-2.5 rounded-pill border border-border-strong bg-surface text-[12px] text-ink-2 hover:text-ink-1 hover:bg-surface-3 transition-colors duration-[140ms] disabled:opacity-50"
              >
                {label}
              </button>
            ))}
          </div>
          {reply && <div className="mt-2 text-[12px] text-ink-2 leading-[1.5]">{reply.message}</div>}
          {failed && <div className="mt-2 text-[12px] text-[color:var(--dds-danger-ink)]">{failed}</div>}
          {!reply && !failed && (
            <div className="mt-1.5 text-[11px] text-ink-4 leading-[1.5]">
              A verdict is the only thing the agent learns from while the gate runs. It moves this state's
              values a step; several in the same direction change the decision.
            </div>
          )}
        </div>
      )}
    </div>
  );
}
