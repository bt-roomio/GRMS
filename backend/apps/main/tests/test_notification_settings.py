from django.core.cache import caches
from django.test import override_settings
from django.urls import reverse

from alarms.whatsapp import quota
from core.tests.base import BaseTestCase
from main.models import Tenant

TENANT_ID = "28c81921-f78e-4864-87d2-cec674f19d1c"


@override_settings(WA_PHONE_NUMBER_ID="1295729336966479", WA_ACCESS_TOKEN="EAAroomio", WA_DAILY_LIMIT=50)
class NotificationSettingsTest(BaseTestCase):
    fixtures = (
        "tenant_profile.yaml",
        "tenant.yaml",
        "roles_permissions.yaml",
        "users.yaml",
    )

    def setUp(self):
        self.client.credentials(HTTP_AUTHORIZATION=self.karina_token)
        self.url = reverse("main:notification-settings")
        caches["default"].delete(quota.counter_key(Tenant.objects.get(pk=TENANT_ID)))

    def test_get_returns_the_defaults_for_an_unconfigured_tenant(self):
        response = self.get(self.url)

        self.assertEqual(response.status_code, 200)
        self.assertEqual(str(response.data["tenant_id"]), TENANT_ID)
        self.assertEqual(response.data["notify_delay_sec"], 300)
        self.assertEqual(response.data["min_severity"], "MINOR")
        self.assertEqual(
            response.data["channels"],
            {
                "telegram": {"enabled": False, "chat_id": "", "last_error": None},
                "whatsapp": {
                    "enabled": False,
                    "recipients": [],
                    "last_error": None,
                    "daily_limit": 50,
                    "sent_today": 0,
                },
                "email": {"enabled": False, "recipients": [], "last_error": None},
            },
        )

    def test_put_stores_the_settings(self):
        response = self.put(
            self.url,
            data={"min_severity": "MAJOR", "channels": {"telegram": {"enabled": True, "chat_id": "-100500"}}},
            format="json",
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["min_severity"], "MAJOR")
        self.assertEqual(response.data["channels"]["telegram"]["chat_id"], "-100500")
        self.assertTrue(response.data["channels"]["telegram"]["enabled"])

    def test_a_put_to_one_channel_leaves_the_other_alone(self):
        self.put(self.url, data={"channels": {"telegram": {"enabled": True, "chat_id": "-100500"}}}, format="json")
        response = self.put(
            self.url, data={"channels": {"email": {"enabled": True, "recipients": ["ops@hotel.uz"]}}}, format="json"
        )

        self.assertEqual(response.data["channels"]["telegram"]["chat_id"], "-100500")
        self.assertTrue(response.data["channels"]["telegram"]["enabled"])
        self.assertEqual(response.data["channels"]["email"]["recipients"], ["ops@hotel.uz"])

        # A partial channel block merges, it does not replace.
        response = self.put(self.url, data={"channels": {"telegram": {"enabled": False}}}, format="json")
        self.assertEqual(response.data["channels"]["telegram"]["chat_id"], "-100500")

    def test_other_settings_blocks_are_left_alone(self):
        self.put(self.url, data={"channels": {"telegram": {"chat_id": "-100500"}}}, format="json")

        tenant = Tenant.objects.get(pk=TENANT_ID)
        self.assertIn("general_settings", tenant.additional_info)
        self.assertIn("integration_settings", tenant.additional_info)

    def test_editing_a_channel_clears_only_its_last_error(self):
        tenant = Tenant.objects.get(pk=TENANT_ID)
        info = tenant.additional_info or {}
        info["notification_settings"] = {
            "channels": {
                "telegram": {"chat_id": "-1", "last_error": "chat not found"},
                "email": {"recipients": ["old@hotel.uz"], "last_error": "refused"},
            }
        }
        Tenant.objects.filter(pk=TENANT_ID).update(additional_info=info)

        response = self.put(self.url, data={"channels": {"telegram": {"chat_id": "-100500"}}}, format="json")
        self.assertIsNone(response.data["channels"]["telegram"]["last_error"])
        self.assertEqual(response.data["channels"]["email"]["last_error"], "refused")

    def test_the_last_error_is_read_only(self):
        response = self.put(self.url, data={"channels": {"telegram": {"last_error": "spoofed"}}}, format="json")
        self.assertIsNone(response.data["channels"]["telegram"]["last_error"])

    def test_email_recipients_are_validated_and_deduplicated(self):
        response = self.put(
            self.url,
            data={"channels": {"email": {"recipients": ["Ops@hotel.uz", "ops@hotel.uz", "eng@hotel.uz"]}}},
            format="json",
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["channels"]["email"]["recipients"], ["ops@hotel.uz", "eng@hotel.uz"])

        response = self.put(self.url, data={"channels": {"email": {"recipients": ["not-an-email"]}}}, format="json")
        self.assertEqual(response.status_code, 400)

    def test_whatsapp_numbers_are_normalised_and_deduplicated(self):
        response = self.put(
            self.url,
            data={"channels": {"whatsapp": {"recipients": ["+998 90 123-45-67", "998901234567", "(7) 9161234567"]}}},
            format="json",
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["channels"]["whatsapp"]["recipients"], ["998901234567", "79161234567"])

        for bad in ("12345", "0998901234567", "+998-90-ABC", "1234567890123456"):
            response = self.put(self.url, data={"channels": {"whatsapp": {"recipients": [bad]}}}, format="json")
            self.assertEqual(response.status_code, 400, bad)

    def test_whatsapp_shows_the_tenants_daily_budget(self):
        tenant = Tenant.objects.get(pk=TENANT_ID)
        Tenant.objects.filter(pk=TENANT_ID).update(whatsapp_daily_limit=10)
        tenant.refresh_from_db()
        quota.take(tenant)

        block = self.get(self.url).data["channels"]["whatsapp"]

        self.assertEqual((block["daily_limit"], block["sent_today"]), (10, 1))

    def test_the_tenant_cannot_change_its_own_budget(self):
        response = self.put(self.url, data={"channels": {"whatsapp": {"daily_limit": 1000}}}, format="json")

        self.assertEqual(response.data["channels"]["whatsapp"]["daily_limit"], 50)
        self.assertIsNone(Tenant.objects.get(pk=TENANT_ID).whatsapp_daily_limit)

    def test_whatsapp_can_be_enabled_with_just_recipients(self):
        response = self.put(
            self.url, data={"channels": {"whatsapp": {"enabled": True, "recipients": ["998901234567"]}}}, format="json"
        )

        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.data["channels"]["whatsapp"]["enabled"])

    @override_settings(WA_PHONE_NUMBER_ID="", WA_ACCESS_TOKEN="")
    def test_whatsapp_cannot_be_enabled_without_the_installation_sender(self):
        response = self.put(
            self.url, data={"channels": {"whatsapp": {"enabled": True, "recipients": ["998901234567"]}}}, format="json"
        )

        self.assertEqual(response.status_code, 400)
        self.assertIn("enabled", response.data["channels"]["whatsapp"])

    def test_the_old_per_hotel_sender_is_hidden_and_dropped_on_edit(self):
        tenant = Tenant.objects.get(pk=TENANT_ID)
        tenant.additional_info = {
            "notification_settings": {
                "channels": {
                    "whatsapp": {
                        "enabled": False,
                        "recipients": [],
                        "phone_number_id": "1295729336966479",
                        "access_token": "gAAAAAciphertext",
                    }
                }
            }
        }
        tenant.save(update_fields=["additional_info"])

        block = self.get(self.url).data["channels"]["whatsapp"]
        self.assertNotIn("access_token", block)
        self.assertNotIn("phone_number_id", block)

        self.put(self.url, data={"channels": {"whatsapp": {"recipients": ["998901234567"]}}}, format="json")

        stored = Tenant.objects.get(pk=TENANT_ID).additional_info["notification_settings"]["channels"]["whatsapp"]
        self.assertNotIn("access_token", stored)
        self.assertNotIn("phone_number_id", stored)

    def test_an_invalid_severity_is_rejected(self):
        response = self.put(self.url, data={"min_severity": "URGENT"}, format="json")
        self.assertEqual(response.status_code, 400)

    def test_authentication_is_required(self):
        self.client.credentials()
        self.assertEqual(self.get(self.url).status_code, 401)
