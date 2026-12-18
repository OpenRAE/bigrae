"""Bootstrap listener CA, offline-root PKI verification, JWKS conversion, and TLS readback probes."""

from __future__ import annotations

import base64
import hashlib
import socket
import ssl
from collections.abc import Mapping, Sequence
from datetime import UTC, datetime, timedelta
from ipaddress import ip_address
from pathlib import Path

from cryptography import x509
from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec, padding, rsa
from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID

from gcp_inputs import DeploymentInputError
from onprem_state import read_private_bytes, write_private_bytes


def format_serial_colon_hex(serial: int) -> str:
    """Format an X.509 certificate serial number in OpenBao lowercase colon-hex form."""
    hex_text = f"{serial:x}"
    if len(hex_text) % 2:
        hex_text = "0" + hex_text
    return ":".join(hex_text[index : index + 2] for index in range(0, len(hex_text), 2))


def format_serial_hyphen_hex(serial: int) -> str:
    """Format an X.509 certificate serial number in OpenBao lowercase hyphen-hex form."""
    return format_serial_colon_hex(serial).replace(":", "-")


def _decode_b64url_int(value: object) -> int:
    """Decode a positive Base64URL unsigned integer from a JWK field."""
    if not isinstance(value, str) or not value:
        raise ValueError
    padded = value + "=" * (-len(value) % 4)
    raw = base64.urlsafe_b64decode(padded.encode("ascii"))
    if not raw:
        raise ValueError
    return int.from_bytes(raw, "big")


def ensure_bootstrap_listener_ca(
    state_root: Path, *, validity_days: int = 3650
) -> tuple[ec.EllipticCurvePrivateKey, x509.Certificate, str, str]:
    """Load or create the private operator-custody CA that protects OpenBao's own listener."""
    key_path = state_root / "openbao-listener-ca.key"
    cert_path = state_root / "openbao-listener-ca.pem"
    if key_path.exists() or key_path.is_symlink() or cert_path.exists() or cert_path.is_symlink():
        try:
            key_bytes = read_private_bytes(key_path, limit=16384)
            cert_bytes = read_private_bytes(cert_path, limit=16384)
            loaded_key = serialization.load_pem_private_key(key_bytes, password=None)
            if not isinstance(loaded_key, ec.EllipticCurvePrivateKey):
                raise ValueError
            cert = x509.load_pem_x509_certificate(cert_bytes)
        except (OSError, ValueError, TypeError):
            raise DeploymentInputError("retained OpenBao bootstrap listener CA is unsafe or malformed") from None
    else:
        loaded_key = ec.generate_private_key(ec.SECP256R1())
        subject = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "BigRAE OpenBao Bootstrap Listener CA")])
        now = datetime.now(UTC) - timedelta(minutes=5)
        cert = (
            x509.CertificateBuilder()
            .subject_name(subject)
            .issuer_name(subject)
            .public_key(loaded_key.public_key())
            .serial_number(x509.random_serial_number())
            .not_valid_before(now)
            .not_valid_after(now + timedelta(days=validity_days))
            .add_extension(x509.BasicConstraints(ca=True, path_length=0), critical=True)
            .add_extension(x509.SubjectKeyIdentifier.from_public_key(loaded_key.public_key()), critical=False)
            .add_extension(x509.AuthorityKeyIdentifier.from_issuer_public_key(loaded_key.public_key()), critical=False)
            .add_extension(
                x509.KeyUsage(
                    digital_signature=True,
                    content_commitment=False,
                    key_encipherment=False,
                    data_encipherment=False,
                    key_agreement=False,
                    key_cert_sign=True,
                    crl_sign=True,
                    encipher_only=False,
                    decipher_only=False,
                ),
                critical=True,
            )
            .sign(loaded_key, hashes.SHA256())
        )
        key_bytes = loaded_key.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        )
        cert_bytes = cert.public_bytes(serialization.Encoding.PEM)
        write_private_bytes(key_path, key_bytes)
        write_private_bytes(cert_path, cert_bytes)
    ca_pem = cert_bytes.decode("utf-8")
    ca_sha256 = hashlib.sha256(cert_bytes).hexdigest()
    return loaded_key, cert, ca_pem, ca_sha256


