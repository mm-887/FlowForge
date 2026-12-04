/*
 * The rules these tests enforce (from docs/api.md and docs/plan.md §1):
 *
 * toWorkflow(name, nodes, edges)
 *   - result is { version: 1, name, nodes, edges }
 *   - node  -> { id, type, position: {x, y}, config }   (config comes from data.config)
 *   - edge  -> { id, source, target } plus sourceHandle ONLY when it is a string
 *   - every React Flow UI key is dropped: selected, dragging, measured, width,
 *     height, targetHandle, ... The backend rejects unknown keys.
 *   - sourceHandle: null (or undefined) means the KEY IS ABSENT, not null
 *   - the inputs are not mutated
 *
 * fromWorkflow(workflow)
 *   - returns { name, nodes, edges } for React Flow
 *   - node  -> { id, type, position, data: { config } }
 *   - edge  -> { id, source, target } plus sourceHandle only when the workflow has one
 *
 * Round trip: toWorkflow(name, ...fromWorkflow(w)) equals w, so save then
 * load loses nothing.
 */
import { describe, expect, it } from "vitest";
import { fromWorkflow, toWorkflow } from "./convert";
import type { FlowEdge, FlowNode, Workflow } from "./types";

// The example workflow from docs/api.md, plus a false branch.
const rainAlert: Workflow = {
  version: 1,
  name: "Rain alert",
  nodes: [
    {
      id: "n1",
      type: "schedule_trigger",
      position: { x: 100, y: 200 },
      config: { time: "08:00", timezone: "Asia/Kolkata", repeat: "daily" },
    },
    {
      id: "n2",
      type: "http_request",
      position: { x: 300, y: 200 },
      config: {
        method: "GET",
        url: "https://example.com/forecast",
        retry: { max_attempts: 3, delay_sec: 2 },
      },
    },
    {
      id: "n3",
      type: "condition",
      position: { x: 500, y: 200 },
      config: {
        left: "{{n2.output.daily.precipitation_probability_max.0}}",
        operator: "greater_than",
        right: 50,
      },
    },
    {
      id: "n4",
      type: "send_message",
      position: { x: 700, y: 150 },
      config: { to: "default", message: "Rain chance is {{n2.output.x}}%" },
    },
    {
      id: "n5",
      type: "send_message",
      position: { x: 700, y: 300 },
      config: { to: "default", message: "No rain" },
    },
  ],
  edges: [
    { id: "e1", source: "n1", target: "n2" },
    { id: "e2", source: "n2", target: "n3" },
    { id: "e3", source: "n3", target: "n4", sourceHandle: "true" },
    { id: "e4", source: "n3", target: "n5", sourceHandle: "false" },
  ],
};

// A node as React Flow really holds it: lots of extra UI keys.
const dirtyNode: FlowNode = {
  id: "n2",
  type: "http_request",
  position: { x: 10, y: 20 },
  data: { config: { url: "https://example.com", method: "GET" } },
  selected: true,
  dragging: false,
  measured: { width: 180, height: 60 },
  width: 180,
  height: 60,
};

describe("toWorkflow", () => {
  it("builds { version, name, nodes, edges }", () => {
    const w = toWorkflow("My flow", [], []);
    expect(w).toStrictEqual({ version: 1, name: "My flow", nodes: [], edges: [] });
  });

  it("moves data.config to config and keeps id, type and position", () => {
    const w = toWorkflow("x", [dirtyNode], []);
    expect(w.nodes[0]).toStrictEqual({
      id: "n2",
      type: "http_request",
      position: { x: 10, y: 20 },
      config: { url: "https://example.com", method: "GET" },
    });
  });

  it("strips every React Flow UI key from nodes", () => {
    const [node] = toWorkflow("x", [dirtyNode], []).nodes;
    for (const key of ["selected", "dragging", "measured", "width", "height", "data"]) {
      expect(key in node).toBe(false);
    }
    expect(Object.keys(node).sort()).toEqual(["config", "id", "position", "type"]);
  });

  it("keeps only x and y in position", () => {
    const node = {
      ...dirtyNode,
      position: { x: 1, y: 2, extra: 3 } as FlowNode["position"],
    };
    expect(toWorkflow("x", [node], []).nodes[0].position).toStrictEqual({ x: 1, y: 2 });
  });

  it("drops sourceHandle: null (the key must be absent)", () => {
    const edge: FlowEdge = { id: "e1", source: "n1", target: "n2", sourceHandle: null };
    const [out] = toWorkflow("x", [], [edge]).edges;
    expect(out).toStrictEqual({ id: "e1", source: "n1", target: "n2" });
    expect("sourceHandle" in out).toBe(false);
  });

  it("drops an undefined sourceHandle too", () => {
    const edge: FlowEdge = { id: "e1", source: "n1", target: "n2" };
    expect("sourceHandle" in toWorkflow("x", [], [edge]).edges[0]).toBe(false);
  });

  it("keeps the true and false handles of a condition", () => {
    const edges: FlowEdge[] = [
      { id: "e3", source: "n3", target: "n4", sourceHandle: "true" },
      { id: "e4", source: "n3", target: "n5", sourceHandle: "false" },
    ];
    const out = toWorkflow("x", [], edges).edges;
    expect(out.map((e) => e.sourceHandle)).toEqual(["true", "false"]);
  });

  it("strips edge UI keys such as targetHandle, selected, animated, type", () => {
    const edge: FlowEdge = {
      id: "e1",
      source: "n1",
      target: "n2",
      targetHandle: null,
      selected: true,
      animated: true,
      type: "smoothstep",
    };
    expect(toWorkflow("x", [], [edge]).edges[0]).toStrictEqual({
      id: "e1",
      source: "n1",
      target: "n2",
    });
  });

  it("keeps config value types (a number stays a number)", () => {
    const node: FlowNode = {
      id: "n3",
      type: "condition",
      position: { x: 0, y: 0 },
      data: { config: { left: "{{n2.output.a}}", operator: "greater_than", right: 50 } },
    };
    expect(toWorkflow("x", [node], []).nodes[0].config.right).toBe(50);
  });

  it("does not mutate its inputs", () => {
    const nodes = [structuredClone(dirtyNode)];
    const edges: FlowEdge[] = [{ id: "e1", source: "a", target: "b", sourceHandle: null }];
    const nodesBefore = structuredClone(nodes);
    const edgesBefore = structuredClone(edges);
    toWorkflow("x", nodes, edges);
    expect(nodes).toStrictEqual(nodesBefore);
    expect(edges).toStrictEqual(edgesBefore);
  });
});

