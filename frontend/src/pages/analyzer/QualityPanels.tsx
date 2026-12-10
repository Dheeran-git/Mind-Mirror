import { useState } from "react";
import { Copy, FileCode2, Gauge, Info, ListChecks, Sigma } from "lucide-react";

import { Card, CardBody, CardHeader } from "@/components/ui/Card";
import { Chip } from "@/components/ui/Chip";
import type { QualityAntipattern, QualityReport } from "@/lib/github";
import type { Tone } from "@/lib/format";

/** Complexity bands as McCabe's thresholds are usually read. */
export const COMPLEXITY_BANDS: Array<{
  key: "low" | "moderate" | "high" | "very_high";
  label: string;
  range: string;
  colour: string;
}> = [
  { key: "low", label: "Simple", range: "1-5", colour: "var(--dds-success)" },
  { key: "moderate", label: "Moderate", range: "6-10", colour: "var(--dds-accent)" },
  { key: "high", label: "Complex", range: "11-20", colour: "var(--dds-warning)" },
  { key: "very_high", label: "Very complex", range: "21+", colour: "var(--dds-danger)" },
];

export function gradeTone(grade: string): Tone {
  if (grade === "A") return "success";
  if (grade === "B") return "info";
  if (grade === "C") return "amber";
  if (grade === "D") return "warning";
  return "danger";
}

function complexityTone(c: number): Tone {
  if (c >= 21) return "danger";
  if (c >= 11) return "warning";
  if (c >= 6) return "amber";
  return "success";
}

function antipatternTone(sev: string): Tone {
  if (sev === "high") return "danger";
  if (sev === "medium") return "warning";
  return "neutral";
}

function shortPath(path: string, max = 54): string {
  return path.length <= max ? path : "…" + path.slice(-(max - 1));
}

export function ComplexityCard({ quality }: { quality: QualityReport }) {
  const s = quality.summary;
  const dist = s.complexity.distribution;
  const total = Math.max(1, s.functions);
  return (
    <Card>
      <CardHeader
        icon={<Sigma className="w-4 h-4" strokeWidth={1.75} />}
        title="Cyclomatic complexity"
        subtitle={`${s.functions.toLocaleString()} function${s.functions === 1 ? "" : "s"} · average ${s.complexity.avg.toFixed(1)} · highest ${s.complexity.max}`}
      />
      <CardBody className="pt-1">
        <div className="flex h-3 rounded-pill overflow-hidden bg-surface-3">
          {COMPLEXITY_BANDS.map((b) =>
            dist[b.key] > 0 ? (
              <div
                key={b.key}
                title={`${b.label}: ${dist[b.key]}`}
                style={{ width: `${(dist[b.key] / total) * 100}%`, background: b.colour }}
              />
            ) : null
          )}
        </div>
        <ul className="mt-3 grid grid-cols-2 gap-x-4 gap-y-2 list-none p-0 m-0">
          {COMPLEXITY_BANDS.map((b) => (
            <li key={b.key} className="flex items-center gap-2 text-[12px]">
              <span className="w-2.5 h-2.5 rounded-pill shrink-0" style={{ background: b.colour }} />
              <span className="text-ink-2">{b.label}</span>
              <span className="text-ink-4 font-mono">{b.range}</span>
              <span className="ml-auto font-mono tabular text-ink-1">{dist[b.key]}</span>
            </li>
          ))}
        </ul>
        <div className="mt-4 flex items-start gap-2 text-[11px] text-ink-4 leading-[1.55]">
          <Info className="w-3.5 h-3.5 shrink-0 mt-0.5" strokeWidth={1.75} />
          <div>
            One plus the number of decision points in each function (branches, loops, handlers,
            boolean operators). Measured exactly from the syntax tree for {s.exact_files} Python
            file{s.exact_files === 1 ? "" : "s"}; estimated from the text for {s.estimated_files}{" "}
            file{s.estimated_files === 1 ? "" : "s"} in other languages.
          </div>
        </div>
      </CardBody>
    </Card>
  );
}

