# FlowForge plan: basic-features milestone

Scope: the basic features in [problem-statement.md](problem-statement.md). The Agent node and LangGraph come next, so nothing here may block them.

## Status (updated 2026-11-29)

- **Backend: done.** Build order steps 1–4 and 5a (§8). 315 tests pass, and a live run against real public APIs covered 28 scenarios, from a 1-node graph to a 12-node chain, plus intentional failures.
- **Frontend: next.** Build order step 5b.
- The API contract the frontend builds on is in [api.md](api.md).
- Parts of this plan that are deliberately left for later are marked _later_ below.

## 1. UI

- **Sidebar with 5 blocks:** Schedule Trigger, HTTP Request, Condition, Send Message (Notify), and Agent. The Agent block is visible but disabled for now.
- **Canvas:** React Flow (`@xyflow/react`). Each block is a node and each connection is an edge.
  - The Condition node has two output handles, with ids `true` and `false`.
  - React Flow gives edges from nodes without named handles `sourceHandle: null`. Convert that to "no handle" before validating.
- **Monitoring on the canvas:** blocks are coloured by step status during a run and after it (see §4).
- **History page:** a paginated list of runs. Clicking a run shows its steps.
- **Run now** button. It works on scheduled workflows too.

## 2. Workflow JSON

```jsonc
{
  "version": 1,                 // the schema will change when the Agent node arrives
  "name": "Rain alert",
  "nodes": [
    { "id": "n1", "type": "schedule_trigger", "position": {...},
      "config": { "time": "08:00", "timezone": "Asia/Kolkata", "repeat": "daily" } },
    { "id": "n2", "type": "http_request", "position": {...},
      "config": { "method": "GET", "url": "...", "retry": { "max_attempts": 3, "delay_sec": 2 } } },
    { "id": "n3", "type": "condition", "position": {...},
      "config": { "left": "{{n2.output.daily.precipitation_probability_max.0}}",
                  "operator": "greater_than", "right": 50 } },
    { "id": "n4", "type": "send_message", ... },
    { "id": "n5", "type": "send_message", ... }
  ],
  "edges": [
    { "id": "e1", "source": "n1", "target": "n2" },
    { "id": "e2", "source": "n2", "target": "n3" },
    { "id": "e3", "source": "n3", "target": "n4", "sourceHandle": "true" },
    { "id": "e4", "source": "n3", "target": "n5", "sourceHandle": "false" }
  ]
}
```

- Each node type has its own Pydantic model for `config`, combined in a union keyed on `type` (a discriminated union).
- Node ids and edge ids must be unique.

## 3. Validation

**Policy:** saving always succeeds and stores a `valid` flag along with the list of errors. Running a workflow or enabling its schedule requires `valid`. Every run validates again, because the API can be called without the UI.

Checks:

1. There is exactly one trigger node, and it has no incoming edges.
2. Every node is reachable from the trigger, so there are no orphan nodes.
3. Every edge's `source` and `target` exist.
4. Edges leaving a Condition have `sourceHandle` `true` or `false`; edges leaving any other node have no handle.
5. There are no cycles. This uses Kahn's algorithm, the same ordering code the executor uses.
6. Every `{{nX...}}` placeholder refers to an **ancestor** of the node it appears in.
7. Every node's config passes its Pydantic model.

## 4. Executor

- **Readiness:** each node keeps a count of parents that are not yet resolved. A parent is resolved when its status is `success` or `skipped`. When the count reaches zero:
  - The node runs if at least one parent succeeded.
  - The node is `skipped` if every parent was skipped.
- **Routing:** a handler returns `(output, chosen_handle | None)`.
  - `None` means every outgoing edge is followed.
  - Otherwise, only edges whose `sourceHandle` matches are followed. Every other outgoing edge sends a skip to its target.
  - The executor never checks for `type == "condition"`.
- **Context:** one dictionary per run, starting as `{"trigger": {fire_time, ...}}`. After each node, the executor stores `context[node_id] = output`. Handlers never change the context themselves.
- **Handler interface:** `async def run(config, context, runtime) -> (output, handle)`, found through a lookup table that maps each type to its handler (`{"http_request": run_http, ...}`). The `runtime` object carries the run id, an event emitter and a cancellation flag.
- **Placeholders:**
  - A field that is only a placeholder gets the raw value with its type kept.
  - A placeholder inside other text is inserted as a string.
  - A path that doesn't exist fails the step.
