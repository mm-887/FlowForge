"""Tests for retry with exponential backoff in app/executor.py.

Run from the repo root:  python -m pytest tests -v

CONTRACT these tests expect (additions to the contract in test_executor.py):

    run_workflow(wf, handlers=None, sleep=asyncio.sleep) -> RunResult

    sleep    async callable taking seconds. Tests inject a fake one that records
             the delays, so nothing really waits.
    RunResult.attempts   dict  node_id -> how many times its handler was called,
                         for every node whose handler was called at least once.
                         Skipped and cancelled nodes are absent.

Rules:
  * A node retries only if its RESOLVED config has a "retry" key
    ({"max_attempts": n, "delay_sec": d}). In this project that is the HTTP node.
    A node with no retry key gets exactly one attempt.
  * If the handler raises (any Exception), try again until max_attempts calls
    have been made. The node then succeeds (output from the successful call), or
    is "failed" with the LAST error message.
  * Backoff: before attempt k+1 wait delay_sec * 2 ** (k - 1) seconds, so
    delays are d, 2d, 4d, ... No wait after the final failure, none after a
    success, none before the first attempt.
  * Placeholders are resolved ONCE, before the first attempt. A ResolveError is
    a config problem, not a transient one: it is never retried.
  * asyncio.CancelledError is never retried or recorded; it propagates.
  * Retries happen inside one node's turn: nothing downstream runs until the
    node finally succeeds or fails, and a final failure aborts the run exactly
    as in test_executor.py.
"""
import asyncio
import copy
import json
from pathlib import Path

from app.schemas import Workflow
from app.executor import run_workflow

FIXTURE = Path(__file__).parent / "fixtures" / "rain_alert.json"
WEATHER = {"daily": {"precipitation_probability_max": [80]}}


# --- helpers ----------------------------------------------------------------

def rain_alert(max_attempts=None, delay_sec=None, url=None) -> Workflow:
    """The Rain alert, with a retry policy set on its HTTP node (n2)."""
    with open(FIXTURE, encoding="utf-8") as f:
        raw = copy.deepcopy(json.load(f))
    if max_attempts is not None:
        raw["nodes"][1]["config"]["retry"] = {
            "max_attempts": max_attempts,
            "delay_sec": delay_sec,
        }
    if url is not None:
        raw["nodes"][1]["config"]["url"] = url
    return Workflow.model_validate(raw)


def flaky(fail_times, calls, output=None, exc=RuntimeError):
    """Fails the first fail_times calls ("try 1", "try 2", ...), then succeeds."""
    async def handler(config, context, runtime):
        calls.append(config)
        if len(calls) <= fail_times:
            raise exc(f"try {len(calls)}")
        return (WEATHER if output is None else output), None
    return handler


def ok(output=None):
    async def handler(config, context, runtime):
        return ({"ok": True} if output is None else output), None
    return handler


def handlers_with(http):
    return {
        "schedule_trigger": ok(),
        "http_request": http,
        "condition": _true_condition,
        "send_message": ok(),
    }


async def _true_condition(config, context, runtime):
    return {"result": True}, "true"


def run(wf, handlers, sleeps=None):
    """Run with a fake sleep that records delays (and never waits)."""
    sleeps = [] if sleeps is None else sleeps

    async def fake_sleep(seconds):
        sleeps.append(seconds)

    return asyncio.run(run_workflow(wf, handlers, sleep=fake_sleep))


# --- success paths ----------------------------------------------------------

def test_success_on_first_try_never_sleeps():
    calls, sleeps = [], []
    result = run(rain_alert(3, 1), handlers_with(flaky(0, calls)), sleeps)
    assert result.status["n2"] == "success"
    assert len(calls) == 1
    assert sleeps == []
    assert result.attempts == {"n1": 1, "n2": 1, "n3": 1, "n4": 1}


def test_node_succeeds_after_retries():
    calls, sleeps = [], []
    result = run(rain_alert(3, 1), handlers_with(flaky(2, calls)), sleeps)
    assert result.status["n2"] == "success"
    assert len(calls) == 3
    assert result.attempts["n2"] == 3
    assert result.errors == {}          # earlier failed attempts leave no error
    assert result.context["n2"] == WEATHER


def test_run_continues_downstream_after_a_successful_retry():
    result = run(rain_alert(3, 1), handlers_with(flaky(2, [])), [])
    assert result.status == {
        "n1": "success", "n2": "success", "n3": "success",
        "n4": "success", "n5": "skipped",
    }


# --- exhausting the attempts ------------------------------------------------

def test_node_fails_when_every_attempt_fails():
    calls = []
    result = run(rain_alert(3, 1), handlers_with(flaky(99, calls)))
    assert result.status["n2"] == "failed"
    assert len(calls) == 3
    assert result.attempts == {"n1": 1, "n2": 3}   # nothing after n2 was called


def test_final_error_is_the_last_attempts_error():
    result = run(rain_alert(3, 1), handlers_with(flaky(99, [])))
    assert list(result.errors) == ["n2"]
    assert "try 3" in result.errors["n2"]


