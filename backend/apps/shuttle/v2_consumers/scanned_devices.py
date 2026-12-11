from asgiref.sync import sync_to_async
from djangochannelsrestframework.observer.generics import action

from shuttle.asyncapi import ws_schema
from shuttle.consumers.aggregations.scanned_devices import main_scanned_devices
from shuttle.v2_consumers.base_generics import BaseGenericAsyncAPIConsumer

# The gateway's connector configuration, filtered and paged in Python (no serializer behind it).
SCAN_QUERY = {
    "type": "object",
    "required": ["entity_id", "connector_name", "query"],
    "properties": {
        "entity_id": {"type": "string", "format": "uuid"},
        "connector_name": {"type": "string"},
        "query": {
            "type": "object",
            "required": ["page_link"],
            "properties": {
                "filters": {"type": "object", "additionalProperties": {"type": "string"}},
                "page_link": {
                    "type": "object",
                    "properties": {
                        "page": {"type": "integer", "default": 1},
                        "size": {"type": "integer", "default": 10},
                        "search_field": {"enum": ["mac_address", "room", "room_type", "ip_address"]},
                        "search_text": {"type": "string"},
                        "sort_by": {"type": "array", "items": {"type": "string"}},
                    },
                },
            },
        },
    },
}
SCANNED_DEVICES = {
    "type": "object",
    "properties": {
        "devices": {"type": "array", "items": {"type": "object"}},
        "upload_status": {"type": ["boolean", "null"]},
        "scan_status": {"type": ["boolean", "null"]},
        "query": {"type": "object", "description": "The request's query; page_link.count is the total."},
    },
}


class ScannedDevicesConsumer(BaseGenericAsyncAPIConsumer):
    async def accept(self, *args, **kwargs):
        self.subscribers = {}
        await super().accept(*args, **kwargs)

    def _build_cmd(self, request_id, query_params):
        return {
            "cmd_id": request_id,
            "entity_id": query_params.get("entity_id"),
            "connector_name": query_params.get("connector_name"),
            "query": query_params.get("query", {}),
        }

    async def fetch_and_reply(self, request_id, action_name, query_params):
        user = await sync_to_async(self.get_user_object)()
        if not user:
            return
        cmd = self._build_cmd(request_id, query_params)
        result = await main_scanned_devices(cmd, [], user)
        await self.reply(data=result["data"], action=action_name, request_id=request_id)

    @ws_schema(query_params=SCAN_QUERY, reply=SCANNED_DEVICES)
    @action()
    async def list(self, request_id, action, query_params, **kwargs):
        await self.fetch_and_reply(request_id, action, query_params)

    async def get_latest_activity(self, message):
        updates = message.get("updates") or ([message["update"]] if message.get("update") else [])
        relevant_keys = {"scanned_devices", "upload_status", "scan_status"}

        for request_id, params in self.subscribers.items():
            query_params = params.get("query_params", {})
            sub_entity = query_params.get("entity_id")
            sub_connector = query_params.get("connector_name")

            is_relevant = any(
                u.get("entity") == sub_entity
                or (u.get("scope") == "CLIENT_SCOPE" and u.get("key_name") in relevant_keys)
                or (u.get("scope") == "SHARED_SCOPE" and u.get("key_name") == sub_connector)
                for u in updates
            )

            if is_relevant:
                await self.fetch_and_reply(request_id, params["action"], query_params)

    @ws_schema(query_params=SCAN_QUERY, reply=SCANNED_DEVICES, push=SCANNED_DEVICES)
    @action()
    async def list_subscribe(self, request_id, action, query_params, **kwargs):
        await self.fetch_and_reply(request_id, action, query_params)
        await self.add_group(f"attribute_kv_updates_{self.tenant_id}")
        self.subscribers[request_id] = {"query_params": query_params, "action": action}

    @action()
    async def list_unsubscribe(self, request_id, **kwargs):
        self.subscribers.pop(request_id, None)
        if not self.subscribers:
            await self.remove_group(f"attribute_kv_updates_{self.tenant_id}")
