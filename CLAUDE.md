# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Project state

FlowForge is an early-stage scaffold with two independent halves that are not yet wired together:

- **Backend** — FastAPI app in `app/main.py` (currently a single `GET /` route). Python deps are in the root `requirements.txt` (`fastapi`, `uvicorn[standard]`), installed into the root `.venv`.
- **Frontend** — React 19 + TypeScript + Vite in `frontend/frontend/` (note the doubled directory; all npm commands run from there). Still the unmodified Vite template UI.

There is no API client, no Vite dev proxy, and no CORS middleware yet. When connecting the two, either add `server.proxy` in `frontend/frontend/vite.config.ts` or `CORSMiddleware` in the FastAPI app (Vite dev server runs on :5173, uvicorn on :8000 by default).

No test framework is configured on either side.

## Commands

Backend (from repo root, Windows PowerShell):

```powershell
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
uvicorn app.main:app --reload
```

Frontend (from `frontend/frontend/`):

```powershell
npm install
npm run dev       # Vite dev server with HMR
npm run build     # tsc -b (type-check via project references) then vite build
npm run lint      # ESLint flat config: typescript-eslint, react-hooks, react-refresh
npm run preview   # serve the production build
```

`npm run build` fails on type errors because `tsc -b` runs first; TypeScript config is split across `tsconfig.app.json` (src) and `tsconfig.node.json` (vite config).

## Project

FlowForge: visual workflow automation and AI agent builder.
Users connect trigger/action/condition/agent nodes on a canvas; the backend runs them.
Full problem statement: docs/problem-statement.md (read it before deciding scope).

## Stack

- Frontend: React + TypeScript + Vite, React Flow (@xyflow/react)
- Backend: FastAPI, LangGraph (execution engine), Gemini API
- DB: SQLite + SQLAlchemy (workflow graph stored as JSON column)

## Architecture

Canvas JSON → validated by Pydantic → compiled to a LangGraph graph → executed;
per-step status streamed to UI; every run saved to execution history.
Workflows are deterministic outlines; only Agent nodes call the LLM.

## Current milestone

Canvas with 5 node types (Trigger, HTTP, Condition, Agent, Notify), executor, execution history.

## How I work

- I write the core logic myself. Don't edit files unless I ask.
- When I'm stuck, give hints in steps: concept → approach → pseudocode. Full code only if I ask for it.
- Review my diffs: point out bugs and explain why, but let me fix them.
- You may write boilerplate (config, CSS, Dockerfile) when I ask. Write all test files whenever needed and provide a clear summary of what was added.
- During development, use a mock LLM provider; real Gemini calls only when I say so.
