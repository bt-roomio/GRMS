from unittest.mock import patch

from core.tests.base import BaseTestCase
from main.models import Guest, Room
from services.management.commands import pms_handler

ROOM_101 = "df77f910-2dcd-45cf-b6be-054c744561a7"


@patch.object(pms_handler, "publish_guest_changes")
class PmsGuestStatusTest(BaseTestCase):
    fixtures = ("tenant_profile.yaml", "tenant.yaml", "room.yaml")

    def setUp(self):
        room = Room.objects.get(id=ROOM_101)
        self.data = {
            "pms_id": "customer-1",
            "tenant": room.tenant,
            "room": room,
            "first_name": "John",
            "last_name": "Doe",
            "check_in_date": "2026-12-20T14:00:00Z",
            "check_out_date": "2026-12-27T10:00:00Z",
        }

    def status(self):
        return Guest.objects.get(pms_id="customer-1").status

    def test_stay(self, publish):
        pms_handler.handle_reservation(dict(self.data))
        self.assertEqual(self.status(), Guest.STATUS.RESERVED)

        pms_handler.handle_checkin(dict(self.data))
        self.assertEqual(self.status(), Guest.STATUS.CHECKED_IN)

        pms_handler.handle_checkout(dict(self.data))
        self.assertEqual(self.status(), Guest.STATUS.CHECKED_OUT)

    def test_cancelled_then_booked_again(self, publish):
        pms_handler.handle_reservation(dict(self.data))
        pms_handler.handle_canceled({"pms_id": "customer-1"})
        self.assertEqual(self.status(), Guest.STATUS.CANCELLED)
        # Subscribers get the new status, not the one the guest was loaded with
        self.assertEqual(publish.call_args.args[0].status, Guest.STATUS.CANCELLED)

        pms_handler.handle_reservation(dict(self.data))
        self.assertEqual(self.status(), Guest.STATUS.RESERVED)
