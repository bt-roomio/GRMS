from unittest.mock import patch
from uuid import uuid4

from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.utils import timezone

from alarms.services.attributes import get_server_attribute, set_gateway_active
from alarms.tests.base import DEVICE_ID, AlarmTestCase
from core.management.mq.handlers.state_device import update_activity_devices_batch
from main.utils.save_attributes import save_attributes
from shuttle.models import AttributeKv, TsKv
from shuttle.services.state_history import record_state_history
from shuttle.utils.has_changed_and_update import invalidate_attributes_cache


class StateHistoryTest(AlarmTestCase):
    def setUp(self):
        self.started = timezone.now()
        invalidate_attributes_cache(DEVICE_ID, AttributeKv.SERVER_SCOPE)
        self.addCleanup(invalidate_attributes_cache, DEVICE_ID, AttributeKv.SERVER_SCOPE)

    def rows(self):
        rows = TsKv.objects.filter(entity_id=DEVICE_ID, ts__gte=self.started).order_by("ts")
        return list(rows.values_list("key__key", "bool_v"))

    def test_device_activity_writes_a_row_only_when_active_changes(self):
        for connected in (True, True, False, False, True):
            update_activity_devices_batch([DEVICE_ID], connected)

        self.assertEqual(self.rows(), [("active", True), ("active", False), ("active", True)])

    def test_other_keys_and_scopes_are_ignored(self):
        record_state_history(
            [
                AttributeKv(
                    entity_id=DEVICE_ID, attribute_key="active", attribute_type=AttributeKv.CLIENT_SCOPE, bool_v=True
                ),
                AttributeKv(entity_id=DEVICE_ID, attribute_key="notifyOnOffline", bool_v=True),
                AttributeKv(entity_id=DEVICE_ID, attribute_key="lastActivityTime", long_v=1),
            ],
            timezone.now(),
        )

        self.assertEqual(self.rows(), [])

    def test_attributes_api_writes_a_row_only_on_a_change(self):
        for value in (False, False, True):
            save_attributes([DEVICE_ID], {"gatewayActive": ("bool_v", value)}, AttributeKv.SERVER_SCOPE)
        save_attributes([DEVICE_ID], {"gatewayActive": ("bool_v", False)}, AttributeKv.SHARED_SCOPE)

        self.assertEqual(self.rows(), [("gatewayActive", False), ("gatewayActive", True)])

    def test_a_deleted_device_does_not_cost_the_others_their_changes(self):
        update_activity_devices_batch([str(uuid4()), DEVICE_ID], True)

        self.assertIs(get_server_attribute(DEVICE_ID, "active"), True)
        self.assertEqual(self.rows(), [("active", True)])

    def test_a_failed_history_write_rolls_back_the_change_and_is_recorded_on_retry(self):
        update_activity_devices_batch([DEVICE_ID], True)

        with (
            patch("shuttle.services.state_history.record_state_history", side_effect=RuntimeError),
            self.assertRaises(RuntimeError),
        ):
            update_activity_devices_batch([DEVICE_ID], False)
        self.assertIs(get_server_attribute(DEVICE_ID, "active"), True)

        update_activity_devices_batch([DEVICE_ID], False)
        self.assertEqual(self.rows(), [("active", True), ("active", False)])

    def test_gateway_active_locks_the_rows_it_is_about_to_change(self):
        set_gateway_active([DEVICE_ID], True)

        with CaptureQueriesContext(connection) as queries:
            self.assertEqual(set_gateway_active([DEVICE_ID], False), 1)

        self.assertTrue(any("FOR UPDATE" in query["sql"] for query in queries))
        self.assertEqual(self.rows(), [("gatewayActive", True), ("gatewayActive", False)])
