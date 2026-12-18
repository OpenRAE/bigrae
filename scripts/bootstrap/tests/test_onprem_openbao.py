"""TDD behavioral tests for P04 OpenBao custody, bootstrap independence, PKI, rotation, and CLI sanitization."""

from __future__ import annotations

import base64
import contextlib
import hashlib
import json
import shlex
import socket
import ssl
import tempfile
import threading
from datetime import UTC, datetime, timedelta
from http.server import BaseHTTPRequestHandler, HTTPServer, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse

import pytest
import yaml
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec, rsa
from cryptography.x509.oid import NameOID
from installation.onprem_release import parse_release_manifest, render_release_manifest

import gcp_deploy
import onprem_openbao
from gcp_inputs import DeploymentInputError
from gcp_process import ProcessResult
from onprem_hosts import SENSITIVE_PATHS
from onprem_openbao import SHARE_FILENAME, OpenbaoRunOptions, run_openbao
from onprem_openbao_client import DirectHttpsTransport, OpenbaoEndpoint, OpenbaoResponse
from onprem_openbao_pki import format_serial_colon_hex, issue_bootstrap_listener_bundle
from onprem_state import OpenbaoCustodyState, foundation_state, write_private_bytes
from tests.test_onprem_openbao_kube import (
    _base_root_dict,
    _binding_of,
    _complete_p02_contracts,
    _openbao_root_dict,
)


def _make_ca(common_name: str, *, days: int = 3650) -> tuple[ec.EllipticCurvePrivateKey, x509.Certificate, str]:
    key = ec.generate_private_key(ec.SECP256R1())
    subject = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, common_name)])
    now = datetime.now(UTC) - timedelta(minutes=5)
    cert = (
        x509.CertificateBuilder()
        .subject_name(subject)
        .issuer_name(subject)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now)
        .not_valid_after(now + timedelta(days=days))
        .add_extension(x509.BasicConstraints(ca=True, path_length=1), critical=True)
        .add_extension(x509.SubjectKeyIdentifier.from_public_key(key.public_key()), critical=False)
        .add_extension(x509.AuthorityKeyIdentifier.from_issuer_public_key(key.public_key()), critical=False)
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
        .sign(key, hashes.SHA256())
    )
    pem = cert.public_bytes(serialization.Encoding.PEM).decode()
    return key, cert, pem


def _sign_intermediate_csr(
    csr_pem: str,
    root_key: ec.EllipticCurvePrivateKey,
    root_cert: x509.Certificate,
    *,
    hours: int = 26280,
    is_ca: bool = True,
) -> tuple[str, str]:
    csr = x509.load_pem_x509_csr(csr_pem.encode())
    now = datetime.now(UTC) - timedelta(minutes=5)
    serial = x509.random_serial_number()
    cert = (
        x509.CertificateBuilder()
        .subject_name(csr.subject)
        .issuer_name(root_cert.subject)
        .public_key(csr.public_key())
        .serial_number(serial)
        .not_valid_before(now)
        .not_valid_after(now + timedelta(hours=hours))
        .add_extension(x509.BasicConstraints(ca=is_ca, path_length=0 if is_ca else None), critical=True)
        .add_extension(x509.SubjectKeyIdentifier.from_public_key(csr.public_key()), critical=False)
        .add_extension(x509.AuthorityKeyIdentifier.from_issuer_public_key(root_cert.public_key()), critical=False)
        .add_extension(
            x509.KeyUsage(
                digital_signature=True,
                content_commitment=False,
                key_encipherment=False,
                data_encipherment=False,
                key_agreement=False,
                key_cert_sign=is_ca,
                crl_sign=is_ca,
                encipher_only=False,
                decipher_only=False,
            ),
            critical=True,
        )
        .sign(root_key, hashes.SHA256())
    )
    pem = cert.public_bytes(serialization.Encoding.PEM).decode()
    root_pem = root_cert.public_bytes(serialization.Encoding.PEM).decode()
    from onprem_openbao_pki import format_serial_colon_hex

    return pem + root_pem, format_serial_colon_hex(serial)


@contextlib.contextmanager
def _local_tls_server(cert_pem: str, key_pem: str):
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    import tempfile

    with tempfile.TemporaryDirectory() as tmp:
        cert_file = Path(tmp) / "cert.pem"
        key_file = Path(tmp) / "key.pem"
        cert_file.write_text(cert_pem)
        key_file.write_text(key_pem)
        context.load_cert_chain(certfile=str(cert_file), keyfile=str(key_file))

    listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    listener.bind(("127.0.0.1", 0))
    listener.listen(5)
    port = listener.getsockname()[1]
    stop = threading.Event()
    listener.settimeout(0.2)

    def serve() -> None:
        while not stop.is_set():
            try:
                conn, _ = listener.accept()
            except TimeoutError:
                continue
            except OSError:
                break
            with conn:
                conn.settimeout(5.0)
                try:
                    with context.wrap_socket(conn, server_side=True) as tls_conn:
                        tls_conn.recv(16)
                except (OSError, ssl.SSLError):
                    pass

    thread = threading.Thread(target=serve, daemon=True)
    thread.start()
    try:
        yield port
    finally:
        stop.set()
        listener.close()
        thread.join(timeout=2)


def test_bootstrap_listener_ca_issues_and_renews_independently_with_real_tls_handshake(tmp_path: Path) -> None:
    from onprem_openbao_pki import issue_bootstrap_listener_bundle, probe_tls_handshake

    state_dir = tmp_path / "state"
    state_dir.mkdir(mode=0o700)
    bundle1, ca_sha1, _ = issue_bootstrap_listener_bundle(
        state_dir,
        dns_names=["openbao.bigrae-openbao.svc", "localhost"],
        ip_addresses=["127.0.0.1"],
    )
    bundle2, ca_sha2, _ = issue_bootstrap_listener_bundle(
        state_dir,
        dns_names=["openbao.bigrae-openbao.svc", "localhost"],
        ip_addresses=["127.0.0.1"],
    )
    assert ca_sha1 == ca_sha2
    assert bundle1["tls.crt"] != bundle2["tls.crt"]

    with _local_tls_server(bundle2["tls.crt"], bundle2["tls.key"]) as port:
        observed_serial = probe_tls_handshake(
            "127.0.0.1",
            port,
            server_hostname="openbao.bigrae-openbao.svc",
            trust_pem=bundle1["ca.crt"],
        )
        assert ":" in observed_serial
        with pytest.raises(DeploymentInputError, match="TLS handshake"):
            probe_tls_handshake(
                "127.0.0.1",
                port,
                server_hostname="wrong-host.bigrae-openbao.svc",
                trust_pem=bundle1["ca.crt"],
            )


def test_offline_root_intermediate_verification_rejects_private_keys_wrong_csr_and_short_expiry() -> None:
    from onprem_openbao_pki import validate_public_ca_bundle, verify_signed_intermediate

    root_key, root_cert, root_pem = _make_ca("Offline Root CA")
    validate_public_ca_bundle(root_pem)

    raw_priv = root_key.private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.PKCS8,
        serialization.NoEncryption(),
    ).decode()
    with pytest.raises(DeploymentInputError, match="private key"):
        validate_public_ca_bundle(root_pem + raw_priv)

    int_key = ec.generate_private_key(ec.SECP256R1())
    csr = (
        x509.CertificateSigningRequestBuilder()
        .subject_name(x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "Intermediate CA")]))
        .sign(int_key, hashes.SHA256())
    )
    csr_pem = csr.public_bytes(serialization.Encoding.PEM).decode()
    signed_chain, serial = _sign_intermediate_csr(csr_pem, root_key, root_cert, hours=4000)

    verified_chain, verified_serial = verify_signed_intermediate(
        signed_chain,
        csr_pem,
        root_pem,
        min_remaining_hours=2160,
    )
    assert verified_serial == serial
    assert "BEGIN CERTIFICATE" in verified_chain

    # Too short remaining validity for leaf_max_ttl_hours
    with pytest.raises(DeploymentInputError, match=r"validity|expiry"):
        verify_signed_intermediate(signed_chain, csr_pem, root_pem, min_remaining_hours=5000)

    # Signed against a different CSR key
    other_csr = (
        x509.CertificateSigningRequestBuilder()
        .subject_name(x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "Intermediate CA")]))
        .sign(ec.generate_private_key(ec.SECP256R1()), hashes.SHA256())
    )
    with pytest.raises(DeploymentInputError, match=r"CSR|public key"):
        verify_signed_intermediate(
            signed_chain,
            other_csr.public_bytes(serialization.Encoding.PEM).decode(),
            root_pem,
            min_remaining_hours=100,
        )

    # Non-CA certificate rejected
    leaf_chain, _ = _sign_intermediate_csr(csr_pem, root_key, root_cert, hours=4000, is_ca=False)
    with pytest.raises(DeploymentInputError, match="CA"):
        verify_signed_intermediate(leaf_chain, csr_pem, root_pem, min_remaining_hours=100)


def test_jwks_to_pem_pubkeys_converts_rsa_and_ec_and_rejects_symmetric_keys() -> None:
    from onprem_openbao_pki import jwks_to_pem_pubkeys

    rsa_key = rsa.generate_private_key(public_exponent=65537, key_size=2048).public_key().public_numbers()
    ec_key = ec.generate_private_key(ec.SECP256R1()).public_key().public_numbers()

    def b64u(num: int, length: int) -> str:
        return base64.urlsafe_b64encode(num.to_bytes(length, "big")).rstrip(b"=").decode()

    jwks = {
        "keys": [
            {
                "kty": "RSA",
                "kid": "rke2-rsa-1",
                "alg": "RS256",
                "use": "sig",
                "n": b64u(rsa_key.n, 256),
                "e": b64u(rsa_key.e, 3),
            },
            {
                "kty": "EC",
                "kid": "rke2-ec-1",
                "crv": "P-256",
                "alg": "ES256",
                "use": "sig",
                "x": b64u(ec_key.x, 32),
                "y": b64u(ec_key.y, 32),
            },
        ]
    }
    pems, kids, algs = jwks_to_pem_pubkeys(jwks)
    assert len(pems) == 2
    assert kids == ["rke2-rsa-1", "rke2-ec-1"]
    assert set(algs) == {"RS256", "ES256"}

    with pytest.raises(DeploymentInputError, match="JWKS"):
        jwks_to_pem_pubkeys({"keys": [{"kty": "oct", "kid": "bad", "alg": "HS256", "k": "secret"}]})


def test_shamir_share_custody_requires_three_separate_private_directories_and_verifies_readback(
    tmp_path: Path,
) -> None:
    from onprem_openbao import capture_shamir_shares, load_unseal_shares

    inputs = tmp_path / "inputs"
    release = tmp_path / "release"
    state = tmp_path / "state"
    for directory in (inputs, release, state):
        directory.mkdir(mode=0o700)

    custody_dirs = [tmp_path / f"custodian-{index}" for index in range(3)]
    for directory in custody_dirs:
        directory.mkdir(mode=0o700)

    shares = ["share-alpha-secret", "share-beta-secret", "share-gamma-secret"]

    # Rejects duplicate custody directories or directories overlapping state/inputs
    with pytest.raises(DeploymentInputError, match="distinct"):
        capture_shamir_shares(
            shares,
            [custody_dirs[0], custody_dirs[0], custody_dirs[2]],
            forbidden=(inputs, release, state),
            installation_id="1" * 32,
        )
    with pytest.raises(DeploymentInputError, match=r"separate|outside"):
        capture_shamir_shares(
            shares,
            [state, custody_dirs[1], custody_dirs[2]],
            forbidden=(inputs, release, state),
            installation_id="1" * 32,
        )

    digests = capture_shamir_shares(
        shares,
        custody_dirs,
        forbidden=(inputs, release, state),
        installation_id="1" * 32,
    )
    assert digests == [hashlib.sha256(item.encode()).hexdigest() for item in shares]
    loaded = load_unseal_shares(
        [custody_dirs[0] / "openbao-unseal-share.json", custody_dirs[2] / "openbao-unseal-share.json"],
        expected_share_sha256s=digests,
        installation_id="1" * 32,
    )
    assert loaded == ["share-alpha-secret", "share-gamma-secret"]


