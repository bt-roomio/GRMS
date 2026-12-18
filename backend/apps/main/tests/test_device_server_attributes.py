from pathlib import Path

import yaml
from django.urls import reverse

from core.tests.base import BaseTestCase
from main.models import Device, DeviceProfile, Tenant
from main.services.device_attributes import RESET_TEMPLATE_TAGS_AFTER_CHECKOUT
from shuttle.models import AttributeKv

TENANT_ID = "28c81921-f78e-4864-87d2-cec674f19d1c"
GATEWAY_ID = "c3d4e5f6-a7b8-9012-cdef-123456789012"
FIXTURE_DEVICE_IDS = [
    row["pk"] for row in yaml.safe_load((Path(__file__).parents[1] / "fixtures" / "device.yaml").read_text())
]


class DeviceServerAttributesTest(BaseTestCase):
    """New devices get ``reset_template_tags_after_checkout`` from the tenant's general settings."""

    fixtures = (
        "tenant_profile.yaml",
        "tenant.yaml",
        "roles_permissions.yaml",
        "users.yaml",
        "room.yaml",
        "device_profile.yaml",
        "device.yaml",
    )

    def setUp(self):
        self.client.credentials(HTTP_AUTHORIZATION=self.karina_token)
        self.profile = DeviceProfile.objects.filter(tenant_id=TENANT_ID).first()

    def set_switch(self, value):
        tenant = Tenant.objects.get(pk=TENANT_ID)
        info = tenant.additional_info or {}
        info.setdefault("general_settings", {})[RESET_TEMPLATE_TAGS_AFTER_CHECKOUT] = value
        tenant.additional_info = info
        tenant.save()

    def switch_of(self, device_id):
        return AttributeKv.objects.get(
            entity_id=device_id,
            attribute_type=AttributeKv.SERVER_SCOPE,
            attribute_key=RESET_TEMPLATE_TAGS_AFTER_CHECKOUT,
        ).bool_v

    def create_device(self, name="New device"):
        return Device.objects.create(name=name, type="default", tenant_id=TENANT_ID, device_profile=self.profile)

    def test_defaults_to_false(self):
        self.assertIs(self.switch_of(self.create_device().id), False)

    def test_copies_tenant_setting(self):
        self.set_switch(True)
        self.assertIs(self.switch_of(self.create_device().id), True)

    def test_only_on_create(self):
        device = self.create_device()
        self.set_switch(True)
        device.label = "renamed"
        device.save()
        self.assertIs(self.switch_of(device.id), False)

    def test_rest_create(self):
        self.set_switch(True)
        response = self.client.post(
            reverse("main:device-list"),
            {"name": "Device DHT", "type": "default", "device_profile": str(self.profile.id)},  # ty: ignore
            format="json",
        )
        assert response.data is not None
        self.assertEqual(response.status_code, 201)
        self.assertIs(self.switch_of(response.data["id"]), True)

    def test_devices_from_configuration(self):
        self.set_switch(True)
        payload = {
            "gatewayId": GATEWAY_ID,
            "devices": [{"macAddress": "AA:BB:CC:DD:EE:01", "addressMapId": 1}],
            "addressMaps": [{"addressMapId": 1, "timeseries": [{"tag": "temperature"}]}],
        }
        response = self.client.post(reverse("main:device-from-conf-list"), data=payload, format="json")
        self.assertEqual(response.status_code, 200)
        device = Device.objects.get(name="AA:BB:CC:DD:EE:01", tenant_id=TENANT_ID)
        self.assertIs(self.switch_of(device.id), True)

    def test_fixture_devices_are_untouched(self):
        # Scoped to the fixture's devices: async tests elsewhere (fleet) create devices through
        # sync_to_async on their own connections, and those committed rows outlive their test.
        attributes = AttributeKv.objects.filter(
            attribute_key=RESET_TEMPLATE_TAGS_AFTER_CHECKOUT, entity_id__in=FIXTURE_DEVICE_IDS
        )
        self.assertFalse(attributes.exists())
