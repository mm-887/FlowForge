"""Tests for the HTTP handler in app/handlers.py.

Run from the repo root:  python -m pytest tests -v
Needs:  pip install httpx   (and add `httpx` to requirements.txt)

No test touches the real network. httpx.MockTransport answers every request
with a response the test chose.

CONTRACT these tests expect from app/handlers.py:

    import httpx
    from app.handlers import HttpRequestError, run_http_request

    async def run_http_request(config, context, runtime) -> (output, None)

  config    RESOLVED plain dict: {"method": "GET", "url": "...", "retry": {...}}
            The handler sends method + url. It ignores "retry": retrying is the
            executor's job, so the handler makes exactly ONE request per call.
  runtime   None in production (real network). Tests pass any object with a
            `.transport` attribute (an httpx transport); the handler builds its
            httpx.AsyncClient with transport=runtime.transport when runtime is
            not None. This is how tests avoid the network.
  handle    always None (an HTTP node has one outgoing path).

Output rules
  2xx + JSON content-type  -> the parsed body (dict / list / ...), so
                              {{n2.output.daily....}} can walk into it
  2xx + anything else      -> the body as a str
  2xx + empty body         -> ""   (e.g. 204 No Content), whatever the type
  2xx + JSON content-type but malformed body -> HttpRequestError

Failure rules (all raise HttpRequestError, a RuntimeError)
  non-2xx status           message contains the status code, the method and the url
  network failure / timeout (httpx.HTTPError)
                           message contains the method and the url
  The executor catches it, so it fails the node (after retries) with that message.
"""
import asyncio
import copy
import json
from pathlib import Path

import httpx

from app.executor import run_workflow
from app.handlers import HttpRequestError, run_condition, run_http_request, run_send_message
from app.schemas import Workflow

FIXTURE = Path(__file__).parent / "fixtures" / "rain_alert.json"
URL = "https://api.example.com/forecast"
WEATHER = {"daily": {"precipitation_probability_max": [80]}}


# --- helpers ----------------------------------------------------------------

class Runtime:
    """Stand-in for the executor's runtime object: just carries a transport."""
    def __init__(self, transport):
        self.transport = transport


def responding(status=200, json_body=None, text=None, headers=None, seen=None):
    """A transport that answers every request the same way (and records them)."""
    def handler(request: httpx.Request) -> httpx.Response:
        if seen is not None:
            seen.append(request)
        if json_body is not None:
            return httpx.Response(status, json=json_body, headers=headers)
        return httpx.Response(status, text=text or "", headers=headers)
    return httpx.MockTransport(handler)


def failing(exc):
    def handler(request: httpx.Request) -> httpx.Response:
        raise exc
    return httpx.MockTransport(handler)


def sequence(*replies, seen=None):
    """Answers request 1 with replies[0], request 2 with replies[1], ...
    A reply is a status code (int) or an Exception to raise."""
    remaining = list(replies)

    def handler(request: httpx.Request) -> httpx.Response:
        if seen is not None:
            seen.append(request)
        reply = remaining.pop(0)
        if isinstance(reply, Exception):
            raise reply
        if reply == 200:
            return httpx.Response(200, json=WEATHER)
        return httpx.Response(reply, text="server said no")
    return httpx.MockTransport(handler)


def call(transport, method="GET", url=URL, **extra):
    config = {"method": method, "url": url, **extra}
    return asyncio.run(run_http_request(config, {}, Runtime(transport)))


def error_of(transport, method="GET", url=URL) -> str:
    try:
        call(transport, method, url)
    except HttpRequestError as exc:
        return str(exc)
    raise AssertionError("expected HttpRequestError")


# --- what it sends ----------------------------------------------------------

def test_sends_the_configured_method_and_url():
    seen = []
    call(responding(json_body=WEATHER, seen=seen))
    assert len(seen) == 1
    assert seen[0].method == "GET"
    assert str(seen[0].url) == URL


def test_other_methods_are_sent_as_given():
    for method in ["POST", "PUT", "PATCH", "DELETE"]:
        seen = []
        call(responding(json_body={}, seen=seen), method=method)
        assert seen[0].method == method


def test_makes_exactly_one_request_even_with_a_retry_block():
    seen = []
    config_extra = {"retry": {"max_attempts": 5, "delay_sec": 1}}
    call(responding(json_body=WEATHER, seen=seen), **config_extra)
    assert len(seen) == 1


def test_does_not_change_its_config():
    config = {"method": "GET", "url": URL, "retry": {"max_attempts": 3, "delay_sec": 1}}
    snapshot = copy.deepcopy(config)
    asyncio.run(run_http_request(config, {}, Runtime(responding(json_body=WEATHER))))
    assert config == snapshot


# --- what it returns --------------------------------------------------------

def test_json_response_is_returned_parsed():
    output, handle = call(responding(json_body=WEATHER))
    assert output == WEATHER
    assert handle is None


def test_json_list_response_is_returned_as_a_list():
    output, _ = call(responding(json_body=[1, 2, 3]))
    assert output == [1, 2, 3]