def test_cli_onprem_openbao_confines_paths_and_suppresses_secret_sentinels(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    import cli

    root = tmp_path / "operator"
    root.mkdir(mode=0o700)
    outside = tmp_path / "outside"
    outside.mkdir(mode=0o700)
    monkeypatch.setenv("BIGRAE_ONPREM_ROOT", str(root))

    monkeypatch.setattr(
        "sys.argv",
        [
            "deploy.py",
            "onprem-openbao",
            "--inputs",
            str(outside),
            "--release",
            str(root / "release"),
            "--state",
            str(root / "state"),
        ],
    )
    with pytest.raises(SystemExit) as exc:
        cli.main()
    assert exc.value.code == 1
    captured = capsys.readouterr()
    assert "BIGRAE_ONPREM_ROOT" in captured.err


class _FakeOpenbaoCluster:
    """In-memory three-node OpenBao REST simulator for deterministic protocol and interruption tests."""

    def __init__(self, issuer_key: ec.EllipticCurvePrivateKey, issuer_cert: x509.Certificate) -> None:
        self.issuer_key = issuer_key
        self.issuer_cert = issuer_cert
        self.nodes: dict[str, dict[str, object]] = {
            f"https://openbao-{i}.openbao-internal.bigrae-openbao.svc.cluster.local:8200": {
                "node_id": f"openbao-{i}",
                "initialized": False,
                "sealed": True,
                "standby": i != 0,
            }
            for i in range(3)
        }
        self.cluster_id = "raft-cluster-synthetic-1"
        self.shares = ["shamir-share-1", "shamir-share-2", "shamir-share-3"]
        self.active_roots: set[str] = set()
        self.operator_tokens: set[str] = set()
        self.workload_tokens: dict[str, str] = {}
        self.revoked_tokens: set[str] = set()
        self.token_accessors: dict[str, tuple[str, list[str]]] = {}
        self.audit_enabled = True
        self.mounts: set[str] = set()
        self.auths: set[str] = set()
        self.policies: dict[str, dict[str, object]] = {}
        self.jwt_config: dict[str, object] = {}
        self.jwt_roles: dict[str, dict[str, object]] = {}
        self.otp: str = ""
        self.nonce: str = ""
        self.gen_root_progress = 0
        self.kv_store: dict[str, dict[int, dict[str, str] | None]] = {}
        self.revoked_serials: list[int] = []
        self.intermediate_key = ec.generate_private_key(ec.SECP256R1())
        self.intermediate_cert: x509.Certificate | None = None
        self.calls: list[tuple[str, str, str | None]] = []

    def _handle_unauthenticated(
        self,
        node: dict[str, object],
        method: str,
        path: str,
        body: dict[str, object],
    ) -> OpenbaoResponse | None:
        if path == "/v1/sys/health":
            code = 501 if not node["initialized"] else (503 if node["sealed"] else (429 if node["standby"] else 200))
            return OpenbaoResponse(
                code,
                {
                    "initialized": node["initialized"],
                    "sealed": node["sealed"],
                    "standby": node["standby"],
                    "cluster_id": self.cluster_id if node["initialized"] else "",
                },
            )
        if path == "/v1/sys/init":
            node["initialized"] = True
            root = "s.root-initial-sentinel"
            self.active_roots.add(root)
            self.token_accessors["acc-root-initial"] = (root, ["root"])
            return OpenbaoResponse(200, {"keys_base64": list(self.shares), "root_token": root})
        if path == "/v1/sys/unseal":
            if body.get("reset"):
                node["progress"] = 0
                return OpenbaoResponse(200, {"sealed": node["sealed"]})
            if body.get("key") in self.shares:
                node["progress"] = int(node.get("progress", 0)) + 1
                if int(node["progress"]) >= 2:
                    node["sealed"] = False
            return OpenbaoResponse(200, {"sealed": node["sealed"]})
        if path == "/v1/sys/storage/raft/join":
            node["initialized"] = True
            return OpenbaoResponse(200, {"joined": True})
        if path.startswith("/v1/sys/generate-root/"):
            return self._handle_generate_root(method, path, body)
        if path == "/v1/auth/jwt/login":
            return self._handle_jwt_login(body)
        return None

    def _handle_generate_root(self, method: str, path: str, body: dict[str, object]) -> OpenbaoResponse:
        if path == "/v1/sys/generate-root/attempt":
            if method == "DELETE":
                self.gen_root_progress = 0
                return OpenbaoResponse(204, {})
            if method == "GET":
                return OpenbaoResponse(200, {"started": False, "otp_length": 24})
            self.otp = str(body["otp"])
            self.nonce = "nonce-1"
            self.gen_root_progress = 0
            return OpenbaoResponse(200, {"nonce": self.nonce, "started": True})
        if body.get("key") in self.shares and body.get("nonce") == self.nonce:
            self.gen_root_progress += 1
        if self.gen_root_progress >= 2:
            new_root = f"s.recovery-{len(self.token_accessors):02d}-" + "x" * (len(self.otp) - 14)
            self.active_roots.add(new_root)
            self.token_accessors[f"acc-root-{len(self.token_accessors)}"] = (new_root, ["root"])
            xored = bytes(a ^ b for a, b in zip(new_root.encode(), self.otp.encode(), strict=True))
            return OpenbaoResponse(
                200,
                {"complete": True, "encoded_token": base64.b64encode(xored).decode().rstrip("=")},
            )
        return OpenbaoResponse(200, {"complete": False})

    def _handle_jwt_login(self, body: dict[str, object]) -> OpenbaoResponse:
        role_name = str(body.get("role", ""))
        jwt_text = str(body.get("jwt", ""))
        role_cfg = self.jwt_roles.get(role_name)
        try:
            claims = json.loads(jwt_text)
        except ValueError:
            return OpenbaoResponse(400, {"errors": ["malformed jwt sentinel"]})
        if (
            not role_cfg
            or claims.get("iss") != self.jwt_config.get("bound_issuer")
            or claims.get("aud") not in role_cfg["bound_audiences"]
            or claims.get("sub") != role_cfg["bound_subject"]
        ):
            return OpenbaoResponse(400, {"errors": ["denied jwt sentinel"]})
        if role_name == "foundation-operator":
            tok = f"s.op-{len(self.operator_tokens) + 1}"
            self.operator_tokens.add(tok)
            self.token_accessors[f"acc-op-{len(self.operator_tokens)}"] = (tok, ["bigrae-foundation-admin"])
        else:
            tok = f"s.wl-{role_name}-{len(self.workload_tokens) + 1}"
            self.workload_tokens[tok] = role_name
            self.token_accessors[f"acc-wl-{len(self.workload_tokens)}"] = (tok, [f"bigrae-workload-{role_name}"])
        return OpenbaoResponse(200, {"auth": {"client_token": tok, "lease_duration": 600, "renewable": True}})

    def _handle_token_accessors(
        self,
        method: str,
        path: str,
        token: str,
        body: dict[str, object],
        *,
        is_root: bool,
    ) -> OpenbaoResponse | None:
        if path in ("/v1/auth/token/accessors?list=true", "/v1/auth/token/accessors"):
            if not is_root:
                return OpenbaoResponse(403, {})
            active_acc = [acc for acc, (tok, _) in self.token_accessors.items() if tok not in self.revoked_tokens]
            return OpenbaoResponse(200, {"data": {"keys": active_acc}})
        if path == "/v1/auth/token/lookup-accessor" and method == "POST":
            if not is_root:
                return OpenbaoResponse(403, {})
            entry = self.token_accessors.get(str(body.get("accessor", "")))
            if entry is None or entry[0] in self.revoked_tokens:
                return OpenbaoResponse(404, {})
            return OpenbaoResponse(200, {"data": {"policies": entry[1]}})
        if path == "/v1/auth/token/revoke-accessor" and method == "POST":
            if not is_root:
                return OpenbaoResponse(403, {})
            entry = self.token_accessors.get(str(body.get("accessor", "")))
            if entry is not None:
                self.revoked_tokens.add(entry[0])
                self.active_roots.discard(entry[0])
            return OpenbaoResponse(204, {})
        return None

    def _handle_sys_and_auth(
        self,
        method: str,
        path: str,
        token: str,
        body: dict[str, object],
        *,
        is_root: bool,
        is_op: bool,
    ) -> OpenbaoResponse | None:
        accessor_resp = self._handle_token_accessors(method, path, token, body, is_root=is_root)
        if accessor_resp is not None:
            return accessor_resp
        if path == "/v1/auth/token/revoke-self":
            self.revoked_tokens.add(token)
            self.active_roots.discard(token)
            return OpenbaoResponse(204, {})
        if path == "/v1/auth/token/lookup-self":
            acc = next((k for k, (tok, _) in self.token_accessors.items() if tok == token), "acc-self")
            return OpenbaoResponse(200, {"data": {"id": "redacted", "accessor": acc, "ttl": 500}})
        if path == "/v1/auth/token/renew-self":
            return OpenbaoResponse(200, {"auth": {"lease_duration": 900}})
        if path.startswith(("/v1/sys/policies/acl/", "/v1/sys/audit")):
            return self._handle_policy_or_audit(method, path, body, is_root=is_root)
        if path == "/v1/sys/storage/raft/configuration":
            if not (is_root or is_op):
                return OpenbaoResponse(403, {})
            voters = [
                {"node_id": item["node_id"], "voter": True} for item in self.nodes.values() if item["initialized"]
            ]
            return OpenbaoResponse(200, {"data": {"config": {"servers": voters}}})
        if path in {
            "/v1/sys/auth",
            "/v1/sys/auth/jwt",
            "/v1/sys/mounts",
            "/v1/sys/mounts/secret",
            "/v1/sys/mounts/pki_int",
            "/v1/sys/mounts/pki_int/tune",
            "/v1/secret/config",
        }:
            return self._handle_mounts(path, is_root=is_root)
        if path == "/v1/auth/jwt/config":
            if not is_root:
                return OpenbaoResponse(403, {})
            self.jwt_config = body
            return OpenbaoResponse(204, {})
        if path.startswith("/v1/auth/jwt/role/"):
            if not is_root:
                return OpenbaoResponse(403, {})
            self.jwt_roles[path.rsplit("/", 1)[-1]] = body
            return OpenbaoResponse(204, {})
        return None

    def _handle_policy_or_audit(
        self, method: str, path: str, body: dict[str, object], *, is_root: bool
    ) -> OpenbaoResponse:
        if not is_root:
            return OpenbaoResponse(403, {"errors": ["root required"]})
        if path == "/v1/sys/audit" and method == "GET":
            return OpenbaoResponse(200, {"data": {"file/": {}} if self.audit_enabled else {}})
        if path == "/v1/sys/audit/file" and method == "PUT":
            self.audit_enabled = True
            return OpenbaoResponse(204, {})
        pol_name = path.rsplit("/", 1)[-1]
        self.policies[pol_name] = json.loads(str(body["policy"]))
        return OpenbaoResponse(204, {})

    def _handle_mounts(self, path: str, *, is_root: bool) -> OpenbaoResponse:
        if not is_root:
            return OpenbaoResponse(403, {})
        if path == "/v1/sys/auth":
            return OpenbaoResponse(200, {"data": {k: {} for k in self.auths}})
        if path == "/v1/sys/auth/jwt":
            self.auths.add("jwt/")
            return OpenbaoResponse(204, {})
        if path == "/v1/sys/mounts":
            return OpenbaoResponse(200, {"data": {k: {} for k in self.mounts}})
        if path == "/v1/sys/mounts/secret":
            self.mounts.add("secret/")
            return OpenbaoResponse(204, {})
        if path == "/v1/sys/mounts/pki_int":
            self.mounts.add("pki_int/")
        return OpenbaoResponse(204, {})

    def _handle_pki(self, path: str, body: dict[str, object], *, is_op: bool) -> OpenbaoResponse | None:
        if not path.startswith("/v1/pki_int/"):
            return None
        if path == "/v1/pki_int/intermediate/generate/internal":
            if not is_op:
                return OpenbaoResponse(403, {})
            csr = (
                x509.CertificateSigningRequestBuilder()
                .subject_name(x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, str(body["common_name"]))]))
                .sign(self.intermediate_key, hashes.SHA256())
            )
            return OpenbaoResponse(200, {"data": {"csr": csr.public_bytes(serialization.Encoding.PEM).decode()}})
        if path == "/v1/pki_int/intermediate/set-signed":
            if not is_op:
                return OpenbaoResponse(403, {})
            certs = x509.load_pem_x509_certificates(str(body["certificate"]).encode())
            self.intermediate_cert = certs[0]
            return OpenbaoResponse(200, {"data": {"imported_issuers": ["issuer-1"]}})
        if path.startswith(("/v1/pki_int/config/", "/v1/pki_int/roles/")):
            return OpenbaoResponse(204 if is_op else 403, {})
        if path.startswith("/v1/pki_int/issue/"):
            return self._issue_fake_leaf(body, is_op=is_op)
        if path == "/v1/pki_int/revoke":
            if not is_op:
                return OpenbaoResponse(403, {})
            self.revoked_serials.append(int(str(body["serial_number"]).replace(":", ""), 16))
            return OpenbaoResponse(200, {})
        if path == "/v1/pki_int/crl/rotate":
            return OpenbaoResponse(200, {"data": {"success": True}})
        if path == "/v1/pki_int/crl/pem" or path.endswith("/crl/pem"):
            return self._build_fake_crl()
        return OpenbaoResponse(404, {})

    def _issue_fake_leaf(self, body: dict[str, object], *, is_op: bool) -> OpenbaoResponse:
        if not is_op:
            return OpenbaoResponse(403, {})
        assert self.intermediate_cert is not None
        leaf_key = ec.generate_private_key(ec.SECP256R1())
        cn = str(body["common_name"])
        now = datetime.now(UTC) - timedelta(minutes=1)
        serial = x509.random_serial_number()
        leaf = (
            x509.CertificateBuilder()
            .subject_name(x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, cn)]))
            .issuer_name(self.intermediate_cert.subject)
            .public_key(leaf_key.public_key())
            .serial_number(serial)
            .not_valid_before(now)
            .not_valid_after(now + timedelta(days=30))
            .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
            .add_extension(x509.SubjectAlternativeName([x509.DNSName(cn)]), critical=False)
            .add_extension(x509.SubjectKeyIdentifier.from_public_key(leaf_key.public_key()), critical=False)
            .add_extension(
                x509.AuthorityKeyIdentifier.from_issuer_public_key(self.intermediate_cert.public_key()),
                critical=False,
            )
            .sign(self.intermediate_key, hashes.SHA256())
        )
        issuing_pem = self.intermediate_cert.public_bytes(serialization.Encoding.PEM).decode()
        return OpenbaoResponse(
            200,
            {
                "data": {
                    "certificate": leaf.public_bytes(serialization.Encoding.PEM).decode(),
                    "private_key": leaf_key.private_bytes(
                        serialization.Encoding.PEM,
                        serialization.PrivateFormat.PKCS8,
                        serialization.NoEncryption(),
                    ).decode(),
                    "issuing_ca": issuing_pem,
                    "ca_chain": [issuing_pem],
                    "serial_number": format_serial_colon_hex(serial),
                }
            },
        )

    def _build_fake_crl(self) -> OpenbaoResponse:
        assert self.intermediate_cert is not None
        now = datetime.now(UTC) - timedelta(minutes=1)
        builder = (
            x509.CertificateRevocationListBuilder()
            .issuer_name(self.intermediate_cert.subject)
            .last_update(now)
            .next_update(now + timedelta(days=7))
        )
        for rev in self.revoked_serials:
            builder = builder.add_revoked_certificate(
                x509.RevokedCertificateBuilder().serial_number(rev).revocation_date(now).build()
            )
        crl = builder.sign(self.intermediate_key, hashes.SHA256())
        return OpenbaoResponse(200, {"text": crl.public_bytes(serialization.Encoding.PEM).decode()})

    def _handle_kv(
        self,
        method: str,
        path: str,
        body: dict[str, object],
        *,
        is_op: bool,
        wl_role: str | None,
    ) -> OpenbaoResponse | None:
        if path.startswith("/v1/secret/metadata/"):
            key = path.removeprefix("/v1/secret/metadata/")
            versions = self.kv_store.get(key)
            if not versions:
                return OpenbaoResponse(404, {})
            return OpenbaoResponse(200, {"data": {"current_version": max(versions)}})
        if path.startswith("/v1/secret/data/"):
            return self._handle_kv_data(method, path, body, is_op=is_op, wl_role=wl_role)
        if path.startswith("/v1/secret/destroy/"):
            if not is_op:
                return OpenbaoResponse(403, {})
            key = path.removeprefix("/v1/secret/destroy/")
            for ver in body.get("versions", []):  # type: ignore[union-attr]
                if key in self.kv_store:
                    self.kv_store[key][int(ver)] = None
            return OpenbaoResponse(204, {})
        return None

    def _handle_kv_data(
        self,
        method: str,
        path: str,
        body: dict[str, object],
        *,
        is_op: bool,
        wl_role: str | None,
    ) -> OpenbaoResponse:
        raw_path, _, query = path.removeprefix("/v1/secret/data/").partition("?")
        if method == "POST":
            if not is_op:
                return OpenbaoResponse(403, {})
            versions = self.kv_store.setdefault(raw_path, {})
            current = max(versions) if versions else 0
            if body.get("options", {}).get("cas") != current:  # type: ignore[union-attr]
                return OpenbaoResponse(400, {"errors": ["cas mismatch"]})
            nxt = current + 1
            versions[nxt] = dict(body["data"])  # type: ignore[arg-type]
            return OpenbaoResponse(200, {"data": {"version": nxt}})
        if wl_role:
            duty = raw_path.split("/")[1]
            allowed = self.policies.get(f"bigrae-workload-{wl_role}", {}).get("path", {})
            if f"secret/data/synthetic/{duty}/*" not in allowed:
                return OpenbaoResponse(403, {})
        versions = self.kv_store.get(raw_path, {})
        if not versions:
            return OpenbaoResponse(404, {})
        ver = int(query.split("=", 1)[1]) if query.startswith("version=") else max(versions)
        val = versions.get(ver)
        if val is None:
            return OpenbaoResponse(404, {"data": {"data": None, "metadata": {"destroyed": True, "version": ver}}})
        return OpenbaoResponse(200, {"data": {"data": val, "metadata": {"version": ver}}})

    def request(self, endpoint, method: str, path: str, *, token: str | None = None, payload=None):
        self.calls.append((method, path, token))
        node = self.nodes[endpoint.url]
        body = dict(payload or {})

        unauth = self._handle_unauthenticated(node, method, path, body)
        if unauth is not None:
            return unauth

        if not token or token in self.revoked_tokens:
            return OpenbaoResponse(403, {"errors": ["permission denied"]})
        is_root = token in self.active_roots
        is_op = token in self.operator_tokens
        wl_role = self.workload_tokens.get(token)
        if not (is_root or is_op or wl_role):
            return OpenbaoResponse(403, {"errors": ["permission denied"]})

        for response in (
            self._handle_sys_and_auth(method, path, token, body, is_root=is_root, is_op=is_op),
            self._handle_pki(path, body, is_op=is_op),
            self._handle_kv(method, path, body, is_op=is_op, wl_role=wl_role),
        ):
            if response is not None:
                return response
        return OpenbaoResponse(404, {})


