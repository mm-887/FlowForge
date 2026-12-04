import { describe, expect, it } from "vitest";
import { isFinished, runSummary, statusClass, stepStatusById } from "./runStatus";
import type { RunDetail, Step, StepStatus } from "../api/types";

function step(node_id: string, status: StepStatus): Step {
  return {
    node_id,
    status,
    input: null,
    output: null,
    error: null,
    attempts: 1,
    started_at: "2026-11-29T13:23:46Z",
    finished_at: null,
  };
}

function makeRun(overrides: Partial<RunDetail> = {}): RunDetail {
  return {
    id: 1,
    workflow_id: 1,
    status: "running",
    error: null,
    triggered_by: "manual",
    created_at: "2026-11-29T13:23:46Z",
    started_at: null,
    finished_at: null,
    user_id: "dev-user",
    snapshot: {},
    steps: [],
    ...overrides,
  };
}

describe("stepStatusById", () => {
  it("is empty when there is no run", () => {
    expect(stepStatusById(null).size).toBe(0);
  });

  it("is empty for a run with no steps yet", () => {
    expect(stepStatusById(makeRun()).size).toBe(0);
  });

  it("maps node ids to their status", () => {
    const run = makeRun({ steps: [step("n1", "success"), step("n2", "running")] });
    const map = stepStatusById(run);
    expect(map.get("n1")).toBe("success");
    expect(map.get("n2")).toBe("running");
  });

  it("leaves out nodes that have no step row yet", () => {
    const run = makeRun({ steps: [step("n1", "success")] });
    expect(stepStatusById(run).has("n2")).toBe(false);
  });

  it("lets a later row for the same node win", () => {
    const run = makeRun({ steps: [step("n1", "running"), step("n1", "success")] });
    expect(stepStatusById(run).get("n1")).toBe("success");
  });
});

describe("statusClass", () => {
  it("is empty (neutral) when there is no step", () => {
    expect(statusClass(undefined)).toBe("");
  });

  it.each(["running", "success", "failed", "skipped", "cancelled"] as const)(
    "gives node--%s",
    (status) => {
      expect(statusClass(status)).toBe(`node--${status}`);
    },
  );
});

describe("isFinished", () => {
  it("is true for success and failed", () => {
    expect(isFinished("success")).toBe(true);
    expect(isFinished("failed")).toBe(true);
  });

  it("is false while the run can still change", () => {
    expect(isFinished("pending")).toBe(false);
    expect(isFinished("running")).toBe(false);
  });
});

describe("runSummary", () => {
  it("is empty when no run is shown", () => {
    expect(runSummary(null)).toBe("");
  });

  it("describes each status", () => {
    expect(runSummary(makeRun({ status: "pending" }))).toBe("Starting…");
    expect(runSummary(makeRun({ status: "running" }))).toBe("Running…");
    expect(runSummary(makeRun({ status: "success" }))).toBe("Run succeeded");
  });

  it("includes the error of a failed run", () => {
    const run = makeRun({ status: "failed", error: "n2: GET https://x failed with status 404" });
    expect(runSummary(run)).toBe("Run failed: n2: GET https://x failed with status 404");
  });

  it("copes with a failed run that has no error text", () => {
    expect(runSummary(makeRun({ status: "failed", error: null }))).toBe("Run failed");
  });

  it("shows the server-restart message", () => {
    expect(runSummary(makeRun({ status: "failed", error: "interrupted" }))).toBe(
      "Run failed: interrupted",
    );
  });
});
