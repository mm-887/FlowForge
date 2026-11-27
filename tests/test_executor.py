"""Tests for app/executor.py.

Run from the repo root:  python -m pytest tests -v

Handlers are faked, so these tests exercise only the scheduler: order,
context, which branch runs, placeholder resolution, and failure handling.

CONTRACT these tests expect from run_workflow(wf, handlers=None):
    returns an object with three attributes
        .status   dict  node_id -> "success" | "skipped" | "failed" | "cancelled"
        .context  dict  "trigger" plus node_id -> output of every node that ran
        .errors   dict  node_id -> error message, for failed nodes only ({} if none)

    Before calling a handler, the executor resolves placeholders in the node's
    config (see tests/test_resolver.py) and passes the handler a plain DICT
    (node.config.model_dump() after resolving), not the pydantic model. If
    resolving raises ResolveError, that node is "failed" like any handler error.
    The workflow object itself is never modified.

Status meanings:
    skipped    a branch decision meant this node was never going to run
    failed     the node's handler (or its placeholder resolution) raised
    cancelled  the run was aborted by an earlier failure before this node's turn
"""
import asyncio
import copy
import json
from pathlib import Path

from app.executor import HANDLERS, run_workflow
from app.schemas import Workflow

FIXTURE = Path(__file__).parent / "fixtures" / "rain_alert.json"

# What the Rain alert's HTTP node returns, as far as n3 and n4 are concerned.
WEATHER = {"daily": {"precipitation_probability_max": [80]}}


# --- helpers ----------------------------------------------------------------

def load_raw() -> dict:
    with open(FIXTURE, encoding="utf-8") as f:
        return copy.deepcopy(json.load(f))


def load_rain_alert() -> Workflow:
    return Workflow.model_validate(load_raw())


def run(wf: Workflow, handlers=None):
    return asyncio.run(run_workflow(wf, handlers))


def returning(output, handle=None):
    """A fake handler that returns a fixed output (and optionally a handle)."""
    async def handler(config, context, runtime):
        return output, handle
    return handler


def condition_returning(handle):
    """A fake condition handler that always picks the given branch."""
    async def handler(config, context, runtime):
        return {"result": handle == "true"}, handle
    return handler


def raising(exc):
    """A fake handler that always fails with exc."""
    async def handler(config, context, runtime):
        raise exc
    return handler


def recording(calls, label, output=None):
    """A fake handler that notes that it ran, then succeeds."""
    async def handler(config, context, runtime):
        calls.append(label)
        return ({"ok": True} if output is None else output), None
    return handler


def capturing(configs, handle=None):
    """A fake handler that stores the config it was given."""
    async def handler(config, context, runtime):
        configs.append(config)
        return {"ok": True}, handle
    return handler


def base_handlers(**overrides):
    """Handlers that make the Rain alert run: HTTP returns weather data.

    Defaults: condition picks "true"; everything else succeeds with {"ok": True}.
    """
    table = {
        "schedule_trigger": returning({"ok": True}),
        "http_request": returning(WEATHER),
        "condition": condition_returning("true"),
        "send_message": returning({"ok": True}),
    }
    table.update(overrides)
    return table


def send(node_id):
    return {"id": node_id, "type": "send_message",
            "config": {"to": "x", "message": "m"}}


def branching_workflow() -> Workflow:
    """n1 trigger -> n2 condition -(true)-> n3 -> n5 -> n6
                                    -(false)-> n4

    With the condition on "true", n4 is skipped *before* n5 and n6 run, which
    lets a test fail n5 and watch skipped, failed and cancelled side by side.
    """
    raw = {
        "name": "branching",
        "nodes": [
            copy.deepcopy(load_raw()["nodes"][0]),  # n1: the schedule trigger
            {"id": "n2", "type": "condition",
             "config": {"left": 1, "operator": "equals", "right": 1}},
            send("n3"), send("n4"), send("n5"), send("n6"),
        ],
        "edges": [
            {"id": "e1", "source": "n1", "target": "n2"},
            {"id": "e2", "source": "n2", "target": "n3", "sourceHandle": "true"},
            {"id": "e3", "source": "n2", "target": "n4", "sourceHandle": "false"},
            {"id": "e4", "source": "n3", "target": "n5"},
            {"id": "e5", "source": "n5", "target": "n6"},
        ],
    }
    return Workflow.model_validate(raw)


# --- the handler table ------------------------------------------------------

def test_every_node_type_has_a_handler():
    assert set(HANDLERS) == {
        "schedule_trigger", "http_request", "condition", "send_message", "agent",
    }


# --- branching --------------------------------------------------------------