def _sample_jwks() -> dict[str, object]:
    ec_pub = ec.generate_private_key(ec.SECP256R1()).public_key().public_numbers()
    b64u = lambda num: base64.urlsafe_b64encode(num.to_bytes(32, "big")).rstrip(b"=").decode()  # noqa: E731
    return {
        "keys": [
            {"kty": "EC", "kid": "rke2-k1", "crv": "P-256", "alg": "ES256", "x": b64u(ec_pub.x), "y": b64u(ec_pub.y)}
        ]
    }


def test_full_service_bootstrap_interruption_recovery_and_three_phase_rotations(tmp_path: Path) -> None:
    from installation.settings_onprem import OnpremSettings

    from onprem_openbao import (
        SHARE_FILENAME,
        bootstrap_openbao_service,
        rotate_certificate_with_overlap,
        rotate_kv_secret_with_overlap,
    )
    from onprem_openbao_client import FOUNDATION_OPERATOR_ROLE, OpenbaoClient, OpenbaoEndpoint
    from onprem_openbao_kube import peer_fqdn
    from onprem_openbao_pki import probe_tls_handshake
    from onprem_state import OpenbaoCustodyState, foundation_state
    from tests.test_onprem_openbao_kube import _openbao_root_dict

    settings = OnpremSettings.model_validate(_openbao_root_dict()["settings"])
    root_key, root_cert, root_pem = _make_ca("Installation Offline Root")
    sim = _FakeOpenbaoCluster(root_key, root_cert)
    client = OpenbaoClient(sim)
    endpoints = [OpenbaoEndpoint(url=f"https://{peer_fqdn(i)}:8200", ca_pem=root_pem) for i in range(3)]
    issuer = "https://192.0.2.17:6443"

    def mint_jwt(ns: str, sa: str, aud: str) -> str:
        return json.dumps({"iss": issuer, "sub": f"system:serviceaccount:{ns}:{sa}", "aud": aud})

    state_dir = tmp_path / "state"
    custody_dirs = [tmp_path / f"share-{i}" for i in range(3)]
    for d in custody_dirs:
        d.mkdir(mode=0o700)

    with foundation_state(state_dir, binding="f" * 64) as fstate:
        bao_state = OpenbaoCustodyState.load(fstate)
        result = bootstrap_openbao_service(
            endpoints=endpoints,
            client=client,
            bao_state=bao_state,
            state_root=state_dir,
            settings=settings,
            deployment_name="synthetic",
            issuer=issuer,
            jwks_payload=_sample_jwks(),
            mint_jwt=mint_jwt,
            share_custody_dirs=custody_dirs,
            root_ca_pem=root_pem,
        )
        assert bao_state.value["root_token_revoked"] is True
        assert not sim.active_roots
        assert result["pki_active"] is False

        # Offline root signs the generated CSR externally; rerun activates PKI and refreshes JWKS idempotently.
        csr_pem = Path(str(result["csr_path"])).read_text()
        signed_chain, _ = _sign_intermediate_csr(csr_pem, root_key, root_cert)
        result2 = bootstrap_openbao_service(
            endpoints=endpoints,
            client=client,
            bao_state=bao_state,
            state_root=state_dir,
            settings=settings,
            deployment_name="synthetic",
            issuer=issuer,
            jwks_payload=_sample_jwks(),
            mint_jwt=mint_jwt,
            root_ca_pem=root_pem,
            signed_intermediate_pem=signed_chain,
        )
        assert result2["pki_active"] is True

        # Authenticate as foundation-operator to exercise three-phase certificate and KV overlap rotations.
        op_jwt = mint_jwt("bigrae-openbao", "openbao-foundation-admin", settings.openbao.jwt_audience)
        op_token, _, _ = client.login_jwt(endpoints[0], role=FOUNDATION_OPERATOR_ROLE, jwt=op_jwt)

        # First certificate issuance
        delivered: dict[str, str] = {}
        first_cert = rotate_certificate_with_overlap(
            endpoint=endpoints[0],
            client=client,
            operator_token=op_token,
            bao_state=bao_state,
            settings=settings,
            role_name="postgresql-server",
            common_name="pg-rw.shifter-platform.svc.cluster.local",
            root_ca_pem=root_pem,
            previous_serial=None,
            deliver_candidate=lambda cert, key, ca: delivered.update(cert=cert, key=key, ca=ca),
            verify_consumer_adoption=lambda trust, host: _handshake_against(
                delivered["cert"], delivered["key"], trust, host, probe_tls_handshake
            ),
        )
        old_cert_pem, old_key_pem, old_serial = delivered["cert"], delivered["key"], first_cert.active_serial

        # Failed adoption (consumer still serving old_cert_pem) holds rotation and MUST NOT revoke old_serial!
        issued_before_hold = sum(1 for _, p, _ in sim.calls if p.startswith("/v1/pki_int/issue/"))
        with pytest.raises(DeploymentInputError, match="older certificate serial"):
            rotate_certificate_with_overlap(
                endpoint=endpoints[0],
                client=client,
                operator_token=op_token,
                bao_state=bao_state,
                settings=settings,
                role_name="postgresql-server",
                common_name="pg-rw.shifter-platform.svc.cluster.local",
                root_ca_pem=root_pem,
                previous_serial=old_serial,
                state_root=state_dir,
                deliver_candidate=lambda cert, key, ca: None,
                verify_consumer_adoption=lambda trust, host: _handshake_against(
                    old_cert_pem, old_key_pem, trust, host, probe_tls_handshake
                ),
            )
        assert not sim.revoked_serials
        issued_after_hold = sum(1 for _, p, _ in sim.calls if p.startswith("/v1/pki_int/issue/"))
        assert issued_after_hold == issued_before_hold + 1

        # Reload fresh state (core-F4): resuming Held rotation reuses the pending candidate without re-issuing,
        # and revokes the ORIGINAL old_serial!
        reloaded_bao_state = OpenbaoCustodyState.load(fstate)
        assert (
            reloaded_bao_state.value["rotations"]["cert:postgresql-server:pg-rw.shifter-platform.svc.cluster.local"][
                "phase"
            ]
            == "Held"
        )
        second_cert = rotate_certificate_with_overlap(
            endpoint=endpoints[0],
            client=client,
            operator_token=op_token,
            bao_state=reloaded_bao_state,
            settings=settings,
            role_name="postgresql-server",
            common_name="pg-rw.shifter-platform.svc.cluster.local",
            root_ca_pem=root_pem,
            previous_serial=None,
            state_root=state_dir,
            deliver_candidate=lambda cert, key, ca: delivered.update(cert=cert, key=key, ca=ca),
            verify_consumer_adoption=lambda trust, host: _handshake_against(
                delivered["cert"], delivered["key"], trust, host, probe_tls_handshake
            ),
        )
        assert sum(1 for _, p, _ in sim.calls if p.startswith("/v1/pki_int/issue/")) == issued_after_hold
        assert second_cert.crl_pem is not None
        assert second_cert.previous_serial == old_serial
        assert int(old_serial.replace(":", ""), 16) in sim.revoked_serials

        # Three-phase KV v2 rotation + Held resumption across fresh state reload (core-F4):
        v1 = rotate_kv_secret_with_overlap(
            endpoint=endpoints[0],
            client=client,
            operator_token=op_token,
            bao_state=reloaded_bao_state,
            deployment_name="synthetic",
            duty="postgresql",
            name="app-db",
            new_secret_data={"password": "v1-secret-value"},
            verify_consumer_adoption=lambda ver: ver == 1,
        )
        assert v1 == 1
        with pytest.raises(DeploymentInputError, match="did not adopt"):
            rotate_kv_secret_with_overlap(
                endpoint=endpoints[0],
                client=client,
                operator_token=op_token,
                bao_state=reloaded_bao_state,
                deployment_name="synthetic",
                duty="postgresql",
                name="app-db",
                new_secret_data={"password": "v2-secret-value"},
                verify_consumer_adoption=lambda ver: False,
            )
        # Version 1 is STILL readable while Held!
        read_v1, _ = client.read_kv(
            endpoints[0], op_token, deployment_name="synthetic", duty="postgresql", name="app-db", version=1
        )
        assert read_v1["password"] == "v1-secret-value"

        # Reload fresh state: writing a DIFFERENT v3 payload while v2 is Held is refused so finite kv_max_versions
        # cannot evict active v1 (core-F2); resuming pending v2 destroys v1 once adopted!
        kv_reloaded_state = OpenbaoCustodyState.load(fstate)
        with pytest.raises(DeploymentInputError, match="pending KV v2 rotation"):
            rotate_kv_secret_with_overlap(
                endpoint=endpoints[0],
                client=client,
                operator_token=op_token,
                bao_state=kv_reloaded_state,
                deployment_name="synthetic",
                duty="postgresql",
                name="app-db",
                new_secret_data={"password": "v3-secret-value"},
                verify_consumer_adoption=lambda ver: True,
            )
        resumed_v2 = rotate_kv_secret_with_overlap(
            endpoint=endpoints[0],
            client=client,
            operator_token=op_token,
            bao_state=kv_reloaded_state,
            deployment_name="synthetic",
            duty="postgresql",
            name="app-db",
            new_secret_data={"password": "v2-secret-value"},
            verify_consumer_adoption=lambda ver: ver == 2,
        )
        assert resumed_v2 == 2
        with pytest.raises(DeploymentInputError):
            client.read_kv(
                endpoints[0],
                op_token,
                deployment_name="synthetic",
                duty="postgresql",
                name="app-db",
                version=1,
            )

        # Simulate sealed-start cold boot + orphaned pre-crash root token swept on recovery (security-F2):
        for node in sim.nodes.values():
            node["sealed"] = True
        sim.active_roots.add("s.orphaned-initial-root")
        sim.token_accessors["acc-orphaned-root"] = ("s.orphaned-initial-root", ["root"])
        kv_reloaded_state.update("openbao-simulated-crash", root_token_revoked=False)
        share_files = [custody_dirs[0] / SHARE_FILENAME, custody_dirs[1] / SHARE_FILENAME]
        bootstrap_openbao_service(
            endpoints=endpoints,
            client=client,
            bao_state=kv_reloaded_state,
            state_root=state_dir,
            settings=settings,
            deployment_name="synthetic",
            issuer=issuer,
            jwks_payload=_sample_jwks(),
            mint_jwt=mint_jwt,
            unseal_share_files=share_files,
            root_ca_pem=root_pem,
        )
        assert kv_reloaded_state.value["root_token_revoked"] is True
        assert not sim.active_roots
        assert "s.orphaned-initial-root" in sim.revoked_tokens


