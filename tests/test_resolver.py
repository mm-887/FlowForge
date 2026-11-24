"""Tests for app/resolver.py (placeholder resolution).

Run from the repo root:  python -m pytest tests -v

CONTRACT these tests expect:

    from app.resolver import resolve, ResolveError

    resolve(value, context) -> new value          (never mutates its input)
    ResolveError                                   (subclass of ValueError)

Rules, from plan section 4:
  * A placeholder looks like {{ path }}; spaces inside the braces are allowed.
  * The path starts with a context key: "trigger" or a node id.
      {{trigger.fire_time}}            walks context["trigger"]["fire_time"]
      {{n2.output.daily.0}}            the word "output" is fixed syntax meaning
                                       "n2's output" = context["n2"]; the rest
                                       ("daily", "0") walks into it.
  * Walking: a dict segment is a key, a list segment is an integer index.
  * A string that is ONLY one placeholder resolves to the raw value, type kept.
  * A placeholder inside other text is inserted as a string.
  * resolve walks dicts and lists recursively; other values pass through.
  * Anything that cannot be resolved raises ResolveError, and the message names
    the placeholder path so the user can find it.
"""
from app.resolver import ResolveError, resolve

CONTEXT = {
    "trigger": {"fire_time": "08:00", "count": 3},
    "n2": {
        "daily": {"precipitation_probability_max": [80, 20], "label": "rain"},
        "ok": True,
        "nothing": None,
        "ratio": 0.5,
    },
}


def fails(value, context=CONTEXT):
    """Run resolve and return the ResolveError message; fail if none is raised."""
    try:
        resolve(value, context)
    except ResolveError as exc:
        return str(exc)
    raise AssertionError(f"expected ResolveError for {value!r}")


# --- plain values pass through ----------------------------------------------

def test_text_without_placeholders_is_unchanged():
    assert resolve("No rain today", CONTEXT) == "No rain today"


def test_non_string_values_pass_through():
    assert resolve(50, CONTEXT) == 50
    assert resolve(1.5, CONTEXT) == 1.5
    assert resolve(True, CONTEXT) is True
    assert resolve(None, CONTEXT) is None


def test_single_braces_and_empty_braces_are_literal_text():
    assert resolve("{n2.output.x}", CONTEXT) == "{n2.output.x}"
    assert resolve("{{}}", CONTEXT) == "{{}}"


# --- whole-field placeholder keeps its type ---------------------------------

def test_whole_field_int_keeps_type():
    value = resolve("{{n2.output.daily.precipitation_probability_max.0}}", CONTEXT)
    assert value == 80 and isinstance(value, int)


def test_whole_field_float_bool_none_keep_type():
    assert resolve("{{n2.output.ratio}}", CONTEXT) == 0.5
    assert resolve("{{n2.output.ok}}", CONTEXT) is True
    assert resolve("{{n2.output.nothing}}", CONTEXT) is None


def test_whole_field_list_and_dict_keep_type():
    assert resolve("{{n2.output.daily.precipitation_probability_max}}", CONTEXT) == [80, 20]
    assert resolve("{{n2.output.daily}}", CONTEXT)["label"] == "rain"


def test_whole_field_node_output_itself():
    assert resolve("{{n2.output}}", CONTEXT) is CONTEXT["n2"]


def test_spaces_inside_braces_are_allowed():
    assert resolve("{{ n2.output.daily.label }}", CONTEXT) == "rain"


# --- placeholder inside text becomes a string -------------------------------

def test_placeholder_inside_text_is_inserted_as_string():
    text = "Rain chance today is {{n2.output.daily.precipitation_probability_max.0}}%."
    assert resolve(text, CONTEXT) == "Rain chance today is 80%."


def test_several_placeholders_in_one_string():
    text = "{{n2.output.daily.label}} at {{trigger.fire_time}}"
    assert resolve(text, CONTEXT) == "rain at 08:00"


def test_two_adjacent_placeholders_make_text_not_a_raw_value():
    # Not "only one placeholder", so the result is a string: "80" + "20".
    text = "{{n2.output.daily.precipitation_probability_max.0}}{{n2.output.daily.precipitation_probability_max.1}}"
    assert resolve(text, CONTEXT) == "8020"


# --- trigger ----------------------------------------------------------------

def test_trigger_path_has_no_output_word():
    assert resolve("{{trigger.fire_time}}", CONTEXT) == "08:00"
    assert resolve("{{trigger.count}}", CONTEXT) == 3


def test_bare_trigger_returns_whole_trigger_dict():
    assert resolve("{{trigger}}", CONTEXT) == CONTEXT["trigger"]


# --- recursion --------------------------------------------------------------

def test_resolves_inside_nested_dicts_and_lists():
    config = {
        "to": "default",
        "body": {"items": ["{{n2.output.daily.label}}", 7], "when": "{{trigger.fire_time}}"},
    }
    assert resolve(config, CONTEXT) == {
        "to": "default",
        "body": {"items": ["rain", 7], "when": "08:00"},
    }


def test_resolve_does_not_mutate_its_input():
    config = {"message": "{{n2.output.daily.label}}", "items": ["{{trigger.fire_time}}"]}
    snapshot = {"message": "{{n2.output.daily.label}}", "items": ["{{trigger.fire_time}}"]}
    resolve(config, CONTEXT)
    assert config == snapshot


# --- errors: every one is a ResolveError that names the placeholder ---------

def test_unknown_node_raises():
    assert "n99" in fails("{{n99.output.x}}")


def test_node_that_has_not_run_raises():
    # n3 exists in the workflow but produced no output (skipped or not reached).
    assert "n3" in fails("{{n3.output.x}}")


def test_missing_key_raises_and_names_the_path():
    message = fails("{{n2.output.daily.nope}}")
    assert "n2.output.daily.nope" in message


def test_index_out_of_range_raises():
    message = fails("{{n2.output.daily.precipitation_probability_max.9}}")
    assert "precipitation_probability_max.9" in message


def test_non_integer_list_index_raises():
    assert "abc" in fails("{{n2.output.daily.precipitation_probability_max.abc}}")


def test_walking_into_a_scalar_raises():
    # "label" is a string; it has no "deeper" part.
    assert "deeper" in fails("{{n2.output.daily.label.deeper}}")


def test_node_path_without_output_word_raises():
    message = fails("{{n2.daily}}")
    assert "output" in message


def test_error_inside_text_still_raises():
    assert "nope" in fails("Chance: {{n2.output.nope}}%")


def test_error_inside_nested_config_still_raises():
    assert "nope" in fails({"a": [{"b": "{{n2.output.nope}}"}]})


def test_resolve_error_is_a_value_error():
    assert issubclass(ResolveError, ValueError)