def test_true_branch_runs_false_branch_skipped():
    result = run(load_rain_alert(), base_handlers(condition=condition_returning("true")))
    assert result.status == {
        "n1": "success", "n2": "success", "n3": "success",
        "n4": "success", "n5": "skipped",
    }


def test_false_branch_runs_true_branch_skipped():
    result = run(load_rain_alert(), base_handlers(condition=condition_returning("false")))
    assert result.status["n4"] == "skipped"
    assert result.status["n5"] == "success"


def test_one_handle_can_feed_several_nodes():
    raw = load_raw()
    raw["nodes"].append(send("n6"))
    raw["edges"].append(
        {"id": "e5", "source": "n3", "target": "n6", "sourceHandle": "true"}
    )
    result = run(Workflow.model_validate(raw), base_handlers())
    assert result.status["n4"] == "success"
    assert result.status["n6"] == "success"
    assert result.status["n5"] == "skipped"


def test_unlabelled_edges_fan_out_to_every_target():
    raw = load_raw()
    raw["nodes"].append(send("n6"))
    raw["edges"].append({"id": "e5", "source": "n2", "target": "n6"})
    result = run(Workflow.model_validate(raw), base_handlers())
    assert result.status["n3"] == "success"
    assert result.status["n6"] == "success"


def test_merge_node_runs_if_any_parent_ran():
    # n4 and n5 both feed n6. Only one of them runs. This test records the
    # current rule ("run if ANY parent ran"). If you switch to "all parents",
    # change this expectation on purpose.
    raw = load_raw()
    raw["nodes"].append(send("n6"))
    raw["edges"] += [
        {"id": "e5", "source": "n4", "target": "n6"},
        {"id": "e6", "source": "n5", "target": "n6"},
    ]
    result = run(Workflow.model_validate(raw), base_handlers())
    assert result.status["n4"] == "success"
    assert result.status["n5"] == "skipped"
    assert result.status["n6"] == "success"


# --- context ----------------------------------------------------------------

def test_context_has_trigger_and_every_run_node():
    result = run(load_rain_alert(), base_handlers())
    assert set(result.context) == {"trigger", "n1", "n2", "n3", "n4"}  # no n5


def test_context_stores_each_nodes_output():
    result = run(load_rain_alert(), base_handlers())
    assert result.context["n2"] == WEATHER


def test_skipped_node_handler_is_never_called():
    calls = []
    result = run(load_rain_alert(), base_handlers(send_message=recording(calls, "send")))
    assert calls == ["send"]  # n4 only; n5 was skipped
    assert result.status["n5"] == "skipped"


# --- ordering and propagation -----------------------------------------------

def test_handlers_run_in_dependency_order():
    seen = []
    handlers = {
        "schedule_trigger": recording(seen, "trigger"),
        "http_request": recording(seen, "http", output=WEATHER),
        "condition": condition_returning("true"),
        "send_message": recording(seen, "notify"),
    }
    run(load_rain_alert(), handlers)
    assert seen == ["trigger", "http", "notify"]


def test_skipping_propagates_downstream():
    raw = load_raw()
    # Hang a new node off the false branch (n5); when n5 is skipped, so is n6.
    raw["nodes"].append(send("n6"))
    raw["edges"].append({"id": "e5", "source": "n5", "target": "n6"})
    result = run(Workflow.model_validate(raw), base_handlers())
    assert result.status["n5"] == "skipped"
    assert result.status["n6"] == "skipped"


# --- placeholder resolution -------------------------------------------------

def test_handlers_receive_a_plain_dict():
    configs = []
    run(load_rain_alert(), base_handlers(http_request=capturing(configs)))
    assert isinstance(configs[0], dict)
    assert configs[0]["method"] == "GET"
    assert configs[0]["url"].startswith("https://api.open-meteo.com")


def test_whole_field_placeholder_arrives_with_its_type():
    configs = []
    run(load_rain_alert(), base_handlers(condition=capturing(configs, handle="true")))
    assert configs[0]["left"] == 80
    assert isinstance(configs[0]["left"], int)  # not the string "80"
    assert configs[0]["right"] == 50
    assert configs[0]["operator"] == "greater_than"


def test_placeholder_inside_text_arrives_as_a_string():
    configs = []
    run(load_rain_alert(), base_handlers(send_message=capturing(configs)))
    assert configs[0]["message"] == "Rain chance today is 80%. Take an umbrella!"
    assert configs[0]["to"] == "default"


def test_trigger_placeholder_is_resolved_from_the_run_context():
    raw = load_raw()
    raw["nodes"][4]["config"]["message"] = "Fired: {{trigger}}"
    configs = []
    run(Workflow.model_validate(raw), base_handlers(
        condition=condition_returning("false"), send_message=capturing(configs)))
    assert configs[0]["message"] == "Fired: {}"  # the trigger context starts empty


