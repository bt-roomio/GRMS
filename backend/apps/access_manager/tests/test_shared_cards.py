from unittest.mock import patch

from access_manager.models import Card, GuestCard, GuestPublicSpace
from access_manager.utilits.card_activate import activate_guest_card
from access_manager.utilits.card_deactivate import deactivate_guest_card
from access_manager.utilits.check_card_assignment import get_card_assignments
from access_manager.utilits.shared_cards import devices_needed_elsewhere
from core.management.mq.fias.utils.rpc import send_rpc_to_guest_devices
from core.tests.base import BaseTestCase
from core.utils.date import unix_to_datetime
from main.models import Device, Guest, Room, RoomType, RoomTypePublicSpaces
from main.serializers.guest import GuestSerializer
from main.utils.access_context import get_guest_access_context

TENANT = "28c81921-f78e-4864-87d2-cec674f19d1c"
OTHER_TENANT = "ac73203f-e25f-4baa-a5c7-a4c9585f5bbc"
ROOM_101 = "df77f910-2dcd-45cf-b6be-054c744561a7"
ROOM_102 = "ab09aa20-77b8-457a-bfc4-5dee69790241"
GUEST_IN_101 = "5b66af57-fb27-4c26-9986-b9994e644605"
GUEST_IN_102 = "52d8ba26-6fac-463b-a131-c16410e42ede"
LOBBY = "ad09aa20-77b8-457a-bfc4-5dee69790243"
LOBBY_DEVICE = "1829490d-f742-400e-8f48-aae5155e4b27"
# The fixtures link a second device to the lobby
LOBBY_DEVICES = {LOBBY_DEVICE, "9829490d-f742-400e-8f38-aae5155e0b27"}
ROOM_102_DEVICE = "3829490d-f742-400e-8f38-aae5155d0b27"
ROOM_101_DEVICES = {
    "47aef21b-6cc9-4ec5-8573-1a6f491940c0",
    "a1561fb2-e031-42ce-812a-0ce84843c0f0",
    "a1b2c3d4-e5f6-7890-abcd-ef1234567890",
    "b2c3d4e5-f6a7-8901-bcde-f12345678901",
}


