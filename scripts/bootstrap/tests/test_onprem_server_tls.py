"""Server certificate and release image checks that several dedicated stages share."""

from __future__ import annotations

import pytest
from cryptography.x509.oid import ExtendedKeyUsageOID

from gcp_inputs import DeploymentInputError
from onprem_database_tls import verify_server_tls_material
from onprem_policy import release_image
from tests.test_onprem_database import _generate_ca_and_certs

NAMES = ["id.example.invalid", "keycloak.bigrae-identity.svc"]
DIGEST = "sha256:" + "a" * 64


def _verify(ca: str, cert: str, key: str) -> str:
    return verify_server_tls_material(ca_pem=ca, cert_pem=cert, key_pem=key, names=frozenset(NAMES))


def test_exact_server_certificate_is_accepted():
    ca, cert, key, *_ = _generate_ca_and_certs(server_sans=NAMES)
    assert int(_verify(ca, cert, key), 16) > 0


@pytest.mark.parametrize(
    "options",
    [
        {"server_sans": NAMES[:1]},
        {"server_sans": [*NAMES, "other.example.invalid"]},
        {"server_sans": []},
        {"server_sans": NAMES, "server_eku": ExtendedKeyUsageOID.CLIENT_AUTH},
        {"server_sans": NAMES, "forge_server_with_other_ca": True},
    ],
)
def test_unsuitable_server_certificate_is_refused(options):
    ca, cert, key, *_ = _generate_ca_and_certs(**options)
    with pytest.raises(DeploymentInputError):
        _verify(ca, cert, key)


def test_key_of_another_certificate_is_refused():
    ca, cert, *_ = _generate_ca_and_certs(server_sans=NAMES)
    _, _, other_key, *_ = _generate_ca_and_certs(server_sans=NAMES)
    with pytest.raises(DeploymentInputError):
        _verify(ca, cert, other_key)


def test_release_image_is_pinned_by_digest():
    assert release_image("oci://registry.example.invalid/keycloak", DIGEST, "Keycloak") == (
        f"registry.example.invalid/keycloak@{DIGEST}"
    )


@pytest.mark.parametrize(
    ("origin", "digest"),
    [
        ("https://registry.example.invalid/keycloak", DIGEST),
        ("oci://registry.example.invalid/keycloak", "sha256:short"),
        ("oci://registry.example.invalid/keycloak' || true", DIGEST),
    ],
)
def test_unsafe_release_image_is_refused(origin, digest):
    with pytest.raises(DeploymentInputError):
        release_image(origin, digest, "Keycloak")