def _handshake_against(cert_pem: str, key_pem: str, trust_pem: str, hostname: str, probe_fn) -> str:
    with _local_tls_server(cert_pem, key_pem) as port:
        return probe_fn("127.0.0.1", port, server_hostname=hostname, trust_pem=trust_pem)


def test_ssh_pod_https_transport_keeps_tokens_out_of_argv_and_sanitizes_errors(tmp_path: Path) -> None:
    from gcp_process import ProcessResult
    from onprem_access import HostAccess
    from onprem_openbao_client import OpenbaoEndpoint, SshPodHttpsTransport

    recorded_argv: list[list[str]] = []
    recorded_stdin: list[str] = []

    class FakeRunner:
        def run(self, argv, *, input_text=None, sensitive=False, timeout=None, check=True):
            assert sensitive is True
            recorded_argv.append(list(argv))
            recorded_stdin.append(input_text or "")
            return ProcessResult(0, json.dumps({"status": 200, "data": {"ok": True}}), "")

    access = HostAccess(FakeRunner(), tmp_path / "ssh-cfg", "platform-1")  # type: ignore[arg-type]
    transport = SshPodHttpsTransport(access)
    secret_token = "s.super-secret-sentinel-token"
    resp = transport.request(
        OpenbaoEndpoint("https://openbao.bigrae-openbao.svc:8200", "CA"),
        "POST",
        "/v1/secret/data/test",
        token=secret_token,
        payload={"password": "private-password-sentinel"},
    )
    assert resp.status == 200
    flat_argv = " ".join(part for call in recorded_argv for part in call)
    assert secret_token not in flat_argv
    assert "private-password-sentinel" not in flat_argv
    assert secret_token in recorded_stdin[0]


class _ScriptedOpenbaoRunner:
    def __init__(
        self,
        *,
        sim: _FakeOpenbaoCluster,
        installation_id: str,
        ed25519_key: str,
        issuer: str,
        jwks: dict[str, object],
    ) -> None:
        self.base_env = {"PATH": "/usr/bin:/bin"}
        self.sim = sim
        self.installation_id = installation_id
        self.ed25519_key = ed25519_key
        self.issuer = issuer
        self.jwks = jwks
        self.consumer_adopted_version: str | None = None
        self.published_ca_bundles: dict[str, str] = {}
        self.deleted_pods: list[str] = []
        self.relay_hosts: list[tuple[str, str | None]] = []
        # Start ONLY with P02 foundation ServiceAccounts (no workload accounts like postgresql-cert-manager yet!).
        self.service_accounts: set[tuple[str, str]] = {
            ("bigrae-system", "default"),
            ("bigrae-system", "kube-vip"),
            ("shifter-platform", "default"),
            ("shifter-jobs", "default"),
            ("shifter-plugins", "default"),
            ("shifter-acquisition", "default"),
        }
        self.network_policy_apply_history: list[tuple[list[str], bool]] = []

    def run(self, argv, *, env=None, input_text=None, sensitive=False, timeout=None, check=True):
        _ = (env, sensitive, timeout, check)
        if argv[0] == "ansible-playbook" and "--version" in argv:
            return ProcessResult(0, "ansible-playbook [core 2.19.15]\n", "")
        if argv[0] == "ssh-keyscan":
            return ProcessResult(0, f"{argv[-1]} ssh-ed25519 {self.ed25519_key}\n", "")
        if argv[0] == "ansible-playbook":
            return ProcessResult(0, "ok\n", "")
        if argv[0] == "ssh":
            return self._handle_ssh(argv, input_text)
        raise AssertionError(f"unexpected command: {' '.join(argv)}")

    def _handle_ssh(self, argv: list[str], input_text: str | None) -> ProcessResult:
        remote = argv[-1]
        host_name = argv[3]
        idx = int(host_name.split("-")[1]) - 1
        if "python3 -" in remote and input_text and "def observe()" in input_text:
            return ProcessResult(0, json.dumps(self._host_observation(host_name, idx)), "")
        if "python3 -c" in remote and input_text:
            return self._relay_https(host_name, input_text)
        if "get configmap cilium-config" in remote:
            return ProcessResult(0, json.dumps({"data": {"enable-encryption-strict-mode-ingress": "true"}}), "")
        if "delete pod openbao-" in remote:
            parts = shlex.split(remote)
            pod_name = parts[parts.index("pod") + 1]
            self.deleted_pods.append(pod_name)
            ord_idx = int(pod_name.split("-")[1])
            node_url = f"https://openbao-{ord_idx}.openbao-internal.bigrae-openbao.svc.cluster.local:8200"
            self.sim.nodes[node_url]["sealed"] = True
            return ProcessResult(0, "deleted\n", "")
        if "get pods -n bigrae-openbao" in remote:
            pods = {
                "items": [
                    {
                        "metadata": {"name": f"openbao-{i}"},
                        "spec": {"nodeName": f"platform-{i + 1}"},
                        "status": {"phase": "Running", "podIP": f"10.42.0.{10 + i}"},
                    }
                    for i in range(3)
                ]
            }
            return ProcessResult(0, json.dumps(pods), "")
        if "get pods -n shifter-platform -l app.kubernetes.io/name=postgresql" in remote:
            annotations = (
                {"bigrae.io/adopted-kv-postgresql-primary": self.consumer_adopted_version}
                if self.consumer_adopted_version is not None
                else {}
            )
            pods = {
                "items": [
                    {
                        "metadata": {"name": "pg-0", "annotations": annotations},
                        "status": {
                            "phase": "Running",
                            "conditions": [{"type": "Ready", "status": "True"}],
                        },
                    }
                ]
            }
            return ProcessResult(0, json.dumps(pods), "")
        if "apply -f -" in remote and input_text:
            return self._record_apply(input_text)
        if "/.well-known/openid-configuration" in remote:
            return ProcessResult(0, json.dumps({"issuer": self.issuer}), "")
        if "/openid/v1/jwks" in remote:
            return ProcessResult(0, json.dumps(self.jwks), "")
        if "create token" in remote:
            return self._mint_token(remote)
        return ProcessResult(0, "ok\n", "")

    def _record_apply(self, input_text: str) -> ProcessResult:
        batch_policies: list[str] = []
        for doc in (item for item in input_text.split("\n---\n") if item.strip()):
            parsed_obj = json.loads(doc)
            for obj in parsed_obj.get("items", [parsed_obj]):
                kind = obj.get("kind")
                meta = obj.get("metadata", {})
                if kind == "ServiceAccount":
                    self.service_accounts.add((meta["namespace"], meta["name"]))
                elif kind == "NetworkPolicy":
                    batch_policies.append(str(meta["name"]))
                elif kind == "ConfigMap" and meta.get("name") == "bigrae-internal-ca":
                    self.published_ca_bundles[meta["namespace"]] = obj["data"]["ca.crt"]
        if batch_policies:
            cluster_uninit = any(not n["initialized"] for n in self.sim.nodes.values())
            self.network_policy_apply_history.append((batch_policies, cluster_uninit or bool(self.sim.active_roots)))
        return ProcessResult(0, "applied\n", "")

    def _host_observation(self, host_name: str, idx: int) -> dict[str, object]:
        return {
            "hardware_id": f"synthetic-{host_name}",
            "os_id": "ubuntu",
            "os_version": "24.04",
            "architecture": "x86_64",
            "boot_serials": [f"{host_name}-boot"],
            "sensitive_paths": {p: [["crypt", "crypto_LUKS", "disk"]] for p in SENSITIVE_PATHS},
            "swap_paths": [[["crypt", "crypto_LUKS", "disk"]]],
            "nested_mounts": {},
            "disks": [
                {
                    "serial": f"{host_name}-data",
                    "type": "disk",
                    "fstype": None,
                    "mountpoints": [],
                    "children": [],
                    "signatures": [],
                }
            ],
            "interfaces": [{"name": "enp2s0", "mtu": 1500, "addresses": [f"192.0.2.{18 + idx}"]}],
            "machine_id": f"{idx + 1:032x}",
            "owner": {"installation_id": self.installation_id, "hardware_id": f"synthetic-{host_name}"},
            "rke2_present": True,
            "token_present": True,
            "cluster_initialized": True,
            "rke2_unit_drop_ins": {},
            "foreign_rke2_inputs": False,
            "kernel": "6.8.0-45-generic",
            "clock_synced": True,
            "tools_ready": True,
            "var_lib_free_bytes": 40 * (1024**3),
            "openbao_owner": None,
            "openbao_raft_initialized": False,
            "openbao_uid_principals": [],
            "openbao_gid_principals": [],
        }

    def _relay_https(self, host_name: str, input_text: str) -> ProcessResult:
        req = json.loads(input_text)
        self.relay_hosts.append((host_name, req.get("connect_address")))
        parsed_url = urlparse(req["url"])
        base = f"{parsed_url.scheme}://{parsed_url.netloc}"
        path_q = parsed_url.path + (f"?{parsed_url.query}" if parsed_url.query else "")
        resp = self.sim.request(
            OpenbaoEndpoint(base, req["ca_pem"], connect_address=req.get("connect_address"), host_name=host_name),
            req["method"],
            path_q,
            token=req.get("token"),
            payload=req.get("payload"),
        )
        return ProcessResult(0, json.dumps({"status": resp.status, "data": resp.data}), "")

    def _mint_token(self, remote: str) -> ProcessResult:
        parts = shlex.split(remote)
        ti = parts.index("token")
        sa = parts[ti + 1]
        ni = parts.index("-n", ti)
        ns = parts[ni + 1]
        if (ns, sa) not in self.service_accounts:
            return ProcessResult(1, "", f'serviceaccounts "{sa}" not found\n')
        aud = next(p.split("=", 1)[1] for p in parts if p.startswith("--audience="))
        return ProcessResult(
            0,
            json.dumps({"iss": self.issuer, "sub": f"system:serviceaccount:{ns}:{sa}", "aud": aud}),
            "",
        )


