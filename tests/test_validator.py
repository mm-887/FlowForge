"""Tests for app/validator.py.

Run from the repo root:  python -m pytest tests -v

Pattern: start from the valid Rain alert, break exactly one thing, and check
that exactly the expected error appears.
"""
import copy
import json
from pathlib import Path

from app.schemas import Workflow
from app.validator import (
    ancestors_of,
    build_parents,
    find_placeholder_ids,
    strings_in,
    topological_order,
    validate_workflow,
)

FIXTURE = Path(__file__).parent / "fixtures" / "rain_alert.json"


def rain_alert() -> dict:
    """A fresh, valid Rain alert dict. Each test gets its own copy to break."""
    with open(FIXTURE, encoding="utf-8") as f:
        return copy.deepcopy(json.load(f))


def errors_for(raw: dict) -> list[str]:
    """Parse (shape check) then validate (meaning check)."""
    return validate_workflow(Workflow.model_validate(raw))


# --- the happy path ---------------------------------------------------------

def test_rain_alert_is_valid():
    assert errors_for(rain_alert()) == []


# --- unique ids -------------------------------------------------------------

def test_duplicate_node_id():
    raw = rain_alert()
    # Add a copy of n5 rather than renaming it, so no edge is left dangling.
    raw["nodes"].append(copy.deepcopy(raw["nodes"][4]))
    raw["nodes"][-1]["id"] = "n1"
    errors = errors_for(raw)
    assert errors == ["duplicate node id: n1"]


def test_duplicate_edge_id():
    raw = rain_alert()
    raw["edges"][3]["id"] = "e3"
    errors = errors_for(raw)
    assert errors == ["duplicate edge id: e3"]


# --- edge endpoints ---------------------------------------------------------

def test_edge_target_missing():
    raw = rain_alert()
    raw["edges"][3]["target"] = "n99"
    errors = errors_for(raw)
    assert any("edge e4" in e and "n99" in e for e in errors)


def test_edge_source_missing_does_not_crash():
    raw = rain_alert()
    raw["edges"][1]["source"] = "n99"
    errors = errors_for(raw)
    assert any("edge e2" in e and "n99" in e for e in errors)


# --- root trigger -----------------------------------------------------------

def test_no_trigger():
    raw = rain_alert()
    raw["nodes"] = raw["nodes"][1:]
    raw["edges"] = raw["edges"][1:]
    errors = errors_for(raw)
    assert len(errors) == 1 and "found none" in errors[0]


def test_two_triggers_reports_once():
    raw = rain_alert()
    second = copy.deepcopy(raw["nodes"][0])
    second["id"] = "n6"
    raw["nodes"].append(second)
    errors = errors_for(raw)
    # Only the trigger error: reachability stays quiet when there is no single start.
    assert len(errors) == 1 and "n1" in errors[0] and "n6" in errors[0]


def test_trigger_with_incoming_edge():
    raw = rain_alert()
    raw["edges"].append({"id": "e9", "source": "n2", "target": "n1"})
    errors = errors_for(raw)
    assert any("n1" in e and "incoming" in e for e in errors)


# --- source handles ---------------------------------------------------------

def test_condition_edge_with_invalid_handle():
    raw = rain_alert()
    raw["edges"][2]["sourceHandle"] = "maybe"
    errors = errors_for(raw)
    assert len(errors) == 1 and "maybe" in errors[0]


def test_condition_edge_without_handle():
    raw = rain_alert()
    del raw["edges"][2]["sourceHandle"]
    errors = errors_for(raw)
    assert len(errors) == 1 and "edge e3" in errors[0]


def test_non_condition_edge_with_handle():
    raw = rain_alert()
    raw["edges"][0]["sourceHandle"] = "true"
    errors = errors_for(raw)
    assert len(errors) == 1 and "edge e1" in errors[0]


# --- cycles and ordering ----------------------------------------------------

def test_cycle_is_reported():
    raw = rain_alert()
    raw["edges"].append({"id": "e9", "source": "n5", "target": "n2"})
    errors = errors_for(raw)
    assert len(errors) == 1 and errors[0].startswith("cycle involves")


def test_self_loop_is_a_cycle():
    raw = rain_alert()
    raw["edges"].append(
        {"id": "e9", "source": "n3", "target": "n3", "sourceHandle": "true"}
    )
    errors = errors_for(raw)
    assert len(errors) == 1 and "n3" in errors[0]


def test_topological_order_of_rain_alert():
    order, stuck = topological_order(Workflow.model_validate(rain_alert()))
    assert stuck == []
    assert sorted(order) == ["n1", "n2", "n3", "n4", "n5"]
    # A parent always comes before its child.
    assert order.index("n1") < order.index("n2") < order.index("n3")
    assert order.index("n3") < order.index("n4")
    assert order.index("n3") < order.index("n5")


