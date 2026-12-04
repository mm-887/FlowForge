import { describe, expect, it } from "vitest";
import type { RunSummary } from "../api/types";
import { durationText, formatTime, mergePages, prettyJson } from "./format";

function run(id: number): RunSummary {
  return {
    id,
    workflow_id: 1,
    status: "success",
    error: null,
    triggered_by: "manual",
    created_at: "2026-11-29T13:23:46Z",
    started_at: null,
    finished_at: null,
  };
}

describe("formatTime", () => {
  it("shows a dash for null", () => {
    expect(formatTime(null)).toBe("—");
  });

  it("returns unparseable text unchanged", () => {
    expect(formatTime("not a date")).toBe("not a date");
  });

  it("formats a real timestamp (locale dependent, so only check the year)", () => {
    expect(formatTime("2026-11-29T13:23:46Z")).toContain("2026");
  });
});

describe("durationText", () => {
  const start = "2026-11-29T13:00:00Z";

  it("shows a dash when either end is missing", () => {
    expect(durationText(null, start)).toBe("—");
    expect(durationText(start, null)).toBe("—");
  });

  it("shows a dash for invalid or negative spans", () => {
    expect(durationText("junk", start)).toBe("—");
    expect(durationText(start, "2026-11-29T12:00:00Z")).toBe("—");
  });

  it("uses milliseconds under one second", () => {
    expect(durationText(start, "2026-11-29T13:00:00.420Z")).toBe("420 ms");
  });

  it("uses seconds under one minute", () => {
    expect(durationText(start, "2026-11-29T13:00:01.500Z")).toBe("1.5 s");
  });

  it("uses minutes and zero-padded seconds above that", () => {
    expect(durationText(start, "2026-11-29T13:02:05Z")).toBe("2m 05s");
  });
});

describe("mergePages", () => {
  it("appends a new page in order", () => {
    const merged = mergePages([run(5), run(4)], [run(3), run(2)]);
    expect(merged.map((r) => r.id)).toEqual([5, 4, 3, 2]);
  });

  it("starts from an empty list", () => {
    expect(mergePages([], [run(2), run(1)]).map((r) => r.id)).toEqual([2, 1]);
  });

  it("skips runs that are already shown", () => {
    const merged = mergePages([run(5), run(4)], [run(4), run(3)]);
    expect(merged.map((r) => r.id)).toEqual([5, 4, 3]);
  });

  it("does not change the input arrays", () => {
    const existing = [run(2)];
    mergePages(existing, [run(1)]);
    expect(existing).toHaveLength(1);
  });

  it("walks every run once across several pages", () => {
    const pages = [[run(6), run(5)], [run(4), run(3)], [run(2), run(1)]];
    const all = pages.reduce(mergePages, [] as RunSummary[]);
    expect(all.map((r) => r.id)).toEqual([6, 5, 4, 3, 2, 1]);
  });
});

describe("prettyJson", () => {
  it("indents objects", () => {
    expect(prettyJson({ a: 1 })).toBe('{\n  "a": 1\n}');
  });

  it("handles null and undefined", () => {
    expect(prettyJson(null)).toBe("null");
    expect(prettyJson(undefined)).toBe("null");
  });

  it("shows plain text as a JSON string", () => {
    expect(prettyJson("hello")).toBe('"hello"');
  });

  it("does not throw on circular data", () => {
    const loop: Record<string, unknown> = {};
    loop.self = loop;
    expect(() => prettyJson(loop)).not.toThrow();
  });
});
