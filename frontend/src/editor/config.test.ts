import { describe, expect, it } from "vitest";
import { parseOperand, updateNodeConfig, withRetry } from "./config";
import type { FlowNode } from "../workflow/types";

describe("parseOperand", () => {
  it("turns plain numbers into numbers", () => {
    expect(parseOperand("50")).toBe(50);
    expect(parseOperand("0")).toBe(0);
    expect(parseOperand("-3.5")).toBe(-3.5);
    expect(parseOperand("007")).toBe(7);
  });

  it("ignores surrounding spaces when deciding it is a number", () => {
    expect(parseOperand(" 50 ")).toBe(50);
  });

  it("turns true and false into booleans (lower case only)", () => {
    expect(parseOperand("true")).toBe(true);
    expect(parseOperand("false")).toBe(false);
    expect(parseOperand("True")).toBe("True");
  });

  it("keeps placeholders as text", () => {
    const p = "{{n2.output.daily.precipitation_probability_max.0}}";
    expect(parseOperand(p)).toBe(p);
  });

  it("keeps ordinary text unchanged", () => {
    expect(parseOperand("hello")).toBe("hello");
    expect(parseOperand("rain 50")).toBe("rain 50");
  });

  it("keeps the empty string and blank text as they are (not 0)", () => {
    expect(parseOperand("")).toBe("");
    expect(parseOperand("   ")).toBe("   ");
  });

  it("keeps a half-typed number as text so typing is not disturbed", () => {
    expect(parseOperand("5.")).toBe("5.");
    expect(parseOperand("-")).toBe("-");
    expect(parseOperand(".5")).toBe(".5");
  });

  it("does not treat exotic number syntax as numbers", () => {
    expect(parseOperand("1e3")).toBe("1e3");
    expect(parseOperand("0x10")).toBe("0x10");
    expect(parseOperand("Infinity")).toBe("Infinity");
    expect(parseOperand("NaN")).toBe("NaN");
  });
});

function makeNodes(): FlowNode[] {
  return [
    {
      id: "n1",
      type: "http_request",
      position: { x: 1, y: 2 },
      data: { config: { method: "GET", url: "" } },
      selected: true,
      measured: { width: 100, height: 40 },
    },
    {
      id: "n2",
      type: "condition",
      position: { x: 3, y: 4 },
      data: { config: { left: "", operator: "equals", right: "" } },
    },
  ];
}

describe("updateNodeConfig", () => {
  it("merges the patch into the target node's config", () => {
    const out = updateNodeConfig(makeNodes(), "n1", { url: "https://x.test" });
    expect(out[0].data.config).toStrictEqual({ method: "GET", url: "https://x.test" });
  });

  it("can add a new key", () => {
    const out = updateNodeConfig(makeNodes(), "n1", { retry: { max_attempts: 2, delay_sec: 1 } });
    expect(out[0].data.config.retry).toStrictEqual({ max_attempts: 2, delay_sec: 1 });
    expect(out[0].data.config.url).toBe("");
  });

  it("keeps everything else on the changed node (position, UI keys, id, type)", () => {
    const [n1] = updateNodeConfig(makeNodes(), "n1", { url: "u" });
    expect(n1.id).toBe("n1");
    expect(n1.type).toBe("http_request");
    expect(n1.position).toStrictEqual({ x: 1, y: 2 });
    expect(n1.selected).toBe(true);
    expect(n1.measured).toStrictEqual({ width: 100, height: 40 });
  });

  it("returns every other node as the same object", () => {
    const nodes = makeNodes();
    const out = updateNodeConfig(nodes, "n1", { url: "u" });
    expect(out[1]).toBe(nodes[1]);
  });

  it("returns a new array and new objects for the changed node", () => {
    const nodes = makeNodes();
    const out = updateNodeConfig(nodes, "n1", { url: "u" });
    expect(out).not.toBe(nodes);
    expect(out[0]).not.toBe(nodes[0]);
    expect(out[0].data).not.toBe(nodes[0].data);
    expect(out[0].data.config).not.toBe(nodes[0].data.config);
  });

  it("does not mutate its input", () => {
    const nodes = makeNodes();
    const before = structuredClone(nodes);
    updateNodeConfig(nodes, "n1", { url: "u", extra: 1 });
    expect(nodes).toStrictEqual(before);
  });

  it("leaves the content unchanged for an unknown id", () => {
    const nodes = makeNodes();
    expect(updateNodeConfig(nodes, "nope", { url: "u" })).toStrictEqual(nodes);
  });

  it("stores typed values untouched (a number stays a number)", () => {
    const out = updateNodeConfig(makeNodes(), "n2", { right: 50 });
    expect(out[1].data.config.right).toBe(50);
  });
});

describe("withRetry", () => {
  it("starts from the backend defaults when nothing is saved", () => {
    expect(withRetry(undefined, {})).toStrictEqual({ max_attempts: 1, delay_sec: 1 });
  });

  it("applies a patch on top of the saved value", () => {
    const current = { max_attempts: 3, delay_sec: 2 };
    expect(withRetry(current, { delay_sec: 5 })).toStrictEqual({ max_attempts: 3, delay_sec: 5 });
  });

  it("clamps attempts to 1..10", () => {
    expect(withRetry(undefined, { max_attempts: 0 }).max_attempts).toBe(1);
    expect(withRetry(undefined, { max_attempts: 99 }).max_attempts).toBe(10);
    expect(withRetry(undefined, { max_attempts: -4 }).max_attempts).toBe(1);
  });

  it("rounds attempts to a whole number", () => {
    expect(withRetry(undefined, { max_attempts: 2.6 }).max_attempts).toBe(3);
  });

  it("never allows a negative delay", () => {
    expect(withRetry(undefined, { delay_sec: -1 }).delay_sec).toBe(0);
  });

  it("allows a fractional delay", () => {
    expect(withRetry(undefined, { delay_sec: 0.5 }).delay_sec).toBe(0.5);
  });

  it("ignores a saved value that is not an object", () => {
    expect(withRetry("oops", {})).toStrictEqual({ max_attempts: 1, delay_sec: 1 });
    expect(withRetry(null, {})).toStrictEqual({ max_attempts: 1, delay_sec: 1 });
  });
});
