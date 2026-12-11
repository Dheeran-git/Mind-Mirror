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

  // RL agent only: what it saw and what its decision rests on
  state?: { key: string; features: Record<string, string> };
  prior?: { action: Action; source: "seed" | "rule" };
  /** Whether a trained table or the hand-written rules decided. */
  policy?: { source: "trained" | "prior"; label: string };
  /** Score per action: learned values (or the rules' head start) plus people's verdicts. */
  q_values?: Record<string, number>;
  /** Trained states only: which actions had enough training samples to be believed. */
  trusted?: Record<string, boolean> | null;
  samples?: Record<string, number> | null;
  /** What people's verdicts add to each action in this state. */
  preferences?: Record<string, number> | null;
  learned_action?: Action;
  learned_override?: boolean;
  /** True when a fixed safety rule decided, whatever was learned. */
  hard_rule?: boolean;
  verdicts?: number;
  row_visits?: number;
  visits?: number;
}

export type RlVerdict = "correct" | "too_strict" | "too_lenient" | "incident";

export interface RlFeedback {
  applied: boolean;
  message: string;
  before?: Action;
  after?: Action;
  changed?: boolean;
  q_values?: Record<string, number>;
  preferences?: Record<string, number>;
  verdicts?: number;
}

/** Which policy the live RL agent follows. */
export interface RlPolicyInfo {
  source: "prior" | "trained";
  label: string;
  run_id?: string;
  algorithm?: string;
  algorithm_name?: string;
  episodes?: number;
  gamma?: number;
  init?: string;
  seed?: number;
  min_evidence?: number;
  reward_per_push?: number;
  incidents_per_100?: number;
  blocked_per_100?: number;
  rules_reward_per_push?: number;
  rules_incidents_per_100?: number;
  optimal_reward_per_push?: number;
  deployed_at?: string;
  states?: number;
}

export interface RlTableRow {
  state: string;
  features: Record<string, string>;
  prior: Action;
  prior_source: "seed" | "rule";
  best: Action;
  changed: boolean;
  source: "trained" | "prior";
  q_values: Record<string, number>;
  visits: number;
  verdicts: number;
}

export interface RlTable {
  visits: number;
  feedback: number;
  rows_seen: number;
  rows_changed: number;
  rows_trained: number;
  state_space: number;
  actions: string[];
  policy: RlPolicyInfo;
  settings: Record<string, number>;
  rows: RlTableRow[];
}

/** What a policy earns in the simulated gate, computed exactly. */
export interface RlEval {
  reward_per_push: number;
  delivered_per_push: number;
  incident_cost_per_push: number;
  incidents_per_100: number;
  blocked_per_100: number;
  safe_blocked_per_100: number;
}

export interface RlParams {
  algorithm: string;
  episodes: number;
  gamma: number;
  alpha: number;
  alpha_decay: number;
  epsilon_start: number;
  epsilon_end: number;
  explore_fraction: number;
  min_evidence: number;
  init: string;
  seed: number;
}

export interface RlCurvePoint {
  episode: number;
  reward: number;
  incidents: number;
  blocked: number;
  epsilon: number;
  train_reward: number | null;
  train_incidents: number | null;
  td_error: number | null;
  optimal_actions: number;
  same_action: number;
  value_error: number;
  states_seen: number;
}

export interface RlChange {
  state: string;
  features: Record<string, string>;
  share: number;
  rules: Action;
  learned: Action;
  optimal: Action;
  matches_optimal: boolean;
  learned_value: number;
  rules_value: number;
  samples: [number, number];
  exact_gain: number;
}

/** [state key, share of pushes, rules, learned, optimal (action indices),
 *   training visits, learned values, exact values, samples per action] */
export type RlPolicyRow = [string, number, number, number, number, number, number[], number[], number[]];

export interface RlRun {
  run_id: string;
  params: RlParams;
  algorithm_name: string;
  episodes: number;
  steps: number;
  warmup_episodes: number;
  start_level: number;
  curve: RlCurvePoint[];
  final: RlEval & {
    optimal_actions: number;
    same_action: number;
    value_error: number;
    of_optimum: number | null;
    of_ceiling: number | null;
    gap_closed: number | null;
  };
  while_training: { reward_per_push: number; incidents_per_100: number };
  references: { rules: RlEval; optimal: RlEval; ceiling: number };
  states: { visited: number; reachable: number; total: number; changed: number; changed_share: number };
  mix?: { learned: Record<string, number>; rules: Record<string, number>; optimal: Record<string, number> };
  policy?: { columns: string[]; rows: RlPolicyRow[] };
  changes?: RlChange[];
  took_ms: number;
}

export interface RlSweepInfo {
  kind: string;
  title: string;
  question: string;
  arms: string[];
}

export interface RlEnv {
  states: number;
  reachable_states: number;
  actions: string[];
  horizon: number;
  features: { name: string; values: string[] }[];
  model: Record<string, number | number[] | number[][]>;
  references: {
    gamma: number;
    rules: RlEval;
    decision_matrix: RlEval;
    optimal: RlEval;
    myopic: RlEval;
    always_pass: RlEval;
    always_block: RlEval;
    random: RlEval;
    ceiling: number;
    mix: { rules: Record<string, number>; optimal: Record<string, number> };
  };
  defaults: RlParams;
  limits: Record<string, [number, number]>;
  algorithms: Record<string, string>;
  inits: Record<string, string>;
  sweeps: RlSweepInfo[];
  policy: RlPolicyInfo;
}

/** One value of one setting, trained with several seeds. */
export interface RlArm {
  index: number;
  label: string;
  set: Partial<RlParams>;
  seeds: number;
  reward: number;
  reward_min: number;
  reward_max: number;
  incidents: number;
  blocked: number;
  optimal_actions: number;
  value_error: number;
  while_training: number;
  exact_optimum: number;
  curve: { episode: number; reward: number }[];
  took_ms: number;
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
  rl_policy?: "prior" | "trained";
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
