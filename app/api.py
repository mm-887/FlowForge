from fastapi import APIRouter, Depends, HTTPException, Query, BackgroundTasks
from datetime import timezone
from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.orm import Session
from app.deps import get_current_user, get_engine, get_runtime
from app.db import WorkflowRecord, create_run, get_run, list_runs, run_in_background, utc_now, Run
from app.schemas import Workflow
from app.validator import validate_workflow


router = APIRouter(prefix = "/api" )


def iso(dt):
    if dt is None: return None
    dt = (dt.replace(tzinfo=timezone.utc))
    text = dt.isoformat()         
    return text.replace("+00:00", "Z")


def check_graph(raw):
    try:
        wf = Workflow.model_validate(raw)
    except ValidationError as e:
        return [ ".".join(str(p) for p in err["loc"]) + ": " + err["msg"] for err in e.errors() ]
    return validate_workflow(wf)


def check_name(body):
    name = body.get("name")
    if not isinstance(name, str) or not name:
        name = "Untitled"
    return name


@router.post("/workflows", status_code=201)
def create_workflow(body: dict, engine=Depends(get_engine), user=Depends(get_current_user)):
    errors = check_graph(body)
    name = check_name(body)
    now = utc_now()
    with Session(engine) as session:
        row = WorkflowRecord(user_id=user, name=name, graph=body, created_at=now,
                             updated_at=now, valid=(errors==[]), errors=errors)
        session.add(row)
        session.commit()
        return { "id": row.id, "name": row.name, "valid": row.valid, "errors": row.errors, "updated_at": iso(row.updated_at) }  


@router.get("/workflows")
def list_workflows(engine = Depends(get_engine), user_id = Depends(get_current_user)):
    """List all workflows for the current user."""
    with Session(engine) as session:
        rows = session.scalars(select(WorkflowRecord).where(WorkflowRecord.user_id == user_id).order_by(WorkflowRecord.id.desc())).all()
        return [
            { "id": r.id, "name": r.name, "valid": r.valid, "updated_at": iso(r.updated_at) }
            for r in rows
        ]


def own(session, id, user):
    row = session.get(WorkflowRecord, id)
    if row is None or row.user_id != user:
        raise HTTPException(status_code=404, detail="Workflow not found")
    return row

@router.get("/workflows/{id}")
def get_workflow(id: int, engine = Depends(get_engine), user_id = Depends(get_current_user)):
    with Session(engine) as session:
        row = own(session, id, user_id)
        return { "id": row.id, "name": row.name, "valid": row.valid, "errors": row.errors, "updated_at": iso(row.updated_at), "graph": row.graph }


@router.put("/workflows/{id}")
def update_workflow(id: int, body: dict, engine = Depends(get_engine), user_id = Depends(get_current_user)):
    """Update a specific workflow by ID."""
    errors = check_graph(body)
    name = check_name(body)
    now = utc_now()
    with Session(engine) as session:
        row = own(session, id, user_id)
        row.name = name
        row.graph = body
        row.updated_at = now
        row.valid = (errors==[])
        row.errors = errors
        session.commit()
        return { "id": row.id, "name": row.name, "valid": row.valid, "errors": row.errors, "updated_at": iso(row.updated_at), "graph": row.graph }


def run_out(d):
    d = d.copy()
    for key in ["created_at", "started_at", "finished_at"]:
        d[key] = iso(d[key])
    if "steps" in d:
        for step in d["steps"]:
            for key in ["started_at", "finished_at"]:
                step[key] = iso(step[key])
    return d


@router.get("/runs/{id}")
def get_run_endpoint(id: int, engine = Depends(get_engine), user_id = Depends(get_current_user)):
    result =  get_run(engine, id, user_id)
    if result is None:
        raise HTTPException(status_code=404, detail="Run not found")
    return run_out(result)


@router.get("/runs")
def list_runs_endpoint(workflow_id: int = None, limit: int = Query(20, ge=1, le=100), before: int = None, engine = Depends(get_engine), user_id = Depends(get_current_user)):
    items =  list_runs(engine, user_id, workflow_id=workflow_id, limit=limit + 1, before=before)
    has_more = len(items) > limit
    items = items[:limit]
    return { "items": [ run_out(r) for r in items ], "next_before": items[-1]["id"] if has_more else None}


@router.post("/workflows/{id}/run", status_code=202)
def start_run(id: int, background_tasks: BackgroundTasks,
              engine=Depends(get_engine), user=Depends(get_current_user), runtime=Depends(get_runtime)):
    with Session(engine) as session:
        row  = own(session, id, user)           
        graph = row.graph
        busy =  session.scalars(select(Run).where(Run.workflow_id == id, Run.status.in_(["pending", "running"]))).first() is not None
    errors = check_graph(graph)
    if errors: raise HTTPException(status_code=422, detail={"errors": errors})
    if busy: raise HTTPException(status_code=409, detail="Workflow is already running")
    wf = Workflow.model_validate(graph)
    run_id = create_run(engine, wf, user, workflow_id=id)
    background_tasks.add_task(run_in_background, engine, run_id, runtime)
    return {"run_id": run_id}