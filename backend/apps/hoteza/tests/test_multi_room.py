from unittest.mock import patch

from hoteza.serializers.checkin import CheckInSerializer
from hoteza.serializers.checkout import CheckOutSerializer
from hoteza.serializers.guest_change import GuestChangeSerializer
from hoteza.utils.exception import JsonValidationError

from core.tests.base import BaseTestCase
from core.utils.date import unix_to_datetime
from main.models import Guest, Room

TENANT = "28c81921-f78e-4864-87d2-cec674f19d1c"
OTHER_TENANT = "ac73203f-e25f-4baa-a5c7-a4c9585f5bbc"
ROOM_101 = "df77f910-2dcd-45cf-b6be-054c744561a7"
ROOM_102 = "ab09aa20-77b8-457a-bfc4-5dee69790241"
ROOM_103 = "cb09aa20-77b8-457a-bfc5-5dee69790243"


@patch("access_manager.utilits.shared_cards.dispatch_card_rpc", return_value={"success": True})
class MultiRoomReservationTest(BaseTestCase):
    """One PMS reservation (one pmsRegNum) booked into several rooms gets a Guest per room."""

    fixtures = (
        "tenant_profile.yaml",
        "tenant.yaml",
        "roles_permissions.yaml",
        "users.yaml",
        "room.yaml",
        "integrations.yaml",
    )

    checkin_payload = {
        "hotelId": "999",
        "guestName": "John",
        "guestFirstName": "Doe",
        "guestTitle": "Mr",
        "pmsRegNum": "REG-1",
        "arrivalDateTS": "1700000000",
        "departureDateTS": "1800000000",
        "guestLanguage": "en",
        "roomShare": "0",
        "swapFlag": "0",
        "nopost": "0",
        "profileNum": "1",
    }

    def setUp(self):
        Guest.objects.all().delete()

    def check_in(self, room_number, **overrides):
        serializer = CheckInSerializer(data={**self.checkin_payload, "roomNumber": room_number, **overrides})
        serializer.is_valid(raise_exception=True)
        return serializer.save()

    def check_out(self, room_number):
        serializer = CheckOutSerializer(
            data={"hotelId": "999", "roomNumber": room_number, "pmsRegNum": "REG-1", "roomShare": "0", "swapFlag": "0"}
        )
        serializer.is_valid(raise_exception=True)
        return serializer.save()

    def guest_change(self, room_number, old_room=None, **overrides):
        payload = {
            "hotelId": "999",
            "roomNumber": room_number,
            "oldRoom": old_room,
            "guestName": "John",
            "guestFirstName": "Doe",
            "guestTitle": "Mr",
            "pmsRegNum": "REG-1",
            "departureDateTS": "1800000000",
            "guestLanguage": "en",
            "roomShare": "0",
            "swapFlag": "0",
            "profileNum": "1",
            **overrides,
        }
        serializer = GuestChangeSerializer(data=payload)
        serializer.is_valid(raise_exception=True)
        return serializer.save()

    def stay(self, room_id):
        return Guest.objects.get(is_active=True, room_id=room_id)

    def test_each_room_gets_its_own_stay(self, _):
        first = self.check_in("101")
        second = self.check_in("102")

        self.assertNotEqual(first.id, second.id)
        self.assertEqual(str(Guest.objects.get(id=first.id).room_id), ROOM_101)
        self.assertEqual(str(Guest.objects.get(id=second.id).room_id), ROOM_102)
        self.assertIn(Room.CheckedIn, Room.objects.get(id=ROOM_101).state)
        self.assertIn(Room.CheckedIn, Room.objects.get(id=ROOM_102).state)

    def test_repeated_check_in_to_the_same_room_updates_its_stay(self, _):
        self.check_in("101")
        self.check_in("102")

        self.check_in("102", departureDateTS="1900000000")

        self.assertEqual(Guest.objects.filter(is_active=True).count(), 2)
        self.assertEqual(self.stay(ROOM_102).check_out, unix_to_datetime(1900000000))
        self.assertEqual(self.stay(ROOM_101).check_out, unix_to_datetime(1800000000))

    def test_check_in_does_not_touch_another_tenant_with_the_same_reservation_number(self, _):
        foreign = Guest.objects.create(
            name="Foreign",
            tenant_id=OTHER_TENANT,
            check_in=unix_to_datetime(1),
            check_out=unix_to_datetime(2),
            additional_info={"pms_reg_num": "REG-1"},
        )

        self.check_in("101")

        foreign.refresh_from_db()
        self.assertEqual(foreign.name, "Foreign")
        self.assertIsNone(foreign.room_id)

    def test_check_out_of_one_room_keeps_the_others(self, _):
        self.check_in("101")
        self.check_in("102")

        self.check_out("101")

        self.assertFalse(Guest.objects.filter(is_active=True, room_id=ROOM_101).exists())
        self.assertIn(Room.Available, Room.objects.get(id=ROOM_101).state)
        self.assertIn(Room.CheckedIn, Room.objects.get(id=ROOM_102).state)
        self.assertEqual(self.stay(ROOM_102).name, "John")

    def test_check_out_of_a_single_room_reservation_held_in_another_room(self, _):
        self.check_in("101")

        # The PMS and GRMS disagree on the room: a one-room reservation is still unambiguous
        self.check_out("102")

        self.assertFalse(Guest.objects.filter(is_active=True).exists())

    def test_guest_change_without_a_move_updates_only_its_room(self, _):
        self.check_in("101")
        self.check_in("102")

        self.guest_change("102", guestName="Jane", departureDateTS="1900000000000")

        changed = self.stay(ROOM_102)
        self.assertEqual(changed.name, "Jane")
        # guestName/guestFirstName land on the same fields as on check-in
        self.assertEqual(changed.lastname, "Doe")
        # Milliseconds are normalised like on check-in
        self.assertEqual(changed.check_out, unix_to_datetime(1900000000))
        untouched = self.stay(ROOM_101)
        self.assertEqual(untouched.name, "John")
        self.assertEqual(untouched.check_out, unix_to_datetime(1800000000))

    def test_guest_change_with_a_move_moves_only_the_old_room(self, _):
        self.check_in("101")
        self.check_in("102")

        self.guest_change("103", old_room="102")

        self.assertTrue(Guest.objects.filter(is_active=True, room_id=ROOM_101).exists())
        self.assertFalse(Guest.objects.filter(is_active=True, room_id=ROOM_102).exists())
        self.assertTrue(Guest.objects.filter(is_active=True, room_id=ROOM_103).exists())
        self.assertIn(Room.CheckedIn, Room.objects.get(id=ROOM_101).state)
        self.assertIn(Room.Available, Room.objects.get(id=ROOM_102).state)
        self.assertIn(Room.CheckedIn, Room.objects.get(id=ROOM_103).state)

    def test_guest_change_for_a_room_outside_a_multi_room_reservation_fails(self, _):
        self.check_in("101")
        self.check_in("102")

        with self.assertRaises(JsonValidationError):
            self.guest_change("103")

        self.assertEqual(
            set(Guest.objects.filter(is_active=True).values_list("room_id", flat=True)),
            {Room.objects.get(id=ROOM_101).id, Room.objects.get(id=ROOM_102).id},
        )

    def test_check_in_keeps_the_rest_of_the_room_additional_info(self, _):
        Room.objects.filter(id=ROOM_101).update(additional_info={"label": "corner"})

        self.check_in("101")

        self.assertEqual(Room.objects.get(id=ROOM_101).additional_info, {"label": "corner", "swap_flag": "0"})

    def test_retried_check_out_of_a_vacated_room_keeps_the_other_room(self, _):
        self.check_in("101")
        self.check_in("102")
        self.check_out("101")

        self.check_out("101")

        self.assertTrue(Guest.objects.filter(is_active=True, room_id=ROOM_102).exists())

    def test_late_guest_change_for_a_vacated_room_moves_nothing(self, _):
        self.check_in("101")
        self.check_in("102")
        self.check_out("101")

        with self.assertRaises(JsonValidationError):
            self.guest_change("101")

        self.assertTrue(Guest.objects.filter(is_active=True, room_id=ROOM_102).exists())

    def test_room_swap_within_the_reservation(self, _):
        self.check_in("101")
        self.check_in("102", guestName="Jane", guestFirstName="Roe")

        self.guest_change("101", old_room="102", guestName="Jane", guestFirstName="Roe")
        self.guest_change("102", old_room="101")

        self.assertEqual(self.stay(ROOM_101).name, "Jane")
        self.assertEqual(self.stay(ROOM_102).name, "John")
