import { useEffect, useState } from "react";

import { AppShell } from "@/components/layout/AppShell";
import { defaultTab } from "@/lib/tabs";

import { OverviewTab } from "./analyzer/OverviewTab";
import { FlowGraphTab } from "./analyzer/FlowGraphTab";
import { AnalysisTab } from "./analyzer/AnalysisTab";
import { DeploymentTab } from "./analyzer/DeploymentTab";
import { HistoryTab } from "./analyzer/HistoryTab";
import { SecurityReportTab } from "./analyzer/SecurityReportTab";
import { CodeQualityTab } from "./analyzer/CodeQualityTab";
import { AutoAISuggestionsTab } from "./analyzer/AutoAISuggestionsTab";
import { AIExploitationTab } from "./analyzer/AIExploitationTab";
import { PlaygroundTab } from "./analyzer/PlaygroundTab";
import { RlLabTab } from "./analyzer/RlLabTab";

const VALID_TABS = new Set([
  "#playground",
  "#rl",
  "#overview",
  "#flow",
  "#analysis",
  "#deployment",
  "#history",
  "#security",
  "#quality",
  "#autofix",
  "#exploit",
]);

function useTab(): string {
  const [tab, setTab] = useState<string>(() => {
    if (typeof window === "undefined") return "#overview";
    const h = window.location.hash;
    return VALID_TABS.has(h) ? h : defaultTab();
  });
  useEffect(() => {
    const sync = () => {
      const h = window.location.hash;
      setTab(VALID_TABS.has(h) ? h : defaultTab());
    };
    window.addEventListener("hashchange", sync);
    return () => window.removeEventListener("hashchange", sync);
  }, []);
  return tab;
}

export default function Analyzer() {
  const tab = useTab();

  return (
    <AppShell>
      <div className="max-w-app mx-auto px-8 py-8 flex flex-col gap-8">
        {tab === "#playground" && <PlaygroundTab />}
        {tab === "#rl" && <RlLabTab />}
        {tab === "#overview" && <OverviewTab />}
        {tab === "#flow" && <FlowGraphTab />}
        {tab === "#analysis" && <AnalysisTab />}
        {tab === "#deployment" && <DeploymentTab />}
        {tab === "#history" && <HistoryTab />}
        {tab === "#security" && <SecurityReportTab />}
        {tab === "#quality" && <CodeQualityTab />}
        {tab === "#autofix" && <AutoAISuggestionsTab />}
        {tab === "#exploit" && <AIExploitationTab />}
      </div>
    </AppShell>
  );
}