def _stage_p04_driver_fixtures(
    tmp_path: Path, root_pem: str
) -> tuple[Path, Path, Path, dict[str, object], str, str, str]:
    inputs = tmp_path / "inputs"
    release = tmp_path / "release"
    state_dir = tmp_path / "state"
    for directory in (inputs, release):
        directory.mkdir(mode=0o700)
    (inputs / "trust").mkdir(mode=0o700)
    write_private_bytes(inputs / "trust/installation-ca.pem", root_pem.encode())
    write_private_bytes(inputs / "ssh-key", b"PRIVATE-SSH-KEY-SENTINEL\n")

    ed25519_key = base64.b64encode(b"\x00" * 32).decode()
    fp = "SHA256:" + base64.b64encode(hashlib.sha256(base64.b64decode(ed25519_key)).digest()).decode().rstrip("=")

    p02_cfg = _base_root_dict()
    p02_cfg["secrets"]["operator_ssh_key"] = "file:ssh-key"  # type: ignore[index]
    for host in p02_cfg["settings"]["inventory"]["platform_hosts"]:  # type: ignore[index]
        host["ssh_host_key_sha256"] = fp
    prev_release_digest = str(p02_cfg["settings"]["release_manifest_digest"])  # type: ignore[index]
    with foundation_state(state_dir, binding=_binding_of(p02_cfg)) as p02_state:
        installation_id = p02_state.installation_id
        _complete_p02_contracts(p02_state)

    image_bytes = b"openbao-oci-archive"
    image_ref = "registry.example.invalid/openbao/openbao-ubi@sha256:" + "d" * 64
    cfg_bytes = json.dumps(
        {"schema": "bigrae.openbao-configuration.v1", "image": image_ref, "uid": 64320, "gid": 64320}
    ).encode()
    (release / "openbao-images.tar.zst").write_bytes(image_bytes)
    (release / "openbao-configuration.json").write_bytes(cfg_bytes)

    manifest_raw = json.loads(
        (Path(__file__).resolve().parents[3] / "shifter/installation/examples/onprem-release.json").read_text()
    )
    manifest_raw["components"]["ansible"]["version"] = "2.19.15"
    manifest_raw["components"]["openbao"] = {
        "version": "2.7.3",
        "origin": "oci://registry.example.invalid/openbao/openbao-ubi",
        "architecture": "amd64",
        "digest": "sha256:" + "d" * 64,
    }
    manifest_raw["openbao"] = {
        "image_archive": {
            "version": "2.7.3",
            "origin": "https://releases.example.invalid/openbao-images.tar.zst",
            "architecture": "amd64",
            "digest": "sha256:" + hashlib.sha256(image_bytes).hexdigest(),
        },
        "configuration": {
            "version": "2.7.3",
            "origin": "https://releases.example.invalid/openbao-configuration.json",
            "architecture": "amd64",
            "digest": "sha256:" + hashlib.sha256(cfg_bytes).hexdigest(),
        },
    }
    rendered_manifest = render_release_manifest(parse_release_manifest(json.dumps(manifest_raw)))
    (release / "onprem-release.json").write_text(rendered_manifest)
    new_release_digest = "sha256:" + hashlib.sha256(rendered_manifest.encode()).hexdigest()

    p04_cfg = _openbao_root_dict()
    p04_cfg["secrets"]["operator_ssh_key"] = "file:ssh-key"  # type: ignore[index]
    p04_cfg["settings"]["release_manifest_digest"] = new_release_digest  # type: ignore[index]
    for host in p04_cfg["settings"]["inventory"]["platform_hosts"]:  # type: ignore[index]
        host["ssh_host_key_sha256"] = fp
    write_private_bytes(inputs / "bigrae.yaml", yaml.safe_dump(p04_cfg).encode())
    return inputs, release, state_dir, p04_cfg, prev_release_digest, installation_id, ed25519_key


def test_run_openbao_driver_orchestrates_bootstrap_sealed_listener_renewal_unseal_and_kv_rotation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root_key, root_cert, root_pem = _make_ca("Driver Offline Root")
    sim = _FakeOpenbaoCluster(root_key, root_cert)
    issuer = "https://192.0.2.17:6443"
    jwks = _sample_jwks()
    inputs, release, state_dir, p04_cfg, prev_release_digest, installation_id, ed25519_key = _stage_p04_driver_fixtures(
        tmp_path, root_pem
    )

    monkeypatch.setattr(
        onprem_openbao,
        "verified_manifest",
        lambda src, wd, st: parse_release_manifest((src / "onprem-release.json").read_text()),
    )
    monkeypatch.setattr(gcp_deploy, "check_tooling_revision", lambda rev, repo_root: None)

    custody_dirs = tuple(tmp_path / f"custody-{i}" for i in range(3))
    for d in custody_dirs:
        d.mkdir(mode=0o700)

    runner = _ScriptedOpenbaoRunner(
        sim=sim,
        installation_id=installation_id,
        ed25519_key=ed25519_key,
        issuer=issuer,
        jwks=jwks,
    )
    run_openbao(
        OpenbaoRunOptions(
            inputs=inputs,
            release=release,
            state_root=state_dir,
            mode="bootstrap",
            share_custody_dirs=custody_dirs,
            previous_release_digest=prev_release_digest,
        ),
        runner=runner,  # type: ignore[arg-type]
    )

    # Verify host-local Pod IP routing and pre-revocation NetworkPolicy isolation (security-F1, core-F1):
    assert ("platform-1", "10.42.0.10") in runner.relay_hosts
    assert ("platform-2", "10.42.0.11") in runner.relay_hosts
    assert ("platform-3", "10.42.0.12") in runner.relay_hosts
    assert ("shifter-platform", "postgresql-cert-manager") not in runner.service_accounts
    assert runner.network_policy_apply_history[0] == (
        ["foundation-default-deny", "openbao-peer-and-dns"],
        True,
    )
    assert runner.network_policy_apply_history[1] == (["openbao-declared-clients"], False)

    # Live unsealed renew-listener-tls WITHOUT shares refuses before deleting any Pod (core-F5)!
    with pytest.raises(DeploymentInputError, match="Shamir unseal shares"):
        run_openbao(
            OpenbaoRunOptions(inputs=inputs, release=release, state_root=state_dir, mode="renew-listener-tls"),
            runner=runner,  # type: ignore[arg-type]
        )
    assert runner.deleted_pods == []
    assert all(not node["sealed"] for node in sim.nodes.values())

    # Live unsealed renew-listener-tls WITH shares restarts and unseals each member one at a time (core-F5)!
    share_files = (custody_dirs[0] / SHARE_FILENAME, custody_dirs[2] / SHARE_FILENAME)
    run_openbao(
        OpenbaoRunOptions(
            inputs=inputs,
            release=release,
            state_root=state_dir,
            mode="renew-listener-tls",
            unseal_share_files=share_files,
        ),
        runner=runner,  # type: ignore[arg-type]
    )
    assert runner.deleted_pods == ["openbao-2", "openbao-1", "openbao-0"]
    assert all(not node["sealed"] for node in sim.nodes.values())

    # Cold-sealed renew-listener-tls WITHOUT shares succeeds, followed by mode="unseal"!
    for node in sim.nodes.values():
        node["sealed"] = True
    run_openbao(
        OpenbaoRunOptions(inputs=inputs, release=release, state_root=state_dir, mode="renew-listener-tls"),
        runner=runner,  # type: ignore[arg-type]
    )
    run_openbao(
        OpenbaoRunOptions(
            inputs=inputs,
            release=release,
            state_root=state_dir,
            mode="unseal",
            unseal_share_files=share_files,
        ),
        runner=runner,  # type: ignore[arg-type]
    )
    assert all(not node["sealed"] for node in sim.nodes.values())

    # Activate intermediate 1, roll over to intermediate 2, retry intermediate 2, and run refresh-jwt-keys (core-F6):
    csr_text = (state_dir / "openbao-intermediate.csr.pem").read_text()
    int_1_pem, _ = _sign_intermediate_csr(csr_text, root_key, root_cert, hours=4000)
    int_2_pem, _ = _sign_intermediate_csr(csr_text, root_key, root_cert, hours=4500)
    int_1_file = tmp_path / "int-1.pem"
    int_2_file = tmp_path / "int-2.pem"
    write_private_bytes(int_1_file, int_1_pem.encode())
    write_private_bytes(int_2_file, int_2_pem.encode())

    for signed_path in (int_1_file, int_2_file, int_2_file):
        run_openbao(
            OpenbaoRunOptions(
                inputs=inputs,
                release=release,
                state_root=state_dir,
                mode="bootstrap",
                signed_intermediate=signed_path,
            ),
            runner=runner,  # type: ignore[arg-type]
        )
    run_openbao(
        OpenbaoRunOptions(
            inputs=inputs,
            release=release,
            state_root=state_dir,
            mode="refresh-jwt-keys",
            unseal_share_files=share_files,
        ),
        runner=runner,  # type: ignore[arg-type]
    )
    assert len(x509.load_pem_x509_certificates(runner.published_ca_bundles["shifter-platform"].encode())) == 3

    # Provision the P10 consumer ServiceAccount before exercising CLI rotate-secret:
    runner.service_accounts.add(("shifter-platform", "postgresql-cert-manager"))

    # Seed initial KV v1 (adopted), then rotate to v2 while consumer Pod is unchanged on v1 (core-F3):
    sec_v1 = tmp_path / "db-secret-v1.json"
    sec_v2 = tmp_path / "db-secret-v2.json"
    write_private_bytes(sec_v1, json.dumps({"password": "rotated-db-password-1"}).encode())
    write_private_bytes(sec_v2, json.dumps({"password": "rotated-db-password-2"}).encode())
    runner.consumer_adopted_version = "1"
    run_openbao(
        OpenbaoRunOptions(
            inputs=inputs,
            release=release,
            state_root=state_dir,
            mode="rotate-secret",
            secret_duty="postgresql",
            secret_name="primary",
            secret_value_file=sec_v1,
            consumer_pod_selector="app.kubernetes.io/name=postgresql",
        ),
        runner=runner,  # type: ignore[arg-type]
    )
    # Unchanged consumer Pod (still reporting version "1") holds v2 rotation and preserves v1 + overlapping CAs!
    with pytest.raises(DeploymentInputError, match="did not adopt"):
        run_openbao(
            OpenbaoRunOptions(
                inputs=inputs,
                release=release,
                state_root=state_dir,
                mode="rotate-secret",
                secret_duty="postgresql",
                secret_name="primary",
                secret_value_file=sec_v2,
                consumer_pod_selector="app.kubernetes.io/name=postgresql",
            ),
            runner=runner,  # type: ignore[arg-type]
        )
    assert sim.kv_store["synthetic/postgresql/primary"][1] == {"password": "rotated-db-password-1"}
    assert len(x509.load_pem_x509_certificates(runner.published_ca_bundles["shifter-platform"].encode())) == 3

    # Once consumer Pod adopts version "2", rerunning rotate-secret resumes v2, destroys v1, and marks Active!
    runner.consumer_adopted_version = "2"
    run_openbao(
        OpenbaoRunOptions(
            inputs=inputs,
            release=release,
            state_root=state_dir,
            mode="rotate-secret",
            secret_duty="postgresql",
            secret_name="primary",
            secret_value_file=sec_v2,
            consumer_pod_selector="app.kubernetes.io/name=postgresql",
        ),
        runner=runner,  # type: ignore[arg-type]
    )
    assert sim.kv_store["synthetic/postgresql/primary"][1] is None
    assert sim.kv_store["synthetic/postgresql/primary"][2] == {"password": "rotated-db-password-2"}
    with foundation_state(state_dir, binding=_binding_of(p04_cfg)) as final_fstate:
        final_bao = OpenbaoCustodyState.load(final_fstate)
        assert final_bao.value["rotations"]["kv:postgresql:primary"]["phase"] == "Active"


