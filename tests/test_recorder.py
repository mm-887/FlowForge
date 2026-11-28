"""Tests for the step recorder hook in app/executor.py.

Run from the repo root:  python -m pytest tests -v

WHY: plan section 5 says a step row is written when the step STARTS and updated
when it ends, so the UI can show "running" while a node works. run_workflow
only returned a RunResult at the very end, so nothing could observe progress.
The recorder is the executor's single outlet for that. The executor never
imports a database; the API later passes a recorder that writes to one.

CONTRACT these tests expect from app/executor.py:

    run_workflow(wf, handlers=None, sleep=asyncio.sleep, runtime=None, recorder=None)

    recorder    None (the default) = record nothing. Otherwise any object with
                two ordinary (non-async) methods:

        step_started(node_id)
        step_finished(node_id, status, input, output, error, attempts)

    (called with exactly these 6 positional arguments for step_finished)

Rules
  * step_started(node_id) is called ONLY for nodes that really begin: right
    before the node's placeholders are resolved, so before any handler call.
    It is called once per node, never once per retry attempt.
  * step_finished(...) is called exactly once for EVERY node in the workflow,
    including skipped and cancelled ones (they get history rows too).
      status    the node's final status; identical to RunResult.status[node_id]
      input     the RESOLVED config the handler received (a dict); None when
                the node never got that far (skipped, cancelled, or the
                placeholders could not be resolved)
      output    the handler's output on success; None otherwise
      error     the failure message on failure; None otherwise
      attempts  handler calls made (0 for skipped, cancelled, unresolvable)
  * Calls happen in execution order: a node's step_started, then its handler
    calls, then its step_finished, before the next node starts.
  * The recorder only observes. RunResult is identical with or without one.
"""
import asyncio
import copy
import json
from pathlib import Path

from app.executor import HANDLERS, run_workflow
from app.schemas import Workflow

FIXTURE = Path(__file__).parent / "fixtures" / "rain_alert.json"
WEATHER = {"daily": {"precipitation_probability_max": [80]}}


# --- helpers ----------------------------------------------------------------

class FakeRecorder:
    """Appends every call to one shared log, so tests can check ordering."""

    def __init__(self, log=None):
        self.log = [] if log is None else log

    def step_started(self, node_id):
        self.log.append(("started", node_id))

    def step_finished(self, node_id, status, input, output, error, attempts):
        self.log.append(("finished", node_id, status, input, output, error, attempts))

    # convenience views -------------------------------------------------------
    def calls(self, kind):
        return [entry for entry in self.log if entry[0] == kind]

    def finished(self, node_id):
        (entry,) = [e for e in self.log if e[0] == "finished" and e[1] == node_id]
        return {
            "status": entry[2], "input": entry[3], "output": entry[4],
            "error": entry[5], "attempts": entry[6],
        }


def rain_alert(max_attempts=None, delay_sec=None, edit=None) -> Workflow:
    with open(FIXTURE, encoding="utf-8") as f:
        raw = copy.deepcopy(json.load(f))
    if max_attempts is not None:
        raw["nodes"][1]["config"]["retry"] = {"max_attempts": max_attempts, "delay_sec": delay_sec}
    if edit is not None:
        edit(raw)
    return Workflow.model_validate(raw)


def handlers_for(http, log=None):
    """Real condition/send_message/trigger; the given function for HTTP.
    If a log is given, every handler call is appended to it as ("handler", id)."""
    def logged(kind, fn):
        async def handler(config, context, runtime):
            if log is not None:
                log.append(("handler", kind))
            return await fn(config, context, runtime)
        return handler

    return {kind: logged(kind, fn) for kind, fn in {**HANDLERS, "http_request": http}.items()}


async def weather(config, context, runtime):
    return WEATHER, None


def failing_http(message="boom"):
    async def http(config, context, runtime):
        raise RuntimeError(message)
    return http


def run(wf, http=weather, recorder=None, log=None):
    async def no_sleep(seconds):
        pass

    return asyncio.run(
        run_workflow(wf, handlers_for(http, log), sleep=no_sleep, recorder=recorder)
    )


# --- the happy path ---------------------------------------------------------

def test_every_node_is_started_and_finished_in_order():
    rec = FakeRecorder()
    run(rain_alert(), recorder=rec)
    # Rain alert at 80%: n1 -> n2 -> n3 -> n4 (true branch); n5 is skipped.
    assert [e[:2] for e in rec.log] == [
        ("started", "n1"), ("finished", "n1"),
        ("started", "n2"), ("finished", "n2"),
        ("started", "n3"), ("finished", "n3"),
        ("started", "n4"), ("finished", "n4"),
        ("finished", "n5"),
    ]


def test_started_comes_before_the_handler_and_finished_after_it():
    shared = []
    rec = FakeRecorder(shared)
    run(rain_alert(), recorder=rec, log=shared)
    n2 = [e for e in shared if (e[0] == "handler" and e[1] == "http_request")
          or (e[0] in ("started", "finished") and e[1] == "n2")]
    assert [e[0] for e in n2] == ["started", "handler", "finished"]