def test_final_failure_cancels_the_rest_of_the_run():
    result = run(rain_alert(2, 1), handlers_with(flaky(99, [])))
    assert result.status == {
        "n1": "success", "n2": "failed",
        "n3": "cancelled", "n4": "cancelled", "n5": "cancelled",
    }
    assert set(result.context) == {"trigger", "n1"}


# --- backoff ----------------------------------------------------------------

def test_delays_double_each_attempt():
    sleeps = []
    run(rain_alert(4, 1), handlers_with(flaky(99, [])), sleeps)
    assert sleeps == [1, 2, 4]          # 4 attempts -> 3 waits


def test_delay_is_scaled_by_delay_sec():
    sleeps = []
    run(rain_alert(4, 1.5), handlers_with(flaky(99, [])), sleeps)
    assert sleeps == [1.5, 3.0, 6.0]


def test_only_waits_as_often_as_it_retried():
    sleeps = []
    run(rain_alert(5, 1), handlers_with(flaky(2, [])), sleeps)
    assert sleeps == [1, 2]             # failed twice, succeeded on the 3rd


def test_no_wait_after_the_final_failure():
    sleeps = []
    run(rain_alert(3, 1), handlers_with(flaky(99, [])), sleeps)
    assert len(sleeps) == 2             # between 3 attempts, not after the last


def test_default_policy_is_a_single_attempt():
    # rain_alert() sets no retry block: RetryConfig defaults to max_attempts=1.
    calls, sleeps = [], []
    result = run(rain_alert(), handlers_with(flaky(1, calls)), sleeps)
    assert result.status["n2"] == "failed"
    assert len(calls) == 1
    assert sleeps == []


def test_the_real_asyncio_sleep_is_the_default():
    # No sleep= argument: uses asyncio.sleep. delay_sec=0 keeps the test instant.
    calls = []
    result = asyncio.run(
        run_workflow(rain_alert(2, 0), handlers_with(flaky(1, calls)))
    )
    assert result.status["n2"] == "success"
    assert len(calls) == 2


# --- what is NOT retried ----------------------------------------------------

def test_nodes_without_a_retry_block_run_once():
    calls = []

    async def flaky_condition(config, context, runtime):
        calls.append(1)
        raise RuntimeError("bad config")

    handlers = handlers_with(ok(WEATHER))
    handlers["condition"] = flaky_condition
    sleeps = []
    result = run(rain_alert(3, 1), handlers, sleeps)
    assert result.status["n3"] == "failed"
    assert len(calls) == 1              # conditions have no retry key
    assert sleeps == []


def test_unresolvable_placeholder_is_not_retried():
    calls, sleeps = [], []
    wf = rain_alert(3, 1, url="https://example.com/{{trigger.missing}}")
    result = run(wf, handlers_with(flaky(0, calls)), sleeps)
    assert result.status["n2"] == "failed"
    assert "trigger.missing" in result.errors["n2"]
    assert calls == []                  # the handler was never called
    assert sleeps == []


def test_unresolvable_placeholder_in_the_first_node_is_a_normal_failure():
    # Regression: the trigger runs first, so there is no earlier node whose retry
    # policy could be (wrongly) inherited. Must fail cleanly, not crash.
    with open(FIXTURE, encoding="utf-8") as f:
        raw = json.load(f)
    raw["nodes"][0]["config"]["timezone"] = "{{trigger.missing}}"
    result = run(Workflow.model_validate(raw), handlers_with(flaky(0, [])))
    assert result.status["n1"] == "failed"
    assert "trigger.missing" in result.errors["n1"]
    assert result.status["n2"] == "cancelled"


def test_bad_placeholder_does_not_inherit_the_previous_nodes_retry_policy():
    # Regression: n2 retries (3 attempts, sleeps). n3 has a bad placeholder and
    # no retry block of its own: it must fail at once, with no wait and no calls.
    with open(FIXTURE, encoding="utf-8") as f:
        raw = json.load(f)
    raw["nodes"][1]["config"]["retry"] = {"max_attempts": 3, "delay_sec": 1}
    raw["nodes"][2]["config"]["left"] = "{{n2.output.nope}}"
    sleeps, cond_calls = [], []

    async def condition(config, context, runtime):
        cond_calls.append(1)
        return {"result": True}, "true"

    handlers = handlers_with(ok(WEATHER))
    handlers["condition"] = condition
    result = run(Workflow.model_validate(raw), handlers, sleeps)
    assert result.status["n3"] == "failed"
    assert sleeps == []
    assert cond_calls == []
    assert "n3" not in result.attempts


def test_task_cancellation_is_not_retried():
    calls, sleeps = [], []

    async def cancelled(config, context, runtime):
        calls.append(1)
        raise asyncio.CancelledError()

    try:
        run(rain_alert(3, 1), handlers_with(cancelled), sleeps)
    except asyncio.CancelledError:
        assert len(calls) == 1 and sleeps == []
        return
    raise AssertionError("CancelledError was swallowed or retried")


# --- config handling --------------------------------------------------------

def test_every_attempt_gets_the_same_resolved_config():
    calls = []
    run(rain_alert(3, 1), handlers_with(flaky(2, calls)))
    assert len(calls) == 3
    assert calls[0] == calls[1] == calls[2]
    assert calls[0]["retry"] == {"max_attempts": 3, "delay_sec": 1}
