"""CTF routes of API v2: only operations whose v1 contract changed (ADR-040)."""

from __future__ import annotations

from django.urls import path

from ctf.api.organizer import attachments, communication_v2

app_name = "ctf"

urlpatterns = [
    path(
        "challenges/<uuid:challenge_id>/files/",
        attachments.ChallengeFileUploadView.as_view(),
        name="api_challenge_file_upload",
    ),
    path(
        "communications/target-options/",
        communication_v2.CommunicationTargetOptionsScanView.as_view(),
        name="api_communication_target_options",
    ),
    path(
        "communications/targets/",
        communication_v2.CommunicationTargetScanView.as_view(),
        name="api_communication_targets",
    ),
]
