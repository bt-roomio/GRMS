"""AsyncAPI 3.0 document of the WebSocket API, built from the consumers.

Streams come from ``Demultiplexer.applications``, actions from each consumer's ``available_actions``
(djangochannelsrestframework), their messages from ``@ws_schema`` / ``ws_actions``. Serializers are
turned into JSON schemas by drf-spectacular, so REST and WebSocket share the same components.
"""

from copy import deepcopy
from typing import Any, Literal, cast

from django.conf import settings

from drf_spectacular.generators import SchemaGenerator
from drf_spectacular.plumbing import force_instance, is_list_serializer
from drf_spectacular.settings import spectacular_settings
from rest_framework.serializers import Serializer
from rest_framework.views import APIView

from core.schema import AutoSchema
from shuttle.asyncapi import terminal
from shuttle.asyncapi.declarations import NO_REPLY, WsAction, both, either, keyed

WS_PATH = "/api/ws/v2/"
CHANNEL = "v2"
Direction = Literal["request", "response"]
PK = {"type": "object", "properties": {"pk": {"type": "string", "format": "uuid"}}, "required": ["pk"]}

# Actions djangochannelsrestframework mixins define; a consumer cannot decorate them.
BUILTIN_ACTIONS = {
    "retrieve": lambda serializer: WsAction(request=PK, reply=serializer),
    "subscribe_instance": lambda serializer: WsAction(
        request=PK, reply=None, push=either(serializer, PK), push_actions=("update", "delete")
    ),
    "unsubscribe_instance": lambda serializer: WsAction(request=PK, reply=None),
}


class MissingDeclarationError(Exception):
    pass


def declaration_of(consumer, name: str) -> WsAction | None:
    declared = getattr(consumer, "ws_actions", {}).get(name)
    if declared is not None:
        return declared
    method = getattr(consumer, consumer.available_actions[name])
    declared = getattr(method, "ws_schema", None)
    if declared is not None:
        return declared
    if name in BUILTIN_ACTIONS and getattr(consumer, "serializer_class", None):
        return BUILTIN_ACTIONS[name](consumer.serializer_class)
    if name.endswith("unsubscribe"):
        return WsAction()
    return None


class _Schemas:
    """drf-spectacular outside of a view: serializers -> refs into one component registry."""

    def __init__(self):
        self.generator = SchemaGenerator()
        self.auto = AutoSchema()
        self.auto.registry = self.generator.registry
        view: Any = APIView()  # no request: serializers see a context without one
        view.request = None
        view.kwargs = {}
        self.auto.view = view
        self.auto.method = "GET"
        self.auto.path = self.auto.path_regex = WS_PATH

    def of(self, value, direction: Direction) -> dict:
        if value is None:
            return {"type": "null"}
        if isinstance(value, dict):  # a raw JSON schema
            return value
        if isinstance(value, keyed):
            return {
                "type": "object",
                "additionalProperties": {"type": "array", "items": self.of(value.item, direction)},
            }
        if isinstance(value, either):
            return {"oneOf": [self.of(option, direction) for option in value.options]}
        if isinstance(value, both):
            return {"allOf": [self.of(part, direction) for part in value.parts]}
        serializer = force_instance(value)
        if is_list_serializer(serializer):
            return {
                "type": "array",
                "items": self.auto.resolve_serializer(cast(Serializer, serializer.child), direction).ref,
            }
        return self.auto.resolve_serializer(serializer, direction).ref

    def components(self) -> dict:
        result: dict[str, Any] = {"openapi": "3.0.3", "paths": {}, "components": self.generator.registry.build({})}
        for hook in spectacular_settings.POSTPROCESSING_HOOKS:
            result = hook(result=result, generator=self.generator, request=None, public=True)
        return {name: to_json_schema(schema) for name, schema in result["components"].get("schemas", {}).items()}


def to_json_schema(schema):
    """OpenAPI 3.0 ``nullable`` -> JSON Schema, which AsyncAPI schemas are."""
    if isinstance(schema, list):
        return [to_json_schema(item) for item in schema]
    if not isinstance(schema, dict):
        return schema
    schema = {key: to_json_schema(value) for key, value in schema.items()}
    if schema.pop("nullable", False):
        if "type" in schema and "enum" not in schema:
            schema["type"] = [schema["type"], "null"]
        else:
            schema = {"oneOf": [schema, {"type": "null"}]}
    return schema


def _frame(stream: str, payload: dict) -> dict:
    return {
        "type": "object",
        "required": ["stream", "payload"],
        "properties": {"stream": {"const": stream}, "payload": payload},
    }


def _reply_payload(actions: list[str], data: dict) -> dict:
    action = {"type": "string"} if not actions else {"const": actions[0]} if len(actions) == 1 else {"enum": actions}
    return {
        "type": "object",
        "required": ["action", "request_id", "response_status", "errors", "data"],
        "properties": {
            "action": action,
            "request_id": {"type": "string"},
            "response_status": {"type": "integer"},
            "errors": {"type": "array", "items": {}},
            "data": data,
        },
    }