def test_direct_https_transport_verifies_tls_and_handles_json_and_pem_responses(tmp_path: Path) -> None:
    state_dir = tmp_path / "tls"
    state_dir.mkdir(mode=0o700)
    bundle, _, _ = issue_bootstrap_listener_bundle(state_dir, dns_names=["localhost"], ip_addresses=["127.0.0.1"])

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: object) -> None:
            _ = (format, args)

        def do_GET(self) -> None:
            if self.path == "/v1/sys/health":
                self.send_response(503)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(b'{"initialized": true, "sealed": true}')
            elif self.path == "/v1/pki_int/crl/pem":
                self.send_response(200)
                self.end_headers()
                self.wfile.write(b"-----BEGIN X509 CRL-----\nDATA\n-----END X509 CRL-----\n")
            else:
                self.send_response(204)
                self.end_headers()

        def do_POST(self) -> None:
            assert self.headers.get("X-Vault-Token") == "s.tok"
            length = int(self.headers.get("Content-Length", "0"))
            payload = json.loads(self.rfile.read(length))
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(json.dumps({"echo": payload["k"]}).encode())

    server = HTTPServer(("127.0.0.1", 0), Handler)
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    with tempfile.TemporaryDirectory() as cert_dir:
        cf = Path(cert_dir) / "c.pem"
        kf = Path(cert_dir) / "k.pem"
        cf.write_text(bundle["tls.crt"])
        kf.write_text(bundle["tls.key"])
        ctx.load_cert_chain(str(cf), str(kf))
    server.socket = ctx.wrap_socket(server.socket, server_side=True)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        transport = DirectHttpsTransport(timeout=5.0)
        ep = OpenbaoEndpoint(f"https://localhost:{port}", bundle["ca.crt"])
        r1 = transport.request(ep, "GET", "/v1/sys/health")
        assert r1.status == 503 and r1.data["sealed"] is True
        r2 = transport.request(ep, "GET", "/v1/pki_int/crl/pem")
        assert r2.status == 200 and "BEGIN X509 CRL" in r2.data["text"]
        r3 = transport.request(ep, "GET", "/v1/empty")
        assert r3.status == 204 and r3.data == {}
        r4 = transport.request(ep, "POST", "/v1/echo", token="s.tok", payload={"k": "v"})
        assert r4.status == 200 and r4.data == {"echo": "v"}

        with pytest.raises(DeploymentInputError, match="HTTPS endpoint"):
            transport.request(OpenbaoEndpoint("http://localhost", bundle["ca.crt"]), "GET", "/v1/sys/health")
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)


def test_pki_and_jwks_negative_validation_and_rsa_crl_verification(tmp_path: Path) -> None:
    from onprem_openbao_pki import (
        crl_contains_serial,
        format_serial_hyphen_hex,
        jwks_to_pem_pubkeys,
        validate_public_ca_bundle,
        verify_signed_intermediate,
    )

    assert format_serial_hyphen_hex(0x01AB) == "01-ab"
    with pytest.raises(DeploymentInputError, match="DNS SAN"):
        issue_bootstrap_listener_bundle(tmp_path, dns_names=[])
    with pytest.raises(DeploymentInputError, match="private key"):
        validate_public_ca_bundle("-----BEGIN PRIVATE KEY-----\ndata\n-----END PRIVATE KEY-----\n")
    with pytest.raises(DeploymentInputError, match="between one and sixteen"):
        jwks_to_pem_pubkeys({"keys": []})
    with pytest.raises(DeploymentInputError, match="key identifier"):
        jwks_to_pem_pubkeys({"keys": [{"kty": "EC", "kid": "", "crv": "P-256"}]})
    with pytest.raises(DeploymentInputError, match="usable signature"):
        jwks_to_pem_pubkeys({"keys": [{"kty": "EC", "kid": "enc-1", "use": "enc"}]})
    with pytest.raises(DeploymentInputError, match="unsupported or malformed"):
        jwks_to_pem_pubkeys({"keys": [{"kty": "EC", "kid": "bad-crv", "crv": "P-521", "x": "AA", "y": "AA"}]})

    rsa_ca_key = rsa.generate_private_key(public_exponent=65537, key_size=3072)
    now = datetime.now(UTC) - timedelta(minutes=5)
    subject = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "RSA Intermediate CA")])
    rsa_ca_cert = (
        x509.CertificateBuilder()
        .subject_name(subject)
        .issuer_name(subject)
        .public_key(rsa_ca_key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now)
        .not_valid_after(now + timedelta(days=30))
        .add_extension(x509.BasicConstraints(ca=True, path_length=0), critical=True)
        .sign(rsa_ca_key, hashes.SHA256())
    )
    rsa_crl = (
        x509.CertificateRevocationListBuilder()
        .issuer_name(subject)
        .last_update(now)
        .next_update(now + timedelta(days=7))
        .add_revoked_certificate(x509.RevokedCertificateBuilder().serial_number(0x1234).revocation_date(now).build())
        .sign(rsa_ca_key, hashes.SHA256())
    )
    rsa_ca_pem = rsa_ca_cert.public_bytes(serialization.Encoding.PEM).decode()
    rsa_crl_pem = rsa_crl.public_bytes(serialization.Encoding.PEM).decode()
    assert crl_contains_serial(rsa_crl_pem, "12:34", rsa_ca_pem) is True
    with pytest.raises(DeploymentInputError, match="malformed"):
        crl_contains_serial("not-a-crl", "12:34", rsa_ca_pem)
    _, _, other_root_pem = _make_ca("Unrelated Root")
    with pytest.raises(DeploymentInputError, match="signature verification failed"):
        crl_contains_serial(rsa_crl_pem, "12:34", other_root_pem)

    root_key, root_cert, _ = _make_ca("Root A")
    csr = (
        x509.CertificateSigningRequestBuilder()
        .subject_name(x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "Int A")]))
        .sign(ec.generate_private_key(ec.SECP256R1()), hashes.SHA256())
    )
    csr_pem = csr.public_bytes(serialization.Encoding.PEM).decode()
    signed_int, _ = _sign_intermediate_csr(csr_pem, root_key, root_cert)
    with pytest.raises(DeploymentInputError, match="offline root CA"):
        verify_signed_intermediate(signed_int, csr_pem, other_root_pem, min_remaining_hours=10)


def test_ssh_pod_https_transport_executes_real_relay_with_cluster_sni_and_pem_crl(tmp_path: Path) -> None:
    import subprocess

    from onprem_access import HostAccess
    from onprem_openbao_client import SshPodHttpsTransport
    from onprem_openbao_kube import peer_fqdn

    state_dir = tmp_path / "relay-tls"
    state_dir.mkdir(mode=0o700)
    cluster_fqdn = peer_fqdn(0)
    # Issue listener cert ONLY for cluster_fqdn (neither localhost nor 127.0.0.1 is in SANs!).
    bundle, _, _ = issue_bootstrap_listener_bundle(state_dir, dns_names=[cluster_fqdn], ip_addresses=[])

    class RelayHandler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: object) -> None:
            _ = (format, args)

        def do_GET(self) -> None:
            if self.path == "/v1/sys/health":
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(b'{"initialized": true, "sealed": false}')
            elif self.path == "/v1/pki_int/crl/pem":
                self.send_response(200)
                self.end_headers()
                self.wfile.write(b"-----BEGIN X509 CRL-----\nPEMDATA\n-----END X509 CRL-----\n")
            else:
                self.send_response(404)
                self.end_headers()

    server = HTTPServer(("127.0.0.1", 0), RelayHandler)
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    with tempfile.TemporaryDirectory() as cert_dir:
        cf = Path(cert_dir) / "c.pem"
        kf = Path(cert_dir) / "k.pem"
        cf.write_text(bundle["tls.crt"])
        kf.write_text(bundle["tls.key"])
        ctx.load_cert_chain(str(cf), str(kf))
    server.socket = ctx.wrap_socket(server.socket, server_side=True)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()

    seen_hosts: list[str] = []

    class LocalPythonSubprocessRunner:
        def run(self, argv, *, input_text=None, sensitive=False, timeout=None, check=True):
            _ = (sensitive, timeout, check)
            seen_hosts.append(argv[3])
            remote_argv = shlex.split(argv[-1])
            assert remote_argv[:2] == ["sudo", "-n"]
            proc = subprocess.run(remote_argv[2:], input=input_text, text=True, capture_output=True, check=False)
            return ProcessResult(proc.returncode, proc.stdout, proc.stderr)

    runner = LocalPythonSubprocessRunner()
    primary = HostAccess(runner, tmp_path / "ssh-cfg", "platform-1")  # type: ignore[arg-type]
    secondary = HostAccess(runner, tmp_path / "ssh-cfg", "platform-2")  # type: ignore[arg-type]
    transport = SshPodHttpsTransport(primary, host_access={"platform-1": primary, "platform-2": secondary})

    try:
        ep = OpenbaoEndpoint(
            url=f"https://{cluster_fqdn}:{port}",
            ca_pem=bundle["ca.crt"],
            connect_address="127.0.0.1",
            host_name="platform-2",
        )
        json_resp = transport.request(ep, "GET", "/v1/sys/health")
        assert json_resp.status == 200 and json_resp.data == {"initialized": True, "sealed": False}
        assert seen_hosts == ["platform-2"]

        pem_resp = transport.request(ep, "GET", "/v1/pki_int/crl/pem")
        assert pem_resp.status == 200 and "BEGIN X509 CRL" in str(pem_resp.data.get("text"))

        # Wrong cluster hostname fails TLS X.509 hostname verification even over 127.0.0.1!
        wrong_host_ep = OpenbaoEndpoint(
            url=f"https://wrong-name.bigrae-openbao.svc.cluster.local:{port}",
            ca_pem=bundle["ca.crt"],
            connect_address="127.0.0.1",
            host_name="platform-2",
        )
        with pytest.raises(DeploymentInputError, match="TLS verification failed"):
            transport.request(wrong_host_ep, "GET", "/v1/sys/health")
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)


