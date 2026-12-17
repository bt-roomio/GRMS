from unittest.mock import patch

from core.tests.base import BaseTestCase
from main.models import GlobalSettingsTemplate, Room, Tenant
from main.services.device_attributes import RESET_TEMPLATE_TAGS_AFTER_CHECKOUT
from main.services.global_settings import TEMPLATE_ID_KEY, reapply_templates_after_checkout
from main.tests.test_global_settings_apply import (
    PUBLISH_TASK,
    PUSH_TASK,
    TENANT_2_ID,
    TENANT_ID,
    GlobalSettingsDevicesMixin,
)
from shuttle.models import AttributeKv

RESET_TASK = "main.tasks.reapply_templates_after_checkout_task.delay"


class CheckoutTriggerTest(BaseTestCase):
    """The template reset is scheduled only by a check-out that leaves the room free."""

    fixtures = ("tenant_profile.yaml", "tenant.yaml")

    def setUp(self):
        self.room = Room.objects.create(number="101", floor="1", block="1", tenant_id=TENANT_ID)

    def save_state(self, persisted, check_out=True):
        Room.objects.filter(pk=self.room.pk).update(state=persisted)
        self.room.state = [Room.Available]
        with self.captureOnCommitCallbacks(execute=True):
            if check_out:
                self.room.save_after_check_out()
            else:
                self.room.save(update_fields=["state"])

    @patch(RESET_TASK)
    def test_check_out_schedules_reset(self, reset):
        self.save_state([Room.CheckedIn])
        reset.assert_called_once_with(str(self.room.id))

    @patch(RESET_TASK)
    def test_room_freed_without_check_out_does_not(self, reset):
        """E.g. the guest moved to another room or the reservation was canceled."""
        self.save_state([Room.CheckedIn], check_out=False)
        reset.assert_not_called()

    @patch(RESET_TASK)
    def test_check_out_of_free_room_does_not(self, reset):
        self.save_state([Room.Available])
        reset.assert_not_called()

    @patch(RESET_TASK)
    def test_mark_does_not_leak_into_next_save(self, reset):
        self.save_state([Room.Available])
        self.save_state([Room.CheckedIn], check_out=False)
        reset.assert_not_called()


@patch(PUBLISH_TASK)
@patch(PUSH_TASK)
class ReapplyTemplatesAfterCheckoutTest(GlobalSettingsDevicesMixin, BaseTestCase):
    fixtures = ("tenant_profile.yaml", "tenant.yaml")

    def setUp(self):
        self.create_devices()
        self.template = GlobalSettingsTemplate.objects.create(
            name="Default", config={"temperature": 22, "eco_mode": True}, tenant_id=TENANT_ID
        )
        self.lamp = self.create_device("Lamp-101", self.room_101)

    def set_server_attr(self, device, key, **value):
        AttributeKv.objects.update_or_create(
            entity=device,
            entity_type="DEVICE",
            attribute_type=AttributeKv.SERVER_SCOPE,
            attribute_key=key,
            defaults={"bool_v": None, "str_v": None, **value},
        )

    def give_template(self, device, template=None, reset=False):
        self.set_server_attr(device, TEMPLATE_ID_KEY, str_v=str((template or self.template).id))
        self.set_server_attr(device, RESET_TEMPLATE_TAGS_AFTER_CHECKOUT, bool_v=reset)

    def set_guest_value(self, device, key, value):
        AttributeKv.objects.update_or_create(
            entity=device,
            entity_type="DEVICE",
            attribute_type=AttributeKv.SHARED_SCOPE,
            attribute_key=key,
            defaults={"long_v": value},
        )

    def shared(self, device):
        return {
            a.attribute_key: a.get_value
            for a in AttributeKv.objects.filter(entity=device, attribute_type=AttributeKv.SHARED_SCOPE)
        }

    def set_tenant_switch(self, value):
        tenant = Tenant.objects.get(pk=TENANT_ID)
        info = tenant.additional_info or {}
        info.setdefault("general_settings", {})[RESET_TEMPLATE_TAGS_AFTER_CHECKOUT] = value
        tenant.additional_info = info
        tenant.save()

    def reset(self):
        with self.captureOnCommitCallbacks(execute=True):
            return reapply_templates_after_checkout(self.room_101.id)

    def test_device_switch_resets_only_that_device(self, push, publish):
        self.give_template(self.gateway, reset=True)
        self.give_template(self.lamp, reset=False)
        self.set_guest_value(self.gateway, "temperature", 30)
        self.set_guest_value(self.lamp, "temperature", 30)

        self.assertEqual(self.reset(), [self.gateway.id])

        self.assertEqual(self.shared(self.gateway), {"temperature": 22, "eco_mode": True})
        self.assertEqual(self.shared(self.lamp), {"temperature": 30})
        device_ids, attributes = push.call_args.args
        self.assertEqual(device_ids, [str(self.gateway.id)])
        self.assertEqual(attributes, {"temperature": 22, "eco_mode": True})

    def test_tenant_switch_resets_every_device_with_template(self, push, publish):
        self.set_tenant_switch(True)
        self.give_template(self.gateway)
        self.give_template(self.lamp)
        self.assertCountEqual(self.reset(), [self.gateway.id, self.lamp.id])

    def test_switches_off_do_nothing(self, push, publish):
        self.give_template(self.gateway)
        self.assertEqual(self.reset(), [])
        push.assert_not_called()

    def test_device_without_template_is_skipped(self, push, publish):
        self.set_tenant_switch(True)
        self.set_server_attr(self.gateway, RESET_TEMPLATE_TAGS_AFTER_CHECKOUT, bool_v=True)
        self.assertEqual(self.reset(), [])
        self.assertEqual(self.shared(self.gateway), {})
        push.assert_not_called()

    def test_deleted_template_is_skipped(self, push, publish):
        self.give_template(self.gateway, reset=True)
        self.template.delete()
        self.assertEqual(self.reset(), [])
        push.assert_not_called()

    def test_template_of_another_tenant_is_skipped(self, push, publish):
        foreign = GlobalSettingsTemplate.objects.create(name="Foreign", config={"x": 1}, tenant_id=TENANT_2_ID)
        self.give_template(self.gateway, template=foreign, reset=True)
        self.assertEqual(self.reset(), [])

    def test_applies_current_config_and_keeps_used(self, push, publish):
        self.give_template(self.gateway, reset=True)
        self.template.config = {"temperature": 18}
        self.template.save()

        self.reset()

        self.assertEqual(self.shared(self.gateway)["temperature"], 18)
        self.template.refresh_from_db()
        self.assertEqual(self.template.used, 0)
        template_attr = AttributeKv.objects.get(
            entity=self.gateway, attribute_type=AttributeKv.SERVER_SCOPE, attribute_key=TEMPLATE_ID_KEY
        )
        self.assertEqual(template_attr.str_v, str(self.template.id))

    def test_inactive_and_other_room_devices_are_untouched(self, push, publish):
        self.set_tenant_switch(True)
        self.give_template(self.inactive)
        self.give_template(self.sub_device)
        self.assertEqual(self.reset(), [])
