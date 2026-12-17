"""Operator inputs and resource construction for the preparation add-on.

The installation shape and the resource builder sit below add-on rendering and
the CEL admission policy, so both import them from here.
"""

import re
from ipaddress import IPv4Network
from typing import Annotated, Any, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, model_validator

from shared.artifact_preparation import ImageRef
from shared.operation_envelope import canonical_payload_digest
from shared.preparation_grant import DNSLabel, ImageDigest, PreparationGrantConfiguration

SECRET_ENV = (
    "DB_SECRET_ID",
    "APP_SECRET_ID",
    "REDIS_SECRET_ID",
    "OIDC_SECRET_ID",
    "GUACAMOLE_SECRET_ID",
    "DC_DOMAIN_PASSWORD_SECRET_ID",
    "EMAIL_API_KEY_SECRET_ID",
)


class PreparationInstallation(BaseModel):
    """Operator inputs contain resource references, never cloud keys or registry passwords."""

    model_config = ConfigDict(extra="forbid", frozen=True)
    grant: PreparationGrantConfiguration
    platform_namespace: DNSLabel
    controller_image: ImageDigest
    service_accounts: dict[Literal["builder", "verifier", "cleanup", "controller"], str]
    network_cidr: str
    cluster_name: DNSLabel
    cluster_location: DNSLabel
    input_images: list[ImageRef] = Field(default_factory=list, max_length=8)
    controller_secret_ids: dict[str, Annotated[str, Field(pattern=r"^[a-zA-Z0-9_-]{1,255}$")]]

    @model_validator(mode="after")
    def validate_identities(self) -> Self:
        """Reject a subnet, secret grant, identity, or namespace outside the preparation boundary."""
        network = IPv4Network(self.network_cidr, strict=True)
        if not network.is_private or not 20 <= network.prefixlen <= 28:
            raise ValueError("preparation requires a bounded private IPv4 subnet")
        if not {"DB_SECRET_ID", "APP_SECRET_ID", "REDIS_SECRET_ID"}.issubset(self.controller_secret_ids) or not set(
            self.controller_secret_ids
        ).issubset(SECRET_ENV):
            raise ValueError("preparation controller requires explicit named runtime secret grants")

        if set(self.service_accounts) != {"builder", "verifier", "cleanup", "controller"}:
            raise ValueError("all preparation cloud identities are required")
        if len(set(self.service_accounts.values())) != 4 or self.platform_namespace == self.grant.namespace:
            raise ValueError("preparation controller and workers require separate identities and namespaces")
        for email in self.service_accounts.values():
            if not re.fullmatch(
                r"[a-z][a-z0-9-]{4,28}[a-z0-9]@" + re.escape(self.grant.project_id) + r"\.iam\.gserviceaccount\.com",
                email,
            ):
                raise ValueError("preparation cloud identity belongs to another project")
        return self

    @property
    def digest(self) -> str:
        """Return the canonical digest of the whole installation specification."""
        return canonical_payload_digest(self.model_dump(mode="json"))

    @property
    def controller_name(self) -> str:
        """A new installation cannot retarget an older controller or its cleanup."""
        return "preparation-controller-" + self.grant.scope_digest[-12:]


def _resource(
    kind: str,
    name: str,
    namespace: str | None = None,
    *,
    api: str = "v1",
    **fields: object,
) -> dict[str, Any]:
    """Handle resource."""
    metadata = {"name": name, "labels": {"app.kubernetes.io/part-of": "shifter"}}
    if namespace:
        metadata["namespace"] = namespace
    return {"apiVersion": api, "kind": kind, "metadata": metadata, **fields}
