#!/usr/bin/env node
// Cross-platform launcher for anything that runs with the project's Python:
//   node scripts/run_python.mjs -m backend.preflight --no-llm
// Finds the virtualenv's interpreter with the right path for the host OS and
// forwards every argument to it.
import { spawn } from "node:child_process";
import { existsSync } from "node:fs";
import { platform } from "node:os";
import { resolve } from "node:path";

const root = resolve(import.meta.dirname, "..");
const isWin = platform() === "win32";
const candidates = isWin
  ? [".venv\\Scripts\\python.exe", ".venv/Scripts/python.exe"]
  : [".venv/bin/python", ".venv/bin/python3"];

const python = candidates.map((c) => resolve(root, c)).find((p) => existsSync(p));
if (!python) {
  console.error("\n[mindmirror] No virtualenv found at .venv/. Run `npm run setup` first.\n");
  process.exit(1);
}

const proc = spawn(python, process.argv.slice(2), { cwd: root, stdio: "inherit", shell: false });
proc.on("exit", (code) => process.exit(code ?? 0));
process.on("SIGINT", () => proc.kill("SIGINT"));
process.on("SIGTERM", () => proc.kill("SIGTERM"));
