import { useMemo, useState } from "react";
import { motion } from "framer-motion";
import { AlertTriangle, Filter, Layers } from "lucide-react";

import { DecisionBanner, bannerPropsFor } from "@/components/analyzer/DecisionBanner";
import { RiskMeter } from "@/components/analyzer/RiskMeter";
import { LayerToggle, type Layer } from "@/components/analyzer/LayerToggle";
import { FlowGraph } from "@/components/analyzer/FlowGraph";
import { NodeInspector } from "@/components/analyzer/NodeInspector";
import { AgentPanel } from "@/components/analyzer/AgentPanel";
import { DebatePanel } from "@/components/analyzer/DebatePanel";
import { BlastRadiusMap } from "@/components/analyzer/BlastRadiusMap";
import { FindingsCard } from "@/components/analyzer/FindingsCard";
import { DeploymentWindowCard } from "@/components/analyzer/DeploymentWindowCard";
import { RollbackPlanCard } from "@/components/analyzer/RollbackPlanCard";
import { DebtTracker } from "@/components/analyzer/DebtTracker";
import { BlameIntelCard } from "@/components/analyzer/BlameIntelCard";
import { Card, CardBody, CardHeader } from "@/components/ui/Card";
import { Chip } from "@/components/ui/Chip";

import type { AnalyzeResponse, BlameAuthor, GraphNode } from "@/lib/types";

type Props = {
  result: AnalyzeResponse;
  /** Emit id="flow"|"agents" anchors for sidebar navigation. */
  anchors?: boolean;
  /** Team roster for the author-history card; omit to show the author only. */
  roster?: BlameAuthor[];
  /** Shows a reset button on the risk-debt card. */
  onResetDebt?: () => void;
};

/** Everything the pipeline produced for one push: the decision, why, the
 *  evidence behind it, and the plans attached to it. */
export function AnalysisResult({ result, anchors = false, roster, onResetDebt }: Props) {
  const [activeLayers, setActiveLayers] = useState<Set<Layer>>(new Set());
  const [inspected, setInspected] = useState<GraphNode | null>(null);

  const activeLayersList = useMemo(() => Array.from(activeLayers), [activeLayers]);
  const findings = result.risk.vulnerabilities.length;

  return (
    <motion.div
      key={result.id}
      initial={{ opacity: 0, y: 8 }}
      animate={{ opacity: 1, y: 0, transition: { duration: 0.32, ease: [0.2, 0.8, 0.2, 1] } }}
      className="flex flex-col gap-6"
    >
      <DecisionBanner {...bannerPropsFor(result)} />

      {result.debt.requires_human && (
        <div className="flex items-center gap-3 rounded-lg border border-[color:rgba(208,52,44,0.3)] bg-danger-soft px-4 py-3 text-[14px] text-[color:var(--dds-danger-ink)]">
          <AlertTriangle className="w-4 h-4" strokeWidth={1.75} />
          Risk debt crossed {result.debt.threshold}. The next merge requires human sign-off regardless of score.
        </div>
      )}

      {result.triage && (
        <Card>
          <CardHeader
            icon={<Filter className="w-4 h-4" strokeWidth={1.75} />}
            title="Scanner report triage"
            subtitle={`From ${result.triage.tool}: duplicates and suppressed results are dropped before the agents see the report.`}
          />
          <CardBody className="pt-1">
            <div className="flex flex-wrap gap-2">
              <Chip tone="neutral" outline>{result.triage.ingested} results in the report</Chip>
              <Chip tone="neutral" outline>{result.triage.duplicates} duplicates dropped</Chip>
              <Chip tone="neutral" outline>{result.triage.suppressed} suppressed dropped</Chip>
              <Chip tone={result.triage.kept > 0 ? "warning" : "success"} dot>
                {result.triage.kept} kept
              </Chip>
            </div>
          </CardBody>
        </Card>
      )}

      <div className="grid grid-cols-1 xl:grid-cols-[minmax(0,2fr)_minmax(0,1fr)] gap-6">
        <div className="flex flex-col gap-6 min-w-0">
          <Card {...(anchors ? { id: "flow" } : {})} className={anchors ? "scroll-mt-20" : undefined}>
            <CardHeader
              icon={<Layers className="w-4 h-4" strokeWidth={1.75} />}
              title="Risk flow"
              subtitle={result.graph.explanation}
              right={
                <div className="flex items-center gap-2">
                  <Chip tone="neutral" outline>
                    {findings} finding{findings === 1 ? "" : "s"}
                  </Chip>
                  <Chip tone={severityToToneChip(result.risk.severity, findings)} dot>
                    {findings === 0 ? "clean" : result.risk.severity}
                  </Chip>
                </div>
              }
            />
            <CardBody className="pt-1">
              <div className="flex flex-col md:flex-row gap-6 items-center md:items-stretch">
                <RiskMeter score={result.risk.risk_score} severity={result.risk.severity} />
                <div className="flex-1 min-w-0">
                  <div className="text-[11px] uppercase tracking-wider text-ink-3 font-medium mb-2">
                    Toggle layers
                  </div>
                  <LayerToggle active={activeLayers} setActive={setActiveLayers} />
                  <div className="mt-3 text-[12px] text-ink-4 min-h-[18px]">
                    {activeLayersList.length
                      ? `Showing ${activeLayersList.join(" · ")}.`
                      : "All layers visible. Click a toggle to isolate one."}
                  </div>
                </div>
              </div>
              <div className="mt-4">
                <FlowGraph graph={result.graph} activeLayers={activeLayers} onInspect={setInspected} />
              </div>
            </CardBody>
          </Card>

          <FindingsCard findings={result.risk.vulnerabilities} />

          <div
            {...(anchors ? { id: "agents" } : {})}
            className={anchors ? "scroll-mt-20 flex flex-col gap-6" : "flex flex-col gap-6"}
          >
            <AgentPanel rl={result.rl} llm={result.llm} provider={result.llm_provider} />
            <DebatePanel debate={result.debate} />
          </div>

          <div className="grid grid-cols-1 md:grid-cols-2 gap-6 items-start">
            <DebtTracker debt={result.debt} onReset={onResetDebt} />
            <BlameIntelCard blame={result.blame} roster={roster} />
          </div>
        </div>

        <div className="flex flex-col gap-6 min-w-0">
          <BlastRadiusMap blast={result.blast} />
          <DeploymentWindowCard window={result.window} />
          <RollbackPlanCard plan={result.rollback} />
        </div>
      </div>

      <NodeInspector node={inspected} onClose={() => setInspected(null)} />
    </motion.div>
  );
}

function severityToToneChip(s: string, findings: number) {
  if (findings === 0) return "success" as const;
  if (s === "critical") return "danger" as const;
  if (s === "high") return "warning" as const;
  if (s === "medium") return "amber" as const;
  return "success" as const;
}