def _request_payload(name: str, declared: WsAction, schemas: _Schemas) -> dict:
    properties = {"action": {"const": name}, "request_id": {"type": "string"}}
    if declared.query_params is not None:
        properties["query_params"] = schemas.of(declared.query_params, "request")
    payload = {"type": "object", "required": ["action", "request_id"], "properties": properties}
    if declared.request is not None:
        payload = {"allOf": [payload, schemas.of(declared.request, "request")]}
    return payload


def build_document(strict: bool = False) -> dict:
    """The document without ``servers``; ``strict`` fails on an undeclared action."""
    from shuttle.demultiplexer import Demultiplexer

    schemas = _Schemas()
    messages: dict[str, dict] = {
        "error": {
            "name": "error",
            "title": "Error reply",
            "summary": "Sent instead of the reply when an action fails: validation, permissions, unknown action.",
            "payload": {
                "type": "object",
                "required": ["stream", "payload"],
                "properties": {
                    "stream": {"type": "string"},
                    "payload": _reply_payload([], {"type": "null"}),
                },
            },
        }
    }
    operations: dict[str, dict] = {}
    tags = []

    for stream, application in Demultiplexer.applications.items():
        consumer = application.consumer_class
        tags.append({"name": stream})
        for name in sorted(consumer.available_actions):
            declared = declaration_of(consumer, name)
            if declared is None:
                if strict:
                    raise MissingDeclarationError(f"{consumer.__name__}.{name}: add @ws_schema(...)")
                declared = WsAction(reply={})
            key = f"{stream}.{name}"
            messages[key] = {
                "name": key,
                "title": f"{stream} · {name}",
                "payload": _frame(stream, _request_payload(name, declared, schemas)),
            }
            operation = {
                "action": "send",
                "channel": {"$ref": f"#/channels/{CHANNEL}"},
                "title": f"{stream}: {name}",
                "tags": [{"name": stream}],
                "messages": [{"$ref": f"#/channels/{CHANNEL}/messages/{key}"}],
            }
            if declared.reply is not NO_REPLY:
                messages[f"{key}.reply"] = {
                    "name": f"{key}.reply",
                    "title": f"{stream} · {name} · reply",
                    "payload": _frame(stream, _reply_payload([name], schemas.of(declared.reply, "response"))),
                }
                operation["reply"] = {
                    "channel": {"$ref": f"#/channels/{CHANNEL}"},
                    "messages": [
                        {"$ref": f"#/channels/{CHANNEL}/messages/{key}.reply"},
                        {"$ref": f"#/channels/{CHANNEL}/messages/error"},
                    ],
                }
            operations[key] = operation

            if declared.push is not None:
                actions = list(declared.push_actions or (name,))
                messages[f"{key}.push"] = {
                    "name": f"{key}.push",
                    "title": f"{stream} · {name} · update",
                    "summary": f"Pushed with the request_id of `{name}` until the matching unsubscribe.",
                    "payload": _frame(stream, _reply_payload(actions, schemas.of(declared.push, "response"))),
                }
                operations[f"{key}.push"] = {
                    "action": "receive",
                    "channel": {"$ref": f"#/channels/{CHANNEL}"},
                    "title": f"{stream}: {name} updates",
                    "tags": [{"name": stream}],
                    "messages": [{"$ref": f"#/channels/{CHANNEL}/messages/{key}.push"}],
                }

    return {
        "asyncapi": "3.0.0",
        "info": {
            "title": f"{settings.SPECTACULAR_SETTINGS['TITLE']} WebSocket",
            "version": settings.SPECTACULAR_SETTINGS["VERSION"],
            "description": (
                'One socket, many streams: every frame is `{"stream": <name>, "payload": {...}}`. '
                "`request_id` links a reply and later updates to the request.\n\n"
                "REST API: [Swagger UI](/api/v1/swagger/) · [ReDoc](/api/v1/redoc/)"
            ),
            "tags": [*tags, terminal.TAG],
        },
        "defaultContentType": "application/json",
        "channels": {
            CHANNEL: {
                "address": WS_PATH,
                "title": "Demultiplexed socket",
                "messages": {key: {"$ref": f"#/components/messages/{key}"} for key in messages},
                "bindings": {"ws": {"query": {"type": "object", "properties": {"token": {"type": "string"}}}}},
            },
            terminal.CHANNEL: terminal.channel(),
        },
        "operations": {**operations, **terminal.operations()},
        "components": {
            "schemas": schemas.components(),
            "messages": {**messages, **terminal.MESSAGES},
            "securitySchemes": {
                "jwt": {
                    "type": "httpApiKey",
                    "name": "token",
                    "in": "query",
                    "description": "JWT access token from POST /api/v1/users/access-token/.",
                }
            },
        },
    }


def build_asyncapi(host: str, secure: bool, document: dict | None = None) -> dict:
    """The document for a server: ``document`` is a ``build_document()`` result to reuse."""
    document = deepcopy(document if document is not None else build_document())
    document["servers"] = {
        "default": {
            "host": host,
            "protocol": "wss" if secure else "ws",
            "security": [{"$ref": "#/components/securitySchemes/jwt"}],
        }
    }
    for channel in document["channels"].values():
        channel["servers"] = [{"$ref": "#/servers/default"}]
    return document
