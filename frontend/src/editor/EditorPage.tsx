import "@xyflow/react/dist/style.css";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  addEdge,
  Background,
  Controls,
  ReactFlow,
  ReactFlowProvider,
  useEdgesState,
  useNodesInitialized,
  useNodesState,
  useReactFlow,
} from "@xyflow/react";
import type { Connection } from "@xyflow/react";
import {
  ApiError,
  createWorkflow,
  getRun,
  getWorkflow,
  listWorkflows,
  startRun,
  updateWorkflow,
} from "../api/client";
import type { RunDetail, SaveResult, WorkflowSummary } from "../api/types";
import { fromWorkflow, toWorkflow } from "../workflow/convert";
import { errorNodeIds, parseSavedGraph } from "../workflow/saved";
import type { FlowEdge, FlowNode, NodeConfig } from "../workflow/types";
import { updateNodeConfig } from "./config";
import ConfigPanel from "./ConfigPanel";
import { BLOCKS, DRAG_MIME } from "./constants";
import { DEFAULT_CONFIG } from "./defaults";
import { nodeTypes } from "./nodeTypes";
import {
  isFinished,
  runSummary,
  statusClass,
  stepStatusById,
} from "./runStatus";
import Sidebar from "./Sidebar";
import Toolbar from "./Toolbar";

/*
 * The editor page: the block sidebar on the left, the toolbar and canvas in
 * the middle, and the config panel for the selected block on the right.
 */

/**
 * The next free node id: "n1", "n2", ... one above the highest existing
 * number. Ids must be unique, and placeholders such as {{n2.output.x}} refer
 * to them. Deriving the id from the current nodes (not a counter) keeps this
 * correct after a saved workflow is loaded.
 */
function nextNodeId(nodes: FlowNode[]): string {
  let max = 0;
  for (const node of nodes) {
    const match = /^n(\d+)$/.exec(node.id);
    if (match) {
      max = Math.max(max, Number(match[1]));
    }
  }
  return `n${max + 1}`;
}

/** React Flow's default minimum is 0.5, too high to fit a long chain on screen. */
const MIN_ZOOM = 0.1;

const FIT_OPTIONS = {
  padding: 0.15,
  minZoom: MIN_ZOOM,
  maxZoom: 1,
  duration: 200,
};

function messagesOf(err: unknown, fallback: string): string[] {
  return err instanceof ApiError ? err.messages : [fallback];
}

