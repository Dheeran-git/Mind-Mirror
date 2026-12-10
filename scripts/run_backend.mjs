#!/usr/bin/env node
// Development backend: uvicorn on port 8000, restarting when backend code changes.
import { runPython } from "./_common.mjs";

runPython([
  "-m", "uvicorn", "backend.main:app",
  "--port", "8000",
  "--reload", "--reload-dir", "backend",
]);
