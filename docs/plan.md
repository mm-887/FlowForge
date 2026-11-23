# FlowForge plan: basic-features milestone

Scope: the basic features in [problem-statement.md](problem-statement.md). The Agent node and LangGraph come next, so nothing here may block them.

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
- **Retry:** follows each node's `retry` setting, with exponential backoff (`delay * 2^attempt`).
  - Retried: network errors, timeouts and 5xx responses.
  - Not retried: 4xx responses, Condition errors and template errors.
- **Async only:** use `httpx.AsyncClient` with a timeout and `asyncio.sleep`; never `requests` or `time.sleep`. Each run also has an overall time limit.
- **Running a workflow:** `POST /workflows/{id}/run` creates the run row, starts a background asyncio task and returns the `run_id` at once.
- **Live status:** the UI follows the run over SSE, or polls `GET /runs/{id}`.
- **Startup:** any run still marked `running` is changed to `failed` with the error "interrupted".
- **Schedules:** APScheduler runs inside the app.
  - Editing or disabling a workflow reschedules or removes its job.
  - Only one scheduler may run, so be careful with `--reload` and with multiple workers.
  - If the previous run of the same workflow is still going when the next one fires, the new run is skipped.

## 5. Data model (SQLite + SQLAlchemy)

| Table       | Fields                                                                                                                                                                                                               |
| ----------- | -------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `users`     | id, email, password_hash, created_at                                                                                                                                                                                 |
| `workflows` | id, user_id, name, graph_json, valid, enabled, version, updated_at                                                                                                                                                   |
| `runs`      | id, workflow_id, graph_snapshot, triggered_by (`manual` / `schedule` / `webhook`), status (`queued` / `running` / `success` / `failed`), started_at, ended_at, error                                                 |
| `steps_run` | id, run_id, node_id, node_type, status, attempts, input (config after placeholders were filled in, with secrets removed), output (a valid shortened version plus a `truncated` flag), error, started_at, duration_ms |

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
2. Where do credentials live? One option is a per-user credentials table that config refers to by id. Whichever is chosen, it also decides what `"to": "default"` in Send Message means and how secrets are kept out of run snapshots and `steps_run.input`.

Known and accepted for now:

- A retried Notify can send its message twice.
- The HTTP node can reach internal addresses (SSRF), which is low priority until deployment.

## 8. Build order

1. Pydantic models and the validator (Kahn's algorithm).
2. The executor loop with fake handlers, tested against the graphs below.
3. The real handlers: HTTP, Condition and Notify, plus a mock LLM provider.
4. The `runs` and `steps_run` tables, writing rows as each step starts.
5. API endpoints and background runs, then canvas colouring and the history page.

## 9. Test graphs

- Linear graph: every step ends in `success`.
- Condition: the true branch runs and the false branch is `skipped`, then the reverse.
- Two Condition branches that merge into one node: that node runs once and the run doesn't hang.
- HTTP endpoint that returns 500: retries happen, the node ends `failed`, and the nodes after it are `cancelled`.
- A cycle, an orphan node and a placeholder pointing at a node that doesn't exist: validation rejects each one.
- Restarting the server during a run: the run becomes `failed` with the error "interrupted".
