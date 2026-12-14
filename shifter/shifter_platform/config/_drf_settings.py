"""Django REST Framework and OpenAPI settings for the platform API."""

from __future__ import annotations

# Dotted model label and public token discriminator, not credentials.
KNOX_TOKEN_MODEL = "knox" + ".AuthToken"
REST_KNOX = {
    "AUTH_HEADER_PREFIX": "Bearer",
    "TOKEN_PREFIX": "shf" + "_",
    "AUTO_REFRESH": False,
}

REST_FRAMEWORK = {
    "DEFAULT_AUTHENTICATION_CLASSES": [
        # Scoped bearer tokens first (PLAT-102; fails closed), then session.
        # Legacy app-local authenticators are declared only on their owner views.
        "shared.api_tokens.authentication.ApiTokenAuthentication",
        "rest_framework.authentication.SessionAuthentication",
    ],
    "DEFAULT_PERMISSION_CLASSES": [
        "rest_framework.permissions.IsAuthenticated",
    ],
    "EXCEPTION_HANDLER": "shared.api.errors.api_exception_handler",
    # Publishes per-operation token scopes (x-required-scopes) and the shared
    # error envelope so the contract is complete without reading source (#1329).
    "DEFAULT_SCHEMA_CLASS": "shared.api.schema.PlatformAutoSchema",
    "DEFAULT_VERSIONING_CLASS": "rest_framework.versioning.NamespaceVersioning",
    "ALLOWED_VERSIONS": ["v1", "v2"],
    "DEFAULT_VERSION": "v1",
    "DEFAULT_FILTER_BACKENDS": [
        "rest_framework.filters.SearchFilter",
        "rest_framework.filters.OrderingFilter",
    ],
    "DEFAULT_PAGINATION_CLASS": "rest_framework.pagination.PageNumberPagination",
    "PAGE_SIZE": 50,
}

SPECTACULAR_SETTINGS = {
    "TITLE": "BigRAE Platform API",
    "DESCRIPTION": "Authenticated HTTP/JSON API for BigRAE platform integrations.",
    # Each schema view and the contract generator pass the exact API major, so
    # info.version is that major alone (ADR-040 aligned major metadata).
    "VERSION": None,
    "SCHEMA_PATH_PREFIX": r"/api/v[0-9]+",
    "SERVE_INCLUDE_SCHEMA": False,
    "SERVE_PERMISSIONS": ["shared.api.permissions.IsAuthenticatedSessionOrApiToken"],
    "SWAGGER_UI_DIST": "SIDECAR",
    "SWAGGER_UI_FAVICON_HREF": "SIDECAR",
    "REDOC_DIST": "SIDECAR",
    # The current exclusion tuple is empty, including CTF. The existing hook
    # affects schema generation only; shared.api.schema owns its configuration.
    "PREPROCESSING_HOOKS": ["shared.api.schema.exclude_unpublished_endpoints"],
    "ENUM_NAME_OVERRIDES": {
        "ParticipantPasswordKindEnum": ["generated", "set"],
        "CommunicationAudienceKindEnum": "ctf.enums_communication.AudienceKind",
        "CommunicationTriggerKindEnum": "ctf.enums_communication.TriggerKind",
        "HierarchyParentKindEnum": ["account", "organization", "workspace"],
        "ResourceStatusEnum": "mission_control.api.serializers.RESOURCE_STATUS_VALUES",
        "WorkspaceRoleEnum": "workspaces.roles.WorkspaceRole",
        "AuthorizationOperationStateEnum": "workspaces.api.serializers.AUTHORIZATION_OPERATION_STATES",
        "AuthorizationAssignmentSubjectKindEnum": ["principal", "group"],
        "AuthorizationActionSubjectKindEnum": ["principal", "group", "role"],
    },
}

# /api/v1/ keeps the shared request/response components it was published with
# (ADR-040-R2). Later majors describe each request body with its own component,
# so non-blank strings state minLength and multipart file fields state binary.
SPECTACULAR_V2_SETTINGS = {"COMPONENT_SPLIT_REQUEST": True}

__all__ = ["KNOX_TOKEN_MODEL", "REST_FRAMEWORK", "REST_KNOX", "SPECTACULAR_SETTINGS", "SPECTACULAR_V2_SETTINGS"]
