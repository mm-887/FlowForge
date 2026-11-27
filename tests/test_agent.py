"""Tests for the 5th node type: the Agent node, and the mock LLM behind it.

Run from the repo root:  python -m pytest tests -v

CONTRACT these tests expect (four small changes in four files):

1. app/schemas.py
     class AgentConfig(StrictModel):
         prompt: str                      # required, at least 1 character
         system_prompt: str | None = None
         retry: RetryConfig = RetryConfig()   # LLM calls are flaky, like HTTP
     class AgentNode(StrictModel):        # same shape as the other nodes
         id: str
         type: Literal["agent"] = "agent"
         config: AgentConfig
         position: CanvasPosition = ...
     ...and AgentNode joins the discriminated union in Workflow.nodes.
   The validator needs NO change: it already walks every config string for
   {{placeholders}}, and an agent is an ordinary one-way node.

2. app/llm.py  (provider interface + the development mock)
     class LLMError(RuntimeError)
     class MockLLM:
         MockLLM(reply=None)
         async complete(prompt: str, system: str | None = None) -> str
             returns `reply` if one was given, else f"[mock] {prompt}"
             records every call in  .calls  as (prompt, system) tuples
     Anything with an async  complete(prompt, system)  is a valid provider.
     Real Gemini will be a second class with the same method (later).

3. app/handlers.py
     async def run_agent(config, context, runtime) -> ({"text": str}, None)
       provider = runtime.llm if runtime is not None else MockLLM()
       text = await provider.complete(config["prompt"], config["system_prompt"])
       Any exception from the provider propagates (the executor retries it
       using config["retry"] and reports the message).

4. app/executor.py
     HANDLERS gains "agent": run_agent
     run_workflow(wf, handlers=None, sleep=asyncio.sleep, runtime=None)
       passes `runtime` (instead of None) as the 3rd argument of every handler.
       This is how tests and, later, the API hand a provider to the Agent node.
"""
import asyncio
import copy
import json
from contextlib import contextmanager
from pathlib import Path

from app.executor import HANDLERS, run_workflow
from app.handlers import (
    run_agent, run_condition, run_http_request, run_schedule_trigger, run_send_message,
)
from app.llm import LLMError, MockLLM
from app.schemas import Workflow
from app.validator import validate_workflow

FIXTURE = Path(__file__).parent / "fixtures" / "rain_alert.json"
TRIGGER = {
    "id": "n1", "type": "schedule_trigger",
    "config": {"time": "08:00", "timezone": "Asia/Kolkata", "repeat": "daily"},
}


# --- helpers ----------------------------------------------------------------

@contextmanager
def raises(exc=Exception):
    """Tiny stand-in for pytest.raises, so the file runs with or without pytest."""
    try:
        yield
    except exc:
        return
    raise AssertionError(f"expected {exc.__name__}")


class Runtime:
    """Stand-in for the object the API will pass: carries the LLM provider."""
    def __init__(self, llm):
        self.llm = llm


def agent_node(node_id="a1", **config):
    config.setdefault("prompt", "Say hello")
    return {"id": node_id, "type": "agent", "config": config}


def message_node(node_id="s1", message="done"):
    return {"id": node_id, "type": "send_message", "config": {"to": "default", "message": message}}


def edge(source, target, handle=None):
    out = {"id": f"{source}-{target}", "source": source, "target": target}
    if handle is not None:
        out["sourceHandle"] = handle
    return out


def workflow(nodes, edges) -> Workflow:
    return Workflow.model_validate({"name": "t", "nodes": nodes, "edges": edges})


def simple_agent_flow(**agent_config) -> Workflow:
    """trigger -> agent -> send message (which shows the agent's text)."""
    return workflow(
        [TRIGGER, agent_node(**agent_config), message_node(message="{{a1.output.text}}")],
        [edge("n1", "a1"), edge("a1", "s1")],
    )


def call_agent(config, llm=None):
    full = {"prompt": "hi", "system_prompt": None, **config}
    runtime = None if llm is None else Runtime(llm)
    return asyncio.run(run_agent(full, {}, runtime))


def run(wf, llm=None, handlers=None, sleeps=None):
    sleeps = [] if sleeps is None else sleeps

    async def fake_sleep(seconds):
        sleeps.append(seconds)

    runtime = None if llm is None else Runtime(llm)
    return asyncio.run(
        run_workflow(wf, handlers or HANDLERS, sleep=fake_sleep, runtime=runtime)
    )


class FlakyLLM:
    """Raises LLMError for the first fail_times calls, then answers."""
    def __init__(self, fail_times, reply="finally"):
        self.fail_times, self.reply, self.calls = fail_times, reply, 0

    async def complete(self, prompt, system=None):
        self.calls += 1
        if self.calls <= self.fail_times:
            raise LLMError(f"model busy (call {self.calls})")
        return self.reply


