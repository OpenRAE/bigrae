"""Canonical identities and migration locations for GCP range secrets.

Dynamic range credentials belong to one deployment-scoped Secret Manager
project.  During rollout that project may intentionally equal the platform
project; in that compatibility state the legacy ids remain authoritative.
After the projects split, existing legacy secrets are read first, new secrets
are created only under canonical ids in the dedicated project, and teardown
checks both exact locations.
"""

from __future__ import annotations

import hashlib
import os
import re
from dataclasses import dataclass
from enum import StrEnum, auto

from cloud.gcp.secrets import (
    DynamicSecretPublicationPending as DynamicSecretPublicationPending,
)
from cloud.gcp.secrets import (
    GoogleSecretExceptions as GoogleSecretExceptions,
)
from cloud.gcp.secrets import (
    SecretDeletionClient as SecretDeletionClient,
)
from cloud.gcp.secrets import (
    SecretLocations as SecretLocations,
)
from cloud.gcp.secrets import (
    SecretManagerClient as SecretManagerClient,
)
from cloud.gcp.secrets import (
    SecretRetrySettings as SecretRetrySettings,
)
from cloud.gcp.secrets import (
    delete_all as delete_all,
)
from cloud.gcp.secrets import (
    read_or_create as read_or_create,
)
from cloud.gcp.secrets import (
    read_published_or_wait as read_published_or_wait,
)
from cloud.gcp.secrets import (
    wait_for_published_value as wait_for_published_value,
)

_MAX_SECRET_ID_LENGTH = 255
_ENVIRONMENT_RE = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")


class DynamicSecretClass(StrEnum):
    """Closed credential classes whose authorization audience is centrally owned."""

    GCE_HOST_SSH = auto()
    GCE_PARTICIPANT_SSH = auto()
    GCE_RDP_PASSWORD = auto()
    RAES_HOST_SSH = auto()
    RAES_ACCOUNT_PASSWORD = auto()
    RAES_ACCOUNT_PUBLIC_KEY = auto()
    RAES_DOMAIN_DSRM_PASSWORD = auto()
    RAES_DOMAIN_AUTHORITY_PASSWORD = auto()
    RAES_DOMAIN_ACCOUNT_PASSWORD = auto()
    GDC_VM_SSH = auto()
    GDC_VM_RDP_PASSWORD = auto()
    VMSERIES_SSH = auto()
    VERTEX_SERVICE_ACCOUNT_KEY = auto()
    VPN_PROFILE = auto()


@dataclass(frozen=True)
class _DynamicSecretNameClass:
    """Stable family and purpose fragments for one credential class."""

    family: str
    purpose: str


_DYNAMIC_SECRET_NAME_CLASSES = {
    DynamicSecretClass.GCE_HOST_SSH: _DynamicSecretNameClass("gce", "ssh"),
    DynamicSecretClass.GCE_PARTICIPANT_SSH: _DynamicSecretNameClass("gce", "ssh"),
    DynamicSecretClass.GCE_RDP_PASSWORD: _DynamicSecretNameClass("gce", "rdp-password"),
    DynamicSecretClass.RAES_HOST_SSH: _DynamicSecretNameClass("raes", "ssh"),
    DynamicSecretClass.RAES_ACCOUNT_PASSWORD: _DynamicSecretNameClass("raes", "account-password"),
    DynamicSecretClass.RAES_ACCOUNT_PUBLIC_KEY: _DynamicSecretNameClass("raes", "account-publickey"),
    DynamicSecretClass.RAES_DOMAIN_DSRM_PASSWORD: _DynamicSecretNameClass("raes", "dsrm-password"),
    DynamicSecretClass.RAES_DOMAIN_AUTHORITY_PASSWORD: _DynamicSecretNameClass("raes", "authority-password"),
    DynamicSecretClass.RAES_DOMAIN_ACCOUNT_PASSWORD: _DynamicSecretNameClass("raes", "account-password"),
    DynamicSecretClass.GDC_VM_SSH: _DynamicSecretNameClass("gdc-vm", "ssh"),
    DynamicSecretClass.GDC_VM_RDP_PASSWORD: _DynamicSecretNameClass("gdc-vm", "rdp-password"),
    DynamicSecretClass.VMSERIES_SSH: _DynamicSecretNameClass("vmseries", "ssh"),
    DynamicSecretClass.VERTEX_SERVICE_ACCOUNT_KEY: _DynamicSecretNameClass("vertex", "service-account-key"),
    DynamicSecretClass.VPN_PROFILE: _DynamicSecretNameClass("vpn", "profile"),
}

