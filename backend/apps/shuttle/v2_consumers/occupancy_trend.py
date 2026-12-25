import asyncio
import logging

from asgiref.sync import sync_to_async
from djangochannelsrestframework.mixins import action

from shuttle.asyncapi import ws_schema
from shuttle.models import TsKv
from shuttle.serializers.occupancy_trend import OccupancyTrendParams, OccupancyTrendSerializer
from shuttle.services.occupancy_trend import OccupancyTrendQuery, get_occupancy_trend
from shuttle.v2_consumers.base_generics import BaseGenericAsyncAPIConsumer

logger = logging.getLogger(__name__)


class OccupancyTrendConsumer(BaseGenericAsyncAPIConsumer):
    """Widget data: the whole period at once, then an update every minute."""

    queryset = TsKv.objects.all()
    serializer_class = OccupancyTrendSerializer
    update_interval = 60.0

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        # request_id -> the task serving that subscription
        self._feeds: dict[str, asyncio.Task] = {}

    @ws_schema(query_params=OccupancyTrendParams, reply=OccupancyTrendSerializer, push=OccupancyTrendSerializer)
    @action()
    async def list_subscribe(self, request_id, action, query_params=None, **kwargs):
        # Before the validation: a rejected request must not leave the previous filters on screen.
        self._stop_feed(request_id)
        query = await sync_to_async(OccupancyTrendParams.to_query)(query_params, self.tenant_id)
        self._feeds[request_id] = asyncio.create_task(self._feed(query, action, request_id))

    @action()
    async def list_unsubscribe(self, request_id, **kwargs):
        self._stop_feed(request_id)

    async def _feed(self, query: OccupancyTrendQuery, action, request_id):
        shown = False
        while True:
            try:
                result = await sync_to_async(get_occupancy_trend)(query)
                await self.reply(data=OccupancyTrendSerializer(result).data, action=action, request_id=request_id)
                shown = True
            except Exception:
                logger.exception("occupancy_trend: loading for %s failed", request_id)
                if not shown:
                    await self.reply(
                        action=action,
                        errors=["Failed to load the data, retrying in a minute."],
                        status=500,
                        request_id=request_id,
                    )
            await asyncio.sleep(self.update_interval)

    def _stop_feed(self, request_id):
        task = self._feeds.pop(request_id, None)
        if task is not None:
            task.cancel()

    def cancel_background_tasks(self):
        super().cancel_background_tasks()
        for request_id in list(self._feeds):
            self._stop_feed(request_id)
