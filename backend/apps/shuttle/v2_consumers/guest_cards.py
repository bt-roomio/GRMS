from asgiref.sync import sync_to_async
from djangochannelsrestframework.mixins import ListModelMixin
from djangochannelsrestframework.observer.generics import ObserverModelInstanceMixin, action

from access_manager.models import GuestCard
from core.schema import paginated
from shuttle.asyncapi import ws_schema
from shuttle.serializers.guest_cards import GuestCardFilterParams, GuestCardSerializer
from shuttle.v2_consumers.base_generics import BaseGenericAsyncAPIConsumer


class GuestCardConsumer(ListModelMixin, ObserverModelInstanceMixin, BaseGenericAsyncAPIConsumer):
    queryset = GuestCard.objects.all()
    serializer_class = GuestCardSerializer

    async def accept(self, *args, **kwargs):
        self.subscribers = {}
        await super().accept(*args, **kwargs)

    @ws_schema(query_params=GuestCardFilterParams, reply=paginated(GuestCardSerializer))
    @action()
    def list(self, **kwargs):  # pyright: ignore
        res = self.get_data_paginated(**kwargs)
        return res, 200

    def get_queryset(self, **kwargs):
        query = super().get_queryset(**kwargs)
        params = GuestCardFilterParams.check(data=kwargs.get("query_params", {}))
        query = query.list(  # pyright: ignore
            tenant_id=self.tenant_id, room=params.get("room"), sort_by=params.get("sort_by", [])
        )
        return query

    async def get_list_activity(self, message, **kwargs):
        self.request_refresh(self.refresh_lists)

    async def refresh_lists(self):
        for request_id, params in list(self.subscribers.items()):
            data = await sync_to_async(self.get_data_paginated)(query_params=params)
            await self.reply(data=data, action="list_subscribe", request_id=request_id)

    @ws_schema(
        query_params=GuestCardFilterParams, reply=paginated(GuestCardSerializer), push=paginated(GuestCardSerializer)
    )
    @action()
    async def list_subscribe(self, **kwargs):
        await self.send_list_paginated(**kwargs)
        await self.add_group(f"guest_cards_{self.tenant_id}")
        self.subscribers[kwargs.get("request_id")] = kwargs.get("query_params")

    @action()
    async def list_unsubscribe(self, request_id, **kwargs):
        self.subscribers.pop(request_id, None)
        if not self.subscribers:
            await self.remove_group(f"guest_cards_{self.tenant_id}")