def issue_bootstrap_listener_bundle(
    state_root: Path,
    *,
    dns_names: Sequence[str],
    ip_addresses: Sequence[str] = ("127.0.0.1",),
    validity_days: int = 90,
) -> tuple[dict[str, str], str, str]:
    """Mint a listener TLS bundle independent of OpenBao's own PKI so sealed renewal always works."""
    if not dns_names:
        raise DeploymentInputError("OpenBao listener certificate requires at least one DNS SAN")
    ca_key, ca_cert, ca_pem, ca_sha256 = ensure_bootstrap_listener_ca(state_root)
    now = datetime.now(UTC) - timedelta(minutes=5)
    if ca_cert.not_valid_after_utc <= now + timedelta(days=1):
        raise DeploymentInputError("retained OpenBao bootstrap listener CA has expired")
    not_after = min(now + timedelta(days=validity_days), ca_cert.not_valid_after_utc)
    leaf_key = ec.generate_private_key(ec.SECP256R1())
    sans: list[x509.GeneralName] = [x509.DNSName(name) for name in dns_names]
    sans.extend(x509.IPAddress(ip_address(addr)) for addr in ip_addresses)
    subject = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, dns_names[0])])
    leaf_cert = (
        x509.CertificateBuilder()
        .subject_name(subject)
        .issuer_name(ca_cert.subject)
        .public_key(leaf_key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now)
        .not_valid_after(not_after)
        .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
        .add_extension(x509.SubjectKeyIdentifier.from_public_key(leaf_key.public_key()), critical=False)
        .add_extension(x509.AuthorityKeyIdentifier.from_issuer_public_key(ca_cert.public_key()), critical=False)
        .add_extension(x509.SubjectAlternativeName(sans), critical=False)
        .add_extension(
            x509.KeyUsage(
                digital_signature=True,
                content_commitment=False,
                key_encipherment=False,
                data_encipherment=False,
                key_agreement=False,
                key_cert_sign=False,
                crl_sign=False,
                encipher_only=False,
                decipher_only=False,
            ),
            critical=True,
        )
        .add_extension(
            x509.ExtendedKeyUsage([ExtendedKeyUsageOID.SERVER_AUTH, ExtendedKeyUsageOID.CLIENT_AUTH]),
            critical=False,
        )
        .sign(ca_key, hashes.SHA256())
    )
    bundle = {
        "tls.crt": leaf_cert.public_bytes(serialization.Encoding.PEM).decode("utf-8"),
        "tls.key": leaf_key.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        ).decode("utf-8"),
        "ca.crt": ca_pem,
    }
    return bundle, ca_sha256, not_after.isoformat()


def _check_strong_public_key(public_key: object) -> None:
    """Accept only RSA >= 2048 or NIST P-256 / P-384 public keys."""
    if isinstance(public_key, rsa.RSAPublicKey):
        if public_key.key_size < 2048:
            raise DeploymentInputError("CA or JWKS RSA key must be at least 2048 bits")
        return
    if isinstance(public_key, ec.EllipticCurvePublicKey):
        if not isinstance(public_key.curve, (ec.SECP256R1, ec.SECP384R1)):
            raise DeploymentInputError("CA or JWKS EC key must use P-256 or P-384")
        return
    raise DeploymentInputError("unsupported public key algorithm")


def validate_public_ca_bundle(pem_text: str, *, now: datetime | None = None) -> list[x509.Certificate]:
    """Require public CA certificates only; refuse private keys, non-CA certs, or expired trust."""
    if not pem_text or "PRIVATE KEY" in pem_text:
        raise DeploymentInputError("CA bundle must contain public certificates only and never a private key")
    try:
        certs = x509.load_pem_x509_certificates(pem_text.encode("utf-8"))
    except ValueError:
        raise DeploymentInputError("CA bundle is not valid PEM X.509 certificate data") from None
    if not certs:
        raise DeploymentInputError("CA bundle contains no certificates")
    reference_now = now or datetime.now(UTC)
    for cert in certs:
        _check_strong_public_key(cert.public_key())
        try:
            constraints = cert.extensions.get_extension_for_class(x509.BasicConstraints).value
        except x509.ExtensionNotFound:
            raise DeploymentInputError("CA bundle certificate lacks BasicConstraints") from None
        if not constraints.ca:
            raise DeploymentInputError("CA bundle certificate is not a CA")
        if (
            cert.not_valid_before_utc > reference_now + timedelta(minutes=5)
            or cert.not_valid_after_utc <= reference_now
        ):
            raise DeploymentInputError("CA bundle contains an expired or not-yet-valid certificate")
    return certs


