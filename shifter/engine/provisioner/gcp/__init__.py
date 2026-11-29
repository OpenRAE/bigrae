"""GCP range secret identities and guest credentials."""

from gcp.dynamic_secrets import (
    DynamicSecretClass,
    SecretLocations,
    canonical_secret_id,
    delete_all,
    dynamic_secret_project_id,
    read_or_create,
    read_published_or_wait,
    secret_locations,
)
from gcp.guest_secrets import (
    delete_raes_account_secret,
    delete_raes_domain_account_secret,
    delete_raes_domain_authority_secret,
    delete_raes_domain_dsrm_secret,
    delete_raes_ssh_secret,
    ensure_raes_account_password_secret,
    ensure_raes_account_public_key_secret,
    ensure_raes_domain_account_password_secret,
    ensure_raes_domain_authority_secret,
    ensure_raes_domain_dsrm_secret,
    ensure_raes_ssh_secret,
)

__all__ = [
    "DynamicSecretClass",
    "SecretLocations",
    "canonical_secret_id",
    "delete_all",
    "delete_raes_account_secret",
    "delete_raes_domain_account_secret",
    "delete_raes_domain_authority_secret",
    "delete_raes_domain_dsrm_secret",
    "delete_raes_ssh_secret",
    "dynamic_secret_project_id",
    "ensure_raes_account_password_secret",
    "ensure_raes_account_public_key_secret",
    "ensure_raes_domain_account_password_secret",
    "ensure_raes_domain_authority_secret",
    "ensure_raes_domain_dsrm_secret",
    "ensure_raes_ssh_secret",
    "read_or_create",
    "read_published_or_wait",
    "secret_locations",
]
