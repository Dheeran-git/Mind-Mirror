#!/usr/bin/env node
// Cross-platform launcher for anything that runs with the project's Python:
//   node scripts/run_python.mjs -m backend.preflight --no-llm
// Finds the virtualenv's interpreter and forwards every argument to it.
import { runPython } from "./_common.mjs";

runPython(process.argv.slice(2));
