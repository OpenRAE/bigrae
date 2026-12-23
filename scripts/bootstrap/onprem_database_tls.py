"""Cryptographic TLS certificate chain and keypair verification for CloudNativePG."""

from __future__ import annotations

import datetime

from cryptography import x509
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec, rsa
from cryptography.x509.oid import ExtendedKeyUsageOID
from cryptography.x509.verification import DNSName, PolicyBuilder, Store, VerificationError

from gcp_inputs import DeploymentInputError

DATABASE_NAMESPACE = "bigrae-database"
CNPG_OPERATOR_NAMESPACE = "cnpg-system"
DATABASE_CLUSTER_NAME = "bigrae-postgres"
READ_WRITE_SERVICE = f"{DATABASE_CLUSTER_NAME}-rw"
READ_ONLY_SERVICE = f"{DATABASE_CLUSTER_NAME}-ro"
REQUIRED_SERVER_DNS_SANS = frozenset(
    {
        f"{READ_WRITE_SERVICE}.{DATABASE_NAMESPACE}.svc",
        f"{READ_WRITE_SERVICE}.{DATABASE_NAMESPACE}.svc.cluster.local",
        f"{READ_ONLY_SERVICE}.{DATABASE_NAMESPACE}.svc",
        f"{READ_ONLY_SERVICE}.{DATABASE_NAMESPACE}.svc.cluster.local",
    }
)
SERVER_TLS_SECRET_NAME = "postgres-server-tls"  # nosec B105 # noqa: S105
REPLICATION_TLS_SECRET_NAME = "postgres-replication-tls"  # nosec B105 # noqa: S105
CA_BUNDLE_SECRET_NAME = "postgres-ca-bundle"  # nosec B105 # noqa: S105
BACKUP_CREDENTIALS_SECRET_NAME = "postgres-backup-rgw"  # nosec B105 # noqa: S105


def _load_certs(pem: str) -> list[x509.Certificate]:
    """Parse one or more PEM certificates through the sanitized deployment error boundary."""
    try:
        certs = x509.load_pem_x509_certificates(pem.encode("utf-8"))
    except (ValueError, TypeError):
        raise DeploymentInputError("database certificate bundle is not valid PEM") from None
    if not certs:
        raise DeploymentInputError("database certificate bundle contains no certificates")
    return certs


def _load_private_key(pem: str) -> rsa.RSAPrivateKey | ec.EllipticCurvePrivateKey:
    """Parse one unencrypted PEM private key and verify RSA (>=2048) or ECDSA strength."""
    try:
        key = serialization.load_pem_private_key(pem.encode("utf-8"), password=None)
    except (ValueError, TypeError):
        raise DeploymentInputError("database private key is not valid PEM") from None
    if isinstance(key, rsa.RSAPrivateKey):
        if key.key_size < 2048:
            raise DeploymentInputError("database RSA private key must be at least 2048 bits")
        return key
    if isinstance(key, ec.EllipticCurvePrivateKey):
        return key
    raise DeploymentInputError("database private key must use RSA (>=2048) or ECDSA")


def _verify_public_key_strength(cert: x509.Certificate) -> None:
    """Require RSA (>=2048-bit) or ECDSA public keys on every certificate in the chain."""
    pub = cert.public_key()
    if isinstance(pub, rsa.RSAPublicKey):
        if pub.key_size < 2048:
            raise DeploymentInputError("database RSA public key must be at least 2048 bits")
    elif not isinstance(pub, ec.EllipticCurvePublicKey):
        raise DeploymentInputError("database certificate must use RSA (>=2048) or ECDSA keys")


def _is_valid_ca(cert: x509.Certificate, now: datetime.datetime) -> bool:
    """Return True when cert is currently valid and carries BasicConstraints(ca=True)."""
    if not (cert.not_valid_before_utc <= now <= cert.not_valid_after_utc):
        return False
    try:
        basic = cert.extensions.get_extension_for_class(x509.BasicConstraints).value
    except x509.ExtensionNotFound:
        return False
    return basic.ca is True


def _verify_end_entity(cert: x509.Certificate, *, expected_eku: x509.ObjectIdentifier) -> None:
    """Require BasicConstraints(ca=False), non-CA KeyUsage, and the expected EKU."""
    try:
        basic = cert.extensions.get_extension_for_class(x509.BasicConstraints).value
    except x509.ExtensionNotFound:
        raise DeploymentInputError("database certificate lacks BasicConstraints") from None
    if basic.ca is not False:
        raise DeploymentInputError("database certificate must be a non-CA end-entity certificate")
    try:
        usage = cert.extensions.get_extension_for_class(x509.KeyUsage).value
    except x509.ExtensionNotFound:
        raise DeploymentInputError("database certificate lacks KeyUsage") from None
    if usage.key_cert_sign or usage.crl_sign or not (usage.digital_signature or usage.key_encipherment):
        raise DeploymentInputError("database certificate has incompatible KeyUsage flags")
    try:
        eku = cert.extensions.get_extension_for_class(x509.ExtendedKeyUsage).value
    except x509.ExtensionNotFound:
        raise DeploymentInputError("database certificate lacks ExtendedKeyUsage") from None
    if expected_eku not in eku:
        raise DeploymentInputError("database certificate lacks the required ExtendedKeyUsage")