- **Failure:** each node runs inside try/except. Once retries are used up, the node is marked `failed`, the run stops, and every node not yet run is marked `cancelled`.
- **Retry:** follows each node's `retry` setting, with exponential backoff (`delay * 2^(attempt-1)`).
  - Retried: network errors, timeouts and 5xx responses.
  - Not retried: 4xx responses, Condition errors and template errors.
  - **Known gap:** template errors are never retried, as planned. But a node with a `retry` block currently retries _every_ handler error, 4xx responses included. Fix this when the HTTP error policy (§7.1) is revisited.
- **Async only:** use `httpx.AsyncClient` with a timeout (10 s now) and `asyncio.sleep`; never `requests` or `time.sleep`. _Later:_ an overall time limit per run.
- **Running a workflow:** `POST /api/workflows/{id}/run` creates the run row as `pending` and returns `run_id` at once (202).
  - **Now:** the run executes through FastAPI `BackgroundTasks`, behind the `run_in_background` wrapper. It depends only on the engine and the run id, so it can move to a queue later.
  - _Later:_ switch to `asyncio.create_task` with a registry of running tasks, when cancellation, the per-run time limit and a Stop button arrive.
  - A run that is already `pending` or `running` blocks a new one with 409.
- **Run errors:** `runs.error` is `"{node_id}: {message}"` from the first failed node, which the UI uses to highlight it. If the wrapper itself crashes, the run is failed with `"{ExceptionType}: {message}"`.
- **Live status:** the UI polls `GET /api/runs/{id}` every 0.5–1 s. _Later:_ SSE, if polling proves too slow.
- **Startup:** any run still marked `pending` **or** `running` is changed to `failed` with the error "interrupted", and its steps stuck in `running` are failed too.
- **Schedules** _(later)_: APScheduler runs inside the app. For now every run is manual, including on scheduled workflows.
  - Editing or disabling a workflow reschedules or removes its job.
  - Only one scheduler may run, so be careful with `--reload` and with multiple workers.
  - If the previous run of the same workflow is still going when the next one fires, the new run is skipped.

## 5. Data model (SQLite + SQLAlchemy)

What exists now (`app/db.py`):

| Table       | Fields |
| ----------- | ------ |
| `workflows` | id, user_id, name, graph (JSON, stored exactly as sent), valid, errors (JSON list), created_at, updated_at |
| `runs`      | id, workflow_id, user_id, status (`pending` / `running` / `success` / `failed`), snapshot (JSON), triggered_by (default `manual`), error, created_at, started_at, finished_at |
| `steps_run` | id, run_id, node_id, status, attempts, input (config after placeholders were filled in), output, error, started_at, finished_at |

_Later_, from the original design:

- a `users` table (email, password_hash), once real auth replaces `DEV_USER`
- `workflows.enabled` and `workflows.version`, with the scheduler
- `steps_run.node_type`, and `duration_ms` (derivable from the two times)
- secrets removed from `input`, and `output` shortened with a `truncated` flag
- Alembic migrations. Until then, `create_all` never alters an existing table, so delete `flowforge.db` after a model change.

- **Step statuses:**

  | Status      | Canvas colour | Meaning                  |
  | ----------- | ------------- | ------------------------ |
  | `pending`   | —             | not started              |
  | `running`   | —             | in progress              |
  | `success`   | green         | finished                 |
  | `failed`    | red           | failed after all retries |
  | `skipped`   | grey          | its branch wasn't taken  |
  | `cancelled` | striped grey  | an earlier block failed  |

- A step row is written when the step **starts** and updated when it ends.
- Every endpoint checks that the workflow, run or step belongs to the current user.

## 6. Room for Agent and LangGraph

- This milestone uses a queue executor you write yourself. LangGraph comes later.
- The handler interface (§4) is the part that stays fixed. Handlers are async, return their output and the handle they chose, and take the runtime object.
  - The returned handle maps onto LangGraph's `add_conditional_edges`.
  - The `{node_id: output}` context maps onto LangGraph state. Branches running at the same time never write the same key.