def test_finished_status_matches_the_run_result():
    rec = FakeRecorder()
    result = run(rain_alert(), recorder=rec)
    for node_id, status in result.status.items():
        assert rec.finished(node_id)["status"] == status


def test_finished_is_called_exactly_once_for_every_node():
    rec = FakeRecorder()
    result = run(rain_alert(), recorder=rec)
    finished_ids = [e[1] for e in rec.calls("finished")]
    assert sorted(finished_ids) == sorted(result.status)


def test_a_successful_step_records_input_and_output():
    rec = FakeRecorder()
    run(rain_alert(), recorder=rec)
    n2 = rec.finished("n2")
    assert n2["status"] == "success"
    assert n2["input"]["url"].startswith("https://api.open-meteo.com")
    assert n2["output"] == WEATHER
    assert n2["error"] is None
    assert n2["attempts"] == 1


def test_input_is_the_resolved_config_not_the_raw_placeholders():
    rec = FakeRecorder()
    run(rain_alert(), recorder=rec)
    n3 = rec.finished("n3")                       # condition: left is a placeholder
    assert n3["input"]["left"] == 80
    assert "{{" not in json.dumps(n3["input"])
    assert rec.finished("n4")["input"]["message"] == "Rain chance today is 80%. Take an umbrella!"


# --- skipped and cancelled --------------------------------------------------

def test_a_skipped_node_is_finished_but_never_started():
    rec = FakeRecorder()
    run(rain_alert(), recorder=rec)
    assert ("started", "n5") not in rec.log
    assert rec.finished("n5") == {
        "status": "skipped", "input": None, "output": None, "error": None, "attempts": 0,
    }


def test_cancelled_nodes_are_finished_but_never_started():
    rec = FakeRecorder()
    run(rain_alert(), http=failing_http(), recorder=rec)
    for node_id in ["n3", "n4", "n5"]:
        assert ("started", node_id) not in rec.log
        assert rec.finished(node_id) == {
            "status": "cancelled", "input": None, "output": None, "error": None, "attempts": 0,
        }


# --- failure and retry ------------------------------------------------------

def test_a_failed_step_records_the_error_and_no_output():
    rec = FakeRecorder()
    run(rain_alert(), http=failing_http("API down"), recorder=rec)
    n2 = rec.finished("n2")
    assert n2["status"] == "failed"
    assert n2["error"] == "API down"
    assert n2["output"] is None
    assert n2["input"]["method"] == "GET"        # it did resolve; the call failed
    assert n2["attempts"] == 1
    assert ("started", "n2") in rec.log


def test_retries_do_not_repeat_started_or_finished():
    rec = FakeRecorder()
    run(rain_alert(max_attempts=3, delay_sec=1), http=failing_http("nope"), recorder=rec)
    assert rec.calls("started").count(("started", "n2")) == 1
    assert len([e for e in rec.calls("finished") if e[1] == "n2"]) == 1
    n2 = rec.finished("n2")
    assert n2["status"] == "failed"
    assert n2["attempts"] == 3
    assert n2["error"] == "nope"


def test_a_step_that_succeeds_after_retries_reports_its_attempts():
    calls = []

    async def flaky(config, context, runtime):
        calls.append(1)
        if len(calls) < 3:
            raise RuntimeError("try again")
        return WEATHER, None

    rec = FakeRecorder()
    run(rain_alert(max_attempts=3, delay_sec=1), http=flaky, recorder=rec)
    n2 = rec.finished("n2")
    assert n2["status"] == "success"
    assert n2["attempts"] == 3
    assert n2["error"] is None
    assert n2["output"] == WEATHER


def test_an_unresolvable_placeholder_is_started_then_failed_with_no_input():
    def edit(raw):
        raw["nodes"][2]["config"]["left"] = "{{n2.output.nope}}"

    rec = FakeRecorder()
    run(rain_alert(edit=edit), recorder=rec)
    assert ("started", "n3") in rec.log
    n3 = rec.finished("n3")
    assert n3["status"] == "failed"
    assert "n2.output.nope" in n3["error"]
    assert n3["input"] is None
    assert n3["attempts"] == 0


# --- the recorder only observes ---------------------------------------------

def test_recorder_is_optional():
    result = run(rain_alert())                    # no recorder at all
    assert result.status["n4"] == "success"


def test_the_run_result_is_identical_with_or_without_a_recorder():
    plain = run(rain_alert(), http=failing_http("x"))
    watched = run(rain_alert(), http=failing_http("x"), recorder=FakeRecorder())
    assert plain == watched


def test_a_recorder_error_is_not_swallowed():
    # A database write that fails should be loud, not silently lose history.
    class Broken(FakeRecorder):
        def step_started(self, node_id):
            raise OSError("disk full")

    try:
        run(rain_alert(), recorder=Broken())
    except OSError as exc:
        assert "disk full" in str(exc)
        return
    raise AssertionError("recorder error was swallowed")
