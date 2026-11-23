"""Tests for app/executor.py.

Run from the repo root:  python -m pytest tests -v

Handlers are faked, so these tests exercise only the scheduler: order,
context, and which branch runs.
"""
import asyncio
import copy
import json
from pathlib import Path

from app.executor import HANDLERS, run_workflow
from app.schemas import Workflow

FIXTURE = Path(__file__).parent / "fixtures" / "rain_alert.json"


def load_rain_alert() -> Workflow:
    with open(FIXTURE, encoding="utf-8") as f:
        return Workflow.model_validate(copy.deepcopy(json.load(f)))


def run(wf: Workflow, handlers=None):
    return asyncio.run(run_workflow(wf, handlers))


def condition_returning(handle):
    """A fake condition handler that always picks the given branch."""
    async def handler(config, context, runtime):
        return {"result": handle == "true"}, handle
    return handler


# --- branching --------------------------------------------------------------

def test_true_branch_runs_false_branch_skipped():
    handlers = {**HANDLERS, "condition": condition_returning("true")}
    status, _ = run(load_rain_alert(), handlers)
    assert status == {
        "n1": "success", "n2": "success", "n3": "success",
        "n4": "success", "n5": "skipped",
    }


def test_false_branch_runs_true_branch_skipped():
    handlers = {**HANDLERS, "condition": condition_returning("false")}
    status, _ = run(load_rain_alert(), handlers)
    assert status["n4"] == "skipped"
    assert status["n5"] == "success"


def test_default_handlers_take_the_true_branch():
    status, _ = run(load_rain_alert())
    assert status["n4"] == "success" and status["n5"] == "skipped"


# --- context ----------------------------------------------------------------

def test_context_has_trigger_and_every_run_node():
    handlers = {**HANDLERS, "condition": condition_returning("true")}
    _, context = run(load_rain_alert(), handlers)
    assert set(context) == {"trigger", "n1", "n2", "n3", "n4"}  # no n5: skipped


def test_skipped_node_handler_is_never_called():
    called = []

    async def spy(config, context, runtime):
        called.append("send_message")
        return {"ok": True}, None

    handlers = {
        **HANDLERS,
        "condition": condition_returning("true"),
        "send_message": spy,
    }
    run(load_rain_alert(), handlers)
    assert called == ["send_message"]  # n4 only, n5 was skipped


# --- ordering and propagation -----------------------------------------------

def test_handlers_run_in_dependency_order():
    seen = []

    def recorder(label):
        async def handler(config, context, runtime):
            seen.append(label)
            return {"ok": True}, None
        return handler

    handlers = {
        "schedule_trigger": recorder("trigger"),
        "http_request": recorder("http"),
        "condition": condition_returning("true"),
        "send_message": recorder("notify"),
    }
    run(load_rain_alert(), handlers)
    assert seen == ["trigger", "http", "notify"]


def test_skipping_propagates_downstream():
    raw = json.loads(FIXTURE.read_text(encoding="utf-8"))
    # Hang a new node off the false branch (n5); when n5 is skipped, so is n6.
    raw["nodes"].append(
        {"id": "n6", "type": "send_message", "config": {"to": "x", "message": "m"}}
    )
    raw["edges"].append({"id": "e5", "source": "n5", "target": "n6"})
    handlers = {**HANDLERS, "condition": condition_returning("true")}
    status, _ = run(Workflow.model_validate(raw), handlers)
    assert status["n5"] == "skipped"
    assert status["n6"] == "skipped"
