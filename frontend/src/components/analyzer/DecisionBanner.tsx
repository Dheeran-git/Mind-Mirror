import { motion } from "framer-motion";
import { AlertTriangle, Ban, Check, MessageSquareWarning, Rocket, ShieldCheck, Wrench, type LucideIcon } from "lucide-react";
import type { Action, AnalyzeResponse } from "@/lib/types";
import { actionCopy, cx, toneClasses } from "@/lib/format";

const ICONS: Record<Action, LucideIcon> = {
  BLOCK_BUILD: Ban,
  ALERT_TEAM: MessageSquareWarning,
  SUGGEST_FIX: Wrench,
  QUARANTINE: ShieldCheck,
  AUTO_FIX: Wrench,
  PASS: Check,
  NEGOTIATE_WINDOW: Rocket,
  STAGED_DEPLOY: Rocket,
};

const SOURCE_LABEL: Record<string, string> = {
  safety: "decided by a safety rule",
  window: "decided by the deployment window",
  agents: "decided by the agents",
};

/** The banner's text for an analysis: the pipeline's own reason for the final
 *  action. Older responses without one fall back to the arbiter's line. */
export function bannerPropsFor(result: AnalyzeResponse) {
  return {
    action: result.final_action,
    reasoning:
      result.final_reason ?? result.debate.transcript[2]?.argument ?? result.rl.reasoning,
    source: result.final_source,
    agentAction: result.agent_action ?? result.debate.agent_action,
  };
}

export function DecisionBanner({
  action,
  reasoning,
  source,
  agentAction,
}: {
  action: Action;
  reasoning: string;
  /** Which part of the system set the final action. */
  source?: "safety" | "window" | "agents";
  /** The agents' verdict before the deployment window; shown when it differs. */
  agentAction?: Action;
}) {
  const copy = actionCopy[action];
  const tone = copy.tone;
  const t = toneClasses[tone];
  const Icon = ICONS[action] ?? AlertTriangle;
  const overridden = agentAction && agentAction !== action;

  return (
    <motion.div
      initial={{ opacity: 0, y: -6, scale: 0.98 }}
      animate={{ opacity: 1, y: 0, scale: 1, transition: { duration: 0.28, ease: [0.34, 1.56, 0.64, 1] } }}
      className={cx("rounded-xl border p-6 md:p-7 flex items-start gap-5", t.bg, t.border)}
    >
      <div className={cx("shrink-0 w-12 h-12 rounded-lg grid place-items-center bg-surface shadow-sm")}>
        <Icon className={cx("w-6 h-6", t.ink)} strokeWidth={1.75} />
      </div>
      <div className="min-w-0 flex-1">
        <div className={cx("text-[11px] uppercase tracking-wider font-medium mb-1", t.ink)}>
          Final action{source ? ` · ${SOURCE_LABEL[source]}` : ""}
        </div>
        <div className="font-display font-semibold text-[32px] md:text-[40px] leading-[1.05] tracking-tighter text-ink-1 text-balance">
          {copy.label}
        </div>
        <p className="mt-2 text-[15px] leading-[1.55] text-ink-2 max-w-[720px] text-pretty">{reasoning}</p>
        {overridden && (
          <p className="mt-2 text-[13px] text-ink-3">
            Agents' verdict before the deadline was considered:{" "}
            <span className="font-medium text-ink-2">{actionCopy[agentAction].label}</span>
            <span className="font-mono text-[11px] text-ink-4"> · {agentAction}</span>
          </p>
        )}
      </div>
    </motion.div>
  );
}
