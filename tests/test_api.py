"""Tests for the HTTP API (app/main.py, app/deps.py and the routes behind them).

Run from the repo root:  python -m pytest tests -v
Needs:  httpx (already in requirements.txt); FastAPI's TestClient is built on it.

WHY: the canvas can only talk to the backend through these endpoints. Each one
is a thin layer over a function that already has tests (create_run, execute_run,
get_run, list_runs, validate_workflow); these tests pin what the layer itself
decides: URLs, status codes, JSON shapes, who may see what, and what happens
when a workflow is invalid.

How the tests reach the app (the three "seams", all in app/deps.py)
    get_engine()        -> the SQLAlchemy engine.   Tests: a fresh in-memory one.
    get_current_user()  -> the user id (str).        Real: the Clerk token's `sub`
                           (tested in test_auth.py). Here: always overridden.
    get_runtime()       -> the executor's runtime.   Default: None (real network).
                           Tests: an object with .transport (httpx.MockTransport),
                           so no test ever touches the internet.
Each is a plain function used with Depends(...), so a test replaces it with
app.dependency_overrides[get_engine] = lambda: engine.
FastAPI's TestClient runs background tasks before client.post(...) returns, so
after "POST .../run" the run is already finished and can be read straight away.
(The real "running" state is covered in test_db.py.)

CONTRACT
    from app.main import app            the FastAPI application
    from app.deps import get_engine, get_current_user, get_runtime

    Every route lives under /api.  Unknown or foreign ids are always 404 (a
    workflow, run or step that belongs to someone else looks exactly like one
    that does not exist).  Every datetime in a response is an ISO-8601 UTC
    string ending in "Z" (or null), because SQLite hands datetimes back naive.

    Startup (FastAPI lifespan, read the env var when the app STARTS, not at import)
        engine = create_engine(os.environ.get("DATABASE_URL", "sqlite:///flowforge.db"))
        create_tables(engine); sweep_interrupted(engine); app.state.engine = engine
        get_engine returns app.state.engine.

    POST /api/workflows           body: any JSON object (the canvas graph)
        -> 201 {"id", "name", "valid", "errors", "updated_at"}
        Saving ALWAYS succeeds, even for a graph that is broken or half built:
            valid=True,  errors=[]            the graph parses AND validate_workflow
                                              finds nothing
            valid=False, errors=[str, ...]    otherwise: Pydantic problems (missing
                                              field, unknown key...) each as one
                                              string that names the field, or the
                                              strings validate_workflow returns
        The raw body is stored untouched. name = body["name"] when that is a
        non-empty string, else "Untitled". A body that is not a JSON object -> 422.
    GET  /api/workflows           -> [{"id","name","valid","updated_at"}, ...]
                                     (no graph), highest id first, only my own
    GET  /api/workflows/{id}      -> {"id","name","valid","errors","graph","updated_at"}
                                     graph is exactly what was saved
    PUT  /api/workflows/{id}      replaces name/graph/valid/errors/updated_at
                                     -> 200, same shape as POST. Same id.

    POST /api/workflows/{id}/run  (no body)
        404  workflow missing or not mine
        422  {"detail": {"errors": [str, ...]}}  the saved graph is invalid.
             It is validated AGAIN now, from the stored graph (the stored `valid`
             flag can be stale); no run is created.
        409  the workflow already has a run that is "pending" or "running"
             (a double click); no run is created.
        202  {"run_id": int}. The run row (triggered_by "manual", workflow_id,
             user_id = me, snapshot = the saved graph as a Workflow) is created,
             then run_in_background(engine, run_id, runtime) is scheduled with
             FastAPI's BackgroundTasks, after the response is sent.

    GET /api/runs/{id}            -> get_run's dict (incl. steps, error,
                                     triggered_by), datetimes as above
    GET /api/runs?workflow_id=&limit=20&before=
        -> {"items": [...], "next_before": int | None}
        items: id, workflow_id, status, error, triggered_by, created_at,
               started_at, finished_at (no snapshot, no steps), highest id first,
               only my own. limit: 1..100 (otherwise 422), default 20.
        before: only runs with id < before. workflow_id: only that workflow.
        next_before is the id of the LAST item when more runs exist after this
        page (pass it as `before` to get the next page), else null.
"""
import copy
import json
import os
import tempfile
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path

