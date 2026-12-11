import type { Action } from "@/lib/types";

/** The six actions in the order the agent's table stores them. */
export const RL_ACTIONS: Action[] = [
  "PASS",
  "SUGGEST_FIX",
  "AUTO_FIX",
  "ALERT_TEAM",
  "STAGED_DEPLOY",
  "BLOCK_BUILD",
];

/** A one-letter code per action, so a grid cell never relies on colour alone. */
export const ACTION_CODE: Record<string, string> = {
  PASS: "P",
  SUGGEST_FIX: "S",
  AUTO_FIX: "F",
  ALERT_TEAM: "A",
  STAGED_DEPLOY: "D",
  BLOCK_BUILD: "B",
};

export const ACTION_NAME: Record<string, string> = {
  PASS: "Pass",
  SUGGEST_FIX: "Suggest fix",
  AUTO_FIX: "Auto-fix",
  ALERT_TEAM: "Alert team",
  STAGED_DEPLOY: "Staged deploy",
  BLOCK_BUILD: "Block build",
};

/** What each action does in the simulated gate, in one line. */
export const ACTION_EFFECT: Record<string, string> = {
  PASS: "Ships as is. Free, fixes nothing.",
  SUGGEST_FIX: "Ships with a suggested fix. The author applies it more often on a feature branch, and learns when they do.",
  AUTO_FIX: "Patches it automatically. Works well for small problems, teaches the author nothing.",
  ALERT_TEAM: "Holds the push for the team. Removes most real problems, costs time, and the author learns.",
  STAGED_DEPLOY: "Ships behind a canary. Removes nothing; contains a minor problem, not a breach.",
  BLOCK_BUILD: "Stops the push. Removes every problem, delivers nothing, and the author learns.",
};

export const fmt = (x: number | null | undefined, digits = 3): string =>
  x == null || Number.isNaN(x) ? "–" : x.toFixed(digits);

export const pct = (x: number | null | undefined, digits = 0): string =>
  x == null || Number.isNaN(x) ? "–" : `${(x * 100).toFixed(digits)}%`;

export const signed = (x: number, digits = 3): string => `${x >= 0 ? "+" : "−"}${Math.abs(x).toFixed(digits)}`;

export function compact(n: number): string {
  if (n >= 1000) return n % 1000 === 0 ? `${n / 1000}k` : `${(n / 1000).toFixed(1)}k`;
  return String(n);
}

/** "risk high (50-74) · severity high · blast 25-50% · feature" */
export function describeFeatures(f: Record<string, string>): string {
  const parts = [`risk ${f.risk ?? "?"}`, `severity ${f.severity ?? "?"}`, `blast ${f.blast ?? "?"}`, f.branch ?? ""];
  if (f.secrets === "exposed") parts.push("secret exposed");
  if (f.blame && f.blame !== "no history") parts.push(`history ${f.blame}`);
  return parts.filter(Boolean).join(" · ");
}
