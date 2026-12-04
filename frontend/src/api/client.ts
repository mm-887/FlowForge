import type {
  RunDetail,
  RunPage,
  RunStartResult,
  SaveResult,
  WorkflowDetail,
  WorkflowSummary,
} from "./types";

export class ApiError extends Error {
  status: number;
  messages: string[];

  constructor(status: number, messages: string[]) {
    super(messages[0] ?? "Request failed");
    this.status = status;
    this.messages = messages;
  }
}

function messagesFromDetail(detail: unknown): string[] {
  if (typeof detail === "string") {
    return [detail]; // 404 / 409
  }

  if (Array.isArray(detail)) {
    return detail.map((d) => {
      if (typeof d?.msg === "string") {
        const where = Array.isArray(d.loc) ? `${d.loc.join(".")}: ` : "";
        return where + d.msg;
      }
      if (typeof d === "string") {
        return d;
      }
      return JSON.stringify(d);
    });
  }

  if (typeof detail === "object" && detail !== null && "errors" in detail) {
    if (Array.isArray(detail.errors)) {
      return detail.errors.map((e) => String(e));
    }
  }

  return ["Request failed"];
}

// Where the session token comes from. The auth layer (Clerk) installs a getter
// once it is ready; until then, and in tests, requests go out without a token.
// The client stays free of any Clerk import, so it can be tested on its own.
type TokenGetter = () => Promise<string | null>;
let tokenGetter: TokenGetter | null = null;

export function setTokenGetter(getter: TokenGetter | null) {
  tokenGetter = getter;
}

/** The current token, or null. A failing getter means "no token", never a crash. */
async function currentToken(): Promise<string | null> {
  if (tokenGetter === null) return null;
  try {
    return await tokenGetter();
  } catch {
    return null;
  }
}

async function request<T>(path: string, options?: RequestInit): Promise<T> {
  const token = await currentToken();
  if (token !== null) {
    const headers = new Headers(options?.headers);
    headers.set("Authorization", `Bearer ${token}`);
    options = { ...options, headers };
  }

  let res: Response;
  try {
    res = await fetch(path, options);
  } catch {
    throw new ApiError(0, ["Network error"]);
  }
  const text = await res.text();
  let body: unknown;
  try {
    body = JSON.parse(text);
  } catch {
    body = null;
  }

  if (!res.ok) {
    let detail: unknown = null;
    if (typeof body === "object" && body !== null && "detail" in body) {
      detail = body.detail;
    }
    throw new ApiError(res.status, messagesFromDetail(detail));
  }

  return body as T;
}

export function listWorkflows() {
  return request<WorkflowSummary[]>("/api/workflows");
}

export function getWorkflow(id: number) {
  return request<WorkflowDetail>(`/api/workflows/${id}`);
}

export function createWorkflow(graph: unknown) {
  return request<SaveResult>("/api/workflows", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(graph),
  });
}

export function updateWorkflow(id: number, graph: unknown) {
  return request<SaveResult>(`/api/workflows/${id}`, {
    method: "PUT",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(graph),
  });
}

export function startRun(id: number) {
  return request<RunStartResult>(`/api/workflows/${id}/run`, {
    method: "POST",
  });
}

export function getRun(id: number) {
  return request<RunDetail>(`/api/runs/${id}`);
}

export function listRuns(
  params: { workflowId?: number; limit?: number; before?: number } = {},
) {
  const query = new URLSearchParams();
  if (params.workflowId !== undefined) {
    query.set("workflow_id", String(params.workflowId));
  }
  if (params.limit !== undefined) {
    query.set("limit", String(params.limit));
  }
  if (params.before !== undefined) {
    query.set("before", String(params.before));
  }
  const qs = query.toString();
  return request<RunPage>(qs ? `/api/runs?${qs}` : "/api/runs");
}
