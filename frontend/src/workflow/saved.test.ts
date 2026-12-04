/*
 * The rules these tests enforce.
 *
 * parseSavedGraph(graph: unknown): Workflow | null
 *   The API stores ANY JSON object, so a loaded graph may be half-built or
 *   hand-written. Return the SAME object (cast to Workflow) when it is safe
 *   to draw, otherwise null. Safe means:
 *     - graph is a plain object (not null, not an array)
 *     - graph.name is a string
 *     - graph.nodes is an array in which every node has
 *         a string id, a known type (the five NodeType values),
 *         position.x and position.y that are finite numbers,
 *         and a config that is a plain object (not null, not an array)
 *     - graph.edges is an array in which every edge has string id, source, target,
 *         and a sourceHandle that is a string when it is present
 *
 * errorNodeIds(errors: string[], nodeIds: string[]): Set<string>
 *   Which node ids do the backend's error strings point at? A node is
 *   flagged when either:
 *     1. an error STARTS with "nodes.<i>." and nodeIds[i] is that node
 *        (an index into the array that was saved), or
 *     2. an error contains the node's id as a WHOLE WORD ("n1" must not match
 *        "n10"). Ids are matched literally, so regex characters in an id
 *        such as "a.b" must be escaped.
 */
import { describe, expect, it } from "vitest";
import { errorNodeIds, parseSavedGraph } from "./saved";

function validGraph() {
  return {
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
        type: "condition",
        position: { x: 300, y: 200 },
        config: { left: 1, operator: "equals", right: 1 },
      },
      {
        id: "n3",
        type: "send_message",
        position: { x: 500, y: 100 },
        config: { to: "default", message: "hi" },
      },
    ],
    edges: [
      { id: "e1", source: "n1", target: "n2" },
      { id: "e2", source: "n2", target: "n3", sourceHandle: "true" },
    ],
  };
}

function without(key: string): Record<string, unknown> {
  const copy: Record<string, unknown> = { ...validGraph() };
  delete copy[key];
  return copy;
}

describe("parseSavedGraph: accepts", () => {
  it("returns the very same object for a valid graph", () => {
    const g = validGraph();
    expect(parseSavedGraph(g)).toBe(g);
  });

  it("accepts an empty workflow", () => {
    const g = { name: "Untitled", nodes: [], edges: [] };
    expect(parseSavedGraph(g)).toBe(g);
  });

  it("accepts a node with an empty config", () => {
    const g = validGraph();
    g.nodes[0].config = {} as (typeof g.nodes)[0]["config"];
    expect(parseSavedGraph(g)).toBe(g);
  });

  it("accepts all five node types", () => {
    const g = validGraph();
    g.nodes = (
      ["schedule_trigger", "http_request", "condition", "send_message", "agent"] as const
    ).map((type, i) => ({
      id: `n${i + 1}`,
      type,
      position: { x: i, y: 0 },
      config: {},
    })) as typeof g.nodes;
    expect(parseSavedGraph(g)).toBe(g);
  });

  it("accepts negative and fractional positions", () => {
    const g = validGraph();
    g.nodes[0].position = { x: -50.5, y: 0.25 };
    expect(parseSavedGraph(g)).toBe(g);
  });

  it("accepts extra keys it does not know about", () => {
    const g = { ...validGraph(), note: "hand written" };
    expect(parseSavedGraph(g)).toBe(g);
  });
});

