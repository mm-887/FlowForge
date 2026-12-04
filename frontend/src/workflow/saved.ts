import type { Workflow } from "./types";

/*
 * Helpers for workflows that come back from the API.
 *
 * The backend stores ANY JSON object it is sent, so a saved graph can be
 * half-built or hand-written. Everything here treats its input as `unknown`
 * and checks it before use.
 */

// Must match NodeType in types.ts.
const NODE_TYPES = [
  "schedule_trigger",
  "http_request",
  "condition",
  "send_message",
  "agent",
];

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

function isNode(value: unknown): boolean {
  if (!isRecord(value)) return false;
  const position = value.position;
  return (
    typeof value.id === "string" &&
    typeof value.type === "string" &&
    NODE_TYPES.includes(value.type) &&
    isRecord(position) &&
    Number.isFinite(position.x) &&
    Number.isFinite(position.y) &&
    isRecord(value.config)
  );
}

function isEdge(value: unknown): boolean {
  if (!isRecord(value)) return false;
  return (
    typeof value.id === "string" &&
    typeof value.source === "string" &&
    typeof value.target === "string" &&
    (value.sourceHandle === undefined || typeof value.sourceHandle === "string")
  );
}

/**
 * Returns the graph itself, typed as a Workflow, when it is safe to draw on
 * the canvas, and null when it is not. Call it before fromWorkflow, so a bad
 * graph shows a message instead of crashing the page.
 */
export function parseSavedGraph(graph: unknown): Workflow | null {
  if (!isRecord(graph)) return null;
  if (typeof graph.name !== "string") return null;
  if (!Array.isArray(graph.nodes) || !graph.nodes.every(isNode)) return null;
  if (!Array.isArray(graph.edges) || !graph.edges.every(isEdge)) return null;
  return graph as unknown as Workflow;
}

function escapeRegExp(text: string): string {
  return text.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
}

/**
 * Which nodes do the backend's error messages point at? Used to outline them
 * on the canvas. Pass the ids in the order they were SAVED, because messages
 * like "nodes.0.http_request.config.url: ..." use an index into that array.
 *
 * A node is flagged when
 *   1. a message STARTS with "nodes.<i>." and nodeIds[i] is that node, or
 *   2. a message contains the node's id as a whole word, so "n1" does not
 *      match "n10". Messages like "cycle involves: n2, n3" are found this way.
 */
export function errorNodeIds(errors: string[], nodeIds: string[]): Set<string> {
  const found = new Set<string>();

  for (const message of errors) {
    const prefix = /^nodes\.(\d+)\./.exec(message);
    if (prefix) {
      const id = nodeIds[Number(prefix[1])];
      if (id !== undefined) {
        found.add(id);
      }
    }
  }

  for (const id of nodeIds) {
    const wholeWord = new RegExp(`\\b${escapeRegExp(id)}\\b`);
    if (errors.some((message) => wholeWord.test(message))) {
      found.add(id);
    }
  }

  return found;
}
