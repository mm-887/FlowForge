"""Tests for the database additions the API needs (app/db.py).

Run from the repo root:  python -m pytest tests -v

WHY: the API (tests/test_api.py) needs a few things test_db.py never asked for:
saved workflows that remember whether they are valid, a run that remembers WHY
it failed, a paginated run list, and a way to make sure no run is ever left
"running" forever (a crashed server, or a bug after the HTTP response was sent).
Every test uses its own in-memory SQLite database and a fake clock.

CONTRACT these tests expect from app/db.py. Everything in test_db.py stays true;
this is only what is NEW.

Columns
    WorkflowRecord  + valid       bool, default False
                    + errors      JSON list, default []
                    + updated_at  datetime, NULLABLE (None until the API sets it)
        The old way of building a record, WorkflowRecord(user_id=, name=,
        graph=, created_at=), must keep working.
    Run             + error         str, nullable (None unless the run failed)
                    + triggered_by  str, default "manual"

    create_run(engine, wf, user_id, workflow_id=None, clock=utc_now,
               triggered_by="manual")

    execute_run     when a step fails, the run's `error` is
                        f"{node_id}: {that step's error}"      e.g. "n2: API down"
                    (the first failed step). A successful run keeps error None.

    get_run         result also has "error" and "triggered_by".
    list_runs(engine, user_id, workflow_id=None, limit=None, before=None)
                    items also have "error" and "triggered_by".
                    workflow_id  only runs of that workflow
                    before       only runs with id < before
                    limit        at most this many (after the filters), still
                                 newest first. None = no limit.

Keeping runs from getting stuck
    mark_run_failed(engine, run_id, error, clock=utc_now)
        run: status "failed", error = the text, finished_at = clock().
        Every step of that run still "running" becomes "failed" with the same
        error text and finished_at = the same clock() reading. Steps that
        already finished are not touched. A run id that does not exist is a
        silent no-op. Other runs are never touched.

    sweep_interrupted(engine, clock=utc_now) -> int
        For EVERY user's run whose status is "pending" or "running": the same
        as mark_run_failed(..., "interrupted"). Runs that are "success" or
        "failed" are left alone. Returns how many runs it changed (a second call
        returns 0). The API calls this once at startup.

    async run_in_background(engine, run_id, runtime=None, clock=utc_now)
        What the API schedules after it answers 202. It awaits
        execute_run(engine, run_id, runtime=runtime, clock=clock). If that
        raises ANY Exception it must not propagate (nobody is listening once the
        response is sent): it calls mark_run_failed with a non-empty error text
        instead. If the run id does not exist it simply returns.
"""
import asyncio
import copy
import json
from datetime import datetime, timedelta
from pathlib import Path

import httpx
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from app.db import (
    DEV_USER, Run, StepRun, WorkflowRecord,
    create_run, create_tables, execute_run, get_run, list_runs,
    mark_run_failed, run_in_background, sweep_interrupted,
)
from app.executor import HANDLERS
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


class Clock:
    """Returns T0, T0+1s, T0+2s, ... one step per call."""
    def __init__(self):
        self.calls = 0

    def __call__(self):
        value = T0 + timedelta(seconds=self.calls)
        self.calls += 1
        return value


class Runtime:
    """Stand-in for the executor's runtime object: carries a transport."""
    def __init__(self, transport):
        self.transport = transport
        self.llm = None


def transport(status=200):
    def handler(request):
        if status == 200:
            return httpx.Response(200, json=WEATHER)
        return httpx.Response(status, text="nope")
    return httpx.MockTransport(handler)


def rain_alert(edit=None) -> Workflow:
    with open(FIXTURE, encoding="utf-8") as f:
        raw = copy.deepcopy(json.load(f))
    if edit is not None:
        edit(raw)
    return Workflow.model_validate(raw)


def new_run(engine, user_id=DEV_USER, **kwargs):
    return create_run(engine, rain_alert(), user_id, **kwargs)


