"""Tests for app/db.py: the tables, the DbRecorder and the run lifecycle.

Run from the repo root:  python -m pytest tests -v
Needs:  pip install sqlalchemy   (and add `sqlalchemy` to requirements.txt)

Every test uses its own in-memory SQLite database (nothing touches disk) and a
fake clock, so timestamps are exact.

CONTRACT these tests expect from app/db.py (SQLAlchemy 2, declarative):

    DEV_USER = "dev-user"          # the stand-in user until real auth exists
    Base                           # the DeclarativeBase
    WorkflowRecord  table "workflows"
        id (int pk), user_id (str), name (str), graph (JSON), created_at (datetime)
    Run             table "runs"
        id (int pk), workflow_id (int FK workflows.id, NULLABLE), user_id (str),
        status (str), snapshot (JSON), created_at, started_at (nullable),
        finished_at (nullable)
    StepRun         table "steps_run"
        id (int pk), run_id (int FK runs.id), node_id (str), status (str),
        input (JSON, nullable), output (JSON, nullable), error (str, nullable),
        attempts (int), started_at, finished_at (nullable)

    utc_now()                       -> datetime   (the default clock)
    create_tables(engine)           creates all three tables
    create_run(engine, wf, user_id, workflow_id=None, clock=utc_now) -> run_id
    async execute_run(engine, run_id, handlers=None, sleep=asyncio.sleep,
                      runtime=None, clock=utc_now) -> RunResult
    DbRecorder(engine, run_id, clock=utc_now)       # the executor's recorder
    get_run(engine, run_id, user_id)  -> dict | None
    list_runs(engine, user_id)        -> list[dict]

`clock` is a zero-argument function returning a datetime. Every function that
writes a time calls it at the moment of the write; nothing else reads the clock.

Run lifecycle and statuses
    create_run     inserts the row: status "pending", started_at/finished_at None,
                   created_at = clock(), snapshot = the workflow as plain JSON
                   (wf.model_dump(mode="json", by_alias=True)).
    execute_run    loads the SNAPSHOT from the row (so it runs exactly what was
                   saved), sets status "running" + started_at, runs the workflow
                   with a DbRecorder, then sets finished_at and the final status:
                       "failed"   if any step failed
                       "success"  otherwise (a skipped branch is normal, not a failure)
                   and returns the executor's RunResult.

DbRecorder
    step_started(node_id)  INSERT a steps_run row: status "running",
                           started_at = clock(), finished_at None, attempts 0.
    step_finished(node_id, status, input, output, error, attempts)
                           UPDATE that row (status, input, output, error,
                           attempts, finished_at = clock()). If no row exists
                           (skipped / cancelled nodes never start) INSERT one
                           with started_at == finished_at == clock().
    Each call commits at once, so another connection sees "running" mid-run.

Reads
    get_run(engine, run_id, user_id) -> dict with keys
        id, workflow_id, user_id, status, created_at, started_at, finished_at,
        snapshot, steps   (steps: list of dicts, in the order the rows were
        written, each with node_id, status, input, output, error, attempts,
        started_at, finished_at)
      or None if the run does not exist OR belongs to another user.
    list_runs(engine, user_id) -> list of dicts (id, workflow_id, status,
        created_at, started_at, finished_at; no snapshot, no steps), newest
        first (highest id first; ids only ever increase, so this is the same as
        newest created), only that user's runs.
"""
import asyncio
import copy
import json
from datetime import datetime, timedelta
from pathlib import Path

from sqlalchemy import create_engine, inspect, select
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from app.db import (
    DEV_USER, DbRecorder, Run, StepRun, WorkflowRecord,
    create_run, create_tables, execute_run, get_run, list_runs, utc_now,
)
from app.executor import HANDLERS
from app.schemas import Workflow

FIXTURE = Path(__file__).parent / "fixtures" / "rain_alert.json"
WEATHER = {"daily": {"precipitation_probability_max": [80]}}
T0 = datetime(2026, 1, 1, 12, 0, 0)


# --- helpers ----------------------------------------------------------------

def make_engine():
    """A fresh in-memory database. StaticPool keeps ONE connection, otherwise
    every new connection would see its own empty in-memory database."""
    engine = create_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    create_tables(engine)
    return engine


class Clock:
    """Returns T0, T0+1s, T0+2s, ... one step per call."""
    def __init__(self):
        self.calls = 0

    def __call__(self):
        value = T0 + timedelta(seconds=self.calls)
        self.calls += 1
        return value


def rain_alert(edit=None) -> Workflow:
    with open(FIXTURE, encoding="utf-8") as f:
        raw = copy.deepcopy(json.load(f))
    if edit is not None:
        edit(raw)
    return Workflow.model_validate(raw)


def rows(engine, model):
    with Session(engine) as session:
        return session.scalars(select(model).order_by(model.id)).all()


