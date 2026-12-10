"""Pydantic request/response models for MindMirror API."""
from __future__ import annotations

import re
from datetime import datetime
from typing import Annotated, Any, Literal

from pydantic import AfterValidator, BaseModel, Field

# Upper bounds on what one request may carry. Generous for real files (a
# 500,000-character source file is far beyond anything reviewable), small
# enough that one request cannot tie the server up.
MAX_CODE_CHARS = 500_000
MAX_SARIF_CHARS = 5_000_000
MAX_NAME_CHARS = 200

_GITHUB_NAME = re.compile(r"[A-Za-z0-9._-]{1,100}")


def _github_name(value: str) -> str:
    """Owner and repository names end up inside GitHub API paths, so only the
    characters GitHub itself allows are accepted: no slash, no "..", no query."""
    value = value.strip()
    if not _GITHUB_NAME.fullmatch(value) or value in {".", ".."}:
        raise ValueError("not a valid GitHub owner or repository name")
    return value


def _repo_path(value: str) -> str:
    """A file path inside a repository: relative, with no way back out of it."""
    value = value.strip()
    parts = value.split("/")
    if (not value or len(value) > 1024 or value.startswith("/") or "\\" in value
            or any(ch < " " for ch in value) or any(p in {"", ".", ".."} for p in parts)):
        raise ValueError("not a valid file path inside the repository")
    return value


GithubName = Annotated[str, AfterValidator(_github_name)]
RepoPath = Annotated[str, AfterValidator(_repo_path)]

Action = Literal[
    "BLOCK_BUILD",
    "ALERT_TEAM",
    "SUGGEST_FIX",
    "QUARANTINE",
    "AUTO_FIX",
    "PASS",
    "NEGOTIATE_WINDOW",
    "STAGED_DEPLOY",
]

Severity = Literal["critical", "high", "medium", "low", "info"]


class AnalyzeRequest(BaseModel):
    code: str = Field(..., max_length=MAX_CODE_CHARS, description="Source snippet being pushed")
    author: str = Field("senior_dev", max_length=MAX_NAME_CHARS, description="Developer username")
    branch: str = Field("feature/demo", max_length=MAX_NAME_CHARS, description="Git branch")
    repo: str = Field("mindmirror/demo", max_length=MAX_NAME_CHARS, description="Repository slug")
    push_time: datetime | None = Field(
        None, description="ISO 8601. Defaults to now if omitted."
    )
    deadline: datetime | None = Field(
        None, description="ISO 8601. Defaults to +8h from push_time if omitted."
    )
    scenario_id: str | None = Field(
        None, max_length=MAX_NAME_CHARS, description="Optional identifier for seeded demo scenarios"
    )
    language: Literal["python", "javascript", "typescript", "auto"] = "auto"
    path: str | None = Field(
        None, max_length=1024, description="File path, when known: says what kind of file the code is"
    )


class SarifAnalyzeRequest(BaseModel):
    sarif_json: str = Field(..., max_length=MAX_SARIF_CHARS, description="Raw SARIF 2.1.0 document as a string")
    author: str = Field("senior_dev", max_length=MAX_NAME_CHARS, description="Developer username")
    branch: str = Field("feature/demo", max_length=MAX_NAME_CHARS, description="Git branch")
    repo: str = Field("mindmirror/demo", max_length=MAX_NAME_CHARS, description="Repository slug")
    push_time: datetime | None = Field(
        None, description="ISO 8601. Defaults to now if omitted."
    )
    deadline: datetime | None = Field(
        None, description="ISO 8601. Defaults to +8h from push_time if omitted."
    )


class Vulnerability(BaseModel):
    id: str
    title: str
    severity: Severity
    line: int
    evidence: str
    category: str
    fix_hint: str | None = None


class RiskReport(BaseModel):
    risk_score: int
    vulnerabilities: list[Vulnerability]
    exposed_secrets: bool
    vuln_type: str
    severity: Severity
    summary: str


class GraphNode(BaseModel):
    id: str
    name: str
    kind: str  # function | input | sink | dead | dependency | data
    risk: Severity | Literal["safe", "dead"]
    line: int | None = None
    layers: list[str] = Field(default_factory=list)
    detail: str = ""
    data_sensitivity: list[str] = Field(default_factory=list)


class GraphEdge(BaseModel):
    id: str
    source: str
    target: str
    tainted: bool = False
    label: str | None = None
    layer: str = "attack"


class FlowGraph(BaseModel):
    nodes: list[GraphNode]
    edges: list[GraphEdge]
    taint_sources: list[str]
    dead_functions: list[str]
    dependency_cves: list[dict[str, Any]]
    privilege_gaps: list[str]
    data_sensitivity: list[str]
    explanation: str


class BlastRadius(BaseModel):
    user_impact_pct: int
    affected_services: list[str]
    downstream_services: list[str]
    recovery_minutes: int
    data_at_risk: list[dict[str, Any]]
    narrative: str


class BlameIntel(BaseModel):
    occurrences: int
    weight: int
    pattern: str
    history: list[dict[str, Any]]


class AgentDecision(BaseModel):
    action: Action
    confidence: float
    reasoning: str
    time_ms: int
    model: str | None = None


class DebateTurn(BaseModel):
    agent: Literal["RL", "LLM", "ARBITER"]
    argument: str
    confidence: float


