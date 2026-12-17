from django.db.models import Prefetch
from djangochannelsrestframework.observer.generics import action

from core.schema import paginated
from main.models import Device
from main.serializers.device import GatewayListSerializer
from shuttle.asyncapi import ws_schema
from shuttle.models import AttributeKv
from shuttle.v2_consumers.base_generics import BaseGenericAsyncAPIConsumer

PAGE = {
    "type": "object",
    "properties": {"page": {"type": "integer", "default": 1}, "size": {"type": "integer", "default": 15}},
}


class GatewayConsumer(BaseGenericAsyncAPIConsumer):
    queryset = Device.objects.is_active().filter(additional_info__gateway=True)
    serializer_class = GatewayListSerializer

    async def accept(self, *args, **kwargs):
        self.subscribers = {}
        await super().accept(*args, **kwargs)

    def get_queryset(self, **kwargs):
        qs = super().get_queryset(**kwargs).filter(tenant_id=self.tenant_id)

        attrs = AttributeKv.objects.filter(
            attribute_type__in=(AttributeKv.SERVER_SCOPE, AttributeKv.SHARED_SCOPE),
            attribute_key__in=("active", "active_connectors", "inactive_connectors"),
            entity__in=qs,
        )

        return qs.prefetch_related(Prefetch("attribute_kvs", queryset=attrs))

    @ws_schema(reply=GatewayListSerializer(many=True))
    @action()
    def list(self, **kwargs):
        return self.get_data(**kwargs), 200

    async def get_latest_activity(self, message):
        updates = message.get("updates") or ([message["update"]] if message.get("update") else [])
        relevant_keys = {"active", "active_connectors", "inactive_connectors"}
        if not any(u.get("key_name") in relevant_keys for u in updates):
            return
        self.request_refresh(self.refresh_lists)

    async def device_latest_activity(self, _):
        self.request_refresh(self.refresh_lists)

    async def refresh_lists(self):
        for request_id, params in list(self.subscribers.items()):
            await self.send_list_paginated(
                action=params.get("action"),
                query_params=params.get("query_params", {}),
                request_id=request_id,
            )

    @ws_schema(query_params=PAGE, reply=paginated(GatewayListSerializer), push=paginated(GatewayListSerializer))
    @action()
    async def list_subscribe(self, **kwargs):
        await self.send_list_paginated(**kwargs)
        await self.add_group(f"attribute_kv_updates_{self.tenant_id}")
        await self.add_group(f"device_{self.tenant_id}")
        self.subscribers[kwargs.get("request_id")] = kwargs

    @action()
    async def list_unsubscribe(self, request_id, **kwargs):
        await self.remove_group(f"attribute_kv_updates_{self.tenant_id}")
        await self.remove_group(f"device_{self.tenant_id}")
        self.subscribers.pop(request_id, None)
