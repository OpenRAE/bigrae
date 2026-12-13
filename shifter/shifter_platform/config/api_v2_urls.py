"""API v2 URL configuration: only the operations whose v1 contract changed (ADR-040).

Every other operation stays in v1. ``openapi/v2.migration.json`` maps each v2
operation to the v1 operation that it replaces.
"""

from __future__ import annotations

from django.urls import include, path
from drf_spectacular.views import SpectacularAPIView, SpectacularSwaggerView

app_name = "api"

urlpatterns = [
    path("schema/", SpectacularAPIView.as_view(api_version="v2"), name="openapi-schema"),
    path("docs/", SpectacularSwaggerView.as_view(url_name="v2:openapi-schema"), name="api-docs"),
    path("ctf/", include("ctf.api.urls_v2")),
]