describe("fromWorkflow", () => {
  it("returns the name", () => {
    expect(fromWorkflow(rainAlert).name).toBe("Rain alert");
  });

  it("puts config under data.config and keeps id, type and position", () => {
    const { nodes } = fromWorkflow(rainAlert);
    expect(nodes).toHaveLength(5);
    expect(nodes[1]).toStrictEqual({
      id: "n2",
      type: "http_request",
      position: { x: 300, y: 200 },
      data: { config: rainAlert.nodes[1].config },
    });
  });

  it("gives plain edges no sourceHandle key at all", () => {
    const { edges } = fromWorkflow(rainAlert);
    expect(edges[0]).toStrictEqual({ id: "e1", source: "n1", target: "n2" });
    expect("sourceHandle" in edges[0]).toBe(false);
  });

  it("keeps the handle on condition edges", () => {
    const { edges } = fromWorkflow(rainAlert);
    expect(edges[2]).toStrictEqual({
      id: "e3",
      source: "n3",
      target: "n4",
      sourceHandle: "true",
    });
    expect(edges[3].sourceHandle).toBe("false");
  });

  it("handles an empty workflow", () => {
    const w: Workflow = { version: 1, name: "Untitled", nodes: [], edges: [] };
    expect(fromWorkflow(w)).toStrictEqual({ name: "Untitled", nodes: [], edges: [] });
  });
});

describe("round trip", () => {
  it("toWorkflow(fromWorkflow(w)) gives back w exactly", () => {
    const { name, nodes, edges } = fromWorkflow(rainAlert);
    expect(toWorkflow(name, nodes, edges)).toStrictEqual(rainAlert);
  });

  it("still gives back w after React Flow adds UI keys and null handles", () => {
    const { name, nodes, edges } = fromWorkflow(rainAlert);
    const messyNodes = nodes.map((n) => ({
      ...n,
      selected: true,
      dragging: false,
      measured: { width: 150, height: 50 },
    }));
    const messyEdges = edges.map((e) => ({
      ...e,
      sourceHandle: e.sourceHandle ?? null, // React Flow sends null for plain edges
      targetHandle: null,
    }));
    expect(toWorkflow(name, messyNodes, messyEdges)).toStrictEqual(rainAlert);
  });

  it("works with the 12-node chain shape (many nodes, no handles)", () => {
    const chain: Workflow = {
      version: 1,
      name: "chain",
      nodes: Array.from({ length: 12 }, (_, i) => ({
        id: `n${i + 1}`,
        type: i === 0 ? ("schedule_trigger" as const) : ("http_request" as const),
        position: { x: i * 150, y: 100 },
        config: i === 0 ? { time: "08:00", timezone: "UTC", repeat: "daily" } : { url: "https://x" },
      })),
      edges: Array.from({ length: 11 }, (_, i) => ({
        id: `e${i + 1}`,
        source: `n${i + 1}`,
        target: `n${i + 2}`,
      })),
    };
    const { name, nodes, edges } = fromWorkflow(chain);
    expect(toWorkflow(name, nodes, edges)).toStrictEqual(chain);
  });
});