- The join rule in §4 matches LangGraph's deferred nodes.
- An agent's reasoning and tool loop runs _inside_ its node, so rejecting loops in the workflow doesn't block agents.
- The LLM sits behind a provider interface. Development uses a mock; real Gemini calls only when explicitly enabled.

## 7. Open decisions

1. Is an HTTP non-2xx response a failure, or a per-node "fail on error status" setting?
   **Decided for now:** any non-2xx response fails the node, and the node's `retry` setting applies. A per-node setting can come later. See the retry gap in §4.
2. Where do credentials live? One option is a per-user credentials table that config refers to by id. Whichever is chosen, it also decides what `"to": "default"` in Send Message means and how secrets are kept out of run snapshots and `steps_run.input`.
   **Also affects error text:** HTTP errors include the full URL (`"n2: GET https://... failed with status 404"`), so a key passed in a query string would be stored in `runs.error` and `steps_run.error` and shown in the UI. The credentials design has to cover error messages too.

Known and accepted for now:

- A retried Notify can send its message twice.
- The HTTP node can reach internal addresses (SSRF), which is low priority until deployment.
- A timeout's error text is `ReadTimeout('')`, because httpx timeouts have an empty message. A readable "timed out after 10 s" belongs in `run_http_request`.
- The 409 check and the run creation aren't atomic, so two requests arriving at the same instant could both start a run. Fine for one user; a lock or a database constraint closes it later.
- Polling costs about 200 ms per request under load, because every step write commits to SQLite. Fine at this scale.

## 8. Build order

1. ✅ Pydantic models and the validator (Kahn's algorithm).
2. ✅ The executor loop with fake handlers, tested against the graphs below.
3. ✅ The real handlers: HTTP, Condition and Notify, plus a mock LLM provider.
4. ✅ The `runs` and `steps_run` tables, writing rows as each step starts.
5. API and UI:
   - **5a ✅** API endpoints and background runs (contract in [api.md](api.md)).
   - **5b, next:** the frontend, one piece at a time:

| # | Piece | Done when |
|---|---|---|
| F0 | Install `@xyflow/react` and `react-router`; add the Vite `/api` proxy | the dev server reaches `/api/workflows` |
| F1 | API client and TypeScript types from [api.md](api.md) | `tsc -b` passes |
| F2 | `toWorkflow` / `fromWorkflow`: canvas ↔ JSON, strip React Flow keys, `sourceHandle: null` → no key | unit tests pass (Vitest, to be added) |
| F3 | Editor page: sidebar with 5 blocks (Agent disabled), a config panel per node, save and load, `errors` shown | a saved graph reloads identically |
| F4 | Run button, polling, step colours (§5) | the 12-node chain colours node by node |
| F5 | History page: paged list with `next_before`, run detail with steps | paging walks every run once |

**Next milestone** (gets its own plan): the Agent node and LangGraph replacing the queue executor (§6), the real Gemini provider, credentials (§7.2), the scheduler, real auth behind `get_current_user`, cancellation with a Stop button, and Alembic.

## 9. Test graphs

- Linear graph: every step ends in `success`.
- Condition: the true branch runs and the false branch is `skipped`, then the reverse.
- Two Condition branches that merge into one node: that node runs once and the run doesn't hang.
- HTTP endpoint that returns 500: retries happen, the node ends `failed`, and the nodes after it are `cancelled`.
- A cycle, an orphan node and a placeholder pointing at a node that doesn't exist: validation rejects each one.
- Restarting the server during a run: the run becomes `failed` with the error "interrupted".

All of the above are covered by the automated tests. These were also checked live against real public APIs on 2026-11-29, and they make good demo graphs for the frontend:

- Fan-out from the trigger to 4 HTTP nodes, then fan-in to one message: the message runs once, after all four.
- A list index in a placeholder (`{{n4.output.0.name}}`) and an HTML (non-JSON) response stored as text.
- A 12-node chain: polling shows each step land in turn.
- A 503 with `max_attempts: 3`: 3 attempts, then `failed`, then the next node is `cancelled`.
- A 10 s timeout, with a second Run click while it's going: 409.
- Repairing an invalid workflow with PUT: same id, then the run succeeds.
- Paging the history 4 at a time: every run once, newest first.
