#!/usr/bin/env node
// Production launcher: one uvicorn process, no reload, serving the API and the
// built frontend (frontend/dist, made by `npm run build`) on one port. Binds
// 0.0.0.0 so other machines on the network can open it too.
import { existsSync } from "node:fs";
import { resolve } from "node:path";
import { root, runPython } from "./_common.mjs";

const port = process.env.PORT || "8000";
if (!existsSync(resolve(root, "frontend", "dist", "index.html"))) {
  console.warn(
    "\n[mindmirror] No frontend build found, so only the API will answer.\n" +
    "             Run `npm run build` first, then `npm run start` again.\n"
  );
} else {
  console.log(`\n[mindmirror] Open http://localhost:${port}\n`);
}

runPython(["-m", "uvicorn", "backend.main:app", "--host", "0.0.0.0", "--port", port]);
