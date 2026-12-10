// Shared by the launcher scripts: where the project is, which Python to use,
// and how to start it the same way on Windows, macOS and Linux.
import { spawn } from "node:child_process";
import { existsSync } from "node:fs";
import { platform } from "node:os";
import { dirname, resolve } from "node:path";
import { fileURLToPath } from "node:url";

export const root = resolve(dirname(fileURLToPath(import.meta.url)), "..");
export const isWin = platform() === "win32";

// UTF-8 for everything Python reads and prints, whatever the Windows code page:
// log lines and model replies then show correctly, also when output is piped.
export const pythonEnv = { ...process.env, PYTHONUTF8: "1", PYTHONIOENCODING: "utf-8" };

/** The virtualenv's interpreter, or null when `npm run setup` has not run yet. */
export function venvPython() {
  const candidates = isWin
    ? [".venv/Scripts/python.exe"]
    : [".venv/bin/python", ".venv/bin/python3"];
  return candidates.map((c) => resolve(root, c)).find((p) => existsSync(p)) ?? null;
}

/** Run the project's Python with these arguments and exit with its exit code. */
export function runPython(args) {
  const python = venvPython();
  if (!python) {
    console.error("\n[mindmirror] No virtualenv found at .venv/. Run `npm run setup` first.\n");
    process.exit(1);
  }
  const proc = spawn(python, args, { cwd: root, stdio: "inherit", shell: false, env: pythonEnv });
  proc.on("error", (e) => {
    console.error(`\n[mindmirror] Could not start ${python}: ${e.message}\n`);
    process.exit(1);
  });
  proc.on("exit", (code, signal) => process.exit(code ?? (signal ? 1 : 0)));
  for (const sig of ["SIGINT", "SIGTERM"]) process.on(sig, () => proc.kill(sig));
}
