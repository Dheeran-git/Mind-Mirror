import type {
  AnalyzeResponse,
  BlameAuthor,
  DebtState,
  Health,
  HistoryEntry,
  RlTable,
  RlTraining,
  Scenario,
} from "./types";
import { describeHttpError, request } from "./httpError";

async function json<T>(path: string, init?: RequestInit): Promise<T> {
  const res = await request(path, {
    ...init,
    headers: { "Content-Type": "application/json", ...(init?.headers ?? {}) },
  });
  if (!res.ok) {
    const text = await res.text().catch(() => "");
    const err = new Error(describeHttpError(res.status, res.statusText, text)) as Error & { status: number };
    err.status = res.status;
    throw err;
  }
  return res.json();
}

export interface AnalyzeRequest {
  code: string;
  author: string;
  branch: string;
  repo?: string;
  push_time?: string;
  deadline?: string;
  scenario_id?: string;
}

export interface SarifAnalyzeRequest {
  sarif_json: string;
  author: string;
  branch: string;
  repo?: string;
  push_time?: string;
  deadline?: string;
}

export const api = {
  health: () => json<Health>("/api/health"),
  scenarios: () => json<{ scenarios: Scenario[] }>("/api/scenarios"),
  analyze: (body: AnalyzeRequest) =>
    json<AnalyzeResponse>("/api/analyze", {
      method: "POST",
      body: JSON.stringify(body),
    }),
  analyzeSarif: (body: SarifAnalyzeRequest) =>
    json<AnalyzeResponse>("/api/analyze/sarif", {
      method: "POST",
      body: JSON.stringify(body),
    }),
  debt: () => json<DebtState>("/api/debt"),
  resetDebt: (to = 28) =>
    json<DebtState>("/api/debt/reset", { method: "POST", body: JSON.stringify({ to }) }),
  blame: () => json<{ authors: BlameAuthor[] }>("/api/blame"),
  history: () => json<{ entries: HistoryEntry[] }>("/api/history"),
  clearHistory: () => json<{ ok: boolean }>("/api/history/clear", { method: "POST" }),
  rlTable: (limit = 60) => json<RlTable>(`/api/rl/table?limit=${limit}`),
  rlReset: () => json<RlTable>("/api/rl/reset", { method: "POST" }),
  rlTrain: (episodes = 20000, seed = 7) =>
    json<RlTraining>("/api/rl/train", {
      method: "POST",
      body: JSON.stringify({ episodes, seed }),
    }),
  demoReset: () =>
    json<{ ok: boolean; debt: DebtState; authors: BlameAuthor[]; rl: RlTable }>("/api/demo/reset", {
      method: "POST",
    }),
};