async def weather(config, context, runtime):
    return WEATHER, None


def failing_http(message="API down"):
    async def http(config, context, runtime):
        raise RuntimeError(message)
    return http


def handlers_with(http):
    return {**HANDLERS, "http_request": http}


def execute(engine, run_id, http=weather, clock=None, **kwargs):
    async def no_sleep(seconds):
        pass

    return asyncio.run(
        execute_run(
            engine, run_id, handlers_with(http), sleep=no_sleep,
            clock=clock or Clock(), **kwargs,
        )
    )


def new_run(engine, wf=None, user_id=DEV_USER, **kwargs):
    return create_run(engine, wf or rain_alert(), user_id, **kwargs)


# --- tables -----------------------------------------------------------------

def test_dev_user_is_a_string():
    assert isinstance(DEV_USER, str) and DEV_USER


def test_create_tables_makes_the_three_tables():
    engine = create_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    create_tables(engine)
    assert {"workflows", "runs", "steps_run"} <= set(inspect(engine).get_table_names())


def test_create_tables_can_be_called_twice():
    engine = make_engine()
    create_tables(engine)                       # must not raise


def test_default_clock_returns_a_datetime():
    assert isinstance(utc_now(), datetime)


# --- DbRecorder: step_started -----------------------------------------------

def test_step_started_inserts_a_running_row():
    engine = make_engine()
    run_id = new_run(engine)
    DbRecorder(engine, run_id, clock=Clock()).step_started("n1")
    (step,) = rows(engine, StepRun)
    assert step.run_id == run_id
    assert step.node_id == "n1"
    assert step.status == "running"
    assert step.started_at == T0
    assert step.finished_at is None
    assert step.attempts == 0


def test_a_running_step_is_visible_to_another_session_at_once():
    engine = make_engine()
    run_id = new_run(engine)
    DbRecorder(engine, run_id, clock=Clock()).step_started("n1")
    with Session(engine) as other:              # a different session, same database
        status = other.scalars(select(StepRun.status)).one()
    assert status == "running"


# --- DbRecorder: step_finished ----------------------------------------------

def test_step_finished_updates_the_same_row():
    engine = make_engine()
    run_id = new_run(engine)
    rec = DbRecorder(engine, run_id, clock=Clock())
    rec.step_started("n2")
    rec.step_finished("n2", "success", {"url": "u"}, WEATHER, None, 2)
    (step,) = rows(engine, StepRun)             # still exactly one row
    assert step.status == "success"
    assert step.input == {"url": "u"}
    assert step.output == WEATHER
    assert step.error is None
    assert step.attempts == 2
    assert step.started_at == T0                # the clock's 1st reading
    assert step.finished_at == T0 + timedelta(seconds=1)   # the 2nd


def test_a_failed_step_stores_the_error_and_no_output():
    engine = make_engine()
    run_id = new_run(engine)
    rec = DbRecorder(engine, run_id, clock=Clock())
    rec.step_started("n2")
    rec.step_finished("n2", "failed", {"url": "u"}, None, "API down", 3)
    (step,) = rows(engine, StepRun)
    assert step.status == "failed"
    assert step.error == "API down"
    assert step.output is None
    assert step.attempts == 3


def test_a_step_that_never_started_is_inserted_with_equal_times():
    engine = make_engine()
    run_id = new_run(engine)
    DbRecorder(engine, run_id, clock=Clock()).step_finished(
        "n5", "skipped", None, None, None, 0
    )
    (step,) = rows(engine, StepRun)
    assert step.status == "skipped"
    assert step.input is None and step.output is None
    assert step.started_at == step.finished_at == T0


def test_nested_json_survives_the_round_trip():
    engine = make_engine()
    run_id = new_run(engine)
    rec = DbRecorder(engine, run_id, clock=Clock())
    rec.step_started("n2")
    output = {"daily": {"values": [1, 2.5, None, True], "text": "café"}}
    rec.step_finished("n2", "success", {"a": [1, {"b": 2}]}, output, None, 1)
    (step,) = rows(engine, StepRun)
    assert step.output == output
    assert step.input == {"a": [1, {"b": 2}]}


def test_a_text_output_is_stored_as_is():
    engine = make_engine()
    run_id = new_run(engine)
    rec = DbRecorder(engine, run_id, clock=Clock())
    rec.step_started("n2")
    rec.step_finished("n2", "success", {}, "plain text body", None, 1)
    assert rows(engine, StepRun)[0].output == "plain text body"


