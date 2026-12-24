from datetime import timedelta
from unittest.mock import patch

from django.utils import timezone

from core.tests.base import BaseTestCase
from main.models import Guest, Room
from main.serializers.guest import GuestSerializer
from main.tasks import auto_check_out

ROOM_101 = "df77f910-2dcd-45cf-b6be-054c744561a7"


class GuestStatusTest(BaseTestCase):
    fixtures = ("tenant_profile.yaml", "tenant.yaml", "room.yaml")

    def setUp(self):
        self.room = Room.objects.get(id=ROOM_101)

    def add_guest(self, **fields):
        return Guest.objects.create(name="John", room=self.room, tenant_id=self.room.tenant_id, **fields)

    def update(self, guest, **data):
        serializer = GuestSerializer(guest, data=data, partial=True, context={"tenant_id": self.room.tenant_id})
        serializer.is_valid(raise_exception=True)
        serializer.save()
        return serializer.data["status"]

    def test_follows_the_flags(self):
        for is_active, is_reservation, status in (
            (True, True, Guest.STATUS.RESERVED),
            (True, False, Guest.STATUS.CHECKED_IN),
            (False, False, Guest.STATUS.CHECKED_OUT),
            (False, True, Guest.STATUS.CANCELLED),
        ):
            with self.subTest(status=status):
                guest = self.add_guest(is_active=is_active, is_reservation=is_reservation)
                self.assertEqual(guest.status, status)
                self.assertIn(guest, Guest.objects.filter(status=status))

    def test_api_returns_the_new_status(self):
        guest = self.add_guest(is_reservation=True)

        self.assertEqual(self.update(guest, is_reservation=False), "checked_in")
        self.assertEqual(self.update(guest, is_active=False), "checked_out")

    def test_api_cancels_a_reservation(self):
        # The client may send the whole guest, with the reservation flag already dropped
        for data in ({}, {"is_reservation": False}):
            with self.subTest(data=data):
                guest = self.add_guest(is_reservation=True)
                self.assertEqual(self.update(guest, is_active=False, **data), "cancelled")
                self.assertIsNone(guest.check_in_source)

    def test_status_is_read_only(self):
        self.assertEqual(self.update(self.add_guest(), status="cancelled"), "checked_in")

    def test_bulk_check_out(self):
        past = timezone.now() - timedelta(days=1)
        guest = self.add_guest(auto_check_out=True, check_out=past)
        no_show = self.add_guest(auto_check_out=True, check_out=past, is_reservation=True)

        with patch("main.tasks.revoke_guest_cards_from_devices"):
            auto_check_out()

        self.assertEqual(Guest.objects.get(id=guest.id).status, "checked_out")
        self.assertEqual(Guest.objects.get(id=no_show.id).status, "cancelled")
