import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import {
  ApiError,
  createWorkflow,
  getRun,
  getWorkflow,
  listRuns,
  listWorkflows,
  setTokenGetter,
  startRun,
  updateWorkflow,
} from "./client";

// fetch is replaced by a mock for every test: nothing here touches the network.
const fetchMock = vi.fn();

beforeEach(() => {
  fetchMock.mockReset();
  vi.stubGlobal("fetch", fetchMock);
});

afterEach(() => {
  vi.unstubAllGlobals();
});

function reply(status: number, body: unknown) {
  const text = typeof body === "string" ? body : JSON.stringify(body);
  fetchMock.mockResolvedValueOnce(new Response(text, { status }));
}

async function failure(promise: Promise<unknown>): Promise<ApiError> {
  try {
    await promise;
  } catch (e) {
    expect(e).toBeInstanceOf(ApiError);
    return e as ApiError;
  }
  throw new Error("expected the request to reject, but it resolved");
}

function lastCall() {
  const [path, options] = fetchMock.mock.calls[0];
  return { path: path as string, options: options as RequestInit | undefined };
}

describe("error handling", () => {
  it("turns a 404 string detail into one message", async () => {
    reply(404, { detail: "Workflow not found" });
    const err = await failure(getWorkflow(999999));
    expect(err.status).toBe(404);
    expect(err.messages).toEqual(["Workflow not found"]);
    expect(err.message).toBe("Workflow not found");
  });

  it("turns a 409 string detail into one message", async () => {
    reply(409, { detail: "Workflow is already running" });
    const err = await failure(startRun(1));
    expect(err.status).toBe(409);
    expect(err.messages).toEqual(["Workflow is already running"]);
  });

  it("formats FastAPI's own 422 (a list of objects) with the field path", async () => {
    reply(422, {
      detail: [
        {
          type: "greater_than_equal",
          loc: ["query", "limit"],
          msg: "Input should be greater than or equal to 1",
          input: "0",
        },
      ],
    });
    const err = await failure(listRuns({ limit: 0 }));
    expect(err.status).toBe(422);
    expect(err.messages).toEqual([
      "query.limit: Input should be greater than or equal to 1",
    ]);
  });

  it("never shows [object Object] for a list item without msg", async () => {
    reply(422, { detail: [{ something: "else" }, "plain text"] });
    const err = await failure(listRuns());
    expect(err.messages).toHaveLength(2);
    expect(err.messages.join(" ")).not.toContain("[object Object]");
    expect(err.messages[1]).toBe("plain text");
  });

  it("keeps the message when a list item has msg but no loc", async () => {
    reply(422, { detail: [{ msg: "Input should be a valid dictionary" }] });
    const err = await failure(createWorkflow([]));
    expect(err.messages).toEqual(["Input should be a valid dictionary"]);
  });

  it("returns every string of a run-start 422 ({ errors: [...] })", async () => {
    reply(422, {
      detail: {
        errors: [
          "workflow must have exactly one root trigger node, found none",
          "cycle involves: n2, n3",
        ],
      },
    });
    const err = await failure(startRun(1));
    expect(err.status).toBe(422);
    expect(err.messages).toEqual([
      "workflow must have exactly one root trigger node, found none",
      "cycle involves: n2, n3",
    ]);
  });

  it("falls back to a generic message when detail has an unknown shape", async () => {
    reply(422, { detail: { errors: "not a list" } });
    const err = await failure(startRun(1));
    expect(err.messages).toEqual(["Request failed"]);
  });

  it("gives an ApiError, not a SyntaxError, for an HTML error page", async () => {
    reply(502, "<html><body>Bad Gateway</body></html>");
    const err = await failure(listWorkflows());
    expect(err.status).toBe(502);
    expect(err.messages).toEqual(["Request failed"]);
  });

  it("handles an empty error body", async () => {
    reply(500, "");
    const err = await failure(getRun(1));
    expect(err.status).toBe(500);
    expect(err.messages).toEqual(["Request failed"]);
  });

  it("uses status 0 when fetch itself rejects (server unreachable)", async () => {
    fetchMock.mockRejectedValueOnce(new TypeError("Failed to fetch"));
    const err = await failure(listWorkflows());
    expect(err.status).toBe(0);
    expect(err.messages).toEqual(["Network error"]);
  });

  it("is a real Error with the first message as its message", () => {
    const err = new ApiError(422, ["first", "second"]);
    expect(err).toBeInstanceOf(Error);
    expect(err.message).toBe("first");
    expect(err.messages).toEqual(["first", "second"]);
  });

  it("has a default message when given no messages", () => {
    expect(new ApiError(500, []).message).toBe("Request failed");
  });
});

