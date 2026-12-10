import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { AnimatePresence, motion } from "framer-motion";
import ReactFlow, {
  Background,
  BackgroundVariant,
  Controls,
  Handle,
  Position,
  useNodesState,
  useReactFlow,
  ReactFlowProvider,
} from "reactflow";
import type { Edge, Node, NodeProps } from "reactflow";
import { ArrowDownLeft, ArrowUpRight, ExternalLink, Folder, Network, X } from "lucide-react";

import { Card, CardBody, CardHeader } from "@/components/ui/Card";
import { Chip } from "@/components/ui/Chip";
import { Button } from "@/components/ui/Button";
import { cx, toneClasses, type Tone } from "@/lib/format";
import type { RepoVisualization, VizNode } from "@/lib/github";

const SEVERITY_TO_TONE: Record<VizNode["severity"], Tone> = {
  critical: "danger",
  high: "warning",
  medium: "amber",
  low: "success",
  safe: "neutral",
};

const SEVERITY_LABEL: Record<VizNode["severity"], string> = {
  critical: "Critical",
  high: "High",
  medium: "Medium",
  low: "Low",
  safe: "Safe",
};

const SEVERITY_RANK: Record<VizNode["severity"], number> = {
  critical: 5,
  high: 4,
  medium: 3,
  low: 2,
  safe: 1,
};

const ALLOWED_SEVERITIES: ReadonlySet<VizNode["severity"]> = new Set([
  "critical",
  "high",
  "medium",
  "low",
  "safe",
]);

function coerceSeverity(s: string | null | undefined): VizNode["severity"] {
  if (s && (ALLOWED_SEVERITIES as Set<string>).has(s)) return s as VizNode["severity"];
  return "low";
}

interface NodeData {
  label: string;
  path: string;
  lang: string;
  loc: number;
  severity: VizNode["severity"];
  findings: number;
  exposedSecrets: boolean;
  onInspect: (id: string) => void;
}

interface FolderData {
  label: string;
  files: number;
}

// One tile per file, all the same size so folders line up as a grid.
const TILE_W = 196;
const TILE_H = 54;
const TILE_GAP = 10;
const FOLDER_COLS = 3;
const FOLDER_PAD = 14;
const FOLDER_HEAD = 46;
const FOLDER_GAP = 28;
const FOLDER_W = FOLDER_PAD * 2 + FOLDER_COLS * TILE_W + (FOLDER_COLS - 1) * TILE_GAP;

// Both ends of an edge attach at the centre of a tile, so a line between two
// files is straight and passes under the tiles rather than around them.
const CENTRE_HANDLE = {
  opacity: 0,
  top: "50%",
  left: "50%",
  width: 1,
  height: 1,
  minWidth: 0,
  minHeight: 0,
  border: 0,
  pointerEvents: "none",
} as const;

function FileNode({ data, id }: NodeProps<NodeData>) {
  const tone = SEVERITY_TO_TONE[data.severity];
  const t = toneClasses[tone];
  return (
    <div
      onClick={() => data.onInspect(id)}
      title={data.path}
      style={{ width: TILE_W, height: TILE_H }}
      className={cx(
        "rounded-md border px-2.5 py-1.5 text-left cursor-pointer shadow-sm transition-shadow duration-base ease-out-dds hover:shadow-md overflow-hidden",
        t.bg,
        t.ink,
        t.border
      )}
    >
      <Handle type="target" position={Position.Top} isConnectable={false} style={CENTRE_HANDLE} />
      <div className="flex items-center gap-1.5">
        <span className={cx("w-1.5 h-1.5 rounded-pill shrink-0", t.dot)} />
        <div className="text-[12px] font-semibold text-ink-1 leading-tight truncate">{data.label}</div>
        {data.exposedSecrets && (
          <span className="ml-auto shrink-0 text-[9px] uppercase tracking-wider font-semibold bg-danger text-ink-inv rounded-pill px-1.5 py-[1px]">
            Secret
          </span>
        )}
      </div>
      <div className="flex items-center gap-1.5 mt-1 text-[10px] text-ink-3 tabular whitespace-nowrap">
        <span className="font-mono">{data.lang}</span>
        <span>·</span>
        <span>{data.loc} LOC</span>
        {data.findings > 0 && (
          <>
            <span>·</span>
            <span className="font-semibold text-ink-1">
              {data.findings} finding{data.findings === 1 ? "" : "s"}
            </span>
          </>
        )}
      </div>
      <Handle type="source" position={Position.Bottom} isConnectable={false} style={CENTRE_HANDLE} />
    </div>
  );
}