import httpx
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from app.db import (
    DEV_USER, Run, StepRun, WorkflowRecord, create_run, create_tables,
)
from app.deps import get_current_user, get_engine, get_runtime
from app.main import app
from app.schemas import Workflow

FIXTURE = Path(__file__).parent / "fixtures" / "rain_alert.json"
WEATHER = {"daily": {"precipitation_probability_max": [80]}}
T0 = datetime(2026, 1, 1, 12, 0, 0)


# --- helpers ----------------------------------------------------------------

def make_engine():
    engine = create_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    create_tables(engine)
    return engine


class Runtime:
    """Stand-in for the executor's runtime object: carries a transport."""
    def __init__(self, transport):
        self.transport = transport
        self.llm = None


def weather_transport(status=200):
    def handler(request):
        if status == 200:
            return httpx.Response(200, json=WEATHER)
        return httpx.Response(status, text="nope")
    return httpx.MockTransport(handler)


@contextmanager
def api(engine, user=None, status=200):
    """A TestClient wired to `engine`, acting as `user` (default: DEV_USER; the real
    token check is tested in test_auth.py), with a fake weather API behind the
    HTTP node. Only one api(...) can be open at a time, so use them one after another."""
    app.dependency_overrides[get_engine] = lambda: engine
    app.dependency_overrides[get_runtime] = lambda: Runtime(weather_transport(status))
    app.dependency_overrides[get_current_user] = lambda: user if user is not None else DEV_USER
    try:
        yield TestClient(app)
    finally:
        app.dependency_overrides.clear()


def raw_rain(edit=None) -> dict:
    with open(FIXTURE, encoding="utf-8") as f:
        raw = copy.deepcopy(json.load(f))
    if edit is not None:
        edit(raw)
    return raw


def save(client, raw=None) -> dict:
    response = client.post("/api/workflows", json=raw if raw is not None else raw_rain())
    assert response.status_code == 201, response.text
    return response.json()


def start_run(client, workflow_id) -> int:
    response = client.post(f"/api/workflows/{workflow_id}/run")
    assert response.status_code == 202, response.text
    return response.json()["run_id"]


def is_utc(value) -> bool:
    return isinstance(value, str) and value.endswith("Z") and bool(datetime.fromisoformat(value))


def new_run(engine, user_id=DEV_USER, workflow_id=None):
    return create_run(engine, Workflow.model_validate(raw_rain()), user_id, workflow_id=workflow_id)


def set_status(engine, run_id, status):
    with Session(engine) as session:
        session.get(Run, run_id).status = status
        session.commit()


def rows(engine, model):
    with Session(engine) as session:
        return session.scalars(select(model).order_by(model.id)).all()


@contextmanager
def database_url(url):
    old = os.environ.get("DATABASE_URL")
    os.environ["DATABASE_URL"] = url
    try:
        yield
    finally:
        if old is None:
            os.environ.pop("DATABASE_URL", None)
        else:
            os.environ["DATABASE_URL"] = old


# --- the seams and the startup ----------------------------------------------

def test_the_default_runtime_is_none_meaning_the_real_network():
    assert get_runtime() is None


def test_routes_live_under_the_api_prefix():
    with api(make_engine()) as client:
        assert client.get("/api/workflows").status_code == 200
        assert client.get("/workflows").status_code == 404


def test_rows_are_stored_under_the_current_user():
    engine = make_engine()
    with api(engine) as client:
        workflow = save(client)
        run_id = start_run(client, workflow["id"])
    assert rows(engine, WorkflowRecord)[0].user_id == DEV_USER
    assert rows(engine, Run)[0].user_id == DEV_USER
    assert rows(engine, Run)[0].id == run_id