# --- schema -----------------------------------------------------------------

def test_agent_node_parses_with_defaults():
    wf = workflow([TRIGGER, agent_node(prompt="Summarise")], [edge("n1", "a1")])
    node = wf.nodes[1]
    assert node.type == "agent"
    assert node.config.prompt == "Summarise"
    assert node.config.system_prompt is None
    assert node.config.retry.max_attempts == 1


def test_agent_node_accepts_a_system_prompt_and_retry():
    wf = workflow(
        [TRIGGER, agent_node(prompt="p", system_prompt="Be brief",
                             retry={"max_attempts": 3, "delay_sec": 2})],
        [edge("n1", "a1")],
    )
    cfg = wf.nodes[1].config
    assert cfg.system_prompt == "Be brief"
    assert cfg.retry.max_attempts == 3


def test_agent_prompt_is_required():
    with raises(Exception):
        workflow([TRIGGER, {"id": "a1", "type": "agent", "config": {}}], [edge("n1", "a1")])


def test_agent_prompt_cannot_be_empty():
    with raises(Exception):
        workflow([TRIGGER, agent_node(prompt="")], [edge("n1", "a1")])


def test_agent_config_rejects_unknown_fields():
    with raises(Exception):
        workflow([TRIGGER, agent_node(prompt="p", temperature=0.2)], [edge("n1", "a1")])


def test_agent_prompt_must_be_text():
    with raises(Exception):
        workflow([TRIGGER, agent_node(prompt=123)], [edge("n1", "a1")])


# --- validator (no code change expected) ------------------------------------

def test_a_workflow_with_an_agent_validates():
    assert validate_workflow(simple_agent_flow()) == []


def test_agent_may_use_an_upstream_placeholder():
    wf = workflow(
        [TRIGGER, agent_node(prompt="Date: {{trigger.date}}")],
        [edge("n1", "a1")],
    )
    assert validate_workflow(wf) == []


def test_placeholder_to_a_node_that_is_not_an_ancestor_is_rejected():
    wf = workflow(
        [TRIGGER, agent_node(prompt="{{s1.output.message}}"), message_node()],
        [edge("n1", "a1"), edge("n1", "s1")],
    )
    errors = validate_workflow(wf)
    assert any("a1" in e and "s1" in e for e in errors)


def test_a_disconnected_agent_is_reported():
    wf = workflow([TRIGGER, agent_node()], [])
    assert validate_workflow(wf) != []


# --- the mock LLM -----------------------------------------------------------

def test_mock_llm_echoes_the_prompt_by_default():
    assert asyncio.run(MockLLM().complete("hello")) == "[mock] hello"


def test_mock_llm_returns_a_fixed_reply_when_given_one():
    assert asyncio.run(MockLLM(reply="sunny").complete("anything")) == "sunny"


def test_mock_llm_records_every_call():
    llm = MockLLM()
    asyncio.run(llm.complete("one"))
    asyncio.run(llm.complete("two", "be brief"))
    assert llm.calls == [("one", None), ("two", "be brief")]


def test_mock_llm_is_deterministic():
    llm = MockLLM()
    assert asyncio.run(llm.complete("x")) == asyncio.run(llm.complete("x"))


def test_llm_error_is_a_runtime_error():
    assert issubclass(LLMError, RuntimeError)


# --- the handler ------------------------------------------------------------

def test_handler_returns_the_models_text_and_no_handle():
    output, handle = call_agent({"prompt": "hi"}, MockLLM(reply="hello there"))
    assert output == {"text": "hello there"}
    assert handle is None


def test_handler_passes_prompt_and_system_prompt_to_the_provider():
    llm = MockLLM()
    call_agent({"prompt": "Summarise", "system_prompt": "Be brief"}, llm)
    assert llm.calls == [("Summarise", "Be brief")]


def test_handler_without_a_runtime_falls_back_to_the_mock():
    output, _ = call_agent({"prompt": "hello"})
    assert output == {"text": "[mock] hello"}


def test_handler_lets_provider_errors_propagate():
    try:
        call_agent({}, FlakyLLM(fail_times=1))
    except LLMError as exc:
        assert "model busy" in str(exc)
        return
    raise AssertionError("expected LLMError")


def test_handler_does_not_change_its_config():
    config = {"prompt": "hi", "system_prompt": None, "retry": {"max_attempts": 2, "delay_sec": 1}}
    snapshot = copy.deepcopy(config)
    asyncio.run(run_agent(config, {}, Runtime(MockLLM())))
    assert config == snapshot


# --- wiring -----------------------------------------------------------------