_PARTICIPANT_SECRET_CLASSES = frozenset(
    {
        DynamicSecretClass.GCE_PARTICIPANT_SSH,
        DynamicSecretClass.GCE_RDP_PASSWORD,
        DynamicSecretClass.RAES_ACCOUNT_PASSWORD,
        DynamicSecretClass.RAES_ACCOUNT_PUBLIC_KEY,
        DynamicSecretClass.GDC_VM_SSH,
        DynamicSecretClass.GDC_VM_RDP_PASSWORD,
        DynamicSecretClass.VMSERIES_SSH,
        DynamicSecretClass.VPN_PROFILE,
    }
)


def _sanitize(value: object) -> str:
    """Normalize a value into a non-empty Secret Manager name fragment."""
    normalized = re.sub(r"[^a-z0-9-]+", "-", str(value).strip().lower())
    return re.sub(r"-{2,}", "-", normalized).strip("-") or "unknown"


def _deployment_environment(environment: str | None) -> str:
    """Resolve the exact deployment namespace used by the IAM prefix."""
    if environment is None:
        configured = os.environ.get("ENVIRONMENT")
        if configured is None or not configured.strip():
            raise RuntimeError("ENVIRONMENT is required to build canonical GCP dynamic-secret names")
    else:
        configured = environment
    deployment = configured.strip()
    if deployment != configured or not _ENVIRONMENT_RE.fullmatch(deployment):
        raise ValueError("dynamic-secret environment must be lowercase alphanumeric words separated by single hyphens")
    return deployment


def canonical_secret_id(
    *,
    credential_class: DynamicSecretClass,
    scope: str,
    environment: str | None = None,
) -> str:
    """Return a canonical ID using the centrally classified authorization audience."""
    if not isinstance(credential_class, DynamicSecretClass):
        raise ValueError(f"unsupported dynamic-secret credential class {credential_class!r}")
    name_class = _DYNAMIC_SECRET_NAME_CLASSES[credential_class]
    audience = "participant" if credential_class in _PARTICIPANT_SECRET_CLASSES else "workload"
    deployment = _deployment_environment(environment)
    identity = "-".join(
        (
            "shifter",
            _sanitize(deployment),
            "dynamic",
            audience,
            name_class.family,
            _sanitize(scope),
            name_class.purpose,
        )
    )
    if len(identity) <= _MAX_SECRET_ID_LENGTH:
        return identity
    digest = hashlib.sha256(identity.encode("utf-8")).hexdigest()[:20]
    return f"{identity[: _MAX_SECRET_ID_LENGTH - len(digest) - 1].rstrip('-')}-{digest}"


def dynamic_secret_project_id() -> str:
    """Resolve the explicitly configured dynamic-secret project.

    A compatibility deployment may explicitly set this to ``platform_project_id``.
    Omission is never compatibility intent: silently substituting the platform
    project would redirect new credential writes across the security boundary.
    """
    dynamic_project_id = os.environ.get("GCP_DYNAMIC_SECRET_PROJECT_ID", "").strip()
    if not dynamic_project_id:
        raise RuntimeError(
            "GCP_DYNAMIC_SECRET_PROJECT_ID is required to manage dynamic range secrets; "
            "set it explicitly to the platform project only during staged migration"
        )
    return dynamic_project_id


def secret_ref(project_id: str, secret_id: str) -> str:
    """Build an exact Secret Manager resource name."""
    if not project_id:
        raise RuntimeError("GCP project ID is required to manage dynamic range secrets")
    return f"projects/{project_id}/secrets/{secret_id}"


def secret_locations(
    *,
    platform_project_id: str,
    dynamic_project_id: str,
    legacy_secret_id: str,
    canonical_secret_id: str,
) -> SecretLocations:
    """Return migration-aware locations without permitting fallback creation."""
    legacy_ref = secret_ref(platform_project_id, legacy_secret_id)
    if dynamic_project_id == platform_project_id:
        return SecretLocations(read_refs=(legacy_ref,), create_ref=legacy_ref, delete_refs=(legacy_ref,))
    canonical_ref = secret_ref(dynamic_project_id, canonical_secret_id)
    refs = (legacy_ref, canonical_ref)
    return SecretLocations(read_refs=refs, create_ref=canonical_ref, delete_refs=refs)
