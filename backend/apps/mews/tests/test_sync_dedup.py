from unittest.mock import MagicMock, patch

from django.test import TestCase
from mews.handlers import ReservationEventHandler

from core.rabbitmq.config import close_rabbitmq
from core.utils.date import datetime_to_unix
from main.models import Guest, Room, Tenant

TENANT_ID = "28c81921-f78e-4864-87d2-cec674f19d1c"
GUEST_ID = "5b66af57-fb27-4c26-9986-b9994e644605"  # fixture guest in room 101
ROOM_ID = "df77f910-2dcd-45cf-b6be-054c744561a7"
PMS_ID = "mews-customer-1"
START = "2026-12-01T12:00:00Z"
END = "2026-12-05T10:00:00Z"


class IsAlreadyAppliedTest(TestCase):
    """Sync must not re-publish a guest pms_handler already has, but must publish any change."""

    fixtures = ("tenant_profile.yaml", "tenant.yaml", "room.yaml", "guest.yaml")

    def setUp(self):
        # Bypass __init__: it builds a Mews API client the check does not need
        self.handler = ReservationEventHandler.__new__(ReservationEventHandler)
        self.handler.tenant = Tenant.objects.get(id=TENANT_ID)
        self.additional_info = {
            "mews_customer_id": PMS_ID,
            "mews_resource_id": "resource-101",
            "mews_reservation_id": "reservation-1",
        }
        # update() keeps the guest signals (WebSocket publishing) out of the test
        Guest.objects.filter(id=GUEST_ID).update(
            pms_id=PMS_ID,
            is_active=True,
            is_reservation=False,
            name="Amigo",
            lastname="Amigoyev",
            check_in=datetime_to_unix(START),
            check_out=datetime_to_unix(END),
            birthday=None,
            gender="Mister",
            language="en-US",
            nationality="",
            additional_info=self.additional_info,
            auto_check_out=False,
        )
        Room.objects.filter(id=ROOM_ID).update(state=[Room.CheckedIn])

    def data(self, **overrides):
        data = {
            "pms_id": PMS_ID,
            "first_name": "Amigo",
            "last_name": "Amigoyev",
            "room_number": "101",
            "check_in_date": START,
            "check_out_date": END,
            "gender": "Mister",
            "language": "en-US",
            "nationality": "",
            "birthday": "",
            "additional_info": dict(self.additional_info),
        }
        data.update(overrides)
        return data

    def test_unchanged_checkin_is_skipped(self):
        self.assertTrue(self.handler._is_already_applied("checkin", self.data()))

    def test_extra_keys_in_additional_info_do_not_block_skip(self):
        Guest.objects.filter(id=GUEST_ID).update(additional_info={**self.additional_info, "other": 1})
        self.assertTrue(self.handler._is_already_applied("checkin", self.data()))

    def test_changed_checkin_is_published(self):
        changes = {
            "stay extension": {"check_out_date": "2026-12-07T10:00:00Z"},
            "room move": {"room_number": "102"},
            "renamed guest": {"last_name": "Amigo-Amigoyev"},
            "new reservation": {
                "additional_info": {**self.additional_info, "mews_reservation_id": "reservation-2"},
            },
        }
        for name, override in changes.items():
            with self.subTest(name):
                self.assertFalse(self.handler._is_already_applied("checkin", self.data(**override)))

    def test_room_left_available_by_a_failed_checkin_is_published(self):
        # Guest row written, room state update never happened: the next sync must repair it
        Room.objects.filter(id=ROOM_ID).update(state=[Room.Available])
        self.assertFalse(self.handler._is_already_applied("checkin", self.data()))

    def test_auto_check_out_flag_is_reset_by_publishing(self):
        # handle_checkin resets auto_check_out, so a guest with it set is not "unchanged"
        Guest.objects.filter(id=GUEST_ID).update(auto_check_out=True)
        self.assertFalse(self.handler._is_already_applied("checkin", self.data()))

    def test_guest_not_checked_in_yet_is_published(self):
        for name, fields in {"reservation": {"is_reservation": True}, "checked out": {"is_active": False}}.items():
            with self.subTest(name):
                Guest.objects.filter(id=GUEST_ID).update(**{"is_active": True, "is_reservation": False, **fields})
                self.assertFalse(self.handler._is_already_applied("checkin", self.data()))

    def test_unknown_guest_is_published(self):
        self.assertFalse(self.handler._is_already_applied("checkin", self.data(pms_id="mews-customer-2")))

    def test_checkout_is_skipped_only_without_active_guest(self):
        self.assertFalse(self.handler._is_already_applied("checkout", self.data()))

        Guest.objects.filter(id=GUEST_ID).update(is_active=False)
        self.assertTrue(self.handler._is_already_applied("checkout", self.data()))

    def test_other_events_are_always_published(self):
        self.assertFalse(self.handler._is_already_applied("reservation", self.data()))
        self.assertFalse(self.handler._is_already_applied("canceled", self.data()))


class PublishClosesConnectionTest(TestCase):
    def test_connection_closed_when_publish_fails(self):
        handler = ReservationEventHandler.__new__(ReservationEventHandler)
        channel = MagicMock()
        with (
            patch("mews.handlers.connect_to_rabbitmq", return_value=channel),
            patch("mews.handlers.send_to_rabbitmq", side_effect=RuntimeError("publish failed")),
        ):
            handler._publish_to_rabbitmq({"event_type": "checkin"})

        channel.connection.close.assert_called_once()


class CloseRabbitmqTest(TestCase):
    def test_closes_open_connection(self):
        channel = MagicMock()
        channel.connection.is_open = True
        close_rabbitmq(channel)
        channel.connection.close.assert_called_once()

    def test_skips_already_closed_connection(self):
        channel = MagicMock()
        channel.connection.is_open = False
        close_rabbitmq(channel)
        channel.connection.close.assert_not_called()

    def test_close_error_does_not_propagate(self):
        channel = MagicMock()
        channel.connection.is_open = True
        channel.connection.close.side_effect = RuntimeError("connection lost")
        close_rabbitmq(channel)  # must not raise