describe("requests", () => {
  it("listWorkflows: GET /api/workflows, returns the parsed body", async () => {
    const summaries = [
      { id: 2, name: "B", valid: true, updated_at: "2026-11-29T13:23:46Z" },
    ];
    reply(200, summaries);
    await expect(listWorkflows()).resolves.toEqual(summaries);
    expect(lastCall().path).toBe("/api/workflows");
    expect(lastCall().options?.method).toBeUndefined();
  });

  it("getWorkflow: GET /api/workflows/{id}", async () => {
    reply(200, { id: 7, graph: {} });
    await getWorkflow(7);
    expect(lastCall().path).toBe("/api/workflows/7");
  });

  it("createWorkflow: POSTs the graph as JSON", async () => {
    const graph = { version: 1, name: "Rain", nodes: [], edges: [] };
    reply(201, { id: 1, errors: [] });
    await createWorkflow(graph);
    const { path, options } = lastCall();
    expect(path).toBe("/api/workflows");
    expect(options?.method).toBe("POST");
    expect(options?.headers).toEqual({ "Content-Type": "application/json" });
    expect(JSON.parse(options?.body as string)).toEqual(graph);
  });

  it("updateWorkflow: PUTs the graph to /api/workflows/{id}", async () => {
    const graph = { name: "Edited" };
    reply(200, { id: 3, errors: [] });
    await updateWorkflow(3, graph);
    const { path, options } = lastCall();
    expect(path).toBe("/api/workflows/3");
    expect(options?.method).toBe("PUT");
    expect(JSON.parse(options?.body as string)).toEqual(graph);
  });

  it("startRun: POST /api/workflows/{id}/run with no body, accepts 202", async () => {
    reply(202, { run_id: 42 });
    await expect(startRun(5)).resolves.toEqual({ run_id: 42 });
    const { path, options } = lastCall();
    expect(path).toBe("/api/workflows/5/run");
    expect(options?.method).toBe("POST");
    expect(options?.body).toBeUndefined();
  });

  it("getRun: GET /api/runs/{id}", async () => {
    reply(200, { id: 9, status: "running", steps: [] });
    await expect(getRun(9)).resolves.toMatchObject({ id: 9, status: "running" });
    expect(lastCall().path).toBe("/api/runs/9");
  });
});

describe("listRuns query string", () => {
  beforeEach(() => {
    reply(200, { items: [], next_before: null });
  });

  it("sends no query string when there are no params", async () => {
    await listRuns();
    expect(lastCall().path).toBe("/api/runs");
  });

  it("sends no query string for an empty params object", async () => {
    await listRuns({});
    expect(lastCall().path).toBe("/api/runs");
  });

  it("sends only `before` when only before is given", async () => {
    await listRuns({ before: 5 });
    expect(lastCall().path).toBe("/api/runs?before=5");
  });

  it("maps workflowId to workflow_id", async () => {
    await listRuns({ workflowId: 3 });
    expect(lastCall().path).toBe("/api/runs?workflow_id=3");
  });

  it("keeps a value of 0 instead of dropping it", async () => {
    await listRuns({ before: 0 });
    expect(lastCall().path).toBe("/api/runs?before=0");
  });

  it("sends all three params together", async () => {
    await listRuns({ workflowId: 3, limit: 4, before: 10 });
    const url = new URL(lastCall().path, "http://x");
    expect(url.pathname).toBe("/api/runs");
    expect(Object.fromEntries(url.searchParams)).toEqual({
      workflow_id: "3",
      limit: "4",
      before: "10",
    });
  });

  it("never sends the text 'undefined'", async () => {
    await listRuns({ workflowId: undefined, limit: 20 });
    expect(lastCall().path).toBe("/api/runs?limit=20");
  });
});

describe("session token", () => {
  afterEach(() => {
    setTokenGetter(null); // the getter is module state: never leak it into other tests
  });

  function sentHeaders(): Headers {
    return new Headers(lastCall().options?.headers);
  }

  it("sends no Authorization header when no getter is installed", async () => {
    reply(200, []);
    await listWorkflows();
    expect(sentHeaders().has("Authorization")).toBe(false);
  });

  it("sends the token as a Bearer header", async () => {
    setTokenGetter(async () => "abc.def.ghi");
    reply(200, []);
    await listWorkflows();
    expect(sentHeaders().get("Authorization")).toBe("Bearer abc.def.ghi");
  });

  it("asks for a fresh token on every request", async () => {
    const getter = vi.fn().mockResolvedValueOnce("first").mockResolvedValueOnce("second");
    setTokenGetter(getter);
    reply(200, []);
    reply(200, []);
    await listWorkflows();
    await listWorkflows();
    expect(getter).toHaveBeenCalledTimes(2);
    expect(new Headers(fetchMock.mock.calls[1][1]?.headers).get("Authorization")).toBe("Bearer second");
  });

  it("sends no header when the getter returns null (signed out)", async () => {
    setTokenGetter(async () => null);
    reply(200, []);
    await listWorkflows();
    expect(sentHeaders().has("Authorization")).toBe(false);
  });

  it("still sends the request when the getter throws", async () => {
    setTokenGetter(async () => {
      throw new Error("clerk not ready");
    });
    reply(200, []);
    await expect(listWorkflows()).resolves.toEqual([]);
    expect(sentHeaders().has("Authorization")).toBe(false);
  });

  it("keeps the other headers when adding the token", async () => {
    setTokenGetter(async () => "tok");
    reply(201, { id: 1, name: "w", valid: true, errors: [], updated_at: "" });
    await createWorkflow({ name: "w" });
    const headers = sentHeaders();
    expect(headers.get("Content-Type")).toBe("application/json");
    expect(headers.get("Authorization")).toBe("Bearer tok");
    expect(lastCall().options?.method).toBe("POST");
  });

  it("reports a 401 from the server as an ApiError", async () => {
    reply(401, { detail: "Not signed in" });
    const error = await failure(listWorkflows());
    expect(error.status).toBe(401);
    expect(error.messages).toEqual(["Not signed in"]);
  });
});