/** The box behind the files of one folder, with the folder's path as its title. */
function FolderNode({ data }: NodeProps<FolderData>) {
  return (
    <div className="w-full h-full rounded-xl border border-border bg-surface-2/70 pointer-events-none">
      <div className="flex items-center gap-2 px-3.5 h-[44px] text-ink-2">
        <Folder className="w-[18px] h-[18px] shrink-0 text-ink-3" strokeWidth={1.75} />
        <span className="text-[17px] font-semibold font-mono truncate" title={data.label}>
          {data.label}
        </span>
        <span className="ml-auto shrink-0 text-[13px] text-ink-3 tabular">
          {data.files} file{data.files === 1 ? "" : "s"}
        </span>
      </div>
    </div>
  );
}

const nodeTypes = { file: FileNode, folder: FolderNode };

interface Layout {
  files: Record<string, { x: number; y: number }>;
  folders: { id: string; label: string; files: number; x: number; y: number; height: number }[];
}

/**
 * Files grouped by folder, folders in path order, laid out like a newspaper:
 * columns of equal width filled top to bottom. The number of columns is chosen
 * so the whole map has roughly the shape of the canvas it is shown in.
 */
function layoutNodes(viz: RepoVisualization): Layout {
  const byDir: Record<string, VizNode[]> = {};
  for (const n of viz.nodes) (byDir[n.dir || ""] ||= []).push(n);
  const dirs = Object.keys(byDir).sort((a, b) => a.localeCompare(b));

  const heightOf = (count: number) => {
    const rows = Math.ceil(count / FOLDER_COLS);
    return FOLDER_HEAD + rows * TILE_H + (rows - 1) * TILE_GAP + FOLDER_PAD;
  };
  const total = dirs.reduce((sum, d) => sum + heightOf(byDir[d].length) + FOLDER_GAP, 0);
  const columns = Math.max(1, Math.min(8, Math.round(Math.sqrt((1.9 * total) / (FOLDER_W + FOLDER_GAP)))));
  const target = total / columns;

  const layout: Layout = { files: {}, folders: [] };
  let col = 0;
  let y = 0;
  for (const dir of dirs) {
    const files = byDir[dir]
      .slice()
      .sort(
        (a, b) =>
          (SEVERITY_RANK[b.severity] ?? 0) - (SEVERITY_RANK[a.severity] ?? 0) ||
          a.name.localeCompare(b.name)
      );
    const height = heightOf(files.length);
    if (y > 0 && col < columns - 1 && y + height > target * 1.15) {
      col += 1;
      y = 0;
    }
    const x = col * (FOLDER_W + FOLDER_GAP);
    layout.folders.push({ id: `folder:${dir}`, label: dir || "(repository root)", files: files.length, x, y, height });
    files.forEach((f, i) => {
      layout.files[f.id] = {
        x: x + FOLDER_PAD + (i % FOLDER_COLS) * (TILE_W + TILE_GAP),
        y: y + FOLDER_HEAD + Math.floor(i / FOLDER_COLS) * (TILE_H + TILE_GAP),
      };
    });
    y += height + FOLDER_GAP;
  }
  return layout;
}

// Above this many import edges the map opens showing only the edges that touch
// a risky file; drawing all of them at once hides the files under the lines.
const ALL_EDGES_LIMIT = 60;

const EDGE_IMPORTS = "#2c6ed0";      // from the hovered file to what it imports
const EDGE_IMPORTED_BY = "#f67e0e";  // from a file that imports the hovered one

/** A risky endpoint colours the edge: red for critical, amber for high. */
function riskEdgeStyle(sourceSev: VizNode["severity"], targetSev: VizNode["severity"]) {
  const worst = Math.max(SEVERITY_RANK[sourceSev] ?? 0, SEVERITY_RANK[targetSev] ?? 0);
  if (worst >= SEVERITY_RANK.critical) return { stroke: "#d0342c", strokeWidth: 1.6, opacity: 0.9 };
  if (worst >= SEVERITY_RANK.high) return { stroke: "#d4a017", strokeWidth: 1.4, opacity: 0.85 };
  return null;
}

