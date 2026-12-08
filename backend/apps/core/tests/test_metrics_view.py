from unittest.mock import patch

from django.http import HttpResponse
from django.test import RequestFactory, SimpleTestCase

from config.urls import metrics_view


@patch("config.urls.prometheus_exports.ExportToDjangoView", return_value=HttpResponse("metrics"))
@patch("config.urls.update_device_metrics")
class MetricsViewAccessTests(SimpleTestCase):
    """/metrics is served to the internal network only, never through nginx-proxy."""

    def setUp(self):
        self.factory = RequestFactory()

    def test_docker_network_scrape_is_served(self, update_metrics, export):
        response = metrics_view(self.factory.get("/metrics", REMOTE_ADDR="172.18.0.12"))

        self.assertEqual(response.status_code, 200)
        update_metrics.assert_called_once()
        export.assert_called_once()

    def test_loopback_is_served(self, update_metrics, export):
        response = metrics_view(self.factory.get("/metrics", REMOTE_ADDR="127.0.0.1"))

        self.assertEqual(response.status_code, 200)

    def test_request_through_proxy_is_hidden(self, update_metrics, export):
        # nginx-proxy connects from a private Docker address but always adds these headers.
        for header in ("HTTP_X_REAL_IP", "HTTP_X_FORWARDED_FOR"):
            with self.subTest(header=header):
                request = self.factory.get("/metrics", REMOTE_ADDR="172.18.0.2", **{header: "203.0.113.7"})

                self.assertEqual(metrics_view(request).status_code, 404)

        update_metrics.assert_not_called()
        export.assert_not_called()

    def test_public_address_is_hidden(self, update_metrics, export):
        response = metrics_view(self.factory.get("/metrics", REMOTE_ADDR="203.0.113.7"))

        self.assertEqual(response.status_code, 404)
        update_metrics.assert_not_called()