def test_two_runs_with_the_same_node_ids_do_not_mix():
    engine = make_engine()
    run_a, run_b = new_run(engine), new_run(engine)
    rec_a = DbRecorder(engine, run_a, clock=Clock())
    rec_b = DbRecorder(engine, run_b, clock=Clock())
    rec_a.step_started("n1")
    rec_b.step_started("n1")
    rec_a.step_finished("n1", "success", {}, {"who": "a"}, None, 1)
    by_run = {s.run_id: s for s in rows(engine, StepRun)}
    assert by_run[run_a].status == "success" and by_run[run_a].output == {"who": "a"}
    assert by_run[run_b].status == "running"


# --- create_run -------------------------------------------------------------

def test_create_run_inserts_a_pending_run():
    engine = make_engine()
    wf = rain_alert()
    run_id = create_run(engine, wf, "alice", clock=Clock())
    assert isinstance(run_id, int)
    (run,) = rows(engine, Run)
    assert run.id == run_id
    assert run.user_id == "alice"
    assert run.status == "pending"
    assert run.workflow_id is None
    assert run.created_at == T0
    assert run.started_at is None and run.finished_at is None


def test_create_run_stores_a_snapshot_that_loads_back_to_the_same_workflow():
    engine = make_engine()
    wf = rain_alert()
    new_run(engine, wf)
    (run,) = rows(engine, Run)
    assert Workflow.model_validate(run.snapshot) == wf


def test_the_snapshot_is_a_copy_not_a_reference():
    engine = make_engine()
    wf = rain_alert()
    run_id = new_run(engine, wf)
    wf.name = "renamed afterwards"
    assert get_run(engine, run_id, DEV_USER)["snapshot"]["name"] != "renamed afterwards"


def test_each_run_gets_its_own_id():
    engine = make_engine()
    assert new_run(engine) != new_run(engine)


def test_a_run_may_point_at_a_saved_workflow():
    engine = make_engine()
    with Session(engine) as session:
        record = WorkflowRecord(
            user_id=DEV_USER, name="Rain alert", graph={"nodes": []}, created_at=T0
        )
        session.add(record)
        session.commit()
        workflow_id = record.id
    run_id = new_run(engine, workflow_id=workflow_id)
    assert get_run(engine, run_id, DEV_USER)["workflow_id"] == workflow_id


# --- execute_run: the happy path --------------------------------------------

def test_execute_run_saves_every_step_and_marks_the_run_successful():
    engine = make_engine()
    run_id = new_run(engine)
    result = execute(engine, run_id)
    run = get_run(engine, run_id, DEV_USER)
    assert run["status"] == "success"
    assert {s["node_id"]: s["status"] for s in run["steps"]} == result.status
    assert result.status["n4"] == "success" and result.status["n5"] == "skipped"


def test_run_times_are_set():
    engine = make_engine()
    run_id = new_run(engine)
    execute(engine, run_id)
    run = get_run(engine, run_id, DEV_USER)
    assert run["started_at"] is not None
    assert run["finished_at"] is not None
    assert run["finished_at"] >= run["started_at"]


def test_execute_run_returns_the_executors_result_and_saves_it_too():
    engine = make_engine()
    run_id = new_run(engine)
    result = execute(engine, run_id)
    steps = {s["node_id"]: s for s in get_run(engine, run_id, DEV_USER)["steps"]}
    assert steps["n2"]["output"] == WEATHER == result.context["n2"]
    assert steps["n4"]["output"]["message"] == "Rain chance today is 80%. Take an umbrella!"
    assert steps["n3"]["input"]["left"] == 80          # the resolved config


def test_steps_come_back_in_execution_order():
    engine = make_engine()
    run_id = new_run(engine)
    execute(engine, run_id)
    nodes = [s["node_id"] for s in get_run(engine, run_id, DEV_USER)["steps"]]
    assert nodes == ["n1", "n2", "n3", "n4", "n5"]


def test_a_skipped_step_has_equal_times_and_no_data():
    engine = make_engine()
    run_id = new_run(engine)
    execute(engine, run_id)
    n5 = next(s for s in get_run(engine, run_id, DEV_USER)["steps"] if s["node_id"] == "n5")
    assert n5["status"] == "skipped"
    assert n5["started_at"] == n5["finished_at"]
    assert n5["input"] is None and n5["output"] is None and n5["attempts"] == 0


def test_every_step_is_finished_when_the_run_ends():
    engine = make_engine()
    run_id = new_run(engine)
    execute(engine, run_id)
    for step in get_run(engine, run_id, DEV_USER)["steps"]:
        assert step["status"] != "running"
        assert step["finished_at"] is not None


# --- execute_run: failure and retry -----------------------------------------

def test_a_failing_step_fails_the_run_and_cancels_the_rest():
    engine = make_engine()
    run_id = new_run(engine)
    execute(engine, run_id, http=failing_http("API down"))
    run = get_run(engine, run_id, DEV_USER)
    assert run["status"] == "failed"
    statuses = {s["node_id"]: s["status"] for s in run["steps"]}
    assert statuses == {
        "n1": "success", "n2": "failed",
        "n3": "cancelled", "n4": "cancelled", "n5": "cancelled",
    }
    n2 = next(s for s in run["steps"] if s["node_id"] == "n2")
    assert n2["error"] == "API down"
    assert run["finished_at"] is not None