def test_startup_creates_the_tables_in_database_url():
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
        path = Path(tmp) / "app.db"
        app.dependency_overrides[get_current_user] = lambda: DEV_USER
        try:
            with database_url("sqlite:///" + path.as_posix()):
                with TestClient(app) as client:               # runs the lifespan
                    response = client.get("/api/workflows")
        finally:
            app.dependency_overrides.clear()
        assert path.exists()
    assert response.status_code == 200
    assert response.json() == []


def test_startup_fails_runs_that_were_interrupted():
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
        url = "sqlite:///" + (Path(tmp) / "app.db").as_posix()
        engine = create_engine(url)
        create_tables(engine)
        running, queued, done = new_run(engine), new_run(engine), new_run(engine)
        set_status(engine, running, "running")
        set_status(engine, done, "success")
        with Session(engine) as session:
            session.add(StepRun(run_id=running, node_id="n2", status="running",
                                attempts=0, started_at=T0))
            session.commit()
        engine.dispose()

        app.dependency_overrides[get_current_user] = lambda: DEV_USER
        try:
            with database_url(url):
                with TestClient(app) as client:
                    seen = {i: client.get(f"/api/runs/{i}").json() for i in (running, queued, done)}
        finally:
            app.dependency_overrides.clear()

    assert seen[running]["status"] == "failed" and seen[running]["error"] == "interrupted"
    assert seen[running]["steps"][0]["status"] == "failed"
    assert seen[queued]["status"] == "failed" and seen[queued]["error"] == "interrupted"
    assert seen[done]["status"] == "success" and seen[done]["error"] is None


# --- POST /api/workflows ----------------------------------------------------

def test_saving_a_valid_workflow():
    with api(make_engine()) as client:
        response = client.post("/api/workflows", json=raw_rain())
    assert response.status_code == 201
    body = response.json()
    assert set(body) >= {"id", "name", "valid", "errors", "updated_at"}
    assert isinstance(body["id"], int)
    assert body["name"] == "Rain alert"
    assert body["valid"] is True
    assert body["errors"] == []


def test_the_save_time_is_a_utc_string():
    with api(make_engine()) as client:
        assert is_utc(save(client)["updated_at"])


def test_each_save_is_a_new_workflow():
    with api(make_engine()) as client:
        assert save(client)["id"] != save(client)["id"]


def test_a_graph_with_a_semantic_problem_is_saved_but_invalid():
    def edit(raw):                                  # n5 loses its only incoming edge
        raw["edges"] = [e for e in raw["edges"] if e["id"] != "e4"]

    with api(make_engine()) as client:
        body = save(client, raw_rain(edit))
    assert body["valid"] is False
    assert "unreachable node: n5" in body["errors"]


def test_a_graph_with_a_bad_config_is_saved_but_invalid():
    def edit(raw):
        del raw["nodes"][1]["config"]["url"]

    with api(make_engine()) as client:
        body = save(client, raw_rain(edit))
    assert body["valid"] is False
    assert body["name"] == "Rain alert"             # still read from the raw body
    assert all(isinstance(e, str) for e in body["errors"])
    assert "url" in " ".join(body["errors"])


def test_canvas_only_keys_are_a_problem_to_report_not_a_crash():
    def edit(raw):
        raw["nodes"][0]["selected"] = True          # React Flow state leaking in

    with api(make_engine()) as client:
        body = save(client, raw_rain(edit))
    assert body["valid"] is False
    assert body["errors"]


def test_a_graph_without_a_name_is_called_untitled():
    def edit(raw):
        del raw["name"]

    with api(make_engine()) as client:
        body = save(client, raw_rain(edit))
    assert body["name"] == "Untitled"
    assert body["valid"] is False


def test_a_body_that_is_not_an_object_is_rejected():
    with api(make_engine()) as client:
        assert client.post("/api/workflows", json=[1, 2, 3]).status_code == 422


# --- GET /api/workflows -----------------------------------------------------

def test_listing_with_nothing_saved_is_empty():
    with api(make_engine()) as client:
        assert client.get("/api/workflows").json() == []


