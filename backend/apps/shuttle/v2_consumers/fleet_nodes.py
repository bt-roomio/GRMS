from djangochannelsrestframework.observer.generics import action

from core.schema import paginated
from fleet.models import FleetNode
from fleet.serializers.fleet_node import FleetNodeFilterParams, FleetNodeSerializer
from shuttle.asyncapi import ws_schema
from shuttle.v2_consumers.base_generics import BaseGenericAsyncAPIConsumer


class FleetNodeConsumer(BaseGenericAsyncAPIConsumer):
    """
    Live fleet list. The poller pushes into `fleet_nodes_{tenant_id}` on every
    mesh-state change, which is what turns a freshly enrolled node green.
    """

    queryset = FleetNode.objects.is_active()
    serializer_class = FleetNodeSerializer

    async def accept(self, *args, **kwargs):
        self.subscribers = {}
        await super().accept(*args, **kwargs)

    def get_queryset(self, **kwargs):
        params = FleetNodeFilterParams.check(kwargs.get("query_params") or {})
        query = super().get_queryset(**kwargs).filter(tenant_id=self.tenant_id).select_related("tenant")

        if params.get("id"):
            query = query.filter(id=params["id"])

        return query

    @ws_schema(query_params=FleetNodeFilterParams, reply=paginated(FleetNodeSerializer))
    @action()
    async def list(self, **kwargs):
        return await self.send_list_paginated(**kwargs), 200

    @ws_schema(
        query_params=FleetNodeFilterParams, reply=paginated(FleetNodeSerializer), push=paginated(FleetNodeSerializer)
    )
    @action()
    async def list_subscribe(self, **kwargs):
        await self.send_list_paginated(**kwargs)
        await self.add_group(f"fleet_nodes_{self.tenant_id}")
        self.subscribers[kwargs.get("request_id")] = kwargs

    @action()
    async def list_unsubscribe(self, request_id, **kwargs):
        await self.remove_group(f"fleet_nodes_{self.tenant_id}")
        self.subscribers.pop(request_id, None)

    async def fleet_node_update(self, message):
        self.request_refresh(self.refresh_lists)

    async def refresh_lists(self):
        for request_id, params in list(self.subscribers.items()):
            await self.send_list_paginated(
                action=params.get("action"),
                query_params=params.get("query_params", {}),
                request_id=request_id,
            )
