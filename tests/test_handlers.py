"""Tests for app/handlers.py: the real Condition and Send message handlers.

Run from the repo root:  python -m pytest tests -v

CONTRACT these tests expect from app/handlers.py:

    from app.handlers import ConditionError, run_condition, run_send_message

    async def run_condition(config, context, runtime) -> (output, handle)
    async def run_send_message(config, context, runtime) -> (output, handle)

A handler receives the RESOLVED config as a plain dict (placeholders already
replaced by the executor), so it never sees "{{...}}". It does its one job and
returns what it produced; it never touches the context.

Condition rules
  config: {"left": ..., "operator": ..., "right": ...}
  returns ({"result": True|False}, "true" | "false")      (handle is a string)
  equals / not_equals     plain ==, no type coercion:  "80" does NOT equal 80
  greater_than / less_than  both sides must be real numbers (int or float, not
                          bool, not str); otherwise raise ConditionError
  contains                left a str   -> right must be a str, substring test
                          left a list  -> membership test
                          anything else -> ConditionError
  unknown operator        ConditionError
  ConditionError is a ValueError whose message names the operator and values,
  so the failed node explains itself in the run history.

Send message rules
  config: {"to": ..., "message": ...}
  returns ({"to": to, "message": message}, None)   None = follow every edge
  No real delivery yet (plan section 7 leaves credentials open); the handler
  must work with runtime=None.
"""
import asyncio
import copy
import json
from pathlib import Path

from app.executor import run_workflow
from app.handlers import ConditionError, run_condition, run_send_message
from app.schemas import Workflow

FIXTURE = Path(__file__).parent / "fixtures" / "rain_alert.json"


# --- helpers ----------------------------------------------------------------

def decide(left, operator, right):
    """Call the condition handler directly and return (output, handle)."""
    config = {"left": left, "operator": operator, "right": right}
    return asyncio.run(run_condition(config, {}, None))


def result_of(left, operator, right) -> bool:
    return decide(left, operator, right)[0]["result"]


def error_of(left, operator, right) -> str:
    try:
        decide(left, operator, right)
    except ConditionError as exc:
        return str(exc)
    raise AssertionError(f"expected ConditionError for {left!r} {operator} {right!r}")


# --- condition: the shape of what it returns --------------------------------

def test_true_result_uses_the_true_handle():
    output, handle = decide(80, "greater_than", 50)
    assert output == {"result": True}
    assert handle == "true" and isinstance(handle, str)


def test_false_result_uses_the_false_handle():
    output, handle = decide(20, "greater_than", 50)
    assert output == {"result": False}
    assert handle == "false" and isinstance(handle, str)


def test_condition_error_is_a_value_error():
    assert issubclass(ConditionError, ValueError)


# --- condition: equals / not_equals -----------------------------------------

def test_equals():
    assert result_of(5, "equals", 5) is True
    assert result_of("rain", "equals", "rain") is True
    assert result_of(5, "equals", 6) is False
    assert result_of("rain", "equals", "sun") is False


def test_not_equals():
    assert result_of(5, "not_equals", 6) is True
    assert result_of(5, "not_equals", 5) is False


def test_equals_does_not_coerce_types():
    assert result_of("80", "equals", 80) is False
    assert result_of("80", "not_equals", 80) is True


# --- condition: greater_than / less_than ------------------------------------

def test_greater_than():
    assert result_of(80, "greater_than", 50) is True
    assert result_of(50, "greater_than", 50) is False   # strictly greater
    assert result_of(20, "greater_than", 50) is False


def test_less_than():
    assert result_of(20, "less_than", 50) is True
    assert result_of(50, "less_than", 50) is False      # strictly less
    assert result_of(80, "less_than", 50) is False


def test_numbers_may_mix_ints_and_floats():
    assert result_of(0.5, "less_than", 1) is True
    assert result_of(2, "greater_than", 1.5) is True


def test_comparing_a_string_to_a_number_is_an_error():
    message = error_of("80", "greater_than", 50)
    assert "greater_than" in message and "80" in message


def test_comparing_booleans_is_an_error():
    # True is an int in Python, but "True > 0" is almost certainly a mistake.
    assert "less_than" in error_of(True, "less_than", 5)


# --- condition: contains ----------------------------------------------------

def test_string_contains_substring():
    assert result_of("hello world", "contains", "world") is True
    assert result_of("hello world", "contains", "moon") is False


def test_list_contains_member():
    assert result_of([1, 2, 3], "contains", 2) is True
    assert result_of([1, 2, 3], "contains", 9) is False
    assert result_of(["rain", "wind"], "contains", "rain") is True


def test_string_contains_needs_a_string_on_the_right():
    assert "contains" in error_of("abc", "contains", 1)


def test_contains_on_a_number_is_an_error():
    assert "contains" in error_of(80, "contains", 8)


# --- condition: bad operator -------------------------------------------------

def test_unknown_operator_is_an_error():
    assert "bogus" in error_of(1, "bogus", 1)


# --- send message -----------------------------------------------------------

def test_send_message_returns_what_it_sent():
    config = {"to": "default", "message": "Take an umbrella!"}
    output, handle = asyncio.run(run_send_message(config, {}, None))
    assert output["to"] == "default"
    assert output["message"] == "Take an umbrella!"
    assert handle is None


def test_send_message_does_not_change_its_config():
    config = {"to": "default", "message": "hi"}
    snapshot = copy.deepcopy(config)
    asyncio.run(run_send_message(config, {}, None))
    assert config == snapshot


# --- the real handlers inside the real executor -----------------------------
# Only the HTTP node is faked (no network yet). Placeholders are resolved by
# the executor, so these prove the whole chain: resolve -> condition -> branch
# -> message.

def rain_alert() -> Workflow:
    with open(FIXTURE, encoding="utf-8") as f:
        return Workflow.model_validate(copy.deepcopy(json.load(f)))


def weather(chance):
    async def http(config, context, runtime):
        return {"daily": {"precipitation_probability_max": [chance]}}, None
    return http


async def trigger(config, context, runtime):
    return {"ok": True}, None


def real_handlers(http):
    return {
        "schedule_trigger": trigger,
        "http_request": http,
        "condition": run_condition,
        "send_message": run_send_message,
    }


def run(wf, handlers):
    return asyncio.run(run_workflow(wf, handlers))


def test_high_rain_chance_sends_the_umbrella_message():
    result = run(rain_alert(), real_handlers(weather(80)))
    assert result.status == {
        "n1": "success", "n2": "success", "n3": "success",
        "n4": "success", "n5": "skipped",
    }
    assert result.context["n3"] == {"result": True}
    assert result.context["n4"]["message"] == "Rain chance today is 80%. Take an umbrella!"


def test_low_rain_chance_sends_the_no_rain_message():
    result = run(rain_alert(), real_handlers(weather(20)))
    assert result.status["n4"] == "skipped"
    assert result.status["n5"] == "success"
    assert result.context["n3"] == {"result": False}
    assert result.context["n5"]["message"] == "No rain today ☀️"


def test_exactly_the_threshold_takes_the_false_branch():
    result = run(rain_alert(), real_handlers(weather(50)))   # 50 > 50 is false
    assert result.status["n5"] == "success"


def test_a_text_value_from_the_api_fails_the_condition_node_clearly():
    result = run(rain_alert(), real_handlers(weather("80")))  # API sent a string
    assert result.status["n3"] == "failed"
    assert "greater_than" in result.errors["n3"]
    assert result.status["n4"] == "cancelled"
    assert result.status["n5"] == "cancelled"