def set_status(engine, run_id, status):
    with Session(engine) as session:
        session.get(Run, run_id).status = status
        session.commit()


def add_step(engine, run_id, node_id, status, error=None, finished_at=None):
    with Session(engine) as session:
        session.add(StepRun(
            run_id=run_id, node_id=node_id, status=status, error=error,
            attempts=1, started_at=T0, finished_at=finished_at,
        ))
        session.commit()


def add_workflow(engine, user_id=DEV_USER):
    with Session(engine) as session:
        record = WorkflowRecord(user_id=user_id, name="w", graph={}, created_at=T0)
        session.add(record)
        session.commit()
        return record.id


def raw_run(engine, run_id):
    with Session(engine) as session:
        return session.get(Run, run_id)


def steps_of(engine, run_id):
    with Session(engine) as session:
        rows = session.scalars(
            select(StepRun).where(StepRun.run_id == run_id).order_by(StepRun.id)
        ).all()
        return {s.node_id: s for s in rows}


async def weather(config, context, runtime):
    return WEATHER, None


def failing_http(message="API down"):
    async def http(config, context, runtime):
        raise RuntimeError(message)
    return http


def execute(engine, run_id, http=weather):
    async def no_sleep(seconds):
        pass

    return asyncio.run(execute_run(
        engine, run_id, {**HANDLERS, "http_request": http}, sleep=no_sleep, clock=Clock(),
    ))


# --- the new columns --------------------------------------------------------

def test_a_workflow_record_can_still_be_built_the_old_way():
    engine = make_engine()
    workflow_id = add_workflow(engine)
    with Session(engine) as session:
        record = session.get(WorkflowRecord, workflow_id)
        assert record.valid is False
        assert record.errors == []
        assert record.updated_at is None


def test_a_workflow_record_stores_validity_errors_and_update_time():
    engine = make_engine()
    with Session(engine) as session:
        record = WorkflowRecord(
            user_id=DEV_USER, name="w", graph={"a": 1}, created_at=T0,
            valid=True, errors=["one", "two"], updated_at=T0 + timedelta(hours=1),
        )
        session.add(record)
        session.commit()
        workflow_id = record.id
    with Session(engine) as session:
        record = session.get(WorkflowRecord, workflow_id)
        assert record.valid is True
        assert record.errors == ["one", "two"]
        assert record.updated_at == T0 + timedelta(hours=1)


def test_a_new_run_has_no_error_and_is_manual_by_default():
    engine = make_engine()
    run = get_run(engine, new_run(engine), DEV_USER)
    assert run["error"] is None
    assert run["triggered_by"] == "manual"


def test_create_run_can_record_who_triggered_it():
    engine = make_engine()
    run_id = new_run(engine, triggered_by="schedule")
    assert get_run(engine, run_id, DEV_USER)["triggered_by"] == "schedule"


def test_list_runs_items_carry_error_and_triggered_by():
    engine = make_engine()
    new_run(engine)
    (item,) = list_runs(engine, DEV_USER)
    assert item["error"] is None
    assert item["triggered_by"] == "manual"


# --- execute_run copies the failure onto the run ----------------------------

def test_a_failed_run_carries_the_failed_steps_error():
    engine = make_engine()
    run_id = new_run(engine)
    execute(engine, run_id, http=failing_http("API down"))
    run = get_run(engine, run_id, DEV_USER)
    assert run["status"] == "failed"
    assert run["error"] == "n2: API down"


def test_a_run_that_fails_to_resolve_a_placeholder_names_the_node():
    def edit(raw):
        raw["nodes"][2]["config"]["left"] = "{{n2.output.nope}}"

    engine = make_engine()
    run_id = create_run(engine, rain_alert(edit), DEV_USER)
    execute(engine, run_id)
    error = get_run(engine, run_id, DEV_USER)["error"]
    assert error.startswith("n3: ")
    assert "n2.output.nope" in error