describe("parseSavedGraph: rejects (null)", () => {
  it.each([
    ["null", null],
    ["undefined", undefined],
    ["a string", "workflow"],
    ["a number", 42],
    ["an array", []],
    ["an empty object", {}],
  ])("not an object with the right shape: %s", (_label, value) => {
    expect(parseSavedGraph(value)).toBeNull();
  });

  it("missing name", () => {
    expect(parseSavedGraph(without("name"))).toBeNull();
  });

  it("name that is not a string", () => {
    expect(parseSavedGraph({ ...validGraph(), name: 5 })).toBeNull();
  });

  it("nodes missing or not an array", () => {
    expect(parseSavedGraph(without("nodes"))).toBeNull();
    expect(parseSavedGraph({ ...validGraph(), nodes: {} })).toBeNull();
  });

  it("edges missing or not an array", () => {
    expect(parseSavedGraph(without("edges"))).toBeNull();
    expect(parseSavedGraph({ ...validGraph(), edges: "none" })).toBeNull();
  });

  it("a node that is not an object", () => {
    const g = { ...validGraph(), nodes: [null] };
    expect(parseSavedGraph(g)).toBeNull();
  });

  it("a node without a string id", () => {
    const g = validGraph();
    (g.nodes[1] as Record<string, unknown>).id = 2;
    expect(parseSavedGraph(g)).toBeNull();
  });

  it("a node with an unknown type", () => {
    const g = validGraph();
    (g.nodes[1] as Record<string, unknown>).type = "banana";
    expect(parseSavedGraph(g)).toBeNull();
  });

  it("a node without a position", () => {
    const g = validGraph();
    delete (g.nodes[0] as Record<string, unknown>).position;
    expect(parseSavedGraph(g)).toBeNull();
  });

  it("a position with a non-number coordinate", () => {
    const g = validGraph();
    (g.nodes[0].position as Record<string, unknown>).x = "10";
    expect(parseSavedGraph(g)).toBeNull();
  });

  it("a position that is not finite (NaN or Infinity)", () => {
    const nan = validGraph();
    nan.nodes[0].position.x = Number.NaN;
    expect(parseSavedGraph(nan)).toBeNull();
    const inf = validGraph();
    inf.nodes[0].position.y = Infinity;
    expect(parseSavedGraph(inf)).toBeNull();
  });

  it.each([
    ["missing", undefined],
    ["null", null],
    ["a string", "x"],
    ["an array", []],
  ])("a config that is %s", (_label, config) => {
    const g = validGraph();
    (g.nodes[0] as Record<string, unknown>).config = config;
    expect(parseSavedGraph(g)).toBeNull();
  });

  it.each(["id", "source", "target"])("an edge whose %s is not a string", (key) => {
    const g = validGraph();
    (g.edges[0] as Record<string, unknown>)[key] = 7;
    expect(parseSavedGraph(g)).toBeNull();
  });

  it("an edge that is not an object", () => {
    const g = { ...validGraph(), edges: ["e1"] };
    expect(parseSavedGraph(g)).toBeNull();
  });

  it("an edge whose sourceHandle is present but not a string", () => {
    const g = validGraph();
    (g.edges[1] as Record<string, unknown>).sourceHandle = 1;
    expect(parseSavedGraph(g)).toBeNull();
  });
});

describe("errorNodeIds", () => {
  const ids = ["n1", "n2", "n3", "n4"];

  it("returns an empty set when there are no errors", () => {
    expect(errorNodeIds([], ids)).toEqual(new Set());
  });

  it("finds ids named in a cycle error", () => {
    expect(errorNodeIds(["cycle involves: n2, n3"], ids)).toEqual(new Set(["n2", "n3"]));
  });

  it("finds the existing node in an edge error that also names a missing one", () => {
    const errors = ["edge n2-ghost target id: ghost not found"];
    expect(errorNodeIds(errors, ids)).toEqual(new Set(["n2"]));
  });

  it("maps a nodes.<i>. prefix to the node at that index", () => {
    const errors = ["nodes.0.schedule_trigger.config.time: String should match pattern"];
    expect(errorNodeIds(errors, ["n7", "n9"])).toEqual(new Set(["n7"]));
    const second = ["nodes.1.http_request.config.url: Field required"];
    expect(errorNodeIds(second, ["n7", "n9"])).toEqual(new Set(["n9"]));
  });

  it("ignores an index that is out of range", () => {
    expect(errorNodeIds(["nodes.5.condition.config.left: x"], ["n1", "n2"])).toEqual(new Set());
  });

  it("only treats nodes.<i>. as an index at the START of the message", () => {
    const errors = ["something about nodes.1. in the middle"];
    expect(errorNodeIds(errors, ["n7", "n9"])).toEqual(new Set());
  });

  it("matches whole words only (n1 must not match n10)", () => {
    const wide = ["n1", "n10"];
    expect(errorNodeIds(["cycle involves: n10"], wide)).toEqual(new Set(["n10"]));
    expect(errorNodeIds(["cycle involves: n1"], wide)).toEqual(new Set(["n1"]));
  });

  it("matches ids literally, so regex characters are not special", () => {
    const odd = ["a.b", "axb"];
    expect(errorNodeIds(["cycle involves: axb"], odd)).toEqual(new Set(["axb"]));
    expect(errorNodeIds(["cycle involves: a.b"], odd)).toEqual(new Set(["a.b"]));
  });

  it("combines several errors and both rules", () => {
    const errors = ["nodes.0.schedule_trigger.config.time: bad", "cycle involves: n3, n4"];
    expect(errorNodeIds(errors, ids)).toEqual(new Set(["n1", "n3", "n4"]));
  });

  it("returns nothing for an error that names no node", () => {
    const errors = ["workflow must have exactly one root trigger node, found none"];
    expect(errorNodeIds(errors, ids)).toEqual(new Set());
  });
});
