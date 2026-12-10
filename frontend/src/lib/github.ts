import { describeHttpError, request } from "./httpError";
import type { AnalyzeResponse } from "./types";

const TOKEN_KEY = "mindmirror.gh.token";

export function getToken(): string | null {
  try {
    return localStorage.getItem(TOKEN_KEY);
  } catch {
    return null;
  }
}

export function setToken(token: string): void {
  try {
    localStorage.setItem(TOKEN_KEY, token);
  } catch {
    /* localStorage may be unavailable in private mode */
  }
}

export function clearToken(): void {
  try {
    localStorage.removeItem(TOKEN_KEY);
  } catch {
    /* */
  }
}

// --- Types matching backend/schemas.py ---

export interface GithubDeviceCode {
  user_code: string;
  device_code: string;
  verification_uri: string;
  verification_uri_complete?: string | null;
  interval: number;
  expires_in: number;
}

export interface GithubPollResult {
  status: "pending" | "slow_down" | "success" | "expired" | "denied" | "error";
  access_token?: string;
  interval?: number;
  message?: string;
}

export interface GithubUser {
  login: string;
  name: string | null;
  avatar_url: string;
  html_url: string;
}

export interface GithubRepo {
  id: number;
  name: string;
  full_name: string;
  private: boolean;
  default_branch: string;
  pushed_at: string | null;
  html_url: string;
  description: string | null;
  language: string | null;
}

export interface GithubCommitFile {
  path: string;
  status: string;
  additions: number;
  deletions: number;
  analysis: AnalyzeResponse | null;
  skipped_reason: string | null;
}

export interface GithubCommitAnalysis {
  repo: string;
  branch: string;
  sha: string;
  short_sha: string;
  message: string;
  author: string;
  author_login: string | null;
  committed_at: string | null;
  html_url: string;
  files: GithubCommitFile[];
}

export type VizSeverity = "critical" | "high" | "medium" | "low" | "safe";

export interface VizFinding {
  title: string;
  severity: string;
  line: number | null;
  category: string | null;
  fix_hint: string | null;
  /** Literal offending line from the source file (may be null for findings
   *  surfaced outside the rule loop, or when the backend didn't include it). */
  evidence?: string | null;
}

export interface VizNode {
  id: string;
  path: string;
  name: string;
  dir: string;
  lang: string;
  loc: number;
  size: number;
  risk_score: number;
  severity: VizSeverity;
  exposed_secrets: boolean;
  vuln_type: string;
  findings: VizFinding[];
  summary_line: string;
}

export interface VizEdge {
  id: string;
  source: string;
  target: string;
  kind: string;
}

export interface VizDir {
  id: string;
  name: string;
  path: string;
  count: number;
}

export type DeploymentState =
  | "success"
  | "failure"
  | "error"
  | "pending"
  | "queued"
  | "in_progress"
  | "inactive"
  | "unknown";

export interface RepoDeployment {
  id: number | null;
  ref: string | null;
  sha: string;
  short_sha: string;
  environment: string;
  production_environment: boolean;
  transient_environment: boolean;
  description: string | null;
  creator_login: string | null;
  creator_avatar_url: string | null;
  created_at: string | null;
  updated_at: string | null;
  commit_url: string | null;
  deployment_url: string | null;
  state: DeploymentState;
  state_description: string | null;
  environment_url: string | null;
  log_url: string | null;
  status_created_at: string | null;
}

export interface SbomEntry {
  name: string;
  version: string;
  ecosystem: string;
  source: string;
}

// --- Code quality (backend/engines/code_quality.py) ---

export interface QualityFunction {
  path: string;
  name: string;
  line: number;
  end_line: number;
  length: number;
  complexity: number;
  max_nesting: number;
  params: number;
}

export interface QualityAntipattern {
  path: string;
  id: string;
  title: string;
  severity: "high" | "medium" | "low";
  line: number;
  evidence: string;
  hint: string;
}

export interface QualityDuplicate {
  /** Significant lines in the repeated block. */
  lines: number;
  occurrences: Array<{ path: string; start: number; end: number }>;
  preview: string;
}

export interface QualityFile {
  lang: string;
  /** True when measured from a real parse; false when estimated from text. */
  exact: boolean;
  sloc: number;
  functions: number;
  complexity_max: number;
  complexity_avg: number;
  docstring_pct: number | null;
  antipatterns: number;
  duplication_pct: number;
  score: number;
  grade: string;
}

export interface QualityReport {
  summary: {
    files_analyzed: number;
    functions: number;
    sloc: number;
    comment_ratio: number;
    complexity: {
      avg: number;
      max: number;
      distribution: { low: number; moderate: number; high: number; very_high: number };
    };
    docstrings: { documented: number; total: number; pct: number | null };
    antipatterns: {
      total: number;
      by_severity: Record<string, number>;
      by_id: Array<{ id: string; title: string; severity: string; count: number }>;
    };
    duplication: { pct: number; duplicated_lines: number; total_lines: number; blocks: number };
    maintainability: { score: number; grade: string };
    exact_files: number;
    estimated_files: number;
  };
  files: Record<string, QualityFile>;
  hotspots: QualityFunction[];
  antipatterns: QualityAntipattern[];
  duplicates: QualityDuplicate[];
}

