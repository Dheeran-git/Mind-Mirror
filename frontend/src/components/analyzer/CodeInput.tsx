import { useRef } from "react";
import { Card, CardBody, CardHeader } from "@/components/ui/Card";
import { FieldLabel, SelectInput, TextInput, Textarea } from "@/components/ui/Input";
import { Button } from "@/components/ui/Button";
import { Chip } from "@/components/ui/Chip";
import { FileUp, Play, TerminalSquare } from "lucide-react";
import { cx } from "@/lib/format";
import { EXAMPLES, SAMPLE_SARIF, type PlaygroundExample } from "@/lib/examples";

export type InputMode = "code" | "sarif";

const AUTHORS = ["senior_dev", "junior_dev", "dev_team", "maya_chen", "priya_r"];
const BRANCHES = [
  "main",
  "feature/login-v2",
  "feature/dashboard-v3",
  "hotfix/auth-patch",
  "release/2.4",
];

/** Time left before the release deadline. Under 2 hours the pipeline is in
 *  "tight" mode; from 14 hours a staged rollout can be offered. */
export const DEADLINES: Array<{ minutes: number; label: string }> = [
  { minutes: 15, label: "15 minutes · tight" },
  { minutes: 60, label: "1 hour · tight" },
  { minutes: 180, label: "3 hours" },
  { minutes: 480, label: "8 hours" },
  { minutes: 720, label: "12 hours" },
  { minutes: 960, label: "16 hours · room for a staged rollout" },
  { minutes: 2880, label: "2 days" },
];

export interface CodeInputState {
  mode: InputMode;
  code: string;
  sarif: string;
  author: string;
  branch: string;
  deadlineMinutes: number;
  /** Set while the form holds an unedited seeded scenario. */
  scenarioId: string | null;
  exampleId: string;
}

export const INITIAL_INPUT: CodeInputState = {
  mode: "code",
  code: EXAMPLES[0].code,
  sarif: "",
  author: EXAMPLES[0].author,
  branch: EXAMPLES[0].branch,
  deadlineMinutes: EXAMPLES[0].deadlineMinutes,
  scenarioId: null,
  exampleId: EXAMPLES[0].id,
};

