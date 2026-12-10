export type Action =
  | "BLOCK_BUILD"
  | "ALERT_TEAM"
  | "SUGGEST_FIX"
  | "QUARANTINE"
  | "AUTO_FIX"
  | "PASS"
  | "NEGOTIATE_WINDOW"
  | "STAGED_DEPLOY";

export type Severity = "critical" | "high" | "medium" | "low" | "info";
export type RiskLevel = Severity | "safe" | "dead";

export interface Vulnerability {
  id: string;
  title: string;
  severity: Severity;
  line: number;
  evidence: string;
  category: string;
  fix_hint?: string;
}

export interface RiskReport {
  risk_score: number;
  vulnerabilities: Vulnerability[];
  exposed_secrets: boolean;
  vuln_type: string;
  severity: Severity;
  summary: string;
}

export interface GraphNode {
  id: string;
  name: string;
  kind: string;
  risk: RiskLevel;
  line?: number | null;
  layers: string[];
  detail: string;
  data_sensitivity: string[];
}

export interface GraphEdge {
  id: string;
  source: string;
  target: string;
  tainted: boolean;
  label?: string | null;
  layer: string;
}

export interface FlowGraph {
  nodes: GraphNode[];
  edges: GraphEdge[];
  taint_sources: string[];
  dead_functions: string[];
  dependency_cves: Array<Record<string, unknown>>;
  privilege_gaps: string[];
  data_sensitivity: string[];
  explanation: string;
}

export interface BlastRadius {
  user_impact_pct: number;
  affected_services: string[];
  downstream_services: string[];
  recovery_minutes: number;
  data_at_risk: Array<{ service: string; category: string; estimated_records: number }>;
  narrative: string;
}

export interface BlameIntel {
  occurrences: number;
  weight: number;
  pattern: string;
  history: Array<{ timestamp: string; action: Action; vuln_type: string; branch: string }>;
}

export interface AgentDecision {
  action: Action;
  confidence: number;
  reasoning: string;
  time_ms: number;
  model?: string | null;

  // LLM agent only
  /** Why the answer did not come from Claude (simulator, scripted scenario, failed call). */
  note?: string | null;
  /** True when Claude answered and was given the source code. */
  read_code?: boolean;

  // RL agent only: what it saw and what it has learned for that state
  state?: { key: string; features: Record<string, string> };
  prior?: { action: Action; source: "seed" | "rule" };
  q_values?: Record<string, number>;
  reward?: number;
  row_visits?: number;
  visits?: number;
  learned_override?: boolean;
  exploring?: boolean;
}

export interface RlTableRow {
  state: string;
  features: Record<string, string>;
  prior: Action;
  prior_source: "seed" | "rule";
  best: Action;
  changed: boolean;
  q_values: Record<string, number>;
  visits: number;
}

export interface RlTrainingPoint {
  episode: number;
  reward: number;
  optimal_rate: number;
  baseline_reward: number;
  baseline_optimal_rate: number;
  scratch_reward: number;
  scratch_optimal_rate: number;
}

export interface RlTrainingChange {
  state: string;
  features: Record<string, string>;
  prior: Action;
  prior_source: "seed" | "rule";
  learned: Action;
  prior_reward: number;
  learned_reward: number;
  more_cautious: boolean;
  visits: number;
}

export interface RlTraining {
  episodes: number;
  seed: number;
  explore_rate: number;
  curve: RlTrainingPoint[];
  states_seen: number;
  state_space: number;
  rows_changed: number;
  changes: RlTrainingChange[];
  learning: { start: number; end: number; reward: number };
  scratch: { start: number; end: number; reward: number };
  baseline: { optimal_rate: number; reward: number };
  hyperparameters: Record<string, number>;
  took_ms: number;
}

export interface RlTable {
  visits: number;
  rows_seen: number;
  rows_changed: number;
  state_space: number;
  actions: string[];
  exploring: boolean;
  hyperparameters: Record<string, number>;
  rows: RlTableRow[];
}

export interface DebateTurn {
  agent: "RL" | "LLM" | "ARBITER";
  argument: string;
  confidence: number;
}

export interface DebateResult {
  conflict: boolean;
  transcript: DebateTurn[];
  winner: "RL" | "LLM" | "CONSENSUS";
  /** How the arbiter settled it. */
  rule?: "consensus" | "cautious-wins" | "context-wins";
  /** What the agents decided, before the deployment window had its say. */
  agent_action?: Action;
  final_action: Action;
  final_confidence: number;
}

export interface CanaryPhase {
  name: string;
  traffic_pct: number;
  duration_min: number;
  health_checks: string[];
}

export interface DeploymentWindow {
  mode: "tight" | "comfortable";
  action: Action;
  hours_available: number;
  window_start: string | null;
  canary_plan: CanaryPhase[];
  fix_complexity: "simple" | "environment" | "refactor" | "dependency" | "none";
  fix_preview: string | null;
  reasoning: string;
}

export interface RollbackPlan {
  git_command: string;
  recovery_minutes: number;
  steps: string[];
  health_checks: string[];
  notify_channels: string[];
  affected_services: string[];
}

export interface DebtState {
  score: number;
  delta: number;
  requires_human: boolean;
  threshold: number;
  rolling_30d: number[];
}

export interface HistoryEntry {
  timestamp: string;
  action: Action;
  author: string;
  branch: string;
  risk_score: number;
  scenario_id: string | null;
  summary: string;
}

export interface AnalyzeResponse {
  id: string;
  risk: RiskReport;
  graph: FlowGraph;
  blast: BlastRadius;
  blame: BlameIntel;
  rl: AgentDecision;
  llm: AgentDecision;
  debate: DebateResult;
  /** The agents' verdict, before the deployment window. */
  agent_action?: Action;
  final_action: Action;
  /** Which part of the system set the final action. */
  final_source?: "safety" | "window" | "agents";
  /** Plain-language reason for the final action. */
  final_reason?: string;
  window: DeploymentWindow;
  rollback: RollbackPlan;
  debt: DebtState;
  history_entry: HistoryEntry;
  took_ms: number;
  llm_provider: string;
  /** Present for SARIF uploads: what the triage step kept and dropped. */
  triage?: SarifTriage;
}

export interface SarifTriage {
  tool: string;
  ingested: number;
  suppressed: number;
  duplicates: number;
  kept: number;
}

export interface BlameAuthor {
  author: string;
  pattern: string;
  occurrences: number;
  weight: number;
}

export interface Health {
  status: string;
  llm_enabled: boolean;
  llm_provider: string;
  llm_reads_code?: boolean;
  scenario_llm?: "live" | "simulate";
  github_enabled?: boolean;
  rl_exploring?: boolean;
}

export interface Scenario {
  id: string;
  order: number;
  title: string;
  summary: string;
  severity: Severity;
  expected_action: Action;
  code: string;
  author: string;
  branch: string;
  repo: string;
  push_time_offset_min: number;
  deadline_offset_min: number;
}
