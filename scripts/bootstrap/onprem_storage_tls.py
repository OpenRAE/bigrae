"""Cryptographic X.509 verification of bootstrap RGW TLS material before cluster changes."""

from __future__ import annotations

import datetime

from cryptography import x509
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec, rsa
from cryptography.x509.oid import ExtendedKeyUsageOID
from cryptography.x509.verification import DNSName, PolicyBuilder, Store, VerificationError

from gcp_inputs import DeploymentInputError

STORAGE_NAMESPACE = "rook-ceph"
OBJECT_STORE_NAME = "dedicated-store"
INTERNAL_RGW_SERVICE = f"rook-ceph-rgw-{OBJECT_STORE_NAME}.{STORAGE_NAMESPACE}.svc"
INTERNAL_RGW_FQDN = f"{INTERNAL_RGW_SERVICE}.cluster.local"


def _verify_public_key_strength(cert: x509.Certificate) -> None:
    """Require RSA (>=2048-bit) or ECDSA public keys on every certificate in the chain."""
    public_key = cert.public_key()
    if isinstance(public_key, rsa.RSAPublicKey):
        if public_key.key_size < 2048:
            raise DeploymentInputError("RGW X.509 RSA keys must be at least 2048 bits")
    elif not isinstance(public_key, ec.EllipticCurvePublicKey):
        raise DeploymentInputError("RGW X.509 certificates must use RSA (>=2048) or ECDSA keys")


def _is_ca(cert: x509.Certificate, now: datetime.datetime) -> bool:
    """Return True when cert is currently valid and carries BasicConstraints(ca=True)."""
    if not (cert.not_valid_before_utc <= now <= cert.not_valid_after_utc):
        return False
    try:
        basic = cert.extensions.get_extension_for_class(x509.BasicConstraints).value
    except x509.ExtensionNotFound:
        return False
    return basic.ca is True


def _verify_end_entity_leaf_extensions(leaf: x509.Certificate) -> None:
    """Require BasicConstraints(ca=False) and non-CA server KeyUsage flags on the leaf certificate."""
    try:
        basic = leaf.extensions.get_extension_for_class(x509.BasicConstraints).value
    except x509.ExtensionNotFound:
        raise DeploymentInputError("RGW server TLS certificate requires BasicConstraints(ca=False)") from None
    if basic.ca is not False:
        raise DeploymentInputError("RGW server TLS leaf certificate must not be a CA certificate")

    try:
        usage = leaf.extensions.get_extension_for_class(x509.KeyUsage).value
    except x509.ExtensionNotFound:
        raise DeploymentInputError("RGW server TLS certificate lacks a required KeyUsage extension") from None
    if usage.key_cert_sign or usage.crl_sign or not (usage.digital_signature or usage.key_encipherment):
        raise DeploymentInputError("RGW server TLS leaf certificate has incompatible KeyUsage flags")


def _verify_private_key_matches_leaf(leaf: x509.Certificate, private_key: object) -> None:
    """Verify private key algorithm/size and exact public-key match with the leaf certificate."""
    if isinstance(private_key, rsa.RSAPrivateKey):
        if private_key.key_size < 2048:
            raise DeploymentInputError("RGW RSA private key must be at least 2048 bits")
    elif not isinstance(private_key, ec.EllipticCurvePrivateKey):
        raise DeploymentInputError("RGW TLS private key must use RSA (>=2048) or ECDSA")

    leaf_pub = leaf.public_key().public_bytes(
        serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo
    )
    key_pub = private_key.public_key().public_bytes(
        serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo
    )
    if leaf_pub != key_pub:
        raise DeploymentInputError("RGW TLS private key does not match the server certificate")


def _verify_leaf_sans_and_chain(
    leaf: x509.Certificate,
    intermediates: list[x509.Certificate],
    roots: list[x509.Certificate],
    rgw_hostname: str,
    now: datetime.datetime,
) -> None:
    """Verify serverAuth EKU, external/internal RGW DNS SANs, and X.509 trust path against roots."""
    try:
        eku = leaf.extensions.get_extension_for_class(x509.ExtendedKeyUsage).value
        sans = set(
            leaf.extensions.get_extension_for_class(x509.SubjectAlternativeName).value.get_values_for_type(x509.DNSName)
        )
    except x509.ExtensionNotFound:
        raise DeploymentInputError("RGW TLS certificate lacks required EKU or DNS SAN extensions") from None

    required_sans = (rgw_hostname, INTERNAL_RGW_SERVICE, INTERNAL_RGW_FQDN)
    if ExtendedKeyUsageOID.SERVER_AUTH not in eku or not set(required_sans).issubset(sans):
        raise DeploymentInputError(
            "RGW TLS certificate must authorize server authentication for external and internal RGW DNS names"
        )

    store = Store(roots)
    try:
        for dns_name in required_sans:
            verifier = PolicyBuilder().store(store).time(now).build_server_verifier(DNSName(dns_name))
            verifier.verify(leaf, intermediates)
    except VerificationError:
        raise DeploymentInputError("RGW TLS certificate chain failed X.509 path validation against CA bundle") from None


def verify_rgw_tls_material(*, ca_pem: str, cert_pem: str, key_pem: str, rgw_hostname: str) -> None:
    """Require valid CA trust, end-entity leaf constraints, matching key, server EKU, and DNS SANs."""
    now = datetime.datetime.now(datetime.UTC)
    try:
        roots = x509.load_pem_x509_certificates(ca_pem.encode("utf-8"))
        chain = x509.load_pem_x509_certificates(cert_pem.encode("utf-8"))
        private_key = serialization.load_pem_private_key(key_pem.encode("utf-8"), password=None)
    except (ValueError, TypeError):
        raise DeploymentInputError("RGW TLS certificate, CA bundle, or private key is not valid PEM") from None

    if not roots or not all(_is_ca(root, now) for root in roots) or not chain:
        raise DeploymentInputError("RGW CA bundle or certificate chain is invalid or expired")

    leaf, intermediates = chain[0], chain[1:]
    for cert in (*roots, *chain):
        _verify_public_key_strength(cert)
    if not (leaf.not_valid_before_utc <= now <= leaf.not_valid_after_utc):
        raise DeploymentInputError("RGW server TLS certificate is expired or not yet valid")
    _verify_end_entity_leaf_extensions(leaf)
    _verify_private_key_matches_leaf(leaf, private_key)
    _verify_leaf_sans_and_chain(leaf, intermediates, roots, rgw_hostname, now)
