from typing import ClassVar

from django.db import models


class RPCMessage(models.Model):
    id: int
    created_at = models.DateTimeField(auto_now_add=True)
    received = models.BooleanField(default=False)
    additional_info = models.JSONField(blank=True, null=True)

    def __str__(self) -> str:
        return str(self.id)

    class Meta:
        db_table = "shuttle_rpc_message"
        permissions: ClassVar = [
            ("send_jsonrpc", "Can send json rpc request"),
        ]
