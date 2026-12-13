"""API v2 URL configuration: only the operations whose v1 contract changed (ADR-040).

Every other operation stays in v1. ``openapi/v2.migration.json`` maps each v2
operation to the v1 operation that it replaces.
"""

from __future__ import annotations

from django.urls import include, path
from drf_spectacular.views import SpectacularAPIView, SpectacularSwaggerView

from config._drf_settings import SPECTACULAR_V2_SETTINGS

app_name = "api"

urlpatterns = [
    path(
        "schema/",
        SpectacularAPIView.as_view(api_version="v2", custom_settings=SPECTACULAR_V2_SETTINGS),
        name="openapi-schema",
    ),
    path("docs/", SpectacularSwaggerView.as_view(url_name="v2:openapi-schema"), name="api-docs"),
    path("cms/", include("cms.api.urls_v2", namespace="cms")),
    path("ctf/", include("ctf.api.urls_v2")),
]
