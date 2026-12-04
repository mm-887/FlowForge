import type { RunDetail, RunStatus, StepStatus } from "../api/types";

/*
 * Pure helpers that turn a run (from GET /api/runs/{id}) into what the editor
 * shows: a colour class per node and a one-line summary for the toolbar.
 * Colours are plain CSS classes (editor.css), so changing the palette never
 * touches this file.
 */

/**
 * The newest step status of every node that has a step row yet. A node
 * without a row has not started, and is simply absent from the map. If a node
 * ever has two rows, the later one wins.
 */
export function stepStatusById(run: RunDetail | null): Map<string, StepStatus> {
  const byId = new Map<string, StepStatus>();
  for (const step of run?.steps ?? []) {
    byId.set(step.node_id, step.status);
  }
  return byId;
}

export function statusClass(status: StepStatus | undefined): string {
  return status === undefined ? "" : `node--${status}`;
}

export function isFinished(status: RunStatus): boolean {
  return status === "success" || status === "failed";
}

/** One line for the toolbar. Empty when no run is being shown. */
export function runSummary(run: RunDetail | null): string {
  if (run === null) return "";
  switch (run.status) {
    case "pending":
      return "Starting…";
    case "running":
      return "Running…";
    case "success":
      return "Run succeeded";
    case "failed":
      return run.error ? `Run failed: ${run.error}` : "Run failed";
  }
}