def test_the_list_is_newest_first_and_has_no_graph():
    with api(make_engine()) as client:
        first = save(client)
        second = save(client)
        listed = client.get("/api/workflows").json()
    assert [w["id"] for w in listed] == [second["id"], first["id"]]
    assert set(listed[0]) >= {"id", "name", "valid", "updated_at"}
    assert "graph" not in listed[0]
    assert is_utc(listed[0]["updated_at"])


def test_the_list_only_shows_my_workflows():
    engine = make_engine()
    with api(engine, "alice") as client:
        mine = save(client)
    with api(engine, "bob") as client:
        save(client)
        assert [w["id"] for w in client.get("/api/workflows").json()] != [mine["id"]]
    with api(engine, "alice") as client:
        assert [w["id"] for w in client.get("/api/workflows").json()] == [mine["id"]]


# --- GET /api/workflows/{id} ------------------------------------------------

def test_loading_a_workflow_returns_the_graph_exactly_as_saved():
    raw = raw_rain()
    with api(make_engine()) as client:
        saved = save(client, raw)
        body = client.get(f"/api/workflows/{saved['id']}").json()
    assert body["graph"] == raw
    assert set(body) >= {"id", "name", "valid", "errors", "graph", "updated_at"}
    assert body["valid"] is True and body["errors"] == []


def test_an_invalid_graph_comes_back_untouched_with_its_errors():
    def edit(raw):
        del raw["nodes"][1]["config"]["url"]

    raw = raw_rain(edit)
    with api(make_engine()) as client:
        saved = save(client, raw)
        body = client.get(f"/api/workflows/{saved['id']}").json()
    assert body["graph"] == raw
    assert body["valid"] is False
    assert body["errors"] == saved["errors"]


def test_loading_a_missing_workflow_is_404():
    with api(make_engine()) as client:
        response = client.get("/api/workflows/999")
    assert response.status_code == 404
    assert "detail" in response.json()


def test_loading_someone_elses_workflow_is_404():
    engine = make_engine()
    with api(engine, "alice") as client:
        workflow_id = save(client)["id"]
    with api(engine, "bob") as client:
        assert client.get(f"/api/workflows/{workflow_id}").status_code == 404


# --- PUT /api/workflows/{id} ------------------------------------------------

def test_updating_replaces_the_graph_and_the_validity():
    def break_it(raw):
        raw["name"] = "Broken now"
        raw["edges"] = [e for e in raw["edges"] if e["id"] != "e4"]

    broken = raw_rain(break_it)
    with api(make_engine()) as client:
        workflow_id = save(client)["id"]
        response = client.put(f"/api/workflows/{workflow_id}", json=broken)
        loaded = client.get(f"/api/workflows/{workflow_id}").json()
    assert response.status_code == 200
    assert response.json()["valid"] is False
    assert loaded["graph"] == broken
    assert loaded["name"] == "Broken now"
    assert "unreachable node: n5" in loaded["errors"]


def test_updating_can_repair_an_invalid_workflow():
    def edit(raw):
        del raw["nodes"][1]["config"]["url"]

    with api(make_engine()) as client:
        workflow_id = save(client, raw_rain(edit))["id"]
        body = client.put(f"/api/workflows/{workflow_id}", json=raw_rain()).json()
    assert body["valid"] is True
    assert body["errors"] == []


def test_updating_keeps_the_id_and_does_not_add_a_workflow():
    with api(make_engine()) as client:
        workflow_id = save(client)["id"]
        body = client.put(f"/api/workflows/{workflow_id}", json=raw_rain()).json()
        listed = client.get("/api/workflows").json()
    assert body["id"] == workflow_id
    assert [w["id"] for w in listed] == [workflow_id]


def test_updating_stamps_a_utc_update_time_that_does_not_go_backwards():
    with api(make_engine()) as client:
        first = save(client)
        second = client.put(f"/api/workflows/{first['id']}", json=raw_rain()).json()
    assert is_utc(second["updated_at"])
    assert datetime.fromisoformat(second["updated_at"]) >= datetime.fromisoformat(first["updated_at"])


