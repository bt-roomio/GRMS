from unittest.mock import patch

from core.tests.base import BaseTestCase
from main.models import Guest, Room
from main.serializers.guest import GuestSerializer

ROOM_101 = "df77f910-2dcd-45cf-b6be-054c744561a7"
ROOM_103 = "cb09aa20-77b8-457a-bfc5-5dee69790243"
GUEST_IN_101 = "5b66af57-fb27-4c26-9986-b9994e644605"


@patch("main.serializers.guest.move_guest_cards")
class GuestRoomChangeTest(BaseTestCase):
    fixtures = ("tenant_profile.yaml", "tenant.yaml", "room.yaml", "guest.yaml")

    def setUp(self):
        Room.objects.filter(id=ROOM_101).update(state=[Room.CheckedIn])
        Room.objects.filter(id=ROOM_103).update(state=[Room.Available])

    def change_room(self, guest, room_id, **data):
        serializer = GuestSerializer(context={"source": Guest.SOURCE.ROOMIO})
        return serializer.update(guest, {"room": Room.objects.get(id=room_id), **data})

    def test_room_states_follow_the_guest(self, move_guest_cards):
        self.change_room(Guest.objects.get(id=GUEST_IN_101), ROOM_103)

        self.assertIn(Room.Available, Room.objects.get(id=ROOM_101).state)
        self.assertNotIn(Room.CheckedIn, Room.objects.get(id=ROOM_101).state)
        self.assertIn(Room.CheckedIn, Room.objects.get(id=ROOM_103).state)
        move_guest_cards.assert_called_once()

    def test_unchanged_room_moves_nothing(self, move_guest_cards):
        self.change_room(Guest.objects.get(id=GUEST_IN_101), ROOM_101, name="Renamed")

        move_guest_cards.assert_not_called()
        self.assertEqual(Guest.objects.get(id=GUEST_IN_101).name, "Renamed")
