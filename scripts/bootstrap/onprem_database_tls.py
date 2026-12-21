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


def _load_certs(pem: str, *, label: str) -> list[x509.Certificate]:
    """Parse one or more PEM certificates through the sanitized deployment error boundary."""
    try:
        certs = x509.load_pem_x509_certificates(pem.encode("utf-8"))
    except (ValueError, TypeError):
        raise DeploymentInputError(f"database {label} certificate bundle is not valid PEM") from None
    if not certs:
        raise DeploymentInputError(f"database {label} certificate bundle contains no certificates")
    return certs


def _load_private_key(pem: str, *, label: str) -> rsa.RSAPrivateKey | ec.EllipticCurvePrivateKey:
    """Parse one unencrypted PEM private key and verify RSA (>=2048) or ECDSA strength."""
    try:
        key = serialization.load_pem_private_key(pem.encode("utf-8"), password=None)
    except (ValueError, TypeError):
        raise DeploymentInputError(f"database {label} private key is not valid PEM") from None
    if isinstance(key, rsa.RSAPrivateKey):
        if key.key_size < 2048:
            raise DeploymentInputError(f"database {label} RSA private key must be at least 2048 bits")
        return key
    if isinstance(key, ec.EllipticCurvePrivateKey):
        return key
    raise DeploymentInputError(f"database {label} private key must use RSA (>=2048) or ECDSA")


def _verify_public_key_strength(cert: x509.Certificate, *, label: str) -> None:
    """Require RSA (>=2048-bit) or ECDSA public keys on every certificate in the chain."""
    pub = cert.public_key()
    if isinstance(pub, rsa.RSAPublicKey):
        if pub.key_size < 2048:
            raise DeploymentInputError(f"database {label} RSA public key must be at least 2048 bits")
    elif not isinstance(pub, ec.EllipticCurvePublicKey):
        raise DeploymentInputError(f"database {label} certificate must use RSA (>=2048) or ECDSA keys")


def _is_valid_ca(cert: x509.Certificate, now: datetime.datetime) -> bool:
    """Return True when cert is currently valid and carries BasicConstraints(ca=True)."""
    if not (cert.not_valid_before_utc <= now <= cert.not_valid_after_utc):
        return False
    try:
        basic = cert.extensions.get_extension_for_class(x509.BasicConstraints).value
    except x509.ExtensionNotFound:
        return False
    return basic.ca is True


def _verify_end_entity(cert: x509.Certificate, *, expected_eku: x509.ObjectIdentifier, label: str) -> None:
    """Require BasicConstraints(ca=False), non-CA KeyUsage, and the expected EKU."""
    try:
        basic = cert.extensions.get_extension_for_class(x509.BasicConstraints).value
    except x509.ExtensionNotFound:
        raise DeploymentInputError(f"database {label} certificate lacks BasicConstraints") from None
    if basic.ca is not False:
        raise DeploymentInputError(f"database {label} certificate must be a non-CA end-entity certificate")
    try:
        usage = cert.extensions.get_extension_for_class(x509.KeyUsage).value
    except x509.ExtensionNotFound:
        raise DeploymentInputError(f"database {label} certificate lacks KeyUsage") from None
    if usage.key_cert_sign or usage.crl_sign or not (usage.digital_signature or usage.key_encipherment):
        raise DeploymentInputError(f"database {label} certificate has incompatible KeyUsage flags")
    try:
        eku = cert.extensions.get_extension_for_class(x509.ExtendedKeyUsage).value
    except x509.ExtensionNotFound:
        raise DeploymentInputError(f"database {label} certificate lacks ExtendedKeyUsage") from None
    if expected_eku not in eku:
        raise DeploymentInputError(f"database {label} certificate lacks the required ExtendedKeyUsage")


def _verify_keypair_match(
    cert: x509.Certificate,
    private_key: rsa.RSAPrivateKey | ec.EllipticCurvePrivateKey,
    *,
    label: str,
) -> None:
    """Require the supplied private key to match the leaf certificate public key."""
    cert_pub = cert.public_key().public_bytes(
        serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo
    )
    key_pub = private_key.public_key().public_bytes(
        serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo
    )
    if cert_pub != key_pub:
        raise DeploymentInputError(f"database {label} private key does not match its certificate")


def _verify_chain(
    leaf: x509.Certificate,
    intermediates: list[x509.Certificate],
    roots: list[x509.Certificate],
    *,
    server_dns_name: str | None,
    now: datetime.datetime,
    label: str,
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
        raise DeploymentInputError(f"database {label} certificate chain failed CA verification") from None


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
    ca_certs = _load_certs(ca_pem, label="CA")
    roots = [cert for cert in ca_certs if _is_valid_ca(cert, current)]
    if not roots:
        raise DeploymentInputError("database ca_bundle_ref contains no valid CA certificate")
    for root in roots:
        _verify_public_key_strength(root, label="CA")

    server_chain = _load_certs(server_cert_pem, label="server")
    server_leaf, server_intermediates = server_chain[0], server_chain[1:]
    _verify_public_key_strength(server_leaf, label="server")
    _verify_end_entity(server_leaf, expected_eku=ExtendedKeyUsageOID.SERVER_AUTH, label="server")
    try:
        san = server_leaf.extensions.get_extension_for_class(x509.SubjectAlternativeName).value
    except x509.ExtensionNotFound:
        raise DeploymentInputError("database server certificate lacks SubjectAlternativeName") from None
    dns_names = set(san.get_values_for_type(x509.DNSName))
    if not REQUIRED_SERVER_DNS_SANS.issubset(dns_names):
        raise DeploymentInputError("database server certificate lacks required service DNS SANs")
    for name in sorted(REQUIRED_SERVER_DNS_SANS):
        _verify_chain(server_leaf, server_intermediates, roots, server_dns_name=name, now=current, label="server")
    if server_key_pem is not None:
        _verify_keypair_match(server_leaf, _load_private_key(server_key_pem, label="server"), label="server")

    client_chain = _load_certs(client_cert_pem, label="replication client")
    client_leaf, client_intermediates = client_chain[0], client_chain[1:]
    _verify_public_key_strength(client_leaf, label="replication client")
    _verify_end_entity(client_leaf, expected_eku=ExtendedKeyUsageOID.CLIENT_AUTH, label="replication client")
    _verify_chain(
        client_leaf,
        client_intermediates,
        roots,
        server_dns_name=None,
        now=current,
        label="replication client",
    )
    if client_key_pem is not None:
        _verify_keypair_match(
            client_leaf,
            _load_private_key(client_key_pem, label="replication client"),
            label="replication client",
        )
    return format(server_leaf.serial_number, "x"), format(client_leaf.serial_number, "x")
