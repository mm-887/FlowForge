import httpx

from app.llm import MockLLM


class ConditionError(ValueError):
    """Raised when a condition cannot be evaluated (wrong types, unknown operator)."""


def _is_number(value) -> bool:
    """True for int and float, but not bool."""
    return isinstance(value, (int, float)) and not isinstance(value, bool)


async def run_schedule_trigger(config, context, runtime):
    """Succeeds with a fixed output, follows every edge."""
    return {"ok": True}, None



async def run_condition(config, context, runtime):
    left, operator, right = config["left"], config["operator"], config["right"]

    def fail(reason: str) -> ConditionError:
        """One message format, naming the operator and both values."""
        return ConditionError(
            f"condition '{operator}' cannot compare {left!r} and {right!r}: {reason}"
        )

    if operator == "equals":
        result = left == right
    elif operator == "not_equals":
        result = left != right
    elif operator in ("greater_than", "less_than"):
        if not (_is_number(left) and _is_number(right)):
            raise fail("both sides must be numbers")
        result = left > right if operator == "greater_than" else left < right
    elif operator == "contains":
        if isinstance(left, str):
            if not isinstance(right, str):
                raise fail("text can only contain text")
            result = right in left
        elif isinstance(left, list):
            result = right in left
        else:
            raise fail("the left side must be text or a list")
    else:
        raise ConditionError(f"unknown operator '{operator}'")

    return {"result": result}, ("true" if result else "false")


async def run_send_message(config, context, runtime):
    return {"to": config["to"], "message": config["message"]}, None


class HttpRequestError(RuntimeError):
    """Raised when an HTTP request fails."""


async def run_http_request(config, context, runtime):
    method = config["method"]
    url = config["url"]
    transport = runtime.transport if runtime is not None else None

    async with httpx.AsyncClient(
        transport=transport, timeout=10, follow_redirects=True
    ) as client:
        try:
            response = await client.request(method, url)
        except httpx.HTTPError as exc:
            raise HttpRequestError(f"{method} {url} failed: {exc!r}") from exc

    if not response.is_success:
        raise HttpRequestError(
            f"{method} {url} failed with status {response.status_code}"
        )


    if not response.content:
        return "", None
    if "json" in response.headers.get("content-type", ""):
        try:
            return response.json(), None
        except ValueError as exc:
            raise HttpRequestError(
                f"{method} {url} returned invalid JSON: {exc}"
            ) from exc
    return response.text, None


async def run_agent(config, context, runtime):
    provider = runtime.llm if runtime is not None else MockLLM()
    text = await provider.complete(config["prompt"], system=config["system_prompt"])
    return ({"text": text}, None)