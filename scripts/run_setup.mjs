#!/usr/bin/env node
// One-time setup, the same on Windows, macOS and Linux. Safe to run again:
//   1. a Python virtualenv in .venv/ with the backend's dependencies,
//   2. the frontend's dependencies,
//   3. the one root dependency `npm run dev` uses to run both servers,
//   4. a .env file to fill in, when there is none yet.
import { spawnSync } from "node:child_process";
import { copyFileSync, existsSync } from "node:fs";
import { resolve } from "node:path";
import { isWin, pythonEnv, root, venvPython } from "./_common.mjs";

const MIN_MINOR = 10;      // Python 3.10 is the oldest the backend runs on
const TESTED_MINOR = 14;   // newest Python the test suite has been run on

function fail(message) {
  console.error(`\n[mindmirror] ${message}\n`);
  process.exit(1);
}

function run(cmd, args, hint = "") {
  console.log(`\n$ ${cmd} ${args.join(" ")}`);
  const r = spawnSync(cmd, args, { cwd: root, stdio: "inherit", shell: false, env: pythonEnv });
  if (r.error || r.status !== 0) {
    fail(`Failed: ${cmd} ${args.join(" ")}${r.error ? `\n             ${r.error.message}` : ""}${hint ? `\n             ${hint}` : ""}`);
  }
}

// npm is a .cmd file on Windows, which Node only starts through a shell. The
// command line is fixed text, so nothing is interpolated into the shell.
function npm(args) {
  const line = `npm ${args.join(" ")}`;
  console.log(`\n$ ${line}`);
  const r = isWin
    ? spawnSync(line, { cwd: root, stdio: "inherit", shell: true })
    : spawnSync("npm", args, { cwd: root, stdio: "inherit", shell: false });
  if (r.error || r.status !== 0) {
    fail(`Failed: ${line}${r.error ? `\n             ${r.error.message}` : ""}`);
  }
}

/** [major, minor] of a Python command, or null when it does not run. */
function pythonVersion(cmd, args = []) {
  const r = spawnSync(cmd, [...args, "-c", "import sys; print('%d.%d' % sys.version_info[:2])"], {
    cwd: root, encoding: "utf8", shell: false, windowsHide: true,
  });
  const m = r.status === 0 && /^(\d+)\.(\d+)\s*$/.exec(r.stdout || "");
  return m ? [Number(m[1]), Number(m[2])] : null;
}

/** The best Python on this machine: a tested version first, then any 3.10+. */
function findSystemPython() {
  const tested = [13, 12, 11, 14, 10];
  const candidates = isWin
    ? [...tested.map((m) => ["py", `-3.${m}`]), ["py", "-3"], ["python"], ["python3"]]
    : [...tested.map((m) => [`python3.${m}`]), ["python3"], ["python"]];
  let tooOld = null;
  for (const [cmd, ...args] of candidates) {
    const v = pythonVersion(cmd, args);
    if (!v) continue;
    if (v[0] === 3 && v[1] >= MIN_MINOR) return { cmd, args, version: v };
    tooOld = v;
  }
  fail(
    tooOld
      ? `Found Python ${tooOld.join(".")}, but MindMirror needs Python 3.${MIN_MINOR} or newer.\n             Install Python 3.12 from https://www.python.org/downloads/ and run this again.`
      : "Python was not found. Install Python 3.12 from https://www.python.org/downloads/\n             (on Windows, tick \"Add python.exe to PATH\" in the installer), open a new terminal and run this again."
  );
}

const nodeMajor = Number(process.versions.node.split(".")[0]);
if (nodeMajor < 18) fail(`Node ${process.versions.node} is too old. Install Node 20 or newer from https://nodejs.org/`);

if (!venvPython()) {
  const py = findSystemPython();
  console.log(`[mindmirror] Creating a virtualenv at .venv/ with Python ${py.version.join(".")} ...`);
  run(py.cmd, [...py.args, "-m", "venv", ".venv"]);
}
const python = venvPython();
if (!python) fail("The virtualenv was not created. Delete the .venv folder and run this again.");

const v = pythonVersion(python);
if (!v) fail("The virtualenv in .venv/ does not run. Delete the .venv folder and run this again.");
if (v[0] !== 3 || v[1] < MIN_MINOR) {
  fail(`The virtualenv in .venv/ uses Python ${v.join(".")}; MindMirror needs 3.${MIN_MINOR} or newer.\n             Delete the .venv folder and run this again.`);
}
if (v[1] > TESTED_MINOR) {
  console.log(`[mindmirror] Note: Python ${v.join(".")} is newer than the versions this was tested on (3.${MIN_MINOR} to 3.${TESTED_MINOR}).`);
}

console.log(`[mindmirror] Installing backend dependencies (Python ${v.join(".")}) ...`);
run(python, ["-m", "pip", "install", "--upgrade", "pip", "--quiet"]);
// requirements-dev.txt is the app's requirements plus pytest, so `npm test` works.
run(
  python,
  ["-m", "pip", "install", "-r", "backend/requirements-dev.txt", "--quiet"],
  "If pip tried to build a package from source, this Python has no ready-made package for it:\n" +
  "             install Python 3.12, delete the .venv folder and run this again."
);

console.log("[mindmirror] Installing frontend dependencies ...");
npm(["--prefix", "frontend", "install", "--no-audit", "--no-fund"]);

if (!existsSync(resolve(root, "node_modules", "concurrently"))) {
  console.log("[mindmirror] Installing the dev runner ...");
  npm(["install", "--no-audit", "--no-fund"]);
}

const envFile = resolve(root, ".env");
if (!existsSync(envFile) && !existsSync(resolve(root, "backend", ".env"))) {
  copyFileSync(resolve(root, ".env.example"), envFile);
  console.log(
    "\n[mindmirror] Created .env from .env.example. Open it and fill in:\n" +
    "               ANTHROPIC_API_KEY   for the real Claude model (the simulator answers without it)\n" +
    "               GITHUB_CLIENT_ID    for \"Sign in with GitHub\" (the Playground works without it)"
  );
}

console.log(
  "\n[mindmirror] Setup complete.\n" +
  "             npm run preflight   checks everything, including one real Claude request\n" +
  "             npm run dev         starts the app at http://localhost:5173\n"
);