def test_default_handler_table_covers_all_five_node_types():
    assert set(HANDLERS) == {
        "schedule_trigger", "http_request", "condition", "send_message", "agent",
    }
    assert HANDLERS["schedule_trigger"] is run_schedule_trigger
    assert HANDLERS["http_request"] is run_http_request
    assert HANDLERS["condition"] is run_condition
    assert HANDLERS["send_message"] is run_send_message
    assert HANDLERS["agent"] is run_agent


def test_executor_passes_its_runtime_to_every_handler():
    seen = []

    async def spy(config, context, runtime):
        seen.append(runtime)
        return {"text": "x"}, None

    marker = object()
    handlers = {kind: spy for kind in HANDLERS}
    asyncio.run(run_workflow(simple_agent_flow(), handlers, runtime=marker))
    assert seen == [marker, marker, marker]


def test_runtime_defaults_to_none():
    seen = []

    async def spy(config, context, runtime):
        seen.append(runtime)
        return {"text": "x"}, None

    asyncio.run(run_workflow(simple_agent_flow(), {kind: spy for kind in HANDLERS}))
    assert seen == [None, None, None]


# --- the agent inside the real executor -------------------------------------

def test_agent_text_flows_to_the_next_node():
    result = run(simple_agent_flow(prompt="Greet me"), MockLLM(reply="Good morning!"))
    assert result.status == {"n1": "success", "a1": "success", "s1": "success"}
    assert result.context["a1"] == {"text": "Good morning!"}
    assert result.context["s1"]["message"] == "Good morning!"


def test_default_run_uses_the_mock_when_no_runtime_is_given():
    result = run(simple_agent_flow(prompt="Greet me"))
    assert result.context["s1"]["message"] == "[mock] Greet me"


def test_placeholders_in_the_prompt_are_resolved_before_the_llm_sees_them():
    async def weather(config, context, runtime):
        return {"daily": {"precipitation_probability_max": [80]}}, None

    wf = workflow(
        [
            TRIGGER,
            {"id": "n2", "type": "http_request", "config": {"url": "https://example.com"}},
            agent_node(prompt="Rain chance is {{n2.output.daily.precipitation_probability_max.0}}%"),
            message_node(message="{{a1.output.text}}"),
        ],
        [edge("n1", "n2"), edge("n2", "a1"), edge("a1", "s1")],
    )
    llm = MockLLM()
    result = run(wf, llm, {**HANDLERS, "http_request": weather})
    assert llm.calls == [("Rain chance is 80%", None)]
    assert result.status["s1"] == "success"


def test_an_unresolvable_placeholder_fails_the_agent_without_calling_the_llm():
    llm = MockLLM()
    result = run(simple_agent_flow(prompt="{{trigger.missing}}"), llm)
    assert result.status["a1"] == "failed"
    assert "trigger.missing" in result.errors["a1"]
    assert llm.calls == []
    assert result.status["s1"] == "cancelled"


def test_agent_is_retried_with_backoff_using_its_retry_block():
    llm, sleeps = FlakyLLM(fail_times=2), []
    wf = simple_agent_flow(retry={"max_attempts": 3, "delay_sec": 1})
    result = run(wf, llm, sleeps=sleeps)
    assert result.status["a1"] == "success"
    assert result.attempts["a1"] == 3
    assert sleeps == [1, 2]
    assert result.context["s1"]["message"] == "finally"


def test_agent_fails_with_the_providers_message_when_attempts_run_out():
    llm = FlakyLLM(fail_times=99)
    result = run(simple_agent_flow(retry={"max_attempts": 2, "delay_sec": 1}), llm)
    assert result.status["a1"] == "failed"
    assert "model busy (call 2)" in result.errors["a1"]
    assert result.status["s1"] == "cancelled"
    assert llm.calls == 2


def test_agent_without_a_retry_block_gets_one_attempt():
    llm, sleeps = FlakyLLM(fail_times=99), []
    result = run(simple_agent_flow(), llm, sleeps=sleeps)
    assert result.status["a1"] == "failed"
    assert llm.calls == 1
    assert sleeps == []


def test_agent_can_sit_on_a_condition_branch():
    # trigger -> condition -> (true) agent -> message ; (false) nothing runs.
    wf = workflow(
        [
            TRIGGER,
            {"id": "c1", "type": "condition",
             "config": {"left": 80, "operator": "greater_than", "right": 50}},
            agent_node(prompt="It is wet"),
            message_node(message="{{a1.output.text}}"),
        ],
        [edge("n1", "c1"), edge("c1", "a1", "true"), edge("a1", "s1")],
    )
    result = run(wf, MockLLM(reply="Take an umbrella"))
    assert result.status["a1"] == "success"

    wf_false = copy.deepcopy(wf.model_dump(by_alias=True))
    wf_false["nodes"][1]["config"]["left"] = 10
    llm = MockLLM()
    skipped = run(Workflow.model_validate(wf_false), llm)
    assert skipped.status["a1"] == "skipped"
    assert llm.calls == []
