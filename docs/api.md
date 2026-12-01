# FlowForge API

The contract between the canvas and the backend. `tests/test_api.py` checks every rule on this page; if the two ever disagree, the tests are right and this page needs fixing.

- Base path: everything lives under `/api`. In development, Vite proxies `/api` to uvicorn on `:8000`.
- Interactive docs: `http://127.0.0.1:8000/docs` while the server runs.
- Auth: none yet. Every request acts as `dev-user` (`get_current_user` in `app/deps.py`). Real auth replaces that one function.

## Conventions

| Rule | Detail |
|---|---|
| Ownership | A workflow or run that belongs to someone else answers **404**, the same as one that doesn't exist. The API never confirms that someone else's id exists. |
| Times | Every datetime is an ISO-8601 UTC string ending in `Z`, such as `"2026-11-29T13:23:46.657066Z"`, or `null`. Parse it with `new Date(s)`. |
| Ids | Integers. A non-numeric id in a path answers 422. |
| Ordering | Lists are newest first (highest id first). |

### Two kinds of 422

The client has to tell these apart:

```jsonc
// 1. FastAPI rejected the request itself (bad query param, non-numeric id, body not an object)
{ "detail": [ { "type": "...", "loc": ["query", "limit"], "msg": "Input should be greater than or equal to 1", "input": "0" } ] }

// 2. POST /api/workflows/{id}/run: the saved graph is invalid
{ "detail": { "errors": ["workflow must have exactly one root trigger node, found none"] } }
```

`detail` is a list in case 1 and an object with `errors` in case 2. Other errors (404, 409) have a plain string `detail`, such as `"Workflow not found"`.

## Types

TypeScript-style, matching the JSON exactly.

```ts
type WorkflowSummary = {          // list item
  id: number;
  name: string;
  valid: boolean;
  updated_at: string | null;
};

type SaveResult = WorkflowSummary & {   // POST and PUT response
  errors: string[];               // [] when valid
};

type WorkflowDetail = SaveResult & {    // GET by id
  graph: object;                  // exactly the body that was saved, extra keys included
};

type RunStatus  = "pending" | "running" | "success" | "failed";
type StepStatus = "running" | "success" | "failed" | "skipped" | "cancelled";

type RunSummary = {               // run list item
  id: number;
  workflow_id: number | null;
  status: RunStatus;
  error: string | null;           // "n2: GET ... failed with status 404", or "interrupted"
  triggered_by: string;           // "manual" for now
  created_at: string;
  started_at: string | null;
  finished_at: string | null;
};

type Step = {
  node_id: string;
  status: StepStatus;
  input: object | null;           // config after placeholders were filled in; null if resolving failed
  output: unknown;                // handler output: JSON, text, or null
  error: string | null;
  attempts: number;               // 0 = the handler never ran (e.g. a placeholder failed)
  started_at: string;
  finished_at: string | null;     // null while running
};

type RunDetail = RunSummary & {
  user_id: string;
  snapshot: object;               // the parsed graph as it was when the run started
  steps: Step[];                  // in the order they were written
};
```

## Endpoints

### Workflows

| Method and path | Body | Success | Errors |
|---|---|---|---|
| `POST /api/workflows` | any JSON object (the graph) | **201** `SaveResult` | 422 if the body isn't an object |
| `GET /api/workflows` | none | **200** `WorkflowSummary[]` | none |
| `GET /api/workflows/{id}` | none | **200** `WorkflowDetail` | 404 |
| `PUT /api/workflows/{id}` | any JSON object | **200** `SaveResult`, same id | 404, 422 if the body isn't an object |

**Saving always succeeds.** A half-built or broken graph is stored with `valid: false` and its `errors`, so the user never loses work. Errors are plain strings and come in two kinds:

- Shape problems from Pydantic, prefixed with the field path:
  `"nodes.0.schedule_trigger.config.time: String should match pattern ..."`
- Graph problems from the validator:
  `"cycle involves: n2, n3"`, `"edge n2-ghost target id: ghost not found"`

The `name` is `graph.name` when that's a non-empty string, otherwise `"Untitled"`. PUT replaces the graph, name, `valid`, `errors` and `updated_at`. `created_at` never changes.

### Runs

| Method and path | Success | Errors |
|---|---|---|
| `POST /api/workflows/{id}/run` (no body) | **202** `{ "run_id": number }` | 404, 422 (`{detail: {errors}}`), 409 |
| `GET /api/runs/{id}` | **200** `RunDetail` | 404 |
| `GET /api/runs?workflow_id=&limit=&before=` | **200** `{ items: RunSummary[], next_before: number \| null }` | 422 for a bad `limit` or `before` |

**Starting a run** checks in this order, and a rejected request creates no run:

