import { useState } from "react";
import { Bug, ShieldCheck } from "lucide-react";
import { Card, CardBody, CardHeader } from "@/components/ui/Card";
import { Chip } from "@/components/ui/Chip";
import type { Vulnerability } from "@/lib/types";
import { severityTone } from "@/lib/format";

const COLLAPSED = 5;

/** The scanner's findings for one analysed file or snippet. */
export function FindingsCard({ findings }: { findings: Vulnerability[] }) {
  const [showAll, setShowAll] = useState(false);
  const shown = showAll ? findings : findings.slice(0, COLLAPSED);

  if (findings.length === 0) {
    return (
      <Card>
        <CardHeader
          icon={<ShieldCheck className="w-4 h-4" strokeWidth={1.75} />}
          title="Findings (0)"
          subtitle="No scanner rule matched this code."
        />
      </Card>
    );
  }

  return (
    <Card>
      <CardHeader
        icon={<Bug className="w-4 h-4" strokeWidth={1.75} />}
        title={`Findings (${findings.length})`}
        subtitle="What the scanner matched, most severe first."
      />
      <CardBody className="pt-1">
        <ul className="flex flex-col gap-2 list-none p-0 m-0">
          {shown.map((v) => (
            <li key={v.id} className="rounded-lg border border-border p-3 flex items-start gap-3">
              <Chip tone={severityTone[v.severity] ?? "neutral"} dot>
                {v.severity}
              </Chip>
              <div className="min-w-0 flex-1">
                <div className="text-[13px] font-medium text-ink-1">{v.title}</div>
                <div className="flex items-center gap-2 mt-0.5 text-[11px] text-ink-4 font-mono">
                  <span>{v.category}</span>
                  {v.line != null && v.line > 0 && <span>line {v.line}</span>}
                </div>
                {v.evidence && (
                  <pre className="mt-1.5 text-[12px] font-mono text-ink-2 bg-surface-2 border border-border rounded px-2 py-1 overflow-x-auto scroll-tame whitespace-pre-wrap m-0">
                    {v.evidence}
                  </pre>
                )}
                {v.fix_hint && <div className="mt-1.5 text-[12px] text-ink-3">{v.fix_hint}</div>}
              </div>
            </li>
          ))}
        </ul>
        {findings.length > COLLAPSED && (
          <button
            type="button"
            onClick={() => setShowAll((x) => !x)}
            className="mt-3 text-[12px] text-amber-700 hover:underline"
          >
            {showAll ? "Show fewer" : `Show all ${findings.length} findings`}
          </button>
        )}
      </CardBody>
    </Card>
  );
}