export function CodeInput({
  state,
  setState,
  onSubmit,
  busy,
  authors = [],
}: {
  state: CodeInputState;
  setState: (s: CodeInputState) => void;
  onSubmit: () => void;
  busy?: boolean;
  /** Extra author names to suggest (the team roster). */
  authors?: string[];
}) {
  const fileRef = useRef<HTMLInputElement>(null);
  const isSarif = state.mode === "sarif";
  const text = isSarif ? state.sarif : state.code;

  // Editing anything turns a loaded scenario into a free-form push.
  const update = (patch: Partial<CodeInputState>) =>
    setState({ ...state, scenarioId: null, ...patch });

  const setText = (value: string) =>
    update(isSarif ? { sarif: value } : { code: value, exampleId: "" });

  const loadExample = (ex: PlaygroundExample) =>
    update({
      mode: "code",
      code: ex.code,
      author: ex.author,
      branch: ex.branch,
      deadlineMinutes: ex.deadlineMinutes,
      exampleId: ex.id,
    });

  const onFile = async (file: File | undefined) => {
    if (!file) return;
    const content = await file.text();
    const looksSarif = /\.sarif(\.json)?$/i.test(file.name) || /"runs"\s*:/.test(content.slice(0, 4000));
    if (looksSarif) update({ mode: "sarif", sarif: content });
    else update({ mode: "code", code: content, exampleId: "" });
  };

  const example = EXAMPLES.find((e) => e.id === state.exampleId);
  const authorOptions = Array.from(new Set([...AUTHORS, ...authors]));
  const lines = text ? text.split("\n").length : 0;
  const tight = state.deadlineMinutes < 120;

  return (
    <Card>
      <CardHeader
        icon={<TerminalSquare className="w-4 h-4" strokeWidth={1.75} />}
        title="The push to analyze"
        subtitle="Who pushed what, to which branch, and how long before the release deadline."
        right={
          <div className="inline-flex rounded-pill border border-border-strong p-0.5 bg-surface">
            {(["code", "sarif"] as const).map((m) => (
              <button
                key={m}
                type="button"
                onClick={() => update({ mode: m })}
                className={cx(
                  "px-3 h-7 rounded-pill text-[12px] font-medium transition-colors",
                  state.mode === m ? "bg-accent-soft text-amber-700" : "text-ink-3 hover:text-ink-1"
                )}
              >
                {m === "code" ? "Source code" : "Scanner report (SARIF)"}
              </button>
            ))}
          </div>
        }
      />
      <CardBody className="pt-1">
        <div className="grid grid-cols-1 md:grid-cols-3 gap-3 mb-3">
          <div>
            <FieldLabel>Author</FieldLabel>
            <TextInput
              list="mm-authors"
              value={state.author}
              onChange={(e) => update({ author: e.target.value })}
              placeholder="username"
            />
            <datalist id="mm-authors">
              {authorOptions.map((a) => (
                <option key={a} value={a} />
              ))}
            </datalist>
          </div>
          <div>
            <FieldLabel>Branch</FieldLabel>
            <TextInput
              list="mm-branches"
              value={state.branch}
              onChange={(e) => update({ branch: e.target.value })}
              placeholder="feature/my-change"
            />
            <datalist id="mm-branches">
              {BRANCHES.map((b) => (
                <option key={b} value={b} />
              ))}
            </datalist>
          </div>
          <div>
            <FieldLabel>Time to deadline</FieldLabel>
            <SelectInput
              value={state.deadlineMinutes}
              onChange={(e) => update({ deadlineMinutes: Number(e.target.value) })}
            >
              {DEADLINES.map((d) => (
                <option key={d.minutes} value={d.minutes}>
                  {d.label}
                </option>
              ))}
            </SelectInput>
          </div>
        </div>

        <div className="flex items-end gap-3 mb-1.5 flex-wrap">
          <div className="flex-1 min-w-[240px]">
            <FieldLabel hint={isSarif ? "SARIF 2.1.0 JSON from any scanner" : "Python, JavaScript, config, manifests"}>
              {isSarif ? "Scanner report" : "Source code"}
            </FieldLabel>
            {!isSarif && (
              <SelectInput
                value={state.exampleId}
                onChange={(e) => {
                  const ex = EXAMPLES.find((x) => x.id === e.target.value);
                  if (ex) loadExample(ex);
                }}
              >
                <option value="">Your own code (or load an example…)</option>
                {EXAMPLES.map((ex) => (
                  <option key={ex.id} value={ex.id}>
                    {ex.label}
                  </option>
                ))}
              </SelectInput>
            )}
          </div>
          <div className="flex items-center gap-2 pb-0.5">
            {isSarif && (
              <Button size="sm" variant="secondary" onClick={() => update({ sarif: SAMPLE_SARIF })}>
                Load sample report
              </Button>
            )}
            <Button size="sm" variant="secondary" onClick={() => fileRef.current?.click()}>
              <FileUp className="w-3.5 h-3.5" strokeWidth={1.75} />
              Open a file
            </Button>
            <input
              ref={fileRef}
              type="file"
              className="hidden"
              onChange={(e) => {
                onFile(e.target.files?.[0]);
                e.target.value = "";
              }}
            />
          </div>
        </div>
        {!isSarif && example && <p className="text-[12px] text-ink-3 mb-2">{example.hint}</p>}

        <Textarea
          rows={14}
          value={text}
          onChange={(e) => setText(e.target.value)}
          onKeyDown={(e) => {
            if ((e.ctrlKey || e.metaKey) && e.key === "Enter" && !busy) onSubmit();
          }}
          placeholder={
            isSarif
              ? 'Paste a SARIF report here, e.g. the output of "semgrep --sarif" or CodeQL.'
              : "Paste the code being pushed."
          }
          className="min-h-[260px] resize-y scroll-tame"
          spellCheck={false}
          aria-label={isSarif ? "SARIF report" : "Source code"}
        />

        <div className="mt-4 flex items-center gap-3 flex-wrap">
          <Chip tone={tight ? "warning" : "neutral"} outline>
            {tight ? "tight deadline" : "comfortable deadline"}
          </Chip>
          <span className="text-[12px] text-ink-4 font-mono">
            {lines} line{lines === 1 ? "" : "s"}
          </span>
          {state.scenarioId && (
            <Chip tone="info" outline>
              demo scenario · edit anything to run it as your own push
            </Chip>
          )}
          <span className="ml-auto text-[12px] text-ink-4 hidden md:inline">Ctrl + Enter</span>
          <Button onClick={onSubmit} loading={busy} disabled={busy || !text.trim()}>
            <Play className="w-4 h-4" strokeWidth={1.75} />
            Analyze push
          </Button>
        </div>
      </CardBody>
    </Card>
  );
}
