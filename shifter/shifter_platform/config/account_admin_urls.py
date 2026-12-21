"""Native administration routes mounted first by the production API composition."""

from django.urls import include, path

from config import api_administer_leases as leases
from config import api_secret_rotation as secret_rotation
from config.api_account_administration import PolicyAdministerGrantOrganizerView, PolicyAdministerTransferOwnershipView
from config.api_usage import UsageReportView

api_patterns = [
    path("", include("workspaces.api.account_admin_urls")),
    path("", include("management.api.account_admin_urls")),
    path("cms/", include("cms.api.account_admin_urls")),
    path("administer/users/<int:pk>/transfer-ownership/", PolicyAdministerTransferOwnershipView.as_view()),
    path(
        "administer/principals/<uuid:principal_uuid>/event-creation-grants/",
        PolicyAdministerGrantOrganizerView.as_view(),
    ),
    path("administer/usage/", UsageReportView.as_view()),
    path("administer/mission-control/lease-policy/", leases.PolicyMissionControlLeasePolicySettingsView.as_view()),
    path("administer/mission-control/lease-policy/tenant/", leases.PolicyMissionControlTenantLeasePolicyView.as_view()),
    path(
        "administer/mission-control/lease-policy/tenant/reset/",
        leases.PolicyMissionControlTenantLeasePolicyResetView.as_view(),
    ),
    path(
        "administer/mission-control/lease-policy/groups/<int:group_id>/",
        leases.PolicyMissionControlGroupLeasePolicyView.as_view(),
    ),
    path(
        "administer/mission-control/lease-policy/groups/<int:group_id>/reset/",
        leases.PolicyMissionControlGroupLeasePolicyResetView.as_view(),
    ),
    path("administer/secret-rotation/", secret_rotation.SecretRotationSettingsView.as_view()),
    path("administer/secret-rotation/<str:target>/", secret_rotation.SecretRotationTargetUpdateView.as_view()),
    path("administer/secret-rotation/<str:target>/reset/", secret_rotation.SecretRotationTargetResetView.as_view()),
    path("administer/secret-rotation/<str:target>/rotate/", secret_rotation.SecretRotationTargetRotateView.as_view()),
    path(
        "administer/secret-rotation/<str:target>/reconcile/",
        secret_rotation.SecretRotationTargetReconcileView.as_view(),
    ),
]
urlpatterns = [path("api/v1/", include(api_patterns))]
