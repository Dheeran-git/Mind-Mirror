import { useCallback, useEffect, useMemo } from "react";
import ReactFlow, {
  Background,
  BackgroundVariant,
  Controls,
  Handle,
  Position,
  useEdgesState,
  useNodesState,
} from "reactflow";
import type { Edge, Node, NodeProps } from "reactflow";

import type { FlowGraph as FlowGraphType, GraphNode } from "@/lib/types";
import { riskLevelTone, toneClasses } from "@/lib/format";
import type { Layer } from "./LayerToggle";

interface NodeData {
  name: string;
  detail: string;
  risk: string;
  kind: string;
  layers: string[];
  line?: number | null;
  dimmed: boolean;
  onInspect: (n: GraphNode) => void;
  raw: GraphNode;
}

function CustomNode({ data }: NodeProps<NodeData>) {
  const tone = riskLevelTone(data.risk);
  const t = toneClasses[tone];
  return (
    <div
      onClick={() => data.onInspect(data.raw)}
      className={`rounded-lg border px-3.5 py-2.5 text-left cursor-pointer w-[190px] shadow-sm transition-all duration-base ease-out-dds ${t.bg} ${t.ink} ${t.border}`}
      style={{ opacity: data.dimmed ? 0.28 : 1 }}
    >
      <Handle type="target" position={Position.Left} isConnectable={false} />
      <div className="flex items-center gap-1.5 mb-0.5">
        <span className={`w-1.5 h-1.5 rounded-pill ${t.dot}`} />
        <span className="text-[10px] uppercase tracking-wider font-medium opacity-70">{data.kind}</span>
        {data.line && <span className="ml-auto font-mono text-[10px] opacity-60">L{data.line}</span>}
      </div>
      <div className="text-[13px] font-semibold text-ink-1 leading-tight truncate">{data.name}</div>
      <div className="text-[11px] text-ink-2 mt-0.5 line-clamp-2">{data.detail || " "}</div>
      <Handle type="source" position={Position.Right} isConnectable={false} />
    </div>
  );
}

const nodeTypes = { custom: CustomNode };

export function FlowGraph({
  graph,
  activeLayers,
  onInspect,
}: {
  graph: FlowGraphType;
  activeLayers: Set<Layer>;
  onInspect: (n: GraphNode) => void;
}) {
  const anyActive = activeLayers.size > 0;

  const laidOut = useMemo(() => layout(graph), [graph]);

  const nodeData = useMemo<Node<NodeData>[]>(() => {
    return laidOut.nodes.map((n) => ({
      id: n.id,
      type: "custom",
      position: n.position,
      draggable: true,
      data: {
        name: n.name,
        detail: n.detail,
        risk: n.risk,
        kind: n.kind,
        layers: n.layers,
        line: n.line,
        dimmed: anyActive && !n.layers.some((l) => activeLayers.has(l as Layer)),
        onInspect,
        raw: n,
      },
    }));
  }, [laidOut.nodes, activeLayers, anyActive, onInspect]);

  const edgeData = useMemo<Edge[]>(() => {
    return laidOut.edges.map((e) => {
      const active = !anyActive || activeLayers.has(e.layer as Layer);
      return {
        id: e.id,
        source: e.source,
        target: e.target,
        animated: e.tainted && active,
        label: e.label ?? undefined,
        labelStyle: { fill: "var(--dds-ink-3)", fontSize: 10, fontFamily: "Geist, sans-serif" },
        labelBgStyle: { fill: "var(--dds-canvas)" },
        labelBgPadding: [4, 2] as [number, number],
        labelBgBorderRadius: 4,
        style: {
          stroke: e.tainted ? "var(--dds-danger)" : "var(--dds-border-strong)",
          strokeWidth: e.tainted ? 2 : 1.2,
          opacity: active ? 1 : 0.2,
          strokeDasharray: e.tainted ? "4 4" : undefined,
        },
      };
    });
  }, [laidOut.edges, activeLayers, anyActive]);

  const [nodes, setNodes, onNodesChange] = useNodesState(nodeData);
  const [edges, setEdges, onEdgesChange] = useEdgesState(edgeData);

  useEffect(() => {
    setNodes(nodeData);
    setEdges(edgeData);
  }, [nodeData, edgeData, setNodes, setEdges]);

  const onSelect = useCallback(() => {}, []);

  return (
    <div
      className="rounded-lg border border-border bg-canvas overflow-hidden"
      style={{ height: laidOut.height }}
    >
      <ReactFlow
        nodes={nodes}
        edges={edges}
        nodeTypes={nodeTypes}
        onNodesChange={onNodesChange}
        onEdgesChange={onEdgesChange}
        onSelectionChange={onSelect}
        fitView
        fitViewOptions={{ padding: 0.12 }}
        proOptions={{ hideAttribution: true }}
        minZoom={0.4}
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
  );
}

/** Left-to-right layered layout. A node's column is how far it sits from the
 *  entry node along the edges, but never left of its kind's home column, so
 *  inputs, functions and operations keep their own lanes. */
function layout(graph: FlowGraphType) {
  const home: Record<string, number> = {
    input: 0,
    function: 2,
    dead: 2,
    dependency: 2,
    sink: 3,
  };
  const xGap = 262;
  const yGap = 104;

  // Drop edges that reference a node id not in the graph; ReactFlow errors on
  // dangling source/target handles and silently omits the edge otherwise.
  const nodeIds = new Set(graph.nodes.map((n) => n.id));
  const edges = graph.edges.filter((e) => nodeIds.has(e.source) && nodeIds.has(e.target));

  const level: Record<string, number> = {};
  for (const n of graph.nodes) level[n.id] = n.id === "entry" ? 0 : Math.max(1, home[n.kind] ?? 2);
  // Longest-path relaxation; the pass limit keeps a cycle from looping forever.
  for (let pass = 0; pass < graph.nodes.length; pass++) {
    let moved = false;
    for (const e of edges) {
      if (level[e.target] < level[e.source] + 1) {
        level[e.target] = level[e.source] + 1;
        moved = true;
      }
    }
    if (!moved) break;
  }

  // Close up lanes nothing landed in, so a small graph is not mostly gaps.
  const used = Array.from(new Set(Object.values(level))).sort((a, b) => a - b);
  const lane = new Map(used.map((lv, i) => [lv, i]));

  const rows: Record<number, number> = {};
  const positioned = graph.nodes.map((n) => {
    const col = lane.get(level[n.id]) ?? 0;
    const row = rows[col] ?? 0;
    rows[col] = row + 1;
    return { ...n, position: { x: col * xGap + 40, y: row * yGap + 40 } };
  });
  // Centre each column vertically against the tallest one.
  const tallest = Math.max(1, ...Object.values(rows));
  const centred = positioned.map((n) => {
    const col = Math.round((n.position.x - 40) / xGap);
    const offset = ((tallest - (rows[col] ?? 1)) * yGap) / 2;
    return { ...n, position: { x: n.position.x, y: n.position.y + offset } };
  });
  // Tall enough for the busiest lane, within sensible bounds.
  const height = Math.min(520, Math.max(300, tallest * yGap + 96));
  return { nodes: centred, edges, height };
}
