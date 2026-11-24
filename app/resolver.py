import re
from typing import Any


class ResolveError(ValueError):
    """Raised when a placeholder cannot be resolved."""


# Captures the whole path inside {{ ... }}, e.g. "n2.output.daily.0".
# (validator.py has its own PLACEHOLDER_RE that captures only the node id.)
PLACEHOLDER_RE = re.compile(r"\{\{\s*(\w[^}]*?)\s*\}\}")


def lookup(path: str, context: dict[str, Any]) -> Any:
    """Walk a placeholder path through the run context and return the value.

    "trigger.fire_time"    -> context["trigger"]["fire_time"]
    "n2.output.daily.0"    -> context["n2"]["daily"][0]  ("output" is syntax
                              meaning "this node's output"; it is not a key)

    Every error names the full placeholder so the user can find it.
    """
    head, *rest = path.split(".")
    label = "{{" + path + "}}"

    if head not in context:
        raise ResolveError(f"{label}: '{head}' has no output (unknown node, or it did not run)")

    if head != "trigger":
        if not rest or rest[0] != "output":
            raise ResolveError(f"{label}: a node reference must read '{head}.output...'")
        rest = rest[1:]

    value = context[head]
    for part in rest:
        if isinstance(value, dict):
            if part not in value:
                raise ResolveError(f"{label}: no key '{part}'")
            value = value[part]
        elif isinstance(value, list):
            try:
                value = value[int(part)]
            except ValueError:
                raise ResolveError(f"{label}: '{part}' is not a list index") from None
            except IndexError:
                raise ResolveError(f"{label}: index {part} is out of range") from None
        else:
            raise ResolveError(f"{label}: cannot read '{part}' of a value that has no fields")
    return value


def resolve_string(text: str, context: dict[str, Any]) -> Any:
    """Resolve placeholders in a string using the given context.

    A string that is only one placeholder returns the raw value (type kept);
    placeholders inside other text are inserted as strings.
    """
    match = PLACEHOLDER_RE.fullmatch(text)
    if match:
        return lookup(match.group(1), context)

    def substitute(m):
        return str(lookup(m.group(1), context))

    return PLACEHOLDER_RE.sub(substitute, text)


def resolve(value, context: dict[str, Any]) -> Any:
    """Resolve placeholders in a value using the given context."""
    if isinstance(value, str):
        return resolve_string(value, context)
    elif isinstance(value, list):
        return [resolve(item, context) for item in value]
    elif isinstance(value, dict):
        return {key: resolve(val, context) for key, val in value.items()}
    else:
        return value
