import { useCallback, useEffect, useRef, useState } from "react";
import { motion } from "framer-motion";
import { AlertTriangle, Cpu, RotateCcw } from "lucide-react";

import { useAnalyzer } from "@/lib/analyzerStore";
import { api } from "@/lib/api";
import type { AnalyzeResponse, Health, RlTable, Scenario } from "@/lib/types";
import { Card, CardBody, CardHeader } from "@/components/ui/Card";
import { Chip } from "@/components/ui/Chip";
import { Button } from "@/components/ui/Button";
import { useToast } from "@/components/ui/Toast";
import { CodeInput, INITIAL_INPUT, type CodeInputState } from "@/components/analyzer/CodeInput";
import { ScenarioLauncher } from "@/components/analyzer/ScenarioLauncher";
import { PipelineAnimation } from "@/components/analyzer/PipelineAnimation";
import { AnalysisResult } from "@/components/analyzer/AnalysisResult";
import { RlTableCard } from "@/components/analyzer/RlTableCard";
import { RL_CHANGED } from "@/components/analyzer/AgentPanel";
import { ActionLog } from "@/components/analyzer/ActionLog";
import { TabHeader } from "./shared";

function deadlineFromNow(minutes: number) {
  const now = new Date();
  return {
    push_time: now.toISOString(),
    deadline: new Date(now.getTime() + minutes * 60_000).toISOString(),
  };
}

export function PlaygroundTab() {
  const toast = useToast();
  const { history, roster, refreshSession } = useAnalyzer();

  const [input, setInput] = useState<CodeInputState>(INITIAL_INPUT);
  const [scenarios, setScenarios] = useState<Scenario[]>([]);
  const [health, setHealth] = useState<Health | null>(null);
  const [table, setTable] = useState<RlTable | null>(null);
  const [result, setResult] = useState<AnalyzeResponse | null>(null);
  const [busy, setBusy] = useState(false);
  const [resetting, setResetting] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const resultRef = useRef<HTMLDivElement>(null);

  const refreshTable = useCallback(async () => {
    try {
      setTable(await api.rlTable());
    } catch {
      /* the card shows its loading state */
    }
  }, []);

  useEffect(() => {
    let mounted = true;
    api.scenarios().then((s) => mounted && setScenarios(s.scenarios)).catch(() => {});
    api.health().then((h) => mounted && setHealth(h)).catch(() => {});
    refreshTable();
    window.addEventListener(RL_CHANGED, refreshTable);
    return () => {
      mounted = false;
      window.removeEventListener(RL_CHANGED, refreshTable);
    };
  }, [refreshTable]);

  const run = useCallback(
    async (state: CodeInputState) => {
      setBusy(true);
      setError(null);
      setResult(null);
      const when = deadlineFromNow(state.deadlineMinutes);
      const who = { author: state.author.trim() || "anonymous", branch: state.branch.trim() || "feature/untitled" };
      try {
        const res =
          state.mode === "sarif"
            ? await api.analyzeSarif({ sarif_json: state.sarif, ...who, ...when })
            : await api.analyze({
                code: state.code,
                ...who,
                ...when,
                ...(state.scenarioId ? { scenario_id: state.scenarioId } : {}),
              });
        setResult(res);
        refreshSession();
        refreshTable();
        requestAnimationFrame(() =>
          resultRef.current?.scrollIntoView({ behavior: "smooth", block: "start" })
        );
      } catch (e) {
        const message = e instanceof Error ? e.message : String(e);
        setError(
          /Failed to fetch|NetworkError/i.test(message)
            ? "The backend did not answer. Is it running on port 8000?"
            : message
        );
      } finally {
        setBusy(false);
      }
    },
    [refreshSession, refreshTable]
  );

  const runScenario = (s: Scenario) => {
    const next: CodeInputState = {
      ...input,
      mode: "code",
      code: s.code,
      author: s.author,
      branch: s.branch,
      deadlineMinutes: s.deadline_offset_min - s.push_time_offset_min,
      scenarioId: s.id,
      exampleId: "",
    };
    setInput(next);
    run(next);
  };

  const resetDemo = async () => {
    setResetting(true);
    try {
      const out = await api.demoReset();
      setTable(out.rl);
      setResult(null);
      await refreshSession();
      toast.push("Demo state reset: history, risk debt, author history and RL table.");
    } catch {
      toast.push("Reset failed. Is the backend reachable?");
    } finally {
      setResetting(false);
    }
  };

  const forgetRl = async () => {
    setResetting(true);
    try {
      setTable(await api.rlReset());
      toast.push("The RL agent is back on the hand-written rules.");
    } catch {
      toast.push("Reset failed. Is the backend reachable?");
    } finally {
      setResetting(false);
    }
  };

  const resetDebt = async () => {
    try {
      const debt = await api.resetDebt();
      setResult((r) => (r ? { ...r, debt } : r));
      toast.push("Risk debt reset.");
    } catch {
      toast.push("Reset failed. Is the backend reachable?");
    }
  };

  return (
    <motion.div
      initial={{ opacity: 0, y: 8 }}
      animate={{ opacity: 1, y: 0, transition: { duration: 0.28, ease: [0.2, 0.8, 0.2, 1] } }}
      className="flex flex-col gap-6"
    >
      <TabHeader
        kicker="Playground"
        title="Analyze any push"
        subtitle="Paste code or a scanner report and run the whole pipeline on it: scan, flow graph, blast radius, both agents, the arbiter, the deployment window and the rollback plan. No sign-in needed."
        right={
          <Button size="sm" variant="secondary" onClick={resetDemo} loading={resetting} disabled={resetting}>
            <RotateCcw className="w-3.5 h-3.5" strokeWidth={1.75} />
            Reset demo state
          </Button>
        }
      />

      <EngineStatus health={health} />

      <div className="flex flex-col gap-3">
        <div className="text-[11px] uppercase tracking-wider text-ink-3 font-medium">
          Start from a demo scenario
        </div>
        {scenarios.length > 0 ? (
          <ScenarioLauncher
            scenarios={scenarios}
            activeId={input.scenarioId}
            onRun={runScenario}
            busy={busy}
          />
        ) : (
          <div className="text-[13px] text-ink-4">Loading scenarios…</div>
        )}
      </div>

      <CodeInput
        state={input}
        setState={setInput}
        onSubmit={() => run(input)}
        busy={busy}
        authors={roster.map((r) => r.author)}
      />

      <PipelineAnimation active={busy} />

      {error && (
        <div
          role="alert"
          className="rounded-lg border border-[color:rgba(208,52,44,0.3)] bg-danger-soft px-4 py-3 text-[13px] text-[color:var(--dds-danger-ink)] flex items-start gap-2"
        >
          <AlertTriangle className="w-4 h-4 mt-0.5 shrink-0" strokeWidth={1.75} />
          <div>{error}</div>
        </div>
      )}

      <div ref={resultRef} className="scroll-mt-20">
        {result && <AnalysisResult result={result} roster={roster} onResetDebt={resetDebt} />}
      </div>

      <div className="grid grid-cols-1 xl:grid-cols-[minmax(0,3fr)_minmax(0,2fr)] gap-6 items-start">
        <RlTableCard table={table} onReset={forgetRl} busy={resetting} />
        <ActionLog entries={history} />
      </div>

    </motion.div>
  );
}

/** Which engines are live on this backend, so a viewer knows what they are
 *  looking at before running anything. */
function EngineStatus({ health }: { health: Health | null }) {
  if (!health) return null;
  const live = health.llm_enabled;
  const model = health.llm_provider.replace(/^anthropic\//, "");
  return (
    <Card>
      <CardHeader
        icon={<Cpu className="w-4 h-4" strokeWidth={1.75} />}
        title="What is running"
        subtitle={
          live
            ? "The LLM agent is a live Claude model. The scanner, RL agent, arbiter and planners run locally."
            : "No Anthropic API key on this backend, so the LLM agent is the built-in rule-based simulator. Everything else is live."
        }
      />
      <CardBody className="pt-1">
        <div className="flex flex-wrap gap-2">
          <Chip tone={live ? "info" : "neutral"} dot>
            LLM agent · {live ? `Claude ${model}` : "simulator"}
          </Chip>
          {live && (
            <Chip tone="neutral" outline>
              {health.llm_reads_code ? "LLM reads the pushed code" : "LLM sees the scan report only"}
            </Chip>
          )}
          <Chip tone="neutral" outline>
            {health.scenario_llm === "simulate"
              ? "demo scenarios use the simulator"
              : live
                ? "scenario 3 is scripted, the others ask Claude"
                : "scenario 3 is scripted"}
          </Chip>
          <Chip tone={health.rl_policy === "trained" ? "success" : "neutral"} outline>
            RL agent · {health.rl_policy === "trained" ? "trained policy deployed" : "hand-written rules (nothing deployed)"}
          </Chip>
          <Chip tone={health.github_enabled ? "success" : "neutral"} outline>
            GitHub sign-in {health.github_enabled ? "ready" : "not configured"}
          </Chip>
        </div>
      </CardBody>
    </Card>
  );
}