def test_unresolvable_placeholder_fails_the_node():
    handlers = base_handlers(http_request=returning({"daily": {}}))
    result = run(load_rain_alert(), handlers)  # must return, not raise
    assert result.status["n2"] == "success"
    assert result.status["n3"] == "failed"
    assert "n2.output.daily.precipitation_probability_max.0" in result.errors["n3"]


def test_unresolvable_placeholder_cancels_the_rest_and_skips_the_handler():
    calls = []
    handlers = base_handlers(
        http_request=returning({"daily": {}}),
        condition=recording(calls, "condition"),
        send_message=recording(calls, "send"),
    )
    result = run(load_rain_alert(), handlers)
    assert result.status["n4"] == "cancelled"
    assert result.status["n5"] == "cancelled"
    assert calls == []  # the condition handler never ran with a broken config
    assert "n3" not in result.context


def test_running_does_not_modify_the_workflow():
    wf = load_rain_alert()
    run(wf, base_handlers())
    assert wf.nodes[2].config.left == "{{n2.output.daily.precipitation_probability_max.0}}"
    assert wf.nodes[3].config.message.startswith("Rain chance today is {{n2.output")


# --- failure and cancellation -----------------------------------------------

def test_successful_run_has_no_errors():
    assert run(load_rain_alert(), base_handlers()).errors == {}


def test_failing_node_is_marked_failed():
    handlers = base_handlers(http_request=raising(RuntimeError("boom")))
    result = run(load_rain_alert(), handlers)  # must return, not raise
    assert result.status["n2"] == "failed"
    assert result.status["n1"] == "success"  # finished before the failure


def test_first_node_failing_cancels_everything_else():
    handlers = base_handlers(schedule_trigger=raising(RuntimeError("boom")))
    result = run(load_rain_alert(), handlers)
    assert result.status == {
        "n1": "failed", "n2": "cancelled", "n3": "cancelled",
        "n4": "cancelled", "n5": "cancelled",
    }
    assert result.context == {"trigger": {}}


def test_every_node_after_a_failure_is_cancelled():
    handlers = base_handlers(http_request=raising(RuntimeError("boom")))
    result = run(load_rain_alert(), handlers)
    # n5 would have been skipped had the run continued, but the run is over, so
    # it is "cancelled" like everything else that never got its turn.
    assert result.status == {
        "n1": "success", "n2": "failed",
        "n3": "cancelled", "n4": "cancelled", "n5": "cancelled",
    }


def test_no_handler_runs_after_a_failure():
    calls = []
    handlers = base_handlers(
        http_request=raising(RuntimeError("boom")),
        condition=recording(calls, "condition"),
        send_message=recording(calls, "send"),
    )
    run(load_rain_alert(), handlers)
    assert calls == []


def test_error_message_is_recorded():
    handlers = base_handlers(http_request=raising(RuntimeError("boom")))
    result = run(load_rain_alert(), handlers)
    assert list(result.errors) == ["n2"]
    assert "boom" in result.errors["n2"]


def test_context_keeps_outputs_of_finished_nodes_only():
    handlers = base_handlers(http_request=raising(RuntimeError("boom")))
    result = run(load_rain_alert(), handlers)
    assert set(result.context) == {"trigger", "n1"}  # no n2: it never produced output


def test_skip_decided_before_the_failure_is_kept():
    # Run order is n1, n2, n3, n4, n5, n6. n4 is skipped by the branch before
    # n5 fails, so it must stay "skipped" and not turn into "cancelled".
    calls = []

    async def fail_on_second_send(config, context, runtime):
        # send_message runs for n3 (1st call) and n5 (2nd call); fail on the 2nd.
        calls.append(1)
        if len(calls) == 2:
            raise ValueError("n5 failed")
        return {"ok": True}, None

    handlers = base_handlers(send_message=fail_on_second_send)
    result = run(branching_workflow(), handlers)
    assert result.status == {
        "n1": "success", "n2": "success", "n3": "success",
        "n4": "skipped",     # decided by the branch, before the failure
        "n5": "failed",
        "n6": "cancelled",   # never got its turn
    }
    assert "n5 failed" in result.errors["n5"]


def test_task_cancellation_is_not_swallowed():
    # asyncio.CancelledError is a BaseException. A bare `except Exception`
    # lets it through, which is what you want: the whole run should abort,
    # not be recorded as a normal node failure.
    handlers = base_handlers(http_request=raising(asyncio.CancelledError()))
    try:
        run(load_rain_alert(), handlers)
    except asyncio.CancelledError:
        return
    raise AssertionError("CancelledError was swallowed by the executor")