def _verify_keypair_match(
    cert: x509.Certificate,
    private_key: rsa.RSAPrivateKey | ec.EllipticCurvePrivateKey,
) -> None:
    """Require the supplied private key to match the leaf certificate public key."""
    cert_pub = cert.public_key().public_bytes(
        serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo
    )
    key_pub = private_key.public_key().public_bytes(
        serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo
    )
    if cert_pub != key_pub:
        raise DeploymentInputError("database private key does not match its certificate")


def _verify_chain(
    leaf: x509.Certificate,
    intermediates: list[x509.Certificate],
    roots: list[x509.Certificate],
    *,
    server_dns_name: str | None,
    now: datetime.datetime,
) -> None:
    """Cryptographically verify leaf -> intermediates -> roots using X.509 PolicyBuilder."""
    store = Store(roots)
    try:
        builder = PolicyBuilder().store(store).time(now)
        if server_dns_name is not None:
            verifier = builder.build_server_verifier(DNSName(server_dns_name))
            verifier.verify(leaf, intermediates)
        else:
            verifier = builder.build_client_verifier()
            verifier.verify(leaf, intermediates)
    except VerificationError:
        raise DeploymentInputError("database certificate chain failed CA verification") from None


def verify_server_tls_material(*, ca_pem: str, cert_pem: str, key_pem: str, names: frozenset[str]) -> str:
    """Verify one server chain, key, and exact DNS name set, and return the leaf serial."""
    current = datetime.datetime.now(datetime.UTC)
    roots = [cert for cert in _load_certs(ca_pem) if _is_valid_ca(cert, current)]
    if not roots:
        raise DeploymentInputError("the declared CA bundle contains no valid CA certificate")
    leaf, *intermediates = _load_certs(cert_pem)
    _verify_public_key_strength(leaf)
    _verify_end_entity(leaf, expected_eku=ExtendedKeyUsageOID.SERVER_AUTH)
    try:
        san = leaf.extensions.get_extension_for_class(x509.SubjectAlternativeName).value
    except x509.ExtensionNotFound:
        raise DeploymentInputError("the server certificate lacks SubjectAlternativeName") from None
    if set(san.get_values_for_type(x509.DNSName)) != names:
        raise DeploymentInputError("the server certificate does not name exactly the declared hosts")
    for name in sorted(names):
        _verify_chain(leaf, intermediates, roots, server_dns_name=name, now=current)
    _verify_keypair_match(leaf, _load_private_key(key_pem))
    return format(leaf.serial_number, "x")


def verify_database_tls_material(
    *,
    ca_pem: str,
    server_cert_pem: str,
    client_cert_pem: str,
    server_key_pem: str | None = None,
    client_key_pem: str | None = None,
    now: datetime.datetime | None = None,
) -> tuple[str, str]:
    """Verify full cryptographic chains, SANs, EKUs, and optional private-key matches."""
    current = now or datetime.datetime.now(datetime.UTC)
    ca_certs = _load_certs(ca_pem)
    roots = [cert for cert in ca_certs if _is_valid_ca(cert, current)]
    if not roots:
        raise DeploymentInputError("database ca_bundle_ref contains no valid CA certificate")
    for root in roots:
        _verify_public_key_strength(root)

    server_chain = _load_certs(server_cert_pem)
    server_leaf, server_intermediates = server_chain[0], server_chain[1:]
    _verify_public_key_strength(server_leaf)
    _verify_end_entity(server_leaf, expected_eku=ExtendedKeyUsageOID.SERVER_AUTH)
    try:
        san = server_leaf.extensions.get_extension_for_class(x509.SubjectAlternativeName).value
    except x509.ExtensionNotFound:
        raise DeploymentInputError("database server certificate lacks SubjectAlternativeName") from None
    dns_names = set(san.get_values_for_type(x509.DNSName))
    if not REQUIRED_SERVER_DNS_SANS.issubset(dns_names):
        raise DeploymentInputError("database server certificate lacks required service DNS SANs")
    for name in sorted(REQUIRED_SERVER_DNS_SANS):
        _verify_chain(server_leaf, server_intermediates, roots, server_dns_name=name, now=current)
    if server_key_pem is not None:
        _verify_keypair_match(server_leaf, _load_private_key(server_key_pem))

    client_chain = _load_certs(client_cert_pem)
    client_leaf, client_intermediates = client_chain[0], client_chain[1:]
    _verify_public_key_strength(client_leaf)
    _verify_end_entity(client_leaf, expected_eku=ExtendedKeyUsageOID.CLIENT_AUTH)
    _verify_chain(client_leaf, client_intermediates, roots, server_dns_name=None, now=current)
    if client_key_pem is not None:
        _verify_keypair_match(client_leaf, _load_private_key(client_key_pem))
    return format(server_leaf.serial_number, "x"), format(client_leaf.serial_number, "x")