/** One known vulnerability in one declared dependency. */
export interface ScaVulnerability {
  /** CVE id when there is one, otherwise the advisory database's own id. */
  id: string;
  aliases: string[];
  package: string;
  ecosystem: string;
  /** The version that was checked: the lowest one the declaration allows. */
  version: string;
  /** The version text as written in the manifest. */
  declared: string;
  /** True when the manifest names exactly one version. */
  pinned: boolean;
  source: string;
  summary: string;
  severity: "critical" | "high" | "medium" | "low";
  fixed_in: string | null;
  url: string;
}

export interface ScaReport {
  source: "osv.dev" | "bundled";
  source_label: string;
  online: boolean;
  /** Why the live database was not used, when it was not. */
  error: string | null;
  truncated: boolean;
  packages_total: number;
  packages_checked: number;
  packages_unversioned: number;
  vulnerable_packages: number;
  vulnerabilities: ScaVulnerability[];
  by_severity: Record<string, number>;
  snapshot: { date: string; advisories: number; packages: number };
  took_ms: number;
}

export interface RepoVisualization {
  repo: string;
  branch: string;
  sha: string;
  short_sha: string;
  total_files: number;
  scanned_files: number;
  truncated: boolean;
  summary: { critical: number; high: number; medium: number; low: number; safe: number };
  dirs: VizDir[];
  nodes: VizNode[];
  edges: VizEdge[];
  sbom: SbomEntry[];
  /** Known vulnerabilities in the SBOM's packages. */
  sca?: ScaReport;
  /** Complexity, documentation, antipatterns and duplication. */
  quality?: QualityReport | null;
}

// --- Fetch helpers ---

async function postJSON<T>(path: string, body: unknown, token?: string): Promise<T> {
  const res = await request(path, {
    method: "POST",
    headers: {
      "Content-Type": "application/json",
      ...(token ? { Authorization: `Bearer ${token}` } : {}),
    },
    body: JSON.stringify(body ?? {}),
  });
  return handle<T>(res);
}

async function getJSON<T>(path: string, token?: string): Promise<T> {
  const res = await request(path, {
    headers: token ? { Authorization: `Bearer ${token}` } : undefined,
  });
  return handle<T>(res);
}

async function handle<T>(res: Response): Promise<T> {
  if (!res.ok) {
    const text = await res.text().catch(() => "");
    let payload: unknown = null;
    try {
      const parsed = JSON.parse(text);
      // FastAPI wraps the HTTPException body under `detail`.
      payload = (parsed && typeof parsed === "object" && "detail" in parsed)
        ? (parsed as { detail: unknown }).detail
        : parsed;
    } catch {
      /* not JSON — leave payload null */
    }
    const err = new Error(describeHttpError(res.status, res.statusText, text)) as Error & {
      status: number;
      payload: unknown;
    };
    err.status = res.status;
    err.payload = payload;
    throw err;
  }
  return (await res.json()) as T;
}

// --- Public API ---

export const githubApi = {
  deviceCode: () => postJSON<GithubDeviceCode>("/api/github/device-code", {}),
  pollToken: (deviceCode: string) =>
    postJSON<GithubPollResult>("/api/github/poll-token", { device_code: deviceCode }),
  user: (token: string) => getJSON<GithubUser>("/api/github/user", token),
  repos: (token: string) =>
    getJSON<{ repos: GithubRepo[] }>("/api/github/repos", token),
  analyzeCommit: (token: string, owner: string, repo: string) =>
    postJSON<GithubCommitAnalysis>(
      "/api/github/analyze-commit",
      { owner, repo },
      token
    ),
  visualizeRepo: (token: string, owner: string, repo: string) =>
    postJSON<RepoVisualization>(
      "/api/github/visualize-repo",
      { owner, repo },
      token
    ),
  deployments: (token: string, owner: string, repo: string) =>
    postJSON<{ deployments: RepoDeployment[]; total: number }>(
      "/api/github/deployments",
      { owner, repo },
      token
    ),
  createAutofixPR: (args: {
    owner: string;
    repo: string;
    title: string;
    body: string;
    file: string;
    old_line: string;
    new_line: string;
    line: number | null;
  }) => {
    const token = getToken();
    return postJSON<{ pr_url: string; pr_number: number; branch: string; simulated: boolean }>(
      "/api/github/create-autofix-pr",
      args,
      token || undefined
    );
  },
  aiExploitation: (args: {
    owner: string;
    repo: string;
    prompt: string;
    preset?: string | null;
    scan_context?: {
      scanned_files?: number;
      total_files?: number;
      truncated?: boolean;
      summary?: Record<string, number>;
      files: Array<{
        path: string;
        lang?: string;
        severity?: string;
        exposed_secrets?: boolean;
        findings: Array<{
          title: string;
          category?: string | null;
          severity?: string | null;
          line?: number | null;
        }>;
      }>;
    } | null;
  }) => {
    const token = getToken();
    return postJSON<{
      summary: string;
      findings: Array<{
        title: string;
        severity: string;
        file?: string | null;
        file_exists?: boolean;
        detail: string;
      }>;
      model: string;
      took_ms: number;
      context_files: number;
    }>("/api/github/ai-exploitation", args, token || undefined);
  },
};
