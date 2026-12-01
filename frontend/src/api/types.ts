export type WorkflowSummary = {
  // list item
  id: number;
  name: string;
  valid: boolean;
  updated_at: string | null;
};

export type SaveResult = WorkflowSummary & {
  // POST and PUT response
  errors: string[]; // [] when valid
};

export type WorkflowDetail = SaveResult & {
  // GET by id
  graph: object; // exactly the body that was saved, extra keys included
};

export type RunStatus = "pending" | "running" | "success" | "failed";
export type StepStatus =
  | "running"
  | "success"
  | "failed"
  | "skipped"
  | "cancelled";

export type RunSummary = {
  // run list item
  id: number;
  workflow_id: number | null;
  status: RunStatus;
  error: string | null; // "n2: GET ... failed with status 404", or "interrupted"
  triggered_by: string; // "manual" for now
  created_at: string;
  started_at: string | null;
  finished_at: string | null;
};

export type Step = {
  node_id: string;
  status: StepStatus;
  input: object | null; // config after placeholders were filled in; null if resolving failed
  output: unknown; // handler output: JSON, text, or null
  error: string | null;
  attempts: number; // 0 = the handler never ran (e.g. a placeholder failed)
  started_at: string;
  finished_at: string | null; // null while running
};

export type RunDetail = RunSummary & {
  user_id: string;
  snapshot: object; // the parsed graph as it was when the run started
  steps: Step[]; // in the order they were written
};

export type RunPage = { items: RunSummary[]; next_before: number | null };
export type RunStartResult = { run_id: number };