def test_attempts_are_saved_for_a_retried_step():
    engine = make_engine()
    run_id = new_run(
        engine,
        rain_alert(lambda raw: raw["nodes"][1]["config"].update(
            retry={"max_attempts": 3, "delay_sec": 1})),
    )
    execute(engine, run_id, http=failing_http("nope"))
    n2 = next(s for s in get_run(engine, run_id, DEV_USER)["steps"] if s["node_id"] == "n2")
    assert n2["attempts"] == 3 and n2["status"] == "failed"


def test_a_skipped_branch_alone_does_not_fail_the_run():
    # The false branch is skipped on every run; the run still succeeded.
    engine = make_engine()
    run_id = new_run(engine)
    execute(engine, run_id)
    assert get_run(engine, run_id, DEV_USER)["status"] == "success"


# --- execute_run: it runs the snapshot, and shows progress ------------------

def test_execute_run_runs_the_saved_snapshot():
    engine = make_engine()
    run_id = new_run(engine)
    with Session(engine) as session:           # tamper with the live row's snapshot
        run = session.get(Run, run_id)
        snapshot = copy.deepcopy(run.snapshot)
        snapshot["nodes"][2]["config"]["right"] = 99     # now 80 > 99 is false
        run.snapshot = snapshot
        session.commit()
    result = execute(engine, run_id)
    assert result.status["n4"] == "skipped" and result.status["n5"] == "success"


def test_the_run_and_the_step_read_running_while_the_node_works():
    engine = make_engine()
    run_id = new_run(engine)
    seen = {}

    async def http(config, context, runtime):
        with Session(engine) as other:
            seen["run"] = other.get(Run, run_id).status
            seen["steps"] = {
                s.node_id: s.status for s in other.scalars(select(StepRun)).all()
            }
        return WEATHER, None

    execute(engine, run_id, http=http)
    assert seen["run"] == "running"
    assert seen["steps"] == {"n1": "success", "n2": "running"}


def test_the_run_uses_the_injected_clock():
    engine = make_engine()
    run_id = new_run(engine, clock=Clock())          # created_at = T0
    clock = Clock()
    execute(engine, run_id, clock=clock)
    run = get_run(engine, run_id, DEV_USER)
    assert run["started_at"] == T0                   # the clock's first reading
    assert run["finished_at"] == T0 + timedelta(seconds=clock.calls - 1)  # its last


def test_executing_an_unknown_run_raises_lookup_error():
    engine = make_engine()
    try:
        execute(engine, 999)
    except LookupError:
        return
    raise AssertionError("expected LookupError")


# --- reading, and ownership --------------------------------------------------

def test_get_run_returns_the_expected_fields():
    engine = make_engine()
    run_id = new_run(engine, user_id="alice")
    run = get_run(engine, run_id, "alice")
    assert set(run) >= {
        "id", "workflow_id", "user_id", "status", "created_at",
        "started_at", "finished_at", "snapshot", "steps",
    }
    assert run["id"] == run_id and run["user_id"] == "alice"
    assert run["status"] == "pending" and run["steps"] == []


def test_a_step_dict_has_the_expected_fields():
    engine = make_engine()
    run_id = new_run(engine)
    execute(engine, run_id)
    step = get_run(engine, run_id, DEV_USER)["steps"][0]
    assert set(step) >= {
        "node_id", "status", "input", "output", "error",
        "attempts", "started_at", "finished_at",
    }


def test_another_users_run_is_not_visible():
    engine = make_engine()
    run_id = new_run(engine, user_id="alice")
    assert get_run(engine, run_id, "bob") is None
    assert get_run(engine, run_id, "alice") is not None


def test_a_missing_run_is_none():
    assert get_run(make_engine(), 12345, DEV_USER) is None


def test_list_runs_is_newest_first_and_only_the_users_own():
    engine = make_engine()
    first = new_run(engine, user_id="alice", clock=Clock())
    other = new_run(engine, user_id="bob", clock=Clock())
    second = new_run(engine, user_id="alice", clock=Clock())
    listed = list_runs(engine, "alice")
    assert [r["id"] for r in listed] == [second, first]
    assert other not in [r["id"] for r in listed]


def test_list_runs_omits_the_heavy_fields():
    engine = make_engine()
    new_run(engine)
    (item,) = list_runs(engine, DEV_USER)
    assert "snapshot" not in item and "steps" not in item
    assert set(item) >= {"id", "workflow_id", "status", "created_at", "started_at", "finished_at"}


def test_list_runs_for_a_user_with_no_runs_is_empty():
    assert list_runs(make_engine(), "nobody") == []
