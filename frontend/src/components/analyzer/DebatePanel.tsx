import { motion } from "framer-motion";
import { Card, CardBody, CardHeader } from "@/components/ui/Card";
import { Chip } from "@/components/ui/Chip";
import { Scale, CheckCircle } from "lucide-react";
import type { DebateResult } from "@/lib/types";
import { actionCopy, cx } from "@/lib/format";
import { fadeUp, stagger } from "@/lib/motion";

const TONE: Record<string, string> = {
  RL: "border-[color:rgba(15,157,88,0.3)] bg-success-soft",
  LLM: "border-[color:rgba(44,110,208,0.25)] bg-info-soft",
  ARBITER: "border-amber-300 bg-accent-soft",
};

const TEXT: Record<string, string> = {
  RL: "text-[color:var(--dds-success-ink)]",
  LLM: "text-[color:var(--dds-info-ink)]",
  ARBITER: "text-amber-700",
};

const RULE_TEXT: Record<string, string> = {
  consensus: "Both agents chose the same action. Nothing to settle.",
  "cautious-wins": "The agents disagreed on a high-stakes push, so the more cautious verdict wins.",
  "context-wins": "The agents disagreed on an ordinary push, so the LLM's reading of the code decides.",
};

export function DebatePanel({ debate }: { debate: DebateResult }) {
  const verdict = debate.agent_action ?? debate.final_action;
  const subtitle =
    (debate.rule && RULE_TEXT[debate.rule]) ??
    (debate.conflict ? "RL and LLM disagreed. The arbiter decided on record." : RULE_TEXT.consensus);
  return (
    <Card>
      <CardHeader
        icon={<Scale className="w-4 h-4" strokeWidth={1.75} />}
        title={debate.conflict ? "Agent debate" : "Agent consensus"}
        subtitle={subtitle}
        right={
          <Chip tone={debate.conflict ? "warning" : "success"} dot>
            {debate.conflict ? "conflict" : "consensus"}
          </Chip>
        }
      />
      <CardBody className="pt-1">
        <motion.ol
          initial="hidden"
          animate="visible"
          variants={stagger(0.12)}
          className="flex flex-col gap-2.5 list-none p-0 m-0"
        >
          {debate.transcript.map((turn, i) => (
            <motion.li
              key={i}
              variants={fadeUp}
              className={cx("rounded-md border p-4", TONE[turn.agent])}
            >
              <div className="flex items-center gap-2 mb-1.5">
                <span className={cx("text-[11px] tracking-wider uppercase font-semibold", TEXT[turn.agent])}>
                  {turn.agent}
                </span>
                <span className="ml-auto font-mono text-[11px] text-ink-3 tabular">
                  {Math.round(turn.confidence * 100)}%
                </span>
              </div>
              <div className="text-[13px] leading-[1.6] text-ink-1 text-pretty">{turn.argument}</div>
            </motion.li>
          ))}
        </motion.ol>
        <div className="mt-3 flex items-center flex-wrap gap-x-2 gap-y-1 text-[12px] text-ink-3">
          <CheckCircle className="w-3.5 h-3.5 text-amber-700" strokeWidth={1.75} />
          <span>
            Agents' verdict:{" "}
            <span className="text-ink-1 font-medium">{actionCopy[verdict]?.label ?? verdict}</span>
          </span>
          <span className="font-mono text-ink-4">{verdict}</span>
          <span className="text-ink-4">·</span>
          <span>
            {debate.winner === "CONSENSUS" ? "both agents" : `${debate.winner} agent's call`}
          </span>
        </div>
      </CardBody>
    </Card>
  );
}
