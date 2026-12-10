#!/usr/bin/env node
// Runs the five seeded scenarios against the backend that is already running
// on port 8000 and compares each final action with the expected one.
import { runPython } from "./_common.mjs";

runPython(["scripts_smoke.py"]);
