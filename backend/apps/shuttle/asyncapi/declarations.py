"""How a WebSocket action describes itself for the AsyncAPI document.

A frame on ``/api/ws/v2/`` is ``{"stream": <name>, "payload": {"action", "request_id", ...}}``; the
consumer answers with ``{"stream", "payload": {"action", "request_id", "response_status", "errors",
"data"}}``. Only the variable parts are declared here: what the client sends besides ``action`` and
``request_id``, what ``data`` holds in the reply, and what the server keeps pushing afterwards.
"""

from dataclasses import dataclass
from typing import Any

# ``reply`` default: the action sends no reply (the unsubscribe actions).
NO_REPLY: Any = object()


@dataclass(frozen=True)
class WsAction:
    # Serializer validating ``payload.query_params``.
    query_params: Any = None
    # Serializer of extra top-level ``payload`` fields (``pk`` and the like).
    request: Any = None
    # ``data`` of the reply: a serializer (``many=True`` for lists), ``core.schema.paginated(...)``,
    # keyed/either/both, a raw JSON schema dict, ``None`` for ``"data": null``, or NO_REPLY.
    reply: Any = NO_REPLY
    # ``data`` of the messages pushed after the reply while the subscription lives; same forms as reply.
    push: Any = None
    # ``action`` of the pushed messages; empty means the action's own name.
    push_actions: tuple[str, ...] = ()


@dataclass(frozen=True)
class keyed:  # noqa: N801
    """``{<key>: [item, ...]}``: history grouped by telemetry key."""

    item: Any


class either:  # noqa: N801
    """One of several shapes (``oneOf``)."""

    def __init__(self, *options):
        self.options = options


class both:  # noqa: N801
    """All of several shapes (``allOf``), e.g. a params serializer plus a raw extra field."""

    def __init__(self, *parts):
        self.parts = parts


def point(ts: str = "ts") -> dict:
    """``{"key_name", <ts>, "value"}``: one telemetry or attribute value pushed as it changes."""
    return {
        "type": "object",
        "properties": {"key_name": {"type": "string"}, ts: {"type": "string", "format": "date-time"}, "value": {}},
    }


ANY_OBJECT: dict = {"type": "object"}


def ws_schema(**kwargs):
    """Declare a ``@action`` method's messages, see WsAction. Goes above ``@action()``."""
    declaration = WsAction(**kwargs)

    def decorator(func):
        func.ws_schema = declaration
        return func

    return decorator