def test_a_successful_run_has_no_error():
    engine = make_engine()
    run_id = new_run(engine)
    execute(engine, run_id)
    assert get_run(engine, run_id, DEV_USER)["error"] is None


def test_the_error_shows_up_in_the_run_list_too():
    engine = make_engine()
    run_id = new_run(engine)
    execute(engine, run_id, http=failing_http("API down"))
    (item,) = list_runs(engine, DEV_USER)
    assert item["error"] == "n2: API down"


# --- list_runs: filters and paging ------------------------------------------

def test_limit_keeps_the_newest_runs():
    engine = make_engine()
    ids = [new_run(engine) for _ in range(5)]
    listed = list_runs(engine, DEV_USER, limit=2)
    assert [r["id"] for r in listed] == [ids[4], ids[3]]


def test_before_keeps_only_older_runs():
    engine = make_engine()
    ids = [new_run(engine) for _ in range(5)]
    listed = list_runs(engine, DEV_USER, before=ids[2])
    assert [r["id"] for r in listed] == [ids[1], ids[0]]


def test_limit_and_before_work_together():
    engine = make_engine()
    ids = [new_run(engine) for _ in range(5)]
    listed = list_runs(engine, DEV_USER, limit=2, before=ids[3])
    assert [r["id"] for r in listed] == [ids[2], ids[1]]


def test_before_past_the_end_is_empty():
    engine = make_engine()
    ids = [new_run(engine) for _ in range(3)]
    assert list_runs(engine, DEV_USER, before=ids[0]) == []


def test_workflow_id_filters_the_list():
    engine = make_engine()
    w1, w2 = add_workflow(engine), add_workflow(engine)
    a = new_run(engine, workflow_id=w1)
    b = new_run(engine, workflow_id=w2)
    c = new_run(engine, workflow_id=w1)
    new_run(engine)                                   # no workflow at all
    assert [r["id"] for r in list_runs(engine, DEV_USER, workflow_id=w1)] == [c, a]
    assert [r["id"] for r in list_runs(engine, DEV_USER, workflow_id=w2)] == [b]


def test_filters_never_leak_another_users_runs():
    engine = make_engine()
    w = add_workflow(engine)
    mine = new_run(engine, user_id="alice", workflow_id=w)
    new_run(engine, user_id="bob", workflow_id=w)
    assert [r["id"] for r in list_runs(engine, "alice", workflow_id=w, limit=10)] == [mine]


def test_no_limit_means_every_run():
    engine = make_engine()
    for _ in range(25):
        new_run(engine)
    assert len(list_runs(engine, DEV_USER)) == 25


# --- mark_run_failed --------------------------------------------------------

def test_mark_run_failed_sets_status_error_and_finish_time():
    engine = make_engine()
    run_id = new_run(engine)
    set_status(engine, run_id, "running")
    mark_run_failed(engine, run_id, "kaboom", clock=Clock())
    run = get_run(engine, run_id, DEV_USER)
    assert run["status"] == "failed"
    assert run["error"] == "kaboom"
    assert run["finished_at"] == T0


def test_mark_run_failed_ends_steps_that_are_still_running():
    engine = make_engine()
    run_id = new_run(engine)
    set_status(engine, run_id, "running")
    add_step(engine, run_id, "n1", "success", finished_at=T0)
    add_step(engine, run_id, "n2", "running")
    mark_run_failed(engine, run_id, "kaboom", clock=Clock())
    steps = steps_of(engine, run_id)
    assert steps["n2"].status == "failed"
    assert steps["n2"].error == "kaboom"
    assert steps["n2"].finished_at == T0
    assert steps["n1"].status == "success"            # finished steps are history
    assert steps["n1"].error is None


def test_mark_run_failed_only_touches_that_run():
    engine = make_engine()
    target, other = new_run(engine), new_run(engine)
    set_status(engine, target, "running")
    set_status(engine, other, "running")
    add_step(engine, other, "n1", "running")
    mark_run_failed(engine, target, "kaboom")
    assert raw_run(engine, other).status == "running"
    assert steps_of(engine, other)["n1"].status == "running"