def test_interrupted_initial_bootstrap_revokes_initial_root_token_on_exception(tmp_path: Path) -> None:
    from installation.settings_onprem import OnpremSettings

    from onprem_openbao import bootstrap_openbao_service
    from onprem_openbao_client import OpenbaoClient
    from onprem_openbao_kube import peer_fqdn

    settings = OnpremSettings.model_validate(_openbao_root_dict()["settings"])
    root_key, root_cert, root_pem = _make_ca("Interrupted Offline Root")
    sim = _FakeOpenbaoCluster(root_key, root_cert)
    client = OpenbaoClient(sim)
    endpoints = [OpenbaoEndpoint(url=f"https://{peer_fqdn(i)}:8200", ca_pem=root_pem) for i in range(3)]
    issuer = "https://192.0.2.17:6443"

    state_dir = tmp_path / "state"
    custody_dirs = [tmp_path / f"share-{i}" for i in range(3)]
    for d in custody_dirs:
        d.mkdir(mode=0o700)

    def failing_mint_jwt(ns: str, sa: str, aud: str) -> str:
        _ = (ns, sa, aud)
        raise DeploymentInputError("simulated failure before normal root revocation")

    with foundation_state(state_dir, binding="e" * 64) as fstate:
        bao_state = OpenbaoCustodyState.load(fstate)
        with pytest.raises(DeploymentInputError, match="simulated failure"):
            bootstrap_openbao_service(
                endpoints=endpoints,
                client=client,
                bao_state=bao_state,
                state_root=state_dir,
                settings=settings,
                deployment_name="synthetic",
                issuer=issuer,
                jwks_payload=_sample_jwks(),
                mint_jwt=failing_mint_jwt,
                share_custody_dirs=custody_dirs,
                root_ca_pem=root_pem,
            )
        # Initial root token was immediately revoked by finally: block and cannot be reused (security-F2)!
        assert not sim.active_roots
        assert "s.root-initial-sentinel" in sim.revoked_tokens
        assert bao_state.value["root_token_revoked"] is False


def _start_fake_tls_openbao_member(
    ordinal: int,
    cert_pem: str,
    key_pem: str,
    member_sealed: list[bool],
    shares: list[str],
) -> tuple[HTTPServer, int]:
    class MemberHandler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: object) -> None:
            _ = (format, args)

        def _write_json(self, code: int, payload_obj: dict[str, object]) -> None:
            encoded = json.dumps(payload_obj).encode()
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(encoded)))
            self.send_header("Connection", "close")
            self.end_headers()
            self.wfile.write(encoded)

        def do_GET(self) -> None:
            sealed = member_sealed[ordinal]
            code = 503 if sealed else 200
            self._write_json(code, {"initialized": True, "sealed": sealed, "standby": ordinal != 0})

        def do_PUT(self) -> None:
            length = int(self.headers.get("Content-Length", "0"))
            payload = json.loads(self.rfile.read(length))
            if payload.get("key") in shares:
                member_sealed[ordinal] = False
            self._write_json(200, {"sealed": member_sealed[ordinal]})

    srv = ThreadingHTTPServer(("127.0.0.1", 0), MemberHandler)
    srv.daemon_threads = True
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    with tempfile.TemporaryDirectory() as td:
        cf = Path(td) / "c.pem"
        kf = Path(td) / "k.pem"
        cf.write_text(cert_pem)
        kf.write_text(key_pem)
        ctx.load_cert_chain(str(cf), str(kf))
    srv.socket = ctx.wrap_socket(srv.socket, server_side=True)
    port = srv.server_address[1]
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv, port


class _ExpiredTlsRenewalRunner:
    def __init__(
        self,
        *,
        servers: list[HTTPServer],
        ports: list[int],
        member_sealed: list[bool],
        active_secret: dict[str, str],
        shares: list[str],
    ) -> None:
        self.servers = servers
        self.ports = ports
        self.member_sealed = member_sealed
        self.active_secret = active_secret
        self.shares = shares

    def run(self, argv, *, input_text=None, sensitive=False, timeout=None, check=True):
        import subprocess

        from onprem_openbao_kube import peer_fqdn

        _ = (sensitive, timeout, check)
        remote = argv[-1]
        if "python3 -c" in remote and input_text:
            req = json.loads(input_text)
            for idx in range(3):
                req["url"] = req["url"].replace(f"{peer_fqdn(idx)}:8200", f"{peer_fqdn(idx)}:{self.ports[idx]}")
            remote_argv = shlex.split(remote)[2:]
            proc = subprocess.run(remote_argv, input=json.dumps(req), text=True, capture_output=True, check=False)
            return ProcessResult(proc.returncode, proc.stdout, proc.stderr)
        if "get pods -n bigrae-openbao" in remote:
            pods = {
                "items": [
                    {
                        "metadata": {"name": f"openbao-{i}"},
                        "spec": {"nodeName": f"platform-{i + 1}"},
                        "status": {
                            "phase": "Running",
                            "podIP": "127.0.0.1",
                            "conditions": [{"type": "Ready", "status": "False" if self.member_sealed[i] else "True"}],
                        },
                    }
                    for i in range(3)
                ]
            }
            return ProcessResult(0, json.dumps(pods), "")
        if "apply -f -" in remote and input_text:
            obj = json.loads(input_text)["items"][0]
            for key_name in ("tls.crt", "tls.key", "ca.crt"):
                self.active_secret[key_name] = base64.b64decode(obj["data"][key_name]).decode()
            return ProcessResult(0, "applied\n", "")
        if "delete pod openbao-" in remote:
            parts = shlex.split(remote)
            ord_idx = int(parts[parts.index("pod") + 1].split("-")[1])
            self.servers[ord_idx].shutdown()
            self.servers[ord_idx].server_close()
            self.member_sealed[ord_idx] = True
            new_srv, new_port = _start_fake_tls_openbao_member(
                ord_idx,
                self.active_secret["tls.crt"],
                self.active_secret["tls.key"],
                self.member_sealed,
                self.shares,
            )
            self.servers[ord_idx] = new_srv
            self.ports[ord_idx] = new_port
            return ProcessResult(0, "deleted\n", "")
        return ProcessResult(0, "ok\n", "")


def test_renew_cluster_listener_tls_recovers_real_https_servers_from_expired_certificate(tmp_path: Path) -> None:
    from cryptography.x509.oid import ExtendedKeyUsageOID
    from installation.onprem_inventory import PlatformHost

    from onprem_access import HostAccess
    from onprem_openbao import _renew_cluster_listener_tls, capture_shamir_shares
    from onprem_openbao_client import OpenbaoClient, SshPodHttpsTransport
    from onprem_openbao_kube import listener_dns_names, peer_fqdn
    from onprem_openbao_pki import ensure_bootstrap_listener_ca

    state_dir = tmp_path / "state"
    state_dir.mkdir(mode=0o700)
    _, _, root_pem = _make_ca("Expired Renewal Root")
    ca_key, ca_cert, ca_pem, _ = ensure_bootstrap_listener_ca(state_dir)

    expired_key = ec.generate_private_key(ec.SECP256R1())
    past_start = datetime.now(UTC) - timedelta(days=10)
    past_end = datetime.now(UTC) - timedelta(days=1)
    sans: list[x509.GeneralName] = [x509.DNSName(name) for name in listener_dns_names()]
    expired_cert = (
        x509.CertificateBuilder()
        .subject_name(x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, peer_fqdn(0))]))
        .issuer_name(ca_cert.subject)
        .public_key(expired_key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(past_start)
        .not_valid_after(past_end)
        .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
        .add_extension(x509.SubjectAlternativeName(sans), critical=False)
        .add_extension(x509.ExtendedKeyUsage([ExtendedKeyUsageOID.SERVER_AUTH]), critical=False)
        .sign(ca_key, hashes.SHA256())
    )
    active_secret = {
        "tls.crt": expired_cert.public_bytes(serialization.Encoding.PEM).decode(),
        "tls.key": expired_key.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        ).decode(),
        "ca.crt": ca_pem,
    }

    shares = ["exp-share-1", "exp-share-2", "exp-share-3"]
    member_sealed = [False, False, False]
    servers: list[HTTPServer] = []
    ports: list[int] = []
    for idx in range(3):
        srv, port = _start_fake_tls_openbao_member(
            idx, active_secret["tls.crt"], active_secret["tls.key"], member_sealed, shares
        )
        servers.append(srv)
        ports.append(port)

    hosts = [
        PlatformHost(
            name=f"platform-{i + 1}",
            hardware_id=f"synthetic-platform-{i + 1}",
            management_address=f"192.0.2.{11 + i}",  # type: ignore[arg-type]
            platform_address=f"192.0.2.{18 + i}",  # type: ignore[arg-type]
            platform_interface="enp2s0",
            boot_disk_serial=f"platform-{i + 1}-boot",
            data_disk_serial=f"platform-{i + 1}-data",
            ssh_host_key_sha256="SHA256:" + "A" * 43,
        )
        for i in range(3)
    ]
    runner = _ExpiredTlsRenewalRunner(
        servers=servers,
        ports=ports,
        member_sealed=member_sealed,
        active_secret=active_secret,
        shares=shares,
    )
    access = {h.name: HostAccess(runner, tmp_path / "ssh-cfg", h.name) for h in hosts}  # type: ignore[arg-type]
    primary = access["platform-1"]

    custody_dirs = tuple(tmp_path / f"exp-custody-{i}" for i in range(3))
    for d in custody_dirs:
        d.mkdir(mode=0o700)

    try:
        # Confirm direct TLS health probe against the currently running EXPIRED certificate fails closed!
        probe_client = OpenbaoClient(SshPodHttpsTransport(primary, host_access=access))
        with pytest.raises(DeploymentInputError, match="TLS verification failed"):
            probe_client.health(
                OpenbaoEndpoint(
                    url=f"https://{peer_fqdn(0)}:8200",
                    ca_pem=ca_pem,
                    connect_address="127.0.0.1",
                    host_name="platform-1",
                )
            )

        with foundation_state(state_dir, binding="d" * 64) as fstate:
            digests = capture_shamir_shares(
                shares,
                custody_dirs,
                forbidden=(state_dir,),
                installation_id=fstate.installation_id,
            )
            bao_state = OpenbaoCustodyState.load(fstate)
            bao_state.record_initialized(share_sha256s=digests, cluster_id="exp-cluster")

            # Live Ready Pods with expired TLS cert STILL refuse share-free renewal before deleting any Pod!
            with pytest.raises(DeploymentInputError, match="Shamir unseal shares"):
                _renew_cluster_listener_tls(
                    primary,
                    access,
                    hosts,
                    OpenbaoRunOptions(
                        inputs=tmp_path,
                        release=tmp_path,
                        state_root=state_dir,
                        mode="renew-listener-tls",
                    ),
                    bao_state,
                    root_pem,
                )

            # With Shamir shares, _renew_cluster_listener_tls replaces the expired cert and unseals all 3 members!
            share_files = (custody_dirs[0] / SHARE_FILENAME, custody_dirs[1] / SHARE_FILENAME)
            _renew_cluster_listener_tls(
                primary,
                access,
                hosts,
                OpenbaoRunOptions(
                    inputs=tmp_path,
                    release=tmp_path,
                    state_root=state_dir,
                    mode="renew-listener-tls",
                    unseal_share_files=share_files,
                ),
                bao_state,
                root_pem,
            )
            assert member_sealed == [False, False, False]
            post_health = probe_client.health(
                OpenbaoEndpoint(
                    url=f"https://{peer_fqdn(0)}:8200",
                    ca_pem=active_secret["ca.crt"],
                    connect_address="127.0.0.1",
                    host_name="platform-1",
                )
            )
            assert post_health["sealed"] is False
    finally:
        for srv in servers:
            srv.shutdown()
            srv.server_close()