def _verify_intermediate_constraints(
    intermediate: x509.Certificate,
    csr: x509.CertificateSigningRequest,
    *,
    min_remaining_hours: int,
    reference_now: datetime,
) -> None:
    """Verify public-key match, leaf-only CA BasicConstraints, and remaining validity window."""
    _check_strong_public_key(intermediate.public_key())
    expected_spki = csr.public_key().public_bytes(
        serialization.Encoding.DER,
        serialization.PublicFormat.SubjectPublicKeyInfo,
    )
    actual_spki = intermediate.public_key().public_bytes(
        serialization.Encoding.DER,
        serialization.PublicFormat.SubjectPublicKeyInfo,
    )
    if actual_spki != expected_spki:
        raise DeploymentInputError("signed intermediate public key does not match the OpenBao CSR")
    try:
        constraints = intermediate.extensions.get_extension_for_class(x509.BasicConstraints).value
    except x509.ExtensionNotFound:
        raise DeploymentInputError("signed intermediate lacks BasicConstraints") from None
    if not constraints.ca or (constraints.path_length is not None and constraints.path_length > 0):
        raise DeploymentInputError("signed intermediate must be a leaf-issuing CA with pathlen 0")
    if intermediate.not_valid_before_utc > reference_now + timedelta(minutes=5):
        raise DeploymentInputError("signed intermediate validity has not started")
    if intermediate.not_valid_after_utc <= reference_now + timedelta(hours=min_remaining_hours):
        raise DeploymentInputError("signed intermediate remaining validity is shorter than leaf max TTL")


def _match_offline_root(intermediate: x509.Certificate, roots: list[x509.Certificate]) -> x509.Certificate:
    """Return the trusted offline root certificate that directly signed ``intermediate``."""
    for root in roots:
        if intermediate.issuer != root.subject:
            continue
        try:
            intermediate.verify_directly_issued_by(root)
            return root
        except (ValueError, TypeError, InvalidSignature):
            continue
    raise DeploymentInputError("signed intermediate was not issued by the configured offline root CA")


def verify_signed_intermediate(
    signed_pem: str,
    expected_csr_pem: str,
    root_ca_pem: str,
    *,
    min_remaining_hours: int,
    now: datetime | None = None,
) -> tuple[str, str]:
    """Verify the offline-root-signed intermediate matches the OpenBao CSR and trusted root CA."""
    if not signed_pem or "PRIVATE KEY" in signed_pem:
        raise DeploymentInputError("signed intermediate bundle must not contain a private key")
    roots = validate_public_ca_bundle(root_ca_pem, now=now)
    try:
        chain = x509.load_pem_x509_certificates(signed_pem.encode("utf-8"))
        csr = x509.load_pem_x509_csr(expected_csr_pem.encode("utf-8"))
    except ValueError:
        raise DeploymentInputError("signed intermediate or CSR is malformed PEM") from None
    if not chain or not csr.is_signature_valid:
        raise DeploymentInputError("intermediate certificate chain or CSR signature is invalid")
    intermediate = chain[0]
    _verify_intermediate_constraints(
        intermediate,
        csr,
        min_remaining_hours=min_remaining_hours,
        reference_now=now or datetime.now(UTC),
    )
    matched_root = _match_offline_root(intermediate, roots)
    normalized_pem = intermediate.public_bytes(serialization.Encoding.PEM).decode("utf-8") + matched_root.public_bytes(
        serialization.Encoding.PEM
    ).decode("utf-8")
    return normalized_pem, format_serial_colon_hex(intermediate.serial_number)


def _decode_ec_jwk(entry: Mapping[str, object]) -> tuple[ec.EllipticCurvePublicKey, str]:
    """Decode one EC JWK entry (P-256 or P-384) into an elliptic-curve public key and algorithm."""
    crv = entry.get("crv")
    if crv == "P-256":
        curve: ec.EllipticCurve = ec.SECP256R1()
        expected_alg = "ES256"
    elif crv == "P-384":
        curve = ec.SECP384R1()
        expected_alg = "ES384"
    else:
        raise ValueError
    alg = str(entry.get("alg") or expected_alg)
    if alg != expected_alg:
        raise ValueError
    pub = ec.EllipticCurvePublicNumbers(
        _decode_b64url_int(entry.get("x")),
        _decode_b64url_int(entry.get("y")),
        curve,
    ).public_key()
    return pub, alg