def test_updating_a_missing_workflow_is_404():
    with api(make_engine()) as client:
        assert client.put("/api/workflows/999", json=raw_rain()).status_code == 404


def test_updating_someone_elses_workflow_is_404_and_changes_nothing():
    engine = make_engine()
    with api(engine, "alice") as client:
        workflow_id = save(client)["id"]
    with api(engine, "bob") as client:
        response = client.put(f"/api/workflows/{workflow_id}", json=raw_rain(lambda r: r.update(name="hijacked")))
    assert response.status_code == 404
    with api(engine, "alice") as client:
        assert client.get(f"/api/workflows/{workflow_id}").json()["name"] == "Rain alert"


def test_updating_with_a_body_that_is_not_an_object_is_rejected():
    with api(make_engine()) as client:
        workflow_id = save(client)["id"]
        assert client.put(f"/api/workflows/{workflow_id}", json="nope").status_code == 422


# --- POST /api/workflows/{id}/run -------------------------------------------

def test_running_a_workflow_returns_202_and_a_run_id():
    with api(make_engine()) as client:
        workflow_id = save(client)["id"]
        response = client.post(f"/api/workflows/{workflow_id}/run")
    assert response.status_code == 202
    assert isinstance(response.json()["run_id"], int)


def test_the_run_has_finished_by_the_time_the_client_asks():
    with api(make_engine()) as client:
        run_id = start_run(client, save(client)["id"])
        run = client.get(f"/api/runs/{run_id}").json()
    assert run["status"] == "success"
    assert {s["node_id"]: s["status"] for s in run["steps"]} == {
        "n1": "success", "n2": "success", "n3": "success", "n4": "success", "n5": "skipped",
    }


def test_the_run_used_the_runtime_and_not_the_internet():
    with api(make_engine()) as client:
        run = client.get(f"/api/runs/{start_run(client, save(client)['id'])}").json()
    n2 = next(s for s in run["steps"] if s["node_id"] == "n2")
    assert n2["output"] == WEATHER


def test_the_run_records_where_it_came_from():
    engine = make_engine()
    with api(engine, "alice") as client:
        workflow_id = save(client)["id"]
        run = client.get(f"/api/runs/{start_run(client, workflow_id)}").json()
    assert run["workflow_id"] == workflow_id
    assert run["user_id"] == "alice"
    assert run["triggered_by"] == "manual"


def test_the_run_snapshots_the_workflow_as_saved():
    with api(make_engine()) as client:
        workflow_id = save(client)["id"]
        run_id = start_run(client, workflow_id)
        client.put(f"/api/workflows/{workflow_id}", json=raw_rain(lambda r: r.update(name="Renamed")))
        run = client.get(f"/api/runs/{run_id}").json()
    assert run["snapshot"]["name"] == "Rain alert"       # history shows what really ran


def test_a_failing_run_ends_failed_with_the_reason():
    with api(make_engine(), status=500) as client:
        run = client.get(f"/api/runs/{start_run(client, save(client)['id'])}").json()
    assert run["status"] == "failed"
    assert run["error"].startswith("n2: ")
    assert "500" in run["error"]
    assert {s["node_id"]: s["status"] for s in run["steps"]}["n3"] == "cancelled"


def test_an_invalid_workflow_cannot_run():
    def edit(raw):
        raw["edges"] = [e for e in raw["edges"] if e["id"] != "e4"]

    engine = make_engine()
    with api(engine) as client:
        workflow_id = save(client, raw_rain(edit))["id"]
        response = client.post(f"/api/workflows/{workflow_id}/run")
    assert response.status_code == 422
    assert "unreachable node: n5" in response.json()["detail"]["errors"]
    assert rows(engine, Run) == []


