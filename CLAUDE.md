# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Project state

- **Backend: done for this milestone.** FastAPI app with the validator, the executor, real handlers, the SQLite run history, and the REST API under `/api`. 315 tests pass. The API contract is in `docs/api.md`.
- **Frontend: not started.** React 19 + TypeScript + Vite in `frontend/`, still the unmodified Vite template. All npm commands run from `frontend/`.

There is no API client and no Vite dev proxy yet. Connect the two halves with `server.proxy` for `/api` in `frontend/vite.config.ts`, not with CORS: Vite runs on :5173 and uvicorn on :8000 by default.

## Backend layout (`app/`)

| File | Role |
|---|---|
| `schemas.py` | Pydantic models: the workflow JSON, one config model per node type (discriminated union on `type`) |
| `validator.py` | Graph checks (one trigger, reachability, cycles via Kahn's algorithm, handles, placeholders); returns a list of error strings |
| `resolver.py` | Fills `{{nX.output.path}}` placeholders from the run context |
| `executor.py` | `run_workflow`: the queue executor, with readiness counts, routing by handle, retries with backoff, and `skipped`/`cancelled` propagation |
| `handlers.py` | One async handler per node type, `(config, context, runtime) -> (output, handle)` |
| `llm.py` | LLM provider interface; `MockLLM` is the default |
| `db.py` | SQLAlchemy models (`workflows`, `runs`, `steps_run`), `DbRecorder`, `execute_run`, `run_in_background`, `sweep_interrupted` |
| `deps.py` | FastAPI dependencies, which are also the test seams: `get_engine`, `get_current_user` (returns `DEV_USER`), `get_runtime` (returns `None`) |
| `api.py` | The `/api` router |
| `main.py` | App and lifespan: reads `DATABASE_URL`, creates tables, sweeps interrupted runs |

## Commands

Backend (from the repo root, Windows PowerShell):

```powershell
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
uvicorn app.main:app --reload            # API on :8000, interactive docs at /docs
$env:DATABASE_URL = "sqlite:///other.db" # optional; the default is sqlite:///flowforge.db
```

- `create_all` never alters existing tables. Until Alembic is added, delete `flowforge.db` after changing a model.
- Tests are plain pytest-style functions in `tests/`. pytest is not in `requirements.txt` yet; install it with `pip install pytest`, then run `python -m pytest tests -q`.
- HTTP tests never touch the network: they pass a runtime whose `.transport` is an `httpx.MockTransport`. API tests override the dependencies in `deps.py` with `app.dependency_overrides`.

Frontend (from `frontend/`):

```powershell
npm install
npm run dev       # Vite dev server with HMR
npm run build     # tsc -b (type-check via project references) then vite build
npm run lint      # ESLint flat config: typescript-eslint, react-hooks, react-refresh
npm run preview   # serve the production build
```

`npm run build` fails on type errors because `tsc -b` runs first. The TypeScript config is split across `tsconfig.app.json` (src) and `tsconfig.node.json` (vite config). No frontend test framework yet: Vitest is planned for the canvas ↔ JSON conversion.

## Project

FlowForge: visual workflow automation and AI agent builder.
Users connect trigger/action/condition/agent nodes on a canvas; the backend runs them.
Full problem statement: docs/problem-statement.md (read it before deciding scope).
Milestone plan and build order: docs/plan.md. API contract: docs/api.md.

## Stack

- Frontend: React + TypeScript + Vite, React Flow (@xyflow/react)
- Backend: FastAPI; a hand-written queue executor now, LangGraph in the next milestone; Gemini API behind a provider interface
- DB: SQLite + SQLAlchemy (workflow graph stored as JSON column)

## Architecture

Canvas JSON → saved as-is with a `valid` flag and errors → re-validated by Pydantic and the validator on every run → executed by the queue executor in a background task (LangGraph later) → a step row is written as each step starts and ends → the UI polls `GET /api/runs/{id}`. Every run is saved to the execution history.
Workflows are deterministic outlines; only Agent nodes call the LLM.

## Current milestone

Basic features, frontend half (build order 5b in docs/plan.md): React Flow canvas with 5 node types (Trigger, HTTP, Condition, Notify, and Agent shown but disabled), save/load, Run with live step colouring, and the paginated history page. The backend for this milestone is done.

## How I work

- I write the core logic myself. Don't edit files unless I ask.
- When I'm stuck, give hints in steps: concept → approach → pseudocode. Full code only if I ask for it.
- Review my diffs: point out bugs and explain why, but let me fix them.
- You may write boilerplate (config, CSS, Dockerfile) when I ask. Write all test files whenever needed and provide a clear summary of what was added.
- During development, use a mock LLM provider; real Gemini calls only when I say so.