def test_text_response_is_returned_as_a_string():
    output, handle = call(responding(text="hello", headers={"content-type": "text/plain"}))
    assert output == "hello"
    assert handle is None


def test_json_looking_text_with_a_text_content_type_stays_text():
    # The content-type decides, not what the body happens to look like.
    output, _ = call(responding(text='{"a": 1}', headers={"content-type": "text/plain"}))
    assert output == '{"a": 1}'


def test_json_content_type_with_charset_still_counts_as_json():
    output, _ = call(
        responding(text='{"a": 1}', headers={"content-type": "application/json; charset=utf-8"})
    )
    assert output == {"a": 1}


def test_empty_body_returns_an_empty_string():
    transport = httpx.MockTransport(lambda request: httpx.Response(204))
    output, _ = call(transport)
    assert output == ""


def test_malformed_json_with_a_json_content_type_is_an_error():
    transport = responding(text="{not json", headers={"content-type": "application/json"})
    message = error_of(transport)
    assert "GET" in message and URL in message


# --- failures ---------------------------------------------------------------

def test_non_2xx_raises_with_status_method_and_url():
    for status in [400, 404, 500, 503]:
        message = error_of(responding(status=status, text="nope"))
        assert str(status) in message
        assert "GET" in message
        assert URL in message


def test_error_is_a_runtime_error():
    assert issubclass(HttpRequestError, RuntimeError)


def test_every_2xx_status_is_success():
    for status in [200, 201, 202]:
        output, _ = call(responding(status=status, json_body={"ok": True}))
        assert output == {"ok": True}


def test_connection_failure_raises_with_method_and_url():
    message = error_of(failing(httpx.ConnectError("connection refused")), method="POST")
    assert "POST" in message and URL in message


def test_timeout_raises_with_method_and_url():
    message = error_of(failing(httpx.ReadTimeout("timed out")))
    assert "GET" in message and URL in message


def test_cancellation_is_not_swallowed():
    # Cancellation must propagate so a cancelled run actually stops.
    transport = failing(asyncio.CancelledError())
    try:
        call(transport)
    except asyncio.CancelledError:
        return
    raise AssertionError("CancelledError was swallowed or wrapped")


# --- the real handler inside the real executor ------------------------------
# The executor passes runtime=None, so these wrap the handler to supply the
# mock transport. Condition and Send message are the real ones.

def rain_alert(max_attempts=None, delay_sec=None) -> Workflow:
    with open(FIXTURE, encoding="utf-8") as f:
        raw = copy.deepcopy(json.load(f))
    if max_attempts is not None:
        raw["nodes"][1]["config"]["retry"] = {"max_attempts": max_attempts, "delay_sec": delay_sec}
    return Workflow.model_validate(raw)


def handlers_over(transport):
    async def http(config, context, runtime):
        return await run_http_request(config, context, Runtime(transport))

    async def trigger(config, context, runtime):
        return {"ok": True}, None

    return {
        "schedule_trigger": trigger,
        "http_request": http,
        "condition": run_condition,
        "send_message": run_send_message,
    }


def run(wf, transport, sleeps=None):
    sleeps = [] if sleeps is None else sleeps

    async def fake_sleep(seconds):
        sleeps.append(seconds)

    return asyncio.run(run_workflow(wf, handlers_over(transport), sleep=fake_sleep))


def test_rain_alert_end_to_end_with_a_mocked_api():
    result = run(rain_alert(), responding(json_body=WEATHER))
    assert result.status == {
        "n1": "success", "n2": "success", "n3": "success",
        "n4": "success", "n5": "skipped",
    }
    assert result.context["n2"] == WEATHER
    assert result.context["n4"]["message"] == "Rain chance today is 80%. Take an umbrella!"


def test_a_500_then_a_200_succeeds_on_retry():
    seen, sleeps = [], []
    result = run(rain_alert(3, 1), sequence(500, 200, seen=seen), sleeps)
    assert result.status["n2"] == "success"
    assert result.attempts["n2"] == 2
    assert len(seen) == 2
    assert sleeps == [1]
    assert result.errors == {}


def test_a_timeout_then_a_200_succeeds_on_retry():
    result = run(rain_alert(3, 1), sequence(httpx.ReadTimeout("slow"), 200))
    assert result.status["n2"] == "success"
    assert result.attempts["n2"] == 2


def test_persistent_500_fails_the_node_after_all_attempts():
    seen, sleeps = [], []
    result = run(rain_alert(3, 1), sequence(500, 500, 500, seen=seen), sleeps)
    assert result.status["n2"] == "failed"
    assert len(seen) == 3
    assert sleeps == [1, 2]
    assert "500" in result.errors["n2"]
    assert result.status["n3"] == "cancelled"


def test_a_404_without_a_retry_block_fails_after_one_request():
    seen = []
    result = run(rain_alert(), responding(status=404, text="missing", seen=seen))
    assert result.status["n2"] == "failed"
    assert "404" in result.errors["n2"]
    assert len(seen) == 1