def test_every_run_validates_again_instead_of_trusting_the_saved_flag():
    engine = make_engine()
    with api(engine) as client:
        workflow_id = save(client)["id"]               # saved as valid=True
        with Session(engine) as session:               # ...then the stored graph goes bad
            record = session.get(WorkflowRecord, workflow_id)
            record.graph = raw_rain(lambda r: r.update(edges=[e for e in r["edges"] if e["id"] != "e4"]))
            session.commit()
        response = client.post(f"/api/workflows/{workflow_id}/run")
    assert response.status_code == 422
    assert rows(engine, Run) == []


def test_running_a_missing_workflow_is_404():
    with api(make_engine()) as client:
        assert client.post("/api/workflows/999/run").status_code == 404


def test_running_someone_elses_workflow_is_404_and_creates_no_run():
    engine = make_engine()
    with api(engine, "alice") as client:
        workflow_id = save(client)["id"]
    with api(engine, "bob") as client:
        assert client.post(f"/api/workflows/{workflow_id}/run").status_code == 404
    assert rows(engine, Run) == []


def test_a_workflow_that_is_already_running_answers_409():
    engine = make_engine()
    with api(engine) as client:
        workflow_id = save(client)["id"]
        busy = new_run(engine, workflow_id=workflow_id)
        set_status(engine, busy, "running")
        response = client.post(f"/api/workflows/{workflow_id}/run")
    assert response.status_code == 409
    assert len(rows(engine, Run)) == 1                  # no second run was made


def test_a_pending_run_also_blocks_a_new_one():
    engine = make_engine()
    with api(engine) as client:
        workflow_id = save(client)["id"]
        new_run(engine, workflow_id=workflow_id)        # created, never started
        assert client.post(f"/api/workflows/{workflow_id}/run").status_code == 409


def test_a_finished_run_does_not_block_the_next_one():
    with api(make_engine()) as client:
        workflow_id = save(client)["id"]
        first = start_run(client, workflow_id)
        second = start_run(client, workflow_id)
    assert first != second


def test_another_workflows_run_does_not_block_this_one():
    engine = make_engine()
    with api(engine) as client:
        a, b = save(client)["id"], save(client)["id"]
        busy = new_run(engine, workflow_id=a)
        set_status(engine, busy, "running")
        assert client.post(f"/api/workflows/{b}/run").status_code == 202


# --- GET /api/runs/{id} -----------------------------------------------------

def test_a_run_detail_has_every_field():
    with api(make_engine()) as client:
        run = client.get(f"/api/runs/{start_run(client, save(client)['id'])}").json()
    assert set(run) >= {
        "id", "workflow_id", "user_id", "status", "error", "triggered_by",
        "created_at", "started_at", "finished_at", "snapshot", "steps",
    }
    assert set(run["steps"][0]) >= {
        "node_id", "status", "input", "output", "error", "attempts",
        "started_at", "finished_at",
    }


def test_run_detail_times_are_utc_strings():
    with api(make_engine()) as client:
        run = client.get(f"/api/runs/{start_run(client, save(client)['id'])}").json()
    for key in ("created_at", "started_at", "finished_at"):
        assert is_utc(run[key]), key
    for step in run["steps"]:
        assert is_utc(step["started_at"]) and is_utc(step["finished_at"])


def test_a_run_that_has_not_started_has_null_times_and_no_steps():
    engine = make_engine()
    run_id = new_run(engine)
    with api(engine) as client:
        run = client.get(f"/api/runs/{run_id}").json()
    assert run["status"] == "pending"
    assert is_utc(run["created_at"])
    assert run["started_at"] is None and run["finished_at"] is None
    assert run["steps"] == []


def test_a_missing_run_is_404():
    with api(make_engine()) as client:
        assert client.get("/api/runs/999").status_code == 404


def test_someone_elses_run_is_404():
    engine = make_engine()
    run_id = new_run(engine, user_id="alice")
    with api(engine, "bob") as client:
        assert client.get(f"/api/runs/{run_id}").status_code == 404
    with api(engine, "alice") as client:
        assert client.get(f"/api/runs/{run_id}").status_code == 200


# --- GET /api/runs ----------------------------------------------------------