class DebateResult(BaseModel):
    conflict: bool
    transcript: list[DebateTurn]
    winner: Literal["RL", "LLM", "CONSENSUS"]
    final_action: Action
    final_confidence: float


class CanaryPhase(BaseModel):
    name: str
    traffic_pct: int
    duration_min: int
    health_checks: list[str]


class DeploymentWindow(BaseModel):
    mode: Literal["tight", "comfortable"]
    action: Action
    hours_available: float
    window_start: datetime | None = None
    canary_plan: list[CanaryPhase] = Field(default_factory=list)
    fix_complexity: Literal["simple", "environment", "refactor", "dependency", "none"]
    fix_preview: str | None = None
    reasoning: str


class RollbackPlan(BaseModel):
    git_command: str
    recovery_minutes: int
    steps: list[str]
    health_checks: list[str]
    notify_channels: list[str]
    affected_services: list[str]


class DebtState(BaseModel):
    score: int
    delta: int
    requires_human: bool
    threshold: int = 70
    rolling_30d: list[int] = Field(default_factory=list)


class HistoryEntry(BaseModel):
    timestamp: datetime
    action: Action
    author: str
    branch: str
    risk_score: int
    scenario_id: str | None = None
    summary: str


class AnalyzeResponse(BaseModel):
    id: str
    risk: RiskReport
    graph: FlowGraph
    blast: BlastRadius
    blame: BlameIntel
    rl: AgentDecision
    llm: AgentDecision
    debate: DebateResult
    final_action: Action
    window: DeploymentWindow
    rollback: RollbackPlan
    debt: DebtState
    history_entry: HistoryEntry
    took_ms: int
    llm_provider: str


# ---------- GitHub integration ----------


class GithubDeviceCodeResponse(BaseModel):
    user_code: str
    device_code: str
    verification_uri: str
    verification_uri_complete: str | None = None
    interval: int
    expires_in: int


class GithubPollRequest(BaseModel):
    device_code: str


class GithubPollResponse(BaseModel):
    status: Literal["pending", "slow_down", "success", "expired", "denied", "error"]
    access_token: str | None = None
    interval: int | None = None
    message: str | None = None


class GithubUser(BaseModel):
    login: str
    name: str | None = None
    avatar_url: str
    html_url: str


class GithubRepoSummary(BaseModel):
    id: int
    name: str
    full_name: str
    private: bool
    default_branch: str
    pushed_at: datetime | None = None
    html_url: str
    description: str | None = None
    language: str | None = None


class GithubAnalyzeCommitRequest(BaseModel):
    owner: GithubName
    repo: GithubName


class GithubCommitFile(BaseModel):
    path: str
    status: str
    additions: int
    deletions: int
    analysis: AnalyzeResponse | None = None
    skipped_reason: str | None = None


class GithubCommitAnalysis(BaseModel):
    repo: str
    branch: str
    sha: str
    short_sha: str
    message: str
    author: str
    author_login: str | None = None
    committed_at: datetime
    html_url: str
    files: list[GithubCommitFile]


class GithubDeploymentsResponse(BaseModel):
    """Enriched list item surfaced to the Deployment tab.

    Mirrors the dict returned by `github.fetch_deployments()` — we expose it
    as a TypedDict-style passthrough so FastAPI still documents the shape
    without forcing us to model every GitHub-side field.
    """

    deployments: list[dict]
    total: int


class GithubAutofixPRRequest(BaseModel):
    owner: GithubName
    repo: GithubName
    title: str = Field(..., min_length=1, max_length=300)
    body: str = Field(..., max_length=20_000)
    file: RepoPath
    old_line: str = Field(..., max_length=5_000)
    new_line: str = Field(..., max_length=5_000)
    line: int | None = Field(None, ge=1, le=1_000_000)


class GithubAutofixPRResponse(BaseModel):
    pr_url: str
    pr_number: int
    branch: str
    simulated: bool


class AIExploitationScanFinding(BaseModel):
    """Compact view of a real risk-engine finding, forwarded to the LLM."""
    title: str
    category: str | None = None
    severity: str | None = None
    line: int | None = None


class AIExploitationScanFile(BaseModel):
    """Compact per-file summary the frontend passes from the cached visualize
    response so the LLM reasons over real scan data instead of guessing."""
    path: str
    lang: str | None = None
    severity: str | None = None
    exposed_secrets: bool = False
    findings: list[AIExploitationScanFinding] = Field(default_factory=list)


class AIExploitationScanContext(BaseModel):
    scanned_files: int | None = None
    total_files: int | None = None
    truncated: bool | None = None
    summary: dict[str, int] | None = None
    files: list[AIExploitationScanFile] = Field(default_factory=list)


class AIExploitationRequest(BaseModel):
    owner: GithubName
    repo: GithubName
    prompt: str = Field(..., max_length=8_000)
    preset: str | None = None
    scan_context: AIExploitationScanContext | None = None


class AIExploitationFinding(BaseModel):
    title: str
    severity: Literal["critical", "high", "medium", "low", "info"]
    file: str | None = None
    detail: str


class AIExploitationResponse(BaseModel):
    summary: str
    findings: list[AIExploitationFinding]
    model: str
    took_ms: int