def test_mark_run_failed_on_a_missing_run_is_a_no_op():
    engine = make_engine()
    mark_run_failed(engine, 999, "kaboom")            # must not raise
    assert list_runs(engine, DEV_USER) == []


# --- sweep_interrupted ------------------------------------------------------

def test_sweep_fails_pending_and_running_runs():
    engine = make_engine()
    pending = new_run(engine)
    running = new_run(engine)
    set_status(engine, running, "running")
    assert sweep_interrupted(engine, clock=Clock()) == 2
    for run_id in (pending, running):
        run = get_run(engine, run_id, DEV_USER)
        assert run["status"] == "failed"
        assert run["error"] == "interrupted"
        assert run["finished_at"] is not None


def test_sweep_leaves_finished_runs_alone():
    engine = make_engine()
    done, broken = new_run(engine), new_run(engine)
    execute(engine, done)
    execute(engine, broken, http=failing_http("API down"))
    assert sweep_interrupted(engine) == 0
    assert get_run(engine, done, DEV_USER)["status"] == "success"
    assert get_run(engine, broken, DEV_USER)["error"] == "n2: API down"


def test_sweep_covers_every_users_runs():
    engine = make_engine()
    a = new_run(engine, user_id="alice")
    b = new_run(engine, user_id="bob")
    assert sweep_interrupted(engine) == 2
    assert get_run(engine, a, "alice")["status"] == "failed"
    assert get_run(engine, b, "bob")["status"] == "failed"


def test_sweep_ends_steps_that_were_mid_flight():
    engine = make_engine()
    run_id = new_run(engine)
    set_status(engine, run_id, "running")
    add_step(engine, run_id, "n2", "running")
    sweep_interrupted(engine)
    step = steps_of(engine, run_id)["n2"]
    assert step.status == "failed"
    assert step.error == "interrupted"
    assert step.finished_at is not None


def test_a_second_sweep_has_nothing_to_do():
    engine = make_engine()
    new_run(engine)
    assert sweep_interrupted(engine) == 1
    assert sweep_interrupted(engine) == 0


# --- run_in_background ------------------------------------------------------

def test_run_in_background_runs_the_workflow():
    engine = make_engine()
    run_id = new_run(engine)
    asyncio.run(run_in_background(engine, run_id, runtime=Runtime(transport())))
    run = get_run(engine, run_id, DEV_USER)
    assert run["status"] == "success"
    n2 = next(s for s in run["steps"] if s["node_id"] == "n2")
    assert n2["output"] == WEATHER                    # the runtime was used


def test_a_failing_node_is_still_reported_by_the_normal_path():
    engine = make_engine()
    run_id = new_run(engine)
    asyncio.run(run_in_background(engine, run_id, runtime=Runtime(transport(500))))
    run = get_run(engine, run_id, DEV_USER)
    assert run["status"] == "failed"
    assert run["error"].startswith("n2: ")            # not clobbered by the wrapper


def test_an_unexpected_crash_marks_the_run_failed_instead_of_raising():
    # A run whose snapshot is not a valid workflow makes execute_run raise.
    engine = make_engine()
    with Session(engine) as session:
        run = Run(
            user_id=DEV_USER, status="pending", snapshot={"garbage": True}, created_at=T0,
        )
        session.add(run)
        session.commit()
        run_id = run.id
    asyncio.run(run_in_background(engine, run_id))    # must not raise
    run = get_run(engine, run_id, DEV_USER)
    assert run["status"] == "failed"
    assert isinstance(run["error"], str) and run["error"]
    assert run["finished_at"] is not None


def test_run_in_background_on_a_missing_run_just_returns():
    engine = make_engine()
    assert asyncio.run(run_in_background(engine, 999)) is None