function VisualizerInner({ viz }: { viz: RepoVisualization }) {
  const rf = useReactFlow();
  const [inspected, setInspected] = useState<string | null>(null);
  const inspectedCb = useCallback((id: string) => setInspected(id), []);
  const [hovered, setHovered] = useState<string | null>(null);
  const [showAll, setShowAll] = useState(viz.edges.length <= ALL_EDGES_LIMIT);

  const nodeById = useMemo(() => {
    const m: Record<string, VizNode> = {};
    for (const n of viz.nodes) m[n.id] = n;
    return m;
  }, [viz]);

  const layout = useMemo(() => layoutNodes(viz), [viz]);

  // While a file is under the pointer: the class each other tile gets.
  const relation = useMemo(() => {
    const m: Record<string, string> = {};
    if (!hovered) return m;
    for (const e of viz.edges) {
      if (e.source === hovered) m[e.target] = "mm-imports";
      else if (e.target === hovered && !m[e.source]) m[e.source] = "mm-imported-by";
    }
    m[hovered] = "mm-self";
    return m;
  }, [viz, hovered]);

  const nodeData = useMemo<Node<NodeData | FolderData>[]>(
    () => [
      ...layout.folders.map(
        (f): Node<FolderData> => ({
          id: f.id,
          type: "folder",
          position: { x: f.x, y: f.y },
          style: { width: FOLDER_W, height: f.height },
          data: { label: f.label, files: f.files },
          draggable: false,
          selectable: false,
          focusable: false,
          zIndex: -1,
        })
      ),
      ...viz.nodes.map(
        (n): Node<NodeData> => ({
          id: n.id,
          type: "file",
          position: layout.files[n.id] ?? { x: 0, y: 0 },
          draggable: false,
          data: {
            label: n.name,
            path: n.path,
            lang: n.lang,
            loc: n.loc,
            severity: coerceSeverity(n.severity),
            findings: n.findings.length,
            exposedSecrets: n.exposed_secrets,
            onInspect: inspectedCb,
          },
        })
      ),
    ],
    [viz, layout, inspectedCb]
  );

  const riskEdgeCount = useMemo(
    () =>
      viz.edges.filter((e) =>
        riskEdgeStyle(
          coerceSeverity(nodeById[e.source]?.severity),
          coerceSeverity(nodeById[e.target]?.severity)
        )
      ).length,
    [viz, nodeById]
  );

  // Which edges are drawn: those of the file under the pointer, those that
  // touch a risky file, and the rest only when asked for.
  const edges = useMemo<Edge[]>(() => {
    const out: Edge[] = [];
    for (const e of viz.edges) {
      const risk = riskEdgeStyle(
        coerceSeverity(nodeById[e.source]?.severity),
        coerceSeverity(nodeById[e.target]?.severity)
      );
      const mine = hovered !== null && (e.source === hovered || e.target === hovered);
      if (!mine && !risk && !showAll) continue;
      let style: { stroke: string; strokeWidth: number; opacity: number; strokeDasharray?: string };
      if (mine) {
        style = { stroke: e.source === hovered ? EDGE_IMPORTS : EDGE_IMPORTED_BY, strokeWidth: 2, opacity: 1 };
      } else if (risk) {
        style = { ...risk, strokeDasharray: "6 4", opacity: hovered ? 0.2 : risk.opacity };
      } else {
        style = { stroke: "var(--dds-border-strong)", strokeWidth: 1, opacity: hovered ? 0.12 : 0.45 };
      }
      out.push({
        id: e.id,
        source: e.source,
        target: e.target,
        type: "straight",
        animated: !mine && Boolean(risk) && !hovered,
        interactionWidth: 0,
        focusable: false,
        style,
      });
    }
    return out;
  }, [viz, nodeById, hovered, showAll]);

  const [nodes, setNodes, onNodesChange] = useNodesState(nodeData);

  // Re-sync whenever viz changes AND refit the viewport so the user lands
  // on the new architecture centred, not zoomed into the last repo.
  const lastShaRef = useRef<string | null>(null);
  useEffect(() => {
    setNodes(nodeData);
    if (lastShaRef.current !== viz.sha) {
      lastShaRef.current = viz.sha;
      setHovered(null);
      setShowAll(viz.edges.length <= ALL_EDGES_LIMIT);
      // Let React paint, then fit — fitView before paint is a no-op.
      requestAnimationFrame(() => {
        try {
          rf.fitView({ padding: 0.06, duration: 320 });
        } catch {
          /* ReactFlow not ready yet — harmless */
        }
      });
    }
  }, [nodeData, setNodes, rf, viz.sha, viz.edges.length]);

  // Mark the tiles connected to the hovered file. The node objects are kept
  // and only their class changes: handing ReactFlow fresh objects would drop
  // the sizes it measured and hide every tile for a frame, which ends the
  // hover that caused it.
  useEffect(() => {
    setNodes((current) =>
      current.map((n) => {
        if (n.type !== "file") return n;
        const className = hovered ? relation[n.id] ?? "mm-dim" : undefined;
        return n.className === className ? n : { ...n, className };
      })
    );
  }, [hovered, relation, setNodes]);

  // What the open file imports, and what imports it.
  const neighbours = useMemo(() => {
    const imports: VizNode[] = [];
    const importedBy: VizNode[] = [];
    if (inspected) {
      for (const e of viz.edges) {
        if (e.source === inspected && nodeById[e.target]) imports.push(nodeById[e.target]);
        if (e.target === inspected && nodeById[e.source]) importedBy.push(nodeById[e.source]);
      }
    }
    const byPath = (a: VizNode, b: VizNode) => a.path.localeCompare(b.path);
    return { imports: imports.sort(byPath), importedBy: importedBy.sort(byPath) };
  }, [viz, nodeById, inspected]);

  const onClose = useCallback(() => setInspected(null), []);
  const inspectedNode = inspected ? nodeById[inspected] : null;

  const sourceUrl = (path: string) =>
    `https://github.com/${viz.repo}/blob/${viz.sha}/${path}`;

  return (
    <>
      <Card>
        <CardHeader
          icon={<Network className="w-4 h-4" strokeWidth={1.75} />}
          title={`Architecture map · ${viz.repo}`}
          subtitle={`${viz.branch} · ${viz.short_sha} · ${viz.scanned_files} of ${viz.total_files} files scanned${viz.truncated ? " (tree truncated)" : ""}`}
          right={
            <div className="flex items-center gap-1.5 flex-wrap justify-end">
              {(Object.entries(viz.summary) as [keyof typeof viz.summary, number][])
                .filter(([, count]) => count > 0)
                .map(([sev, count]) => (
                  <Chip key={sev} tone={SEVERITY_TO_TONE[sev as VizNode["severity"]]} dot>
                    {count} {SEVERITY_LABEL[sev as VizNode["severity"]]}
                  </Chip>
                ))}
            </div>
          }
        />
        <CardBody className="pt-1">
          <div className="flex items-start gap-3 flex-wrap mb-3">
            <div className="text-[12px] text-ink-3 leading-[1.55] flex-1 min-w-[280px]">
              Files are grouped by folder and coloured by risk. Point at a file to trace it:{" "}
              <span className="font-medium" style={{ color: EDGE_IMPORTS }}>blue</span> lines go to what it
              imports, <span className="font-medium" style={{ color: EDGE_IMPORTED_BY }}>orange</span> lines
              come from what imports it. Dashed red and amber lines touch a critical or high-risk file.
              Click a file for its findings.
              {viz.edges.length === 0 && viz.nodes.length > 0 && (
                <span className="block mt-1 text-ink-4">
                  No import edges were resolved for this file set — either the repo uses
                  cross-file patterns the heuristic doesn't recognise or the imports resolve
                  outside the scanned window.
                </span>
              )}
            </div>
            {viz.edges.length > 0 && (
              <div className="flex items-center gap-1 rounded-pill border border-border bg-surface-2 p-0.5 text-[12px] shrink-0">
                <button
                  type="button"
                  onClick={() => setShowAll(false)}
                  aria-pressed={!showAll}
                  className={cx(
                    "px-2.5 py-1 rounded-pill transition-colors",
                    !showAll ? "bg-surface text-ink-1 shadow-sm font-medium" : "text-ink-3 hover:text-ink-1"
                  )}
                >
                  Risk edges · {riskEdgeCount}
                </button>
                <button
                  type="button"
                  onClick={() => setShowAll(true)}
                  aria-pressed={showAll}
                  className={cx(
                    "px-2.5 py-1 rounded-pill transition-colors",
                    showAll ? "bg-surface text-ink-1 shadow-sm font-medium" : "text-ink-3 hover:text-ink-1"
                  )}
                >
                  All imports · {viz.edges.length}
                </button>
              </div>
            )}
          </div>
          <div className="h-[640px] rounded-lg border border-border bg-canvas overflow-hidden">
            <ReactFlow
              nodes={nodes}
              edges={edges}
              nodeTypes={nodeTypes}
              onNodesChange={onNodesChange}
              onNodeMouseEnter={(_, node) => node.type === "file" && setHovered(node.id)}
              onNodeMouseLeave={() => setHovered(null)}
              edgesFocusable={false}
              className="mm-repo-map"
              nodesDraggable={false}
              nodesConnectable={false}
              fitView
              fitViewOptions={{ padding: 0.06 }}
              proOptions={{ hideAttribution: true }}
              minZoom={0.1}
              maxZoom={1.6}
            >
              <Background
                variant={BackgroundVariant.Dots}
                gap={18}
                size={1}
                color="var(--dds-border)"
              />
              <Controls showInteractive={false} />
            </ReactFlow>
          </div>
        </CardBody>
      </Card>

      <AnimatePresence>
        {inspectedNode && (
          <>
            <motion.div
              initial={{ opacity: 0 }}
              animate={{ opacity: 1 }}
              exit={{ opacity: 0 }}
              className="fixed inset-0 bg-ink-1/20 backdrop-blur-[2px] z-40"
              onClick={onClose}
            />
            <motion.aside
              initial={{ opacity: 0, x: 20 }}
              animate={{
                opacity: 1,
                x: 0,
                transition: { duration: 0.28, ease: [0.2, 0.8, 0.2, 1] },
              }}
              exit={{ opacity: 0, x: 20, transition: { duration: 0.2 } }}
              className="fixed top-0 right-0 h-full w-full sm:max-w-[480px] z-50 bg-surface border-l border-border shadow-xl flex flex-col"
              role="dialog"
              aria-label="File details"
            >
              <div className="flex items-start gap-3 px-5 py-4 border-b border-border">
                <div className="min-w-0 flex-1">
                  <div className="flex items-center gap-2 text-[11px] tracking-wider uppercase text-ink-3 font-medium">
                    <span>{inspectedNode.lang}</span>
                    <span>·</span>
                    <span>{inspectedNode.loc} lines</span>
                    <Chip tone={SEVERITY_TO_TONE[coerceSeverity(inspectedNode.severity)]} dot>
                      {SEVERITY_LABEL[coerceSeverity(inspectedNode.severity)]}
                    </Chip>
                    {inspectedNode.exposed_secrets && (
                      <Chip tone="danger" dot>
                        Secret
                      </Chip>
                    )}
                  </div>
                  <div
                    className="text-[16px] font-semibold text-ink-1 truncate mt-0.5"
                    title={inspectedNode.name}
                  >
                    {inspectedNode.name}
                  </div>
                  <div
                    className="text-[12px] text-ink-3 font-mono truncate"
                    title={inspectedNode.path}
                  >
                    {inspectedNode.path}
                  </div>
                  <div className="text-[11px] text-ink-4 mt-1 tabular">
                    risk score · <span className="font-mono text-ink-2">{inspectedNode.risk_score}/100</span>
                  </div>
                </div>
                <Button variant="ghost" size="sm" className="px-2" onClick={onClose}>
                  <X className="w-4 h-4" strokeWidth={1.75} />
                </Button>
              </div>
              <div className="px-5 py-4 overflow-y-auto scroll-tame flex-1 flex flex-col gap-4">
                <div className="rounded-lg border border-border bg-surface-2 px-4 py-3 text-[13px] text-ink-2">
                  {inspectedNode.summary_line || "No risk signal detected."}
                </div>

                {inspectedNode.findings.length > 0 ? (
                  <div>
                    <div className="text-[11px] uppercase tracking-wider text-ink-3 font-medium mb-2">
                      Findings ({inspectedNode.findings.length})
                    </div>
                    <ul className="flex flex-col gap-2">
                      {inspectedNode.findings.map((f, i) => {
                        const sev = coerceSeverity(f.severity);
                        const tone = SEVERITY_TO_TONE[sev];
                        return (
                          <li
                            key={i}
                            className={cx(
                              "rounded-lg border p-3 flex flex-col gap-1",
                              toneClasses[tone].bg,
                              toneClasses[tone].border
                            )}
                          >
                            <div className="flex items-start gap-2">
                              <Chip tone={tone} dot>
                                {sev}
                              </Chip>
                              <div className="text-[13px] font-medium text-ink-1 flex-1">
                                {f.title}
                              </div>
                              {f.line != null && (
                                <span className="text-[11px] font-mono text-ink-3">
                                  line {f.line}
                                </span>
                              )}
                            </div>
                            {f.category && (
                              <div className="text-[11px] font-mono text-ink-4 pl-0.5">
                                category · {f.category}
                              </div>
                            )}
                            {f.fix_hint && (
                              <div className="text-[12px] text-ink-2 pl-0.5">{f.fix_hint}</div>
                            )}
                          </li>
                        );
                      })}
                    </ul>
                  </div>
                ) : (
                  <div className="text-[13px] text-ink-3">
                    No known patterns matched. Nothing to fix here.
                  </div>
                )}

                {(neighbours.imports.length > 0 || neighbours.importedBy.length > 0) && (
                  <div className="grid grid-cols-1 gap-3">
                    {(
                      [
                        ["Imports", neighbours.imports, ArrowUpRight, EDGE_IMPORTS],
                        ["Imported by", neighbours.importedBy, ArrowDownLeft, EDGE_IMPORTED_BY],
                      ] as const
                    ).map(([title, list, Icon, colour]) =>
                      list.length === 0 ? null : (
                        <div key={title}>
                          <div className="flex items-center gap-1.5 text-[11px] uppercase tracking-wider text-ink-3 font-medium mb-1.5">
                            <Icon className="w-3.5 h-3.5" strokeWidth={2} style={{ color: colour }} />
                            {title} ({list.length})
                          </div>
                          <ul className="flex flex-col gap-1">
                            {list.map((n) => (
                              <li key={n.id}>
                                <button
                                  type="button"
                                  onClick={() => setInspected(n.id)}
                                  className="w-full flex items-center gap-2 rounded-md border border-border bg-surface-2 hover:bg-surface-3 px-2.5 py-1.5 text-left transition-colors"
                                >
                                  <span
                                    className={cx(
                                      "w-1.5 h-1.5 rounded-pill shrink-0",
                                      toneClasses[SEVERITY_TO_TONE[coerceSeverity(n.severity)]].dot
                                    )}
                                  />
                                  <span className="text-[12px] font-mono text-ink-2 truncate" title={n.path}>
                                    {n.path}
                                  </span>
                                </button>
                              </li>
                            ))}
                          </ul>
                        </div>
                      )
                    )}
                  </div>
                )}

                <a
                  href={sourceUrl(inspectedNode.path)}
                  target="_blank"
                  rel="noopener noreferrer"
                  className="inline-flex items-center gap-1.5 text-[12px] text-amber-700 hover:underline mt-1"
                >
                  Open file on GitHub
                  <ExternalLink className="w-3 h-3" strokeWidth={1.75} />
                </a>
              </div>
            </motion.aside>
          </>
        )}
      </AnimatePresence>
    </>
  );
}

export function RepoVisualizer({ viz }: { viz: RepoVisualization }) {
  // ReactFlowProvider scopes the hook store to this subtree, so swapping
  // repos doesn't leak viewport state into a different component instance.
  return (
    <ReactFlowProvider>
      <VisualizerInner viz={viz} />
    </ReactFlowProvider>
  );
}
