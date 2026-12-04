import type { Edge, Node } from "@xyflow/react";

/*
 * Two families of types live here, because a workflow has two shapes:
 *
 *   1. BACKEND side: the JSON from docs/api.md ("Workflow JSON"). This is
 *      what Save sends and Load receives.
 *   2. CANVAS side: what React Flow keeps in state while the user edits.
 *
 * convert.ts translates between them.
 */

/** The five node kinds the backend knows. The same string is used as the
 *  React Flow node `type`, so custom node components register under these
 *  names. `agent` exists but the UI keeps it disabled for now. */
export type NodeType =
  | "schedule_trigger"
  | "http_request"
  | "condition"
  | "send_message"
  | "agent";

/** One node's settings (url, method, operator, ...). Each type has its own
 *  fields on the backend; the canvas treats it as an opaque object, and only
 *  the config panel knows the fields. */
export type NodeConfig = Record<string, unknown>;

/** A node as saved: no UI state, and the settings are at the top level. */
export type WorkflowNode = {
  id: string;
  type: NodeType;
  position: { x: number; y: number };
  config: NodeConfig;
};

/** A connection as saved. `sourceHandle` exists only on edges leaving a
 *  condition ("true" or "false"). For every other edge the key must be
 *  absent: never `null`, and never `undefined`-valued. */
export type WorkflowEdge = {
  id: string;
  source: string;
  target: string;
  sourceHandle?: string;
};

export type Workflow = {
  version: 1;
  name: string;
  nodes: WorkflowNode[];
  edges: WorkflowEdge[];
};

export type FlowNodeData = { config: NodeConfig };

export type FlowNode = Node<FlowNodeData, NodeType>;

export type FlowEdge = Edge;