function Editor() {
  const [nodes, setNodes, onNodesChange] = useNodesState<FlowNode>([]);
  const [edges, setEdges, onEdgesChange] = useEdgesState<FlowEdge>([]);
  const { screenToFlowPosition, fitView } = useReactFlow();

  // Opening a workflow asks for a "fit to screen", but React Flow can only fit
  // nodes it has MEASURED (their width and height come from the DOM), which
  // happens a moment after they render. So Open only raises this flag, and the
  // effect below does the fit once every node has been measured.
  const needsFit = useRef(false);
  const nodesMeasured = useNodesInitialized();
  useEffect(() => {
    if (needsFit.current && nodesMeasured) {
      needsFit.current = false;
      fitView(FIT_OPTIONS);
    }
  }, [nodesMeasured, fitView]);

  // Which node the config panel edits. We keep the ID and look the node up on
  // every render, because a stored node object would be a stale copy after the
  // first edit. If the node is deleted, find() returns undefined and the panel
  // simply shows its empty state.
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const selectedNode = nodes.find((n) => n.id === selectedId);

  const [name, setName] = useState("Untitled");
  // null means "never saved": the first Save creates it (POST), every later
  // Save updates that same workflow (PUT). Posting twice would make a copy.
  const [workflowId, setWorkflowId] = useState<number | null>(null);
  const [saving, setSaving] = useState(false);
  const [status, setStatus] = useState("");
  const [errors, setErrors] = useState<string[]>([]);
  const [errorIds, setErrorIds] = useState<Set<string>>(new Set());
  const [saved, setSaved] = useState<WorkflowSummary[]>([]);

  const [runId, setRunId] = useState<number | null>(null);
  const [run, setRun] = useState<RunDetail | null>(null);

  const refreshSaved = useCallback(() => {
    listWorkflows()
      .then(setSaved)
      .catch(() => setStatus("Could not load the saved workflows"));
  }, []);

  // Load the Open list once. React runs effects twice in development, so a
  // stale answer is ignored with the `cancelled` flag.
  useEffect(() => {
    let cancelled = false;
    listWorkflows()
      .then((list) => {
        if (!cancelled) setSaved(list);
      })
      .catch(() => {
        if (!cancelled) setStatus("Could not load the saved workflows");
      });
    return () => {
      cancelled = true;
    };
  }, []);

  const stepStatuses = useMemo(() => stepStatusById(run), [run]);

  const shownNodes = useMemo(
    () =>
      nodes.map((n) => {
        const className = [
          statusClass(stepStatuses.get(n.id)),
          errorIds.has(n.id) ? "has-error" : "",
        ]
          .filter(Boolean)
          .join(" ");
        return className ? { ...n, className } : n;
      }),
    [nodes, errorIds, stepStatuses],
  );

  async function onSave(): Promise<SaveResult | null> {
    if (saving) return null;
    setSaving(true);
    setStatus("");
    setErrors([]);
    setErrorIds(new Set());
    try {
      const graph = toWorkflow(name, nodes, edges);
      const result =
        workflowId === null
          ? await createWorkflow(graph)
          : await updateWorkflow(workflowId, graph);

      setWorkflowId(result.id);
      // Saving always succeeds. A broken graph is stored with valid: false
      // and its errors, which are shown, not treated as a failure.
      setErrors(result.errors);
      setErrorIds(
        errorNodeIds(
          result.errors,
          graph.nodes.map((n) => n.id),
        ),
      );
      setStatus(result.valid ? "Saved" : "Saved with problems");
      refreshSaved();
      return result;
    } catch (err) {
      setErrors(messagesOf(err, "Save failed"));
      return null;
    } finally {
      setSaving(false);
    }
  }

  async function onOpen(id: number) {
    setRunId(null);
    setRun(null);
    setStatus("");
    setErrors([]);
    setErrorIds(new Set());
    try {
      const detail = await getWorkflow(id);
      const workflow = parseSavedGraph(detail.graph);
      if (workflow === null) {
        setErrors([
          "This workflow can't be opened: its graph is incomplete or malformed.",
        ]);
        return;
      }

      const flow = fromWorkflow(workflow);
      setNodes(flow.nodes);
      setEdges(flow.edges);
      setName(flow.name);
      setWorkflowId(detail.id);
      setSelectedId(null);
      setErrors(detail.errors);
      setErrorIds(
        errorNodeIds(
          detail.errors,
          flow.nodes.map((n) => n.id),
        ),
      );
      setStatus(detail.valid ? "Opened" : "Opened with problems");
      needsFit.current = flow.nodes.length > 0; // see the effect above
    } catch (err) {
      setErrors(messagesOf(err, "Could not open the workflow"));
    }
  }

  function onNew() {
    needsFit.current = false;
    setRunId(null);
    setRun(null);
    setNodes([]);
    setEdges([]);
    setName("Untitled");
    setWorkflowId(null);
    setSelectedId(null);
    setErrors([]);
    setErrorIds(new Set());
    setStatus("");
  }

  // A run is in progress from the moment we have its id until a finished
  // state arrives (so also during the first poll, when `run` is still null).
  const running = runId !== null && (run === null || !isFinished(run.status));

  async function onRun() {
    // Always run what is on the canvas: save first, and use the saved id.
    const saveResult = await onSave();
    if (saveResult === null) return;
    // A graph with problems can't run (the backend would answer 422). The
    // problems and the outlined nodes are already on screen from the save.
    if (!saveResult.valid) return;

    try {
      setRun(null);
      const started = await startRun(saveResult.id);
      setRunId(started.run_id); // this starts the polling effect below
    } catch (err) {
      // 409 "Workflow is already running", 422 with { errors }, or a network error
      setErrors(messagesOf(err, "Could not start the run"));
    }
  }

  // Follows the run: each time runId changes, poll GET /api/runs/{runId}
  // until it finishes. The cleanup stops the old poll when runId changes
  // (New, Open, a new run) or the page unmounts, so a late answer from an
  // old run can't write over the current canvas.
  useEffect(() => {
    if (runId === null) return;
    const id = runId; // a nested function can't rely on the null check above
    let cancelled = false;
    let timer: ReturnType<typeof setTimeout> | undefined;
    let failures = 0;

    async function poll() {
      try {
        const latest = await getRun(id);
        if (cancelled) return;
        setRun(latest);
        failures = 0;
        if (isFinished(latest.status)) return;
      } catch (err) {
        if (cancelled) return;
        failures += 1;
        // One dropped request is fine; five in a row means the server is gone.
        if (failures >= 5) {
          setErrors(messagesOf(err, "Lost contact with the server"));
          setRunId(null);
          setRun(null);
          return;
        }
      }
      // Scheduled only after the previous request ended, so polls never overlap.
      timer = setTimeout(poll, 700);
    }

    poll();
    return () => {
      cancelled = true;
      clearTimeout(timer);
    };
  }, [runId]);

  const onConfigChange = useCallback(
    (id: string, patch: NodeConfig) =>
      setNodes((nds) => updateNodeConfig(nds, id, patch)),
    [setNodes],
  );

  const onConnect = useCallback(
    (connection: Connection) => setEdges((eds) => addEdge(connection, eds)),
    [setEdges],
  );

  // Without preventDefault here the browser refuses the drop and onDrop never fires.
  const onDragOver = useCallback((event: React.DragEvent) => {
    event.preventDefault();
    event.dataTransfer.dropEffect = "move";
  }, []);

  const onDrop = useCallback(
    (event: React.DragEvent) => {
      event.preventDefault();

      // Which block was dragged? Ignore unknown or disabled ones (the Agent).
      const dragged = event.dataTransfer.getData(DRAG_MIME);
      const block = BLOCKS.find((b) => b.type === dragged && !b.disabled);
      if (!block) {
        return;
      }

      // Screen pixels -> canvas coordinates (the canvas can be panned and zoomed).
      const position = screenToFlowPosition({
        x: event.clientX,
        y: event.clientY,
      });

      // The id is chosen inside the updater so it always sees the latest nodes.
      setNodes((nds) => [
        ...nds,
        {
          id: nextNodeId(nds),
          type: block.type,
          position,
          data: { config: structuredClone(DEFAULT_CONFIG[block.type]) },
        },
      ]);
    },
    [screenToFlowPosition, setNodes],
  );

  return (
    <div className="editor">
      <Sidebar />
      <div className="main">
        <Toolbar
          name={name}
          onNameChange={setName}
          saved={saved}
          currentId={workflowId}
          onOpen={onOpen}
          onNew={onNew}
          onSave={onSave}
          saving={saving}
          onRun={onRun}
          running={running}
          status={runSummary(run) || status}
          errors={errors}
        />
        <div className="canvas" onDrop={onDrop} onDragOver={onDragOver}>
          <ReactFlow
            nodes={shownNodes}
            edges={edges}
            onNodesChange={onNodesChange}
            onEdgesChange={onEdgesChange}
            onConnect={onConnect}
            onNodeClick={(_, node) => setSelectedId(node.id)}
            onNodeDragStart={(_, node) => setSelectedId(node.id)}
            onPaneClick={() => setSelectedId(null)}
            nodeTypes={nodeTypes}
            fitView
            fitViewOptions={FIT_OPTIONS}
            minZoom={MIN_ZOOM}
          >
            <Background />
            <Controls />
          </ReactFlow>
        </div>
      </div>
      {/* key: a different node gets a fresh panel (fields keep their own typing state) */}
      <ConfigPanel
        key={selectedId ?? "none"}
        node={selectedNode}
        onChange={onConfigChange}
      />
    </div>
  );
}

export default function EditorPage() {
  return (
    <ReactFlowProvider>
      <Editor />
    </ReactFlowProvider>
  );
}
