import ipaddress

from django.conf import settings
from django.conf.urls.static import static
from django.contrib import admin
from django.contrib.staticfiles.urls import staticfiles_urlpatterns
from django.http import HttpResponseNotFound
from django.shortcuts import redirect
from django.urls import include, path
from django_prometheus import exports as prometheus_exports

from main.metrics import update_device_metrics

from .schema import urlpatterns as doc_path


def to_front_login(_):
    return redirect(f"{settings.FRONTEND_DOMAIN}/auth/login")


def to_front_signup(_):
    return redirect(f"{settings.FRONTEND_DOMAIN}/auth/login")


# Docker networks are carved out of the RFC 1918 ranges. `is_private` would be too broad: it
# also covers special-purpose ranges such as the TEST-NETs, which are not internal.
_INTERNAL_NETWORKS = tuple(
    ipaddress.ip_network(network)
    for network in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "127.0.0.0/8", "::1/128", "fc00::/7")
)


def _is_internal_request(request) -> bool:
    """Prometheus scrapes django:8000 straight over the Docker network. A request through
    nginx-proxy always carries X-Real-IP / X-Forwarded-For (deploy/nginx/proxy.conf), and its
    peer address is the proxy's, so the headers, not the address, tell the two apart."""
    if "x-real-ip" in request.headers or "x-forwarded-for" in request.headers:
        return False
    try:
        address = ipaddress.ip_address(request.META.get("REMOTE_ADDR", ""))
    except ValueError:
        return False
    return any(address in network for network in _INTERNAL_NETWORKS)


def metrics_view(request):
    # Metrics name tenants and devices: never serve them outside the internal network.
    if not _is_internal_request(request):
        return HttpResponseNotFound()
    update_device_metrics()
    return prometheus_exports.ExportToDjangoView(request)


urlpatterns = [
    path(
        "api/v1/",
        include(
            [
                *doc_path,
                path("users/", include(("users.urls", "users"), namespace="users")),
                path("main/", include(("main.urls", "main"), namespace="main")),
                path("shuttle/", include(("shuttle.urls", "shuttle"), namespace="shuttle")),
                path("access-manager/", include(("access_manager.urls", "access_manager"), namespace="access_manager")),
                path("services/", include(("services.urls", "services"), namespace="services")),
                path("admin/", include(("admin_panel.urls", "admin_panel"), namespace="admin_panel")),
                path("fleet/", include(("fleet.urls", "fleet"), namespace="fleet")),
                path("alarms/", include(("alarms.urls", "alarms"), namespace="alarms")),
            ]
        ),
    ),
    path("metrics", metrics_view, name="prometheus-django-metrics"),
    path("", include(("hoteza.urls", "hoteza"), namespace="hoteza-integration")),
    path("", include(("fleet.install_urls", "fleet_install"), namespace="fleet-install")),
    path("login/", to_front_login),
    path("signup/", to_front_signup),
    path("accounts/login/", to_front_login, name="account_login"),
    path("accounts/signup/", to_front_signup, name="account_signup"),
    path("accounts/", include("allauth.urls")),
]

if settings.DEBUG and not settings.TESTING:
    urlpatterns += [path("admin/", admin.site.urls)]
    urlpatterns += staticfiles_urlpatterns()
    urlpatterns += static(settings.MEDIA_URL, document_root=settings.MEDIA_ROOT)