def test_the_run_list_with_nothing_run_is_empty():
    with api(make_engine()) as client:
        assert client.get("/api/runs").json() == {"items": [], "next_before": None}


def test_run_list_items_are_light_and_newest_first():
    engine = make_engine()
    ids = [new_run(engine) for _ in range(3)]
    with api(engine) as client:
        body = client.get("/api/runs").json()
    assert [r["id"] for r in body["items"]] == ids[::-1]
    item = body["items"][0]
    assert set(item) >= {
        "id", "workflow_id", "status", "error", "triggered_by",
        "created_at", "started_at", "finished_at",
    }
    assert "snapshot" not in item and "steps" not in item
    assert is_utc(item["created_at"])
    assert item["started_at"] is None


def test_the_run_list_only_shows_my_runs():
    engine = make_engine()
    mine = new_run(engine, user_id="alice")
    new_run(engine, user_id="bob")
    with api(engine, "alice") as client:
        assert [r["id"] for r in client.get("/api/runs").json()["items"]] == [mine]


def test_the_run_list_can_be_filtered_by_workflow():
    engine = make_engine()
    with api(engine) as client:
        a, b = save(client)["id"], save(client)["id"]
        run_a, run_b = start_run(client, a), start_run(client, b)
        only_a = client.get("/api/runs", params={"workflow_id": a}).json()["items"]
        only_b = client.get("/api/runs", params={"workflow_id": b}).json()["items"]
    assert [r["id"] for r in only_a] == [run_a]
    assert [r["id"] for r in only_b] == [run_b]


def test_a_failed_run_shows_its_reason_in_the_list():
    with api(make_engine(), status=500) as client:
        start_run(client, save(client)["id"])
        (item,) = client.get("/api/runs").json()["items"]
    assert item["status"] == "failed"
    assert item["error"].startswith("n2: ")


def test_the_default_page_has_twenty_runs():
    engine = make_engine()
    ids = [new_run(engine) for _ in range(25)]
    with api(engine) as client:
        body = client.get("/api/runs").json()
    assert [r["id"] for r in body["items"]] == ids[::-1][:20]
    assert body["next_before"] == body["items"][-1]["id"]


def test_paging_with_before_walks_through_every_run():
    engine = make_engine()
    ids = [new_run(engine) for _ in range(5)]
    newest = ids[::-1]
    with api(engine) as client:
        page1 = client.get("/api/runs", params={"limit": 2}).json()
        page2 = client.get("/api/runs", params={"limit": 2, "before": page1["next_before"]}).json()
        page3 = client.get("/api/runs", params={"limit": 2, "before": page2["next_before"]}).json()
    assert [r["id"] for r in page1["items"]] == newest[0:2]
    assert page1["next_before"] == newest[1]
    assert [r["id"] for r in page2["items"]] == newest[2:4]
    assert page2["next_before"] == newest[3]
    assert [r["id"] for r in page3["items"]] == newest[4:5]
    assert page3["next_before"] is None


def test_the_last_full_page_has_no_next_page():
    engine = make_engine()
    for _ in range(4):
        new_run(engine)
    with api(engine) as client:
        page1 = client.get("/api/runs", params={"limit": 2}).json()
        page2 = client.get("/api/runs", params={"limit": 2, "before": page1["next_before"]}).json()
        everything = client.get("/api/runs", params={"limit": 4}).json()
    assert len(page2["items"]) == 2 and page2["next_before"] is None
    assert len(everything["items"]) == 4 and everything["next_before"] is None


def test_limit_must_be_between_1_and_100():
    with api(make_engine()) as client:
        assert client.get("/api/runs", params={"limit": 0}).status_code == 422
        assert client.get("/api/runs", params={"limit": 101}).status_code == 422
        assert client.get("/api/runs", params={"limit": 100}).status_code == 200
        assert client.get("/api/runs", params={"limit": 1}).status_code == 200


def test_before_must_be_a_number():
    with api(make_engine()) as client:
        assert client.get("/api/runs", params={"before": "abc"}).status_code == 422