def test_ambiguous_kv_cas_commit_reconciles_without_evicting_active_version(tmp_path: Path) -> None:
    """Lock core-F1: a server-committed KV CAS write that fails before Published checkpoint reuses the candidate."""
    from installation.settings_onprem import OnpremSettings

    from onprem_openbao import bootstrap_openbao_service, rotate_kv_secret_with_overlap
    from onprem_openbao_client import FOUNDATION_OPERATOR_ROLE, OpenbaoClient
    from onprem_openbao_kube import peer_fqdn

    root_key, root_cert, root_pem = _make_ca("Ambiguous KV Root")
    sim = _FakeOpenbaoCluster(root_key, root_cert)
    state_dir = tmp_path / "state"
    custody_dirs = tuple(tmp_path / f"custody-{i}" for i in range(3))
    for d in custody_dirs:
        d.mkdir(mode=0o700)
    settings = OnpremSettings.model_validate(_openbao_root_dict()["settings"])
    client = OpenbaoClient(sim)
    endpoints = [OpenbaoEndpoint(url=f"https://{peer_fqdn(i)}:8200", ca_pem=root_pem) for i in range(3)]

    with foundation_state(state_dir, binding="e" * 64) as fstate:
        bao_state = OpenbaoCustodyState.load(fstate)
        bootstrap_openbao_service(
            endpoints=endpoints,
            client=client,
            bao_state=bao_state,
            state_root=state_dir,
            settings=settings,
            deployment_name="synthetic",
            issuer="https://192.0.2.17:6443",
            jwks_payload=_sample_jwks(),
            mint_jwt=lambda ns, sa, aud: json.dumps(
                {"iss": "https://192.0.2.17:6443", "sub": f"system:serviceaccount:{ns}:{sa}", "aud": aud}
            ),
            share_custody_dirs=custody_dirs,
            root_ca_pem=root_pem,
        )
        ep = endpoints[0]
        assert settings.openbao is not None
        op_jwt = json.dumps(
            {
                "iss": "https://192.0.2.17:6443",
                "sub": "system:serviceaccount:bigrae-openbao:openbao-foundation-admin",
                "aud": settings.openbao.jwt_audience,
            }
        )
        op_token, _, _ = client.login_jwt(ep, role=FOUNDATION_OPERATOR_ROLE, jwt=op_jwt)

        v1 = rotate_kv_secret_with_overlap(
            endpoint=ep,
            client=client,
            operator_token=op_token,
            bao_state=bao_state,
            deployment_name="synthetic",
            duty="postgresql",
            name="app",
            new_secret_data={"password": "v1-active-password"},
            verify_consumer_adoption=lambda ver: ver == 1,
        )
        assert v1 == 1

        real_write = client.write_kv_cas

        def write_then_drop_response(*args: object, **kwargs: object) -> int:
            real_write(*args, **kwargs)  # type: ignore[arg-type]
            raise RuntimeError("simulated lost response after OpenBao committed v2")

        client.write_kv_cas = write_then_drop_response  # type: ignore[method-assign]
        with pytest.raises(RuntimeError, match="simulated lost response"):
            rotate_kv_secret_with_overlap(
                endpoint=ep,
                client=client,
                operator_token=op_token,
                bao_state=bao_state,
                deployment_name="synthetic",
                duty="postgresql",
                name="app",
                new_secret_data={"password": "v2-candidate-password"},
                verify_consumer_adoption=lambda ver: True,
            )
        client.write_kv_cas = real_write  # type: ignore[method-assign]

        # Pre-write Publishing checkpoint was recorded before the remote write.
        assert bao_state.value["rotations"]["kv:postgresql:app"]["phase"] == "Publishing"
        assert bao_state.value["rotations"]["kv:postgresql:app"]["previous_id"] == 1
        assert bao_state.value["rotations"]["kv:postgresql:app"]["candidate_id"] == 2

        # Attempting a different replacement payload during ambiguous Publishing is refused without writing v3.
        with pytest.raises(DeploymentInputError, match="pending KV v2 rotation"):
            rotate_kv_secret_with_overlap(
                endpoint=ep,
                client=client,
                operator_token=op_token,
                bao_state=bao_state,
                deployment_name="synthetic",
                duty="postgresql",
                name="app",
                new_secret_data={"password": "v3-divergent-password"},
                verify_consumer_adoption=lambda ver: True,
            )
        assert client.current_kv_version(ep, op_token, deployment_name="synthetic", duty="postgresql", name="app") == 2

        # Retrying with the same v2 payload reconciles candidate 2 without writing v3; failed adoption holds v1 intact!
        with pytest.raises(DeploymentInputError, match="did not adopt"):
            rotate_kv_secret_with_overlap(
                endpoint=ep,
                client=client,
                operator_token=op_token,
                bao_state=bao_state,
                deployment_name="synthetic",
                duty="postgresql",
                name="app",
                new_secret_data={"password": "v2-candidate-password"},
                verify_consumer_adoption=lambda ver: False,
            )
        assert client.current_kv_version(ep, op_token, deployment_name="synthetic", duty="postgresql", name="app") == 2
        v1_data, _ = client.read_kv(ep, op_token, deployment_name="synthetic", duty="postgresql", name="app", version=1)
        assert v1_data == {"password": "v1-active-password"}

        # Once consumer adopts v2, v2 transitions to Active and v1 is destroyed.
        adopted = rotate_kv_secret_with_overlap(
            endpoint=ep,
            client=client,
            operator_token=op_token,
            bao_state=bao_state,
            deployment_name="synthetic",
            duty="postgresql",
            name="app",
            new_secret_data={"password": "v2-candidate-password"},
            verify_consumer_adoption=lambda ver: ver == 2,
        )
        assert adopted == 2


def test_preimport_checkout_gate_and_verified_launcher_block_untracked_stdlib_shadowing(tmp_path: Path) -> None:
    """Lock security-F1: untracked scripts/bootstrap/json.py and caller BIGRAE_SOURCE_REVISION never execute or pass."""
    import os
    import shutil
    import subprocess
    import sys

    repo_src = Path(__file__).resolve().parents[3]
    fake_repo = tmp_path / "checkout"
    (fake_repo / "scripts/bootstrap").mkdir(parents=True)
    shutil.copy2(repo_src / "scripts/bootstrap/deploy.py", fake_repo / "scripts/bootstrap/deploy.py")
    shutil.copy2(repo_src / "scripts/bootstrap/verified-deploy.sh", fake_repo / "scripts/bootstrap/verified-deploy.sh")
    # Put a sentinel sibling module so we prove sibling repository modules are NEVER imported on a dirty tree.
    marker = tmp_path / "executed.marker"
    (fake_repo / "scripts/bootstrap/aws_rollout.py").write_text(
        f"from pathlib import Path\nPath({str(marker)!r}).write_text('sibling-imported')\n",
        encoding="utf-8",
    )

    git = ["git", "-C", str(fake_repo), "-c", "user.name=t", "-c", "user.email=t@example.invalid"]
    subprocess.run([*git[:3], "init", "-q"], check=True)
    subprocess.run(
        [
            *git,
            "add",
            "scripts/bootstrap/deploy.py",
            "scripts/bootstrap/verified-deploy.sh",
            "scripts/bootstrap/aws_rollout.py",
        ],
        check=True,
    )
    subprocess.run([*git, "commit", "-q", "-m", "release", "--no-gpg-sign"], check=True)
    head = subprocess.run([*git[:3], "rev-parse", "HEAD"], check=True, capture_output=True, text=True).stdout.strip()

    release_dir = tmp_path / "release"
    release_dir.mkdir()
    (release_dir / "onprem-release.json").write_text(json.dumps({"source_revision": head}), encoding="utf-8")

    # Add untracked scripts/bootstrap/json.py attempting to hijack `import json` in deploy.py!
    (fake_repo / "scripts/bootstrap/json.py").write_text(
        f"from pathlib import Path\nPath({str(marker)!r}).write_text('stdlib-hijacked')\nraise SystemExit(99)\n",
        encoding="utf-8",
    )

    clean_env = {k: v for k, v in os.environ.items() if k not in ("PYTHONPATH", "BIGRAE_SOURCE_REVISION")}
    direct = subprocess.run(
        [
            sys.executable,
            str(fake_repo / "scripts/bootstrap/deploy.py"),
            "onprem-openbao",
            "--release",
            str(release_dir),
        ],
        env=clean_env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert direct.returncode == 1
    assert not marker.exists(), f"Untracked module executed before gate: {marker.read_text()}"
    assert "untracked" in direct.stderr or "local changes" in direct.stderr

    launcher = subprocess.run(
        [
            str(repo_src / "scripts/bootstrap/verified-deploy.sh"),
            "--repo",
            str(fake_repo),
            "onprem-openbao",
            "--release",
            str(release_dir),
        ],
        env={**clean_env, "BIGRAE_PYTHON": sys.executable},
        capture_output=True,
        text=True,
        check=False,
    )
    assert launcher.returncode == 1
    assert not marker.exists()

    # Even after removing untracked json.py, caller-set BIGRAE_SOURCE_REVISION on a Git checkout is refused!
    (fake_repo / "scripts/bootstrap/json.py").unlink()
    spoof_env = {**clean_env, "BIGRAE_SOURCE_REVISION": head, "BIGRAE_PYTHON": sys.executable}
    spoof_direct = subprocess.run(
        [
            sys.executable,
            str(fake_repo / "scripts/bootstrap/deploy.py"),
            "onprem-openbao",
            "--release",
            str(release_dir),
        ],
        env=spoof_env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert spoof_direct.returncode == 1
    assert not marker.exists()

    spoof_launcher = subprocess.run(
        [
            str(repo_src / "scripts/bootstrap/verified-deploy.sh"),
            "--repo",
            str(fake_repo),
            "onprem-openbao",
            "--release",
            str(release_dir),
        ],
        env=spoof_env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert spoof_launcher.returncode == 1
    assert not marker.exists()


def test_deploy_preimport_helpers_cover_sealed_and_git_branches(
    tmp_path: Path, request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Exercise deploy.py pre-import helpers in-process for coverage and branch parity."""
    import deploy

    rev = "a" * 40
    assert (
        deploy._preimport_unsafe_ignored(
            ["", "scripts/bootstrap/.venv/lib/x.py", "scripts/bootstrap/__pycache__/a.pyc"]
        )
        is False
    )
    assert deploy._preimport_unsafe_ignored(["scripts/bootstrap/rogue.pyc"]) is True
    assert deploy._preimport_unsafe_ignored(["scripts/bootstrap/rogue.py"]) is True

    rel_dir = tmp_path / "rel"
    rel_dir.mkdir()
    (rel_dir / "onprem-release.json").write_text(json.dumps({"source_revision": rev}), encoding="utf-8")
    assert deploy._preimport_manifest_revision("onprem-openbao", [f"--release={rel_dir}"]) == rev
    gcp_manifest = tmp_path / "gcp-rel.json"
    gcp_manifest.write_text(json.dumps({"source_revision": rev}), encoding="utf-8")
    monkeypatch.setenv("BIGRAE_RELEASE_MANIFEST", str(gcp_manifest))
    assert deploy._preimport_manifest_revision("gcp-deploy", ["gcp-deploy"]) == rev

    sealed = tmp_path / "sealed"
    sealed.mkdir()
    sealed_manifest = sealed / "release.json"
    sealed_manifest.write_text(json.dumps({"source_revision": rev}), encoding="utf-8")
    sealed_manifest.chmod(0o444)
    sealed.chmod(0o555)
    request.addfinalizer(lambda: (sealed.chmod(0o755), sealed_manifest.chmod(0o644)))

    monkeypatch.delenv("PYTHONPATH", raising=False)
    monkeypatch.setenv("BIGRAE_SOURCE_REVISION", rev)
    deploy._verify_checkout_before_repo_imports(["gcp-deploy", "--release-manifest", str(gcp_manifest)], sealed)
    deploy._verify_checkout_before_repo_imports(["gcp-deploy", "--help"], sealed)

    other_manifest = tmp_path / "other.json"
    other_manifest.write_text(json.dumps({"source_revision": "b" * 40}), encoding="utf-8")
    with pytest.raises(SystemExit):
        deploy._verify_checkout_before_repo_imports(["gcp-deploy", "--release-manifest", str(other_manifest)], sealed)
    monkeypatch.setenv("PYTHONPATH", str(tmp_path / "untrusted"))
    with pytest.raises(SystemExit):
        deploy._verify_checkout_before_repo_imports(["onprem-openbao"], sealed)
