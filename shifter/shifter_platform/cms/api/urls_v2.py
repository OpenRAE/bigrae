"""CMS routes of API v2: only operations whose v1 contract changed (ADR-040)."""

from __future__ import annotations

from django.urls import path

from cms.api import tenant_packs

app_name = "cms"

urlpatterns = [
    path(
        "organizations/<uuid:organization_uuid>/packs/",
        tenant_packs.TenantPackUploadView.as_view(),
        name="tenant-pack-upload",
    ),
]