def _jwk_entry_to_pem_and_alg(entry: Mapping[str, object]) -> tuple[str, str, str]:
    """Convert one JWK signature entry into `(pem, kid, alg)`."""
    kid = entry.get("kid")
    if not isinstance(kid, str) or not 1 <= len(kid) <= 128:
        raise DeploymentInputError("cluster JWKS entry has no bounded key identifier")
    kty = entry.get("kty")
    try:
        if kty == "RSA":
            pub: rsa.RSAPublicKey | ec.EllipticCurvePublicKey = rsa.RSAPublicNumbers(
                _decode_b64url_int(entry.get("e")),
                _decode_b64url_int(entry.get("n")),
            ).public_key()
            alg = str(entry.get("alg") or "RS256")
            if alg not in ("RS256", "RS384", "RS512"):
                raise ValueError
        elif kty == "EC":
            pub, alg = _decode_ec_jwk(entry)
        else:
            raise ValueError
    except ValueError:
        raise DeploymentInputError("cluster JWKS contains an unsupported or malformed signing key") from None
    _check_strong_public_key(pub)
    pem = pub.public_bytes(
        serialization.Encoding.PEM,
        serialization.PublicFormat.SubjectPublicKeyInfo,
    ).decode("utf-8")
    return pem, kid, alg


def jwks_to_pem_pubkeys(jwks_payload: Mapping[str, object]) -> tuple[list[str], list[str], list[str]]:
    """Convert asymmetric RKE2 JWKS signing keys into PEM verification keys and supported algorithms."""
    keys = jwks_payload.get("keys")
    if not isinstance(keys, list) or not 1 <= len(keys) <= 16:
        raise DeploymentInputError("cluster JWKS must contain between one and sixteen signing keys")
    pems: list[str] = []
    kids: list[str] = []
    algs: list[str] = []
    for entry in keys:
        if not isinstance(entry, dict) or entry.get("use") not in (None, "sig"):
            continue
        pem, kid, alg = _jwk_entry_to_pem_and_alg(entry)
        pems.append(pem)
        kids.append(kid)
        if alg not in algs:
            algs.append(alg)
    if not pems:
        raise DeploymentInputError("cluster JWKS contains no usable signature verification keys")
    return pems, kids, algs


def crl_contains_serial(crl_pem: str, serial_text: str, issuer_pem: str) -> bool:
    """Verify CRL signature against the issuing CA and check whether ``serial_text`` is revoked."""
    try:
        crl = x509.load_pem_x509_crl(crl_pem.encode("utf-8"))
        issuers = x509.load_pem_x509_certificates(issuer_pem.encode("utf-8"))
        serial_int = int(serial_text.replace(":", "").replace("-", ""), 16)
    except ValueError:
        raise DeploymentInputError("CRL or serial number is malformed") from None
    issuer = issuers[0]
    pub = issuer.public_key()
    try:
        if isinstance(pub, ec.EllipticCurvePublicKey):
            assert crl.signature_hash_algorithm is not None
            pub.verify(crl.signature, crl.tbs_certlist_bytes, ec.ECDSA(crl.signature_hash_algorithm))
        elif isinstance(pub, rsa.RSAPublicKey):
            assert crl.signature_hash_algorithm is not None
            pub.verify(crl.signature, crl.tbs_certlist_bytes, padding.PKCS1v15(), crl.signature_hash_algorithm)
        else:
            raise ValueError
    except (ValueError, TypeError, InvalidSignature):
        raise DeploymentInputError("CRL signature verification failed") from None
    return crl.get_revoked_certificate_by_serial_number(serial_int) is not None


def probe_tls_handshake(
    host: str,
    port: int,
    *,
    server_hostname: str,
    trust_pem: str,
    timeout: float = 5.0,
) -> str:
    """Perform a real verified TLS handshake and return the peer leaf serial in colon-hex form."""
    validate_public_ca_bundle(trust_pem)
    context = ssl.create_default_context(cadata=trust_pem)
    context.minimum_version = ssl.TLSVersion.TLSv1_2
    context.verify_mode = ssl.CERT_REQUIRED
    context.check_hostname = True
    try:
        with (
            socket.create_connection((host, port), timeout=timeout) as raw_sock,
            context.wrap_socket(raw_sock, server_hostname=server_hostname) as tls_sock,
        ):
            der_cert = tls_sock.getpeercert(binary_form=True)
    except (OSError, ssl.SSLError, ValueError):
        raise DeploymentInputError("consumer TLS handshake verification failed") from None
    if not der_cert:
        raise DeploymentInputError("consumer TLS handshake returned no peer certificate")
    cert = x509.load_der_x509_certificate(der_cert)
    return format_serial_colon_hex(cert.serial_number)
