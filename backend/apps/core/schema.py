"""OpenAPI schema helpers for drf-spectacular."""

import re
from functools import cache

from drf_spectacular import openapi
from drf_spectacular.utils import inline_serializer
from rest_framework import serializers
from rest_framework.generics import GenericAPIView

_DETAIL_PATH = re.compile(r"\{\w+\}/?$")
# A variable directly followed by another one, as in rpc/{tenant_id}/{room_number}/.
_LEADING_VARIABLE = re.compile(r"\{(\w+)\}/\{")


class AutoSchema(openapi.AutoSchema):
    """Project schema class (``REST_FRAMEWORK["DEFAULT_SCHEMA_CLASS"]``).

    Most views are plain ``APIView``s: their shapes come only from ``@extend_schema``.
    """

    def _get_serializer(self):
        # A plain APIView method without @extend_schema documents no body. That is a
        # decision, not a mistake, so skip the "unable to guess serializer" error.
        view = self.view
        if not isinstance(view, GenericAPIView) and not any(
            hasattr(view, attr) for attr in ("get_serializer", "get_serializer_class", "serializer_class")
        ):
            return None
        return super()._get_serializer()

    def get_operation_id(self):
        # The list and the detail APIView both map GET to "retrieve"; name the list one "list".
        operation_id = super().get_operation_id()
        if self.method == "GET" and operation_id.endswith("_retrieve") and not _DETAIL_PATH.search(self.path):
            operation_id = operation_id.removesuffix("_retrieve") + "_list"
        # One view under several URLs that differ only in their variables (tenant_id vs hotel_id).
        if match := _LEADING_VARIABLE.search(self.path):
            base, _, action = operation_id.rpartition("_")
            operation_id = f"{base}_by_{match.group(1)}_{action}"
        return operation_id


@cache
def paginated(serializer_class: type[serializers.Serializer]) -> serializers.Serializer:
    """Schema of the ``{"count", "results"}`` envelope built by ``core.utils.pagination.pagination``.

    Cached so every endpoint listing the same serializer shares one component.
    """
    meta = getattr(serializer_class, "Meta", None)
    name = getattr(meta, "ref_name", None) or serializer_class.__name__.removesuffix("Serializer")
    return inline_serializer(
        name=f"Paginated{name}List",
        fields={"count": serializers.IntegerField(), "results": serializer_class(many=True)},
    )
