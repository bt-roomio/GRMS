from django.urls import path

from drf_spectacular.views import SpectacularAPIView, SpectacularRedocView, SpectacularSwaggerView

from shuttle.views.asyncapi import AsyncApiSchemaView, AsyncApiUiView

urlpatterns = [
    path("schema/", SpectacularAPIView.as_view(), name="schema"),
    path("swagger/", SpectacularSwaggerView.as_view(url_name="schema"), name="schema-swagger-ui"),
    path("redoc/", SpectacularRedocView.as_view(url_name="schema"), name="schema-redoc"),
    # WebSocket API: OpenAPI has no notion of a socket, so it gets its own AsyncAPI document.
    path("asyncapi.json", AsyncApiSchemaView.as_view(), name="asyncapi-schema"),
    path("asyncapi/", AsyncApiUiView.as_view(), name="asyncapi-ui"),
]