class SharedReservationCardTest(BaseTestCase):
    """One card shared by the stays (one per room) of a multi-room reservation."""

    fixtures = (
        "tenant_profile.yaml",
        "tenant.yaml",
        "roles_permissions.yaml",
        "users.yaml",
        "room.yaml",
        "guest.yaml",
        "public_space.yaml",
        "device_profile.yaml",
        "device.yaml",
        "public_space_device.yaml",
    )

    def setUp(self):
        Guest.objects.filter(pk__in=[GUEST_IN_101, GUEST_IN_102]).update(
            additional_info={"pms_reg_num": "R1"}, check_in=unix_to_datetime(1000), check_out=unix_to_datetime(5000)
        )
        Device.objects.filter(pk=ROOM_102_DEVICE).update(room_id=ROOM_102)
        self.stay_101 = Guest.objects.get(pk=GUEST_IN_101)
        self.stay_102 = Guest.objects.get(pk=GUEST_IN_102)
        for stay in (self.stay_101, self.stay_102):
            GuestPublicSpace.objects.create(guest=stay, public_space_id=LOBBY)

        self.card = Card.objects.create(number="AA BB CC DD", tenant_id=TENANT)
        GuestCard.objects.create(guest=self.stay_101, card=self.card)

    def share_card(self):
        GuestCard.objects.create(guest=self.stay_102, card=self.card)

    def test_reservation_siblings_need_overlapping_dates(self):
        self.assertEqual(list(Guest.objects.reservation_siblings(self.stay_102)), [self.stay_101])

        # A stale stay under a recycled reservation number is not the same booking
        Guest.objects.filter(pk=GUEST_IN_101).update(check_in=unix_to_datetime(100), check_out=unix_to_datetime(900))
        self.assertEqual(list(Guest.objects.reservation_siblings(self.stay_102)), [])

    def test_sibling_stay_may_activate_the_same_card(self):
        result = activate_guest_card([self.card.number], None, self.stay_102)

        self.assertTrue(result["success"])
        self.assertTrue(GuestCard.objects.filter(guest=self.stay_102, card=self.card, is_active=True).exists())

    @patch("access_manager.utilits.card_activate.need_sync")
    def test_guest_of_another_reservation_may_not_activate_the_card(self, need_sync):
        Guest.objects.filter(pk=GUEST_IN_102).update(additional_info={"pms_reg_num": "R2"})
        self.stay_102.refresh_from_db()

        result = activate_guest_card([self.card.number], None, self.stay_102)

        self.assertFalse(result["success"])
        self.assertFalse(GuestCard.objects.filter(guest=self.stay_102, card=self.card).exists())
        need_sync.assert_called_once()

    def test_card_assignment_check_lets_siblings_share(self):
        self.assertEqual(get_card_assignments([self.card.number], TENANT, exclude_guest_id=GUEST_IN_102), {})

        Guest.objects.filter(pk=GUEST_IN_101).update(check_in=unix_to_datetime(100), check_out=unix_to_datetime(900))
        self.assertEqual(
            get_card_assignments([self.card.number], TENANT, exclude_guest_id=GUEST_IN_102),
            {self.card.number: "guest"},
        )

    def test_devices_needed_elsewhere(self):
        self.assertEqual(devices_needed_elsewhere([self.card.number], [self.stay_101]), {})

        self.share_card()

        self.assertEqual(
            devices_needed_elsewhere([self.card.number], [self.stay_101]),
            {self.card.number: {*LOBBY_DEVICES, ROOM_102_DEVICE}},
        )

    @patch("access_manager.utilits.shared_cards.dispatch_card_rpc", return_value={"success": True})
    def test_check_out_keeps_the_card_where_the_other_room_needs_it(self, dispatch):
        self.share_card()

        GuestSerializer(context={"source": Guest.SOURCE.HOTEZA}).update(self.stay_101, {"is_active": False})

        self.assertEqual({call.args[0] for call in dispatch.call_args_list}, ROOM_101_DEVICES)
        # No device answers for the departed stay's row of the kept card, so it is released directly
        self.assertFalse(GuestCard.objects.get(guest=self.stay_101, card=self.card).is_active)
        self.assertTrue(GuestCard.objects.get(guest=self.stay_102, card=self.card).is_active)

    @patch("access_manager.utilits.shared_cards.dispatch_card_rpc", return_value={"success": True})
    def test_check_out_of_an_unshared_card_revokes_it_everywhere(self, dispatch):
        GuestSerializer(context={"source": Guest.SOURCE.HOTEZA}).update(self.stay_101, {"is_active": False})

        self.assertEqual({call.args[0] for call in dispatch.call_args_list}, ROOM_101_DEVICES | LOBBY_DEVICES)

    @patch("core.management.mq.fias.utils.rpc.dispatch_card_rpc", return_value={"success": True})
    def test_fias_key_delete_keeps_the_card_where_the_other_room_needs_it(self, dispatch):
        self.share_card()

        success, _ = send_rpc_to_guest_devices(self.stay_101, self.card.number, access=0)

        self.assertTrue(success)
        self.assertEqual({call.args[0] for call in dispatch.call_args_list}, ROOM_101_DEVICES)

    def test_devices_needed_elsewhere_across_tenants(self):
        self.share_card()
        other_tenant_guest = Guest.objects.create(name="Other", tenant_id=OTHER_TENANT)

        needed = devices_needed_elsewhere([self.card.number], [other_tenant_guest, self.stay_101])

        self.assertEqual(needed, {self.card.number: {*LOBBY_DEVICES, ROOM_102_DEVICE}})

    def test_device_answer_deactivates_the_requesting_guests_row(self):
        # Both stays of the reservation behind the same door
        Guest.objects.filter(pk=GUEST_IN_102).update(room_id=ROOM_101)
        self.share_card()
        device = Device.objects.get(pk=next(iter(ROOM_101_DEVICES)))

        deactivate_guest_card([self.card.number], device, False, guest=self.stay_102)

        self.assertTrue(GuestCard.objects.get(guest=self.stay_101, card=self.card).is_active)
        self.assertFalse(GuestCard.objects.get(guest=self.stay_102, card=self.card).is_active)

    def test_access_context_is_a_snapshot_of_the_room_type_spaces(self):
        spa_type = RoomType.objects.create(title="Deluxe", tenant_id=TENANT)
        RoomTypePublicSpaces.objects.create(room_type=spa_type, public_space_id=LOBBY)
        Room.objects.filter(pk=ROOM_101).update(type=spa_type)
        GuestPublicSpace.objects.filter(guest=self.stay_101).delete()

        context = get_guest_access_context(self.stay_101)
        Guest.objects.filter(pk=GUEST_IN_101).update(room_id=ROOM_102)

        self.assertIn(LOBBY_DEVICE, {str(device.id) for device in context["devices"]})