export function HotspotsCard({ quality }: { quality: QualityReport }) {
  const rows = quality.hotspots;
  return (
    <Card>
      <CardHeader
        icon={<Gauge className="w-4 h-4" strokeWidth={1.75} />}
        title={`Most complex functions (${rows.length})`}
        subtitle="The functions hardest to test and review, most complex first"
      />
      <CardBody className="pt-1 overflow-x-auto">
        {rows.length === 0 ? (
          <div className="py-6 text-center text-[13px] text-ink-3">No functions were found to measure.</div>
        ) : (
          <table className="w-full text-[13px]">
            <thead>
              <tr className="text-[11px] uppercase tracking-wider text-ink-3 font-medium border-b border-border">
                <th className="text-left py-2 pr-4 font-medium">Function</th>
                <th className="text-left py-2 px-3 font-medium">File</th>
                <th className="text-right py-2 px-3 font-medium">Complexity</th>
                <th className="text-right py-2 px-3 font-medium">Lines</th>
                <th className="text-right py-2 px-3 font-medium">Nesting</th>
                <th className="text-right py-2 pl-3 font-medium">Params</th>
              </tr>
            </thead>
            <tbody>
              {rows.map((f) => (
                <tr key={`${f.path}:${f.line}:${f.name}`} className="border-b border-border/60">
                  <td className="py-2.5 pr-4 font-mono text-[12px] text-ink-1 break-all">{f.name}</td>
                  <td className="py-2.5 px-3 font-mono text-[12px] text-ink-3" title={f.path}>
                    {shortPath(f.path, 44)}
                    <span className="text-ink-4">:{f.line}</span>
                  </td>
                  <td className="py-2.5 px-3 text-right">
                    <Chip tone={complexityTone(f.complexity)} dot>
                      {f.complexity}
                    </Chip>
                  </td>
                  <td className="py-2.5 px-3 text-right font-mono tabular">{f.length}</td>
                  <td className="py-2.5 px-3 text-right font-mono tabular">{f.max_nesting}</td>
                  <td className="py-2.5 pl-3 text-right font-mono tabular">{f.params}</td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </CardBody>
    </Card>
  );
}

const ANTIPATTERN_PAGE = 12;

export function AntipatternsCard({ quality }: { quality: QualityReport }) {
  const [only, setOnly] = useState<string | null>(null);
  const [expanded, setExpanded] = useState(false);
  const s = quality.summary.antipatterns;
  const rows: QualityAntipattern[] = only
    ? quality.antipatterns.filter((a) => a.id === only)
    : quality.antipatterns;
  const shown = expanded ? rows : rows.slice(0, ANTIPATTERN_PAGE);

  return (
    <Card>
      <CardHeader
        icon={<ListChecks className="w-4 h-4" strokeWidth={1.75} />}
        title={`Antipatterns (${s.total.toLocaleString()})`}
        subtitle="Lint-style checks: habits that hide bugs or make code harder to change"
        right={
          <div className="flex items-center gap-1.5">
            {(["high", "medium", "low"] as const).map((sev) =>
              s.by_severity[sev] ? (
                <Chip key={sev} tone={antipatternTone(sev)} dot>
                  {s.by_severity[sev]} {sev}
                </Chip>
              ) : null
            )}
          </div>
        }
      />
      <CardBody className="pt-1">
        {s.total === 0 ? (
          <div className="py-6 text-center text-[13px] text-ink-3">None of the checks fired on this code.</div>
        ) : (
          <>
            <div className="flex flex-wrap gap-1.5 mb-3">
              <button
                type="button"
                onClick={() => setOnly(null)}
                className={`px-2.5 py-1 rounded-pill text-[11px] font-medium border transition-colors ${
                  only === null
                    ? "bg-accent-soft text-amber-700 border-amber-200"
                    : "bg-surface text-ink-2 border-border hover:bg-surface-2"
                }`}
              >
                all · {s.total}
              </button>
              {s.by_id.map((b) => (
                <button
                  key={b.id}
                  type="button"
                  title={b.title}
                  onClick={() => {
                    setOnly(only === b.id ? null : b.id);
                    setExpanded(false);
                  }}
                  className={`px-2.5 py-1 rounded-pill text-[11px] font-medium border font-mono transition-colors ${
                    only === b.id
                      ? "bg-accent-soft text-amber-700 border-amber-200"
                      : "bg-surface text-ink-2 border-border hover:bg-surface-2"
                  }`}
                >
                  {b.id} · {b.count}
                </button>
              ))}
            </div>
            <ul className="flex flex-col gap-2 list-none p-0 m-0">
              {shown.map((a, i) => (
                <li key={`${a.path}:${a.line}:${a.id}:${i}`} className="rounded-lg border border-border p-3">
                  <div className="flex items-start gap-3">
                    <Chip tone={antipatternTone(a.severity)} dot>
                      {a.severity}
                    </Chip>
                    <div className="min-w-0 flex-1">
                      <div className="text-[13px] font-medium text-ink-1">{a.title}</div>
                      <div className="text-[11px] text-ink-4 font-mono mt-0.5 break-all">
                        {a.path}:{a.line} · {a.id}
                      </div>
                      {a.evidence && (
                        <pre className="mt-1.5 text-[12px] font-mono text-ink-2 bg-surface-2 border border-border rounded px-2 py-1 overflow-x-auto scroll-tame whitespace-pre-wrap m-0">
                          {a.evidence}
                        </pre>
                      )}
                      {a.hint && <div className="mt-1.5 text-[12px] text-ink-3">{a.hint}</div>}
                    </div>
                  </div>
                </li>
              ))}
            </ul>
            {rows.length > ANTIPATTERN_PAGE && (
              <button
                type="button"
                onClick={() => setExpanded((x) => !x)}
                className="mt-3 text-[12px] text-amber-700 hover:underline"
              >
                {expanded ? "Show fewer" : `Show all ${rows.length} listed`}
              </button>
            )}
            {quality.antipatterns.length < s.total && (
              <div className="mt-2 text-[11px] text-ink-4">
                Listing the {quality.antipatterns.length} most severe of {s.total.toLocaleString()}; the counts
                above cover all of them.
              </div>
            )}
          </>
        )}
      </CardBody>
    </Card>
  );
}

export function DuplicatesCard({ quality }: { quality: QualityReport }) {
  const d = quality.summary.duplication;
  const blocks = quality.duplicates;
  return (
    <Card>
      <CardHeader
        icon={<Copy className="w-4 h-4" strokeWidth={1.75} />}
        title={`Duplicate code (${d.blocks} block${d.blocks === 1 ? "" : "s"})`}
        subtitle={`${d.duplicated_lines.toLocaleString()} of ${d.total_lines.toLocaleString()} code lines appear more than once (${d.pct.toFixed(1)}%)`}
        right={
          <Chip tone={d.pct >= 10 ? "warning" : d.pct >= 3 ? "amber" : "success"} dot>
            {d.pct.toFixed(1)}% duplicated
          </Chip>
        }
      />
      <CardBody className="pt-1">
        {blocks.length === 0 ? (
          <div className="py-6 text-center text-[13px] text-ink-3">
            No repeated blocks of six or more lines were found.
          </div>
        ) : (
          <ul className="flex flex-col gap-3 list-none p-0 m-0">
            {blocks.map((b, i) => (
              <li key={i} className="rounded-lg border border-border p-3">
                <div className="flex items-center gap-2 flex-wrap mb-2">
                  <Chip tone="neutral" outline>
                    {b.lines} lines
                  </Chip>
                  <Chip tone="neutral" outline>
                    {b.occurrences.length} copies
                  </Chip>
                </div>
                <ul className="flex flex-col gap-0.5 list-none p-0 m-0 mb-2">
                  {b.occurrences.map((o) => (
                    <li key={`${o.path}:${o.start}`} className="text-[12px] font-mono text-ink-2 break-all">
                      <FileCode2 className="inline w-3 h-3 mr-1.5 text-ink-4" strokeWidth={1.75} />
                      {o.path}
                      <span className="text-ink-4">
                        :{o.start}-{o.end}
                      </span>
                    </li>
                  ))}
                </ul>
                <pre className="text-[12px] font-mono text-ink-2 bg-surface-2 border border-border rounded px-2 py-1.5 overflow-x-auto scroll-tame m-0">
                  {b.preview}
                </pre>
              </li>
            ))}
          </ul>
        )}
        {d.blocks > blocks.length && (
          <div className="mt-2 text-[11px] text-ink-4">
            Showing the {blocks.length} largest of {d.blocks} blocks.
          </div>
        )}
      </CardBody>
    </Card>
  );
}

export function MethodCard({ quality }: { quality: QualityReport }) {
  const s = quality.summary;
  const items: Array<[string, string]> = [
    [
      "complexity",
      `McCabe's cyclomatic complexity per function. Python files are parsed, so their numbers are exact (${s.exact_files} file${s.exact_files === 1 ? "" : "s"}). Other languages are estimated by counting decision keywords inside each function body (${s.estimated_files} file${s.estimated_files === 1 ? "" : "s"}).`,
    ],
    [
      "documentation",
      "The share of public functions, classes and modules that carry a docstring (Python) or a comment directly above them (other languages).",
    ],
    [
      "antipatterns",
      "Lint-style checks run on every source file: swallowed exceptions, mutable default arguments, unreachable code, leftover debugging, loose equality, oversized or deeply nested functions, and similar.",
    ],
    [
      "duplication",
      "Runs of six or more identical code lines found in more than one place, after ignoring indentation, blank lines, comments and import lines.",
    ],
    [
      "maintainability",
      "A 0-100 score per file that starts at 100 and loses points for complexity, antipattern density, duplication and missing documentation. The repository grade is the size-weighted average.",
    ],
  ];
  return (
    <Card>
      <CardHeader
        icon={<Info className="w-4 h-4" strokeWidth={1.75} />}
        title="How these numbers are measured"
        subtitle="Computed by MindMirror from the scanned files; no external linter is called"
      />
      <CardBody className="pt-1">
        <ul className="grid grid-cols-1 md:grid-cols-2 gap-3 text-[12px] text-ink-3 leading-[1.55] list-none p-0 m-0">
          {items.map(([name, text]) => (
            <li key={name} className="flex items-start gap-2">
              <span className="text-ink-4 font-mono shrink-0 w-[104px]">{name}</span>
              <span>{text}</span>
            </li>
          ))}
        </ul>
      </CardBody>
    </Card>
  );
}