def test_topological_order_reports_stuck_nodes():
    raw = rain_alert()
    raw["edges"].append({"id": "e9", "source": "n5", "target": "n2"})
    order, stuck = topological_order(Workflow.model_validate(raw))
    assert order == ["n1"]
    assert "n2" in stuck and "n3" in stuck and "n5" in stuck


# --- reachability -----------------------------------------------------------

def test_orphan_node():
    raw = rain_alert()
    raw["nodes"].append(
        {"id": "n6", "type": "send_message", "config": {"to": "x", "message": "m"}}
    )
    errors = errors_for(raw)
    assert errors == ["unreachable node: n6"]


# --- the validator as a whole -----------------------------------------------

def test_validate_collects_every_error():
    raw = rain_alert()
    raw["nodes"].append(copy.deepcopy(raw["nodes"][4]))
    raw["nodes"][-1]["id"] = "n1"              # duplicate node id
    raw["edges"][2]["sourceHandle"] = "maybe"  # bad handle
    errors = errors_for(raw)
    assert any("duplicate node id" in e for e in errors)
    assert any("maybe" in e for e in errors)


# --- placeholder regex ------------------------------------------------------

def test_placeholder_simple():
    assert find_placeholder_ids("{{n2.output.x}}") == ["n2"]


def test_placeholder_inside_text():
    text = "Rain chance today is {{n2.output.daily.precipitation_probability_max.0}}%."
    assert find_placeholder_ids(text) == ["n2"]


def test_placeholder_allows_spaces():
    assert find_placeholder_ids("{{ n2.output.x }}") == ["n2"]


def test_placeholder_multiple_in_order():
    assert find_placeholder_ids("{{n1.a}} and {{n3.b}} and {{n1.c}}") == ["n1", "n3", "n1"]


def test_placeholder_none():
    assert find_placeholder_ids("No rain today") == []
    assert find_placeholder_ids("{n2.output}") == []       # single braces
    assert find_placeholder_ids("{{}}") == []               # empty


# --- placeholder ancestry ---------------------------------------------------
# Rain alert reminder: n1 -> n2 -> n3 -> (true) n4 / (false) n5.
# n3 and n4 already use {{n2...}}, so the valid case is covered by
# test_rain_alert_is_valid.

def test_placeholder_to_trigger_is_allowed():
    raw = rain_alert()
    raw["nodes"][4]["config"]["message"] = "Fired at {{trigger.fire_time}}"
    assert errors_for(raw) == []


def test_placeholder_to_sibling_branch_is_rejected():
    raw = rain_alert()
    # n5 is the false branch; n4 (the true branch) never feeds it.
    raw["nodes"][4]["config"]["message"] = "{{n4.output.x}}"
    assert errors_for(raw) == ["node n5: placeholder n4 is not an ancestor"]


def test_placeholder_to_later_node_is_rejected():
    raw = rain_alert()
    # n2 runs before n3, so it cannot read n3's output.
    raw["nodes"][1]["config"]["url"] += "&x={{n3.output.x}}"
    assert errors_for(raw) == ["node n2: placeholder n3 is not an ancestor"]


def test_placeholder_to_unknown_node_is_rejected():
    raw = rain_alert()
    raw["nodes"][3]["config"]["message"] = "{{n99.output.x}}"
    assert errors_for(raw) == ["node n4: placeholder refers to unknown node n99"]


def test_placeholder_to_itself_is_rejected():
    raw = rain_alert()
    raw["nodes"][3]["config"]["message"] = "{{n4.output.x}}"
    assert errors_for(raw) == ["node n4: placeholder refers to itself"]


def test_repeated_bad_placeholder_is_reported_once():
    raw = rain_alert()
    raw["nodes"][4]["config"]["message"] = "{{n4.a}} and {{n4.b}}"
    assert errors_for(raw) == ["node n5: placeholder n4 is not an ancestor"]


def test_placeholder_check_survives_a_cycle():
    raw = rain_alert()
    raw["edges"].append({"id": "e9", "source": "n5", "target": "n2"})
    raw["nodes"][4]["config"]["message"] = "{{n2.output.x}}"
    errors = errors_for(raw)  # must return, not loop forever
    assert any(e.startswith("cycle involves") for e in errors)


def test_strings_in_walks_nested_values():
    value = {"a": "x", "b": {"c": ["y", 5, {"d": "z"}]}, "e": 1.5, "f": True}
    assert sorted(strings_in(value)) == ["x", "y", "z"]


def test_ancestors_of_rain_alert():
    parents = build_parents(Workflow.model_validate(rain_alert()))
    assert ancestors_of("n4", parents) == {"n1", "n2", "n3"}
    assert ancestors_of("n1", parents) == set()


def test_ancestors_of_terminates_on_cycle():
    parents = {"a": ["b"], "b": ["a"]}
    assert ancestors_of("a", parents) == {"a", "b"}
