#!/usr/bin/env node
// Turns the result lines of a check's output into one GitHub Actions notice,
// so the outcome can be read from the run's summary without opening the log.
//   node scripts/ci_annotate.mjs "<title>" <file>
import { readFileSync } from "node:fs";

const [title, file] = process.argv.slice(2);
const text = readFileSync(file, "utf8").replace(/\r/g, "");
const keep = text
  .split("\n")
  .filter((line) => /^\s*\[\s*(ok|warn|FAIL)\]|^\d+ ok, |^RESULT/.test(line))
  .map((line) => line.trim());
const body = (keep.length ? keep : text.trim().split("\n").slice(-25)).join("\n").slice(0, 6000);
const escaped = body.replace(/%/g, "%25").replace(/\r/g, "%0D").replace(/\n/g, "%0A");
const level = /\[FAIL\]|^RESULT failed/m.test(body) ? "error" : "notice";
console.log(`::${level} title=${title}::${escaped}`);