1. **404**: the workflow is missing or not yours.
2. **422**: the stored graph is validated again now, because the saved `valid` flag can be stale.
3. **409** `"Workflow is already running"`: this workflow already has a `pending` or `running` run (for example, a double click).
4. **202**: the run row is created as `pending` and executed in the background after the response is sent.

**Run list parameters:**

| Param | Default | Meaning |
|---|---|---|
| `limit` | 20 | page size, 1 to 100 |
| `before` | none | only runs with `id < before` |
| `workflow_id` | none | only runs of that workflow |

`next_before` is the id of the last item when more runs exist; pass it as `before` to get the next page. It is `null` on the last page, including a last page that is exactly full. This is keyset paging, so new runs arriving while someone pages don't shift or repeat rows.

## Following a run (polling)

1. `POST /api/workflows/{id}/run` returns `run_id`.
2. Poll `GET /api/runs/{run_id}` every 0.5 to 1 s.
3. Stop when `status` is `success` or `failed`.

`pending` usually lasts only milliseconds. Progress shows up in `steps`: a row appears with `running` when a step starts and is updated when it ends. Measured live, a 12-node chain showed `running(1) → running(2) → … → success(12)` across polls.

**Canvas colours by step status:**

| Step state | Colour |
|---|---|
| no row yet | neutral |
| `running` | pulsing |
| `success` | green |
| `failed` | red |
| `skipped` (its branch wasn't taken) | grey |
| `cancelled` (an earlier node failed) | striped grey |

`run.error` starts with the failing node's id (`"n2: …"`), so the UI can highlight that node. A run that was cut off by a server restart ends `failed` with the error `"interrupted"`.

## Workflow JSON (request body)

```jsonc
{
  "version": 1,
  "name": "Rain alert",
  "nodes": [
    { "id": "n1", "type": "schedule_trigger", "position": { "x": 100, "y": 200 },
      "config": { "time": "08:00", "timezone": "Asia/Kolkata", "repeat": "daily" } },
    { "id": "n2", "type": "http_request", "position": { "x": 300, "y": 200 },
      "config": { "method": "GET", "url": "https://...", "retry": { "max_attempts": 3, "delay_sec": 2 } } },
    { "id": "n3", "type": "condition", "position": { "x": 500, "y": 200 },
      "config": { "left": "{{n2.output.daily.precipitation_probability_max.0}}", "operator": "greater_than", "right": 50 } },
    { "id": "n4", "type": "send_message", "position": { "x": 700, "y": 150 },
      "config": { "to": "default", "message": "Rain chance is {{n2.output.daily.precipitation_probability_max.0}}%" } }
  ],
  "edges": [
    { "id": "e1", "source": "n1", "target": "n2" },
    { "id": "e2", "source": "n2", "target": "n3" },
    { "id": "e3", "source": "n3", "target": "n4", "sourceHandle": "true" }
  ]
}
```

**Node configs.** Unknown keys are errors, not ignored.

| `type` | `config` fields |
|---|---|
| `schedule_trigger` | `time` (`"HH:MM"`, 24 h), `timezone`, `repeat`: `once` / `daily` / `weekly` |
| `http_request` | `url`, `method` (default `GET`), `retry`: `{max_attempts: 1..10, delay_sec ≥ 0}` (default 1 attempt) |
| `condition` | `left`, `operator`: `equals` / `not_equals` / `greater_than` / `less_than` / `contains`, `right` |
| `send_message` | `to`, `message` |
| `agent` | `prompt` (non-empty), `system_prompt` (optional), `retry` |

**Edges:**
- An edge leaving a Condition needs `sourceHandle` `"true"` or `"false"`.
- Every other edge has no `sourceHandle`. React Flow sends `sourceHandle: null` for plain edges; drop that key before saving.
- Strip React Flow's UI-only keys (`selected`, `dragging`, `measured`, `width`, `height`, …) before saving. The models reject unknown keys, so leftovers make the workflow invalid rather than crashing anything.

**Placeholders.** `{{nX.output.path.to.value}}` reads an earlier node's output.
- List items use numeric segments: `{{n4.output.0.name}}`.
- A field that is only a placeholder keeps the value's type, so a number stays a number for `greater_than`.
- A placeholder inside other text is inserted as a string.
- A path that doesn't exist fails the step with `"{{n2.output.owner.login}}: no key 'owner'"`, and it is never retried.

**Outputs by node type:**

| Node | Output |
|---|---|
| Trigger | `{"ok": true}` |
| HTTP | parsed JSON, or the body as text for other content types |
| Condition | `{"result": bool}`, and it follows the matching handle |
| Send Message | `{"to", "message"}` (a stub for now) |
| Agent | `{"text"}` (from the mock LLM in development) |
