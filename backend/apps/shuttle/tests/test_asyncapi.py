"""The AsyncAPI document of the WebSocket API (/api/v1/asyncapi.json)."""

import json
from pathlib import Path
from unittest import mock

from django.test import TestCase, override_settings
from django.urls import reverse
from jsonschema import Draft7Validator
from jsonschema.protocols import Validator
from referencing import Registry
from referencing.jsonschema import DRAFT7

from shuttle.asyncapi.generator import build_asyncapi, build_document
from shuttle.views import asyncapi as asyncapi_views

# The official schema: schemas/3.0.0.json of @asyncapi/specs 6.11.1, minified.
SPEC = Path(__file__).parent / "schemas" / "asyncapi-3.0.0.json"


def spec_validator() -> Validator:
    spec = json.loads(SPEC.read_text())
    # The bundled definitions point at each other by $id.
    resources = []
    stack = [spec]
    while stack:
        node = stack.pop()
        if isinstance(node, dict):
            if isinstance(node.get("$id"), str):
                resources.append((node["$id"], DRAFT7.create_resource(node)))
            stack.extend(node.values())
        elif isinstance(node, list):
            stack.extend(node)
    return Draft7Validator(spec, registry=Registry().with_resources(resources))


def refs(node):
    if isinstance(node, dict):
        if isinstance(node.get("$ref"), str):
            yield node["$ref"]
        for value in node.values():
            yield from refs(value)
    elif isinstance(node, list):
        for value in node:
            yield from refs(value)


def resolve(document: dict, ref: str):
    node = document
    for part in ref.removeprefix("#/").split("/"):
        node = node[part.replace("~1", "/").replace("~0", "~")]
    return node


class AsyncApiDocumentTest(TestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        # strict: an action without @ws_schema fails the build.
        cls.document = build_asyncapi("testserver", secure=True, document=build_document(strict=True))

    def test_matches_asyncapi_spec(self):
        errors = [
            f"{'/'.join(map(str, error.absolute_path))}: {error.message}"
            for error in spec_validator().iter_errors(self.document)
        ]
        self.assertEqual(errors, [])

    def test_refs_resolve(self):
        for ref in sorted(set(refs(self.document))):
            with self.subTest(ref=ref):
                resolve(self.document, ref)

    def test_serializer_components_are_shared_with_rest(self):
        message = self.document["components"]["messages"]["rooms.list.reply"]
        data = message["payload"]["properties"]["payload"]["properties"]["data"]
        self.assertEqual(data, {"$ref": "#/components/schemas/PaginatedRoomList"})
        self.assertIn("Room", self.document["components"]["schemas"])

    def test_subscriptions_document_their_updates(self):
        self.assertEqual(self.document["operations"]["rooms.list_subscribe.push"]["action"], "receive")
        self.assertNotIn("reply", self.document["operations"]["rooms.list_unsubscribe"])


class AsyncApiViewTest(TestCase):
    @override_settings(ALLOWED_HOSTS=["grms.example.com"])
    def test_document_names_the_requesting_server(self):
        response = self.client.get(
            reverse("asyncapi-schema"), HTTP_HOST="grms.example.com", HTTP_X_FORWARDED_PROTO="https"
        )
        self.assertEqual(response.status_code, 200)
        server = response.json()["servers"]["default"]
        self.assertEqual((server["host"], server["protocol"]), ("grms.example.com", "wss"))

    def test_ui_loads_the_document(self):
        response = self.client.get(reverse("asyncapi-ui"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, reverse("asyncapi-schema"))

    def test_ui_prefers_the_bundle_in_static(self):
        """The Docker image ships the bundle; a checkout without it falls back to the CDN."""
        self.addCleanup(asyncapi_views.ui_assets.cache_clear)
        for found, expected in ((True, "/static/asyncapi/"), (False, "https://cdn.jsdelivr.net/")):
            asyncapi_views.ui_assets.cache_clear()
            with self.subTest(found=found), mock.patch.object(asyncapi_views.finders, "find", return_value=found):
                response = self.client.get(reverse("asyncapi-ui"))
                self.assertContains(response, f'<script src="{expected}')

    def test_rest_docs_load_assets_locally(self):
        response = self.client.get(reverse("schema-swagger-ui"))
        self.assertContains(response, "/static/drf_spectacular_sidecar/")
        self.assertNotContains(response, "cdn.jsdelivr.net")
