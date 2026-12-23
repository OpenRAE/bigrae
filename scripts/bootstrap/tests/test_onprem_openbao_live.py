"""Live three-node OpenBao Raft integration tests exercising real sealed recovery, JWT, PKI, and overlap rotation."""

from __future__ import annotations

import base64
import json
import os
import shutil
import socket
import subprocess
import time
from collections.abc import Callable, Sequence
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path

import pytest
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec, utils
from installation.settings_onprem import OnpremSettings

from gcp_inputs import DeploymentInputError
from onprem_keycloak import SecretStore, secret_location
from onprem_openbao import (
    SHARE_FILENAME,
    _wait_for_active_leader,
    activate_signed_intermediate,
    bootstrap_openbao_service,
    load_unseal_shares,
    rotate_certificate_with_overlap,
    rotate_kv_secret_with_overlap,
)
from onprem_openbao_client import (
    FOUNDATION_OPERATOR_ROLE,
    DirectHttpsTransport,
    OpenbaoClient,
    OpenbaoEndpoint,
)
from onprem_openbao_pki import crl_contains_serial, issue_bootstrap_listener_bundle, probe_tls_handshake
from onprem_state import OpenbaoCustodyState, foundation_state
from tests.test_onprem_openbao import _local_tls_server, _make_ca, _sign_intermediate_csr
from tests.test_onprem_openbao_kube import _openbao_root_dict

pytestmark = pytest.mark.integration


def _require_bao_binary() -> str:
    binary = shutil.which("bao")
    if binary:
        return binary
    if os.environ.get("CI") == "true":
        pytest.fail("OpenBao binary (bao) must be installed in CI for live Raft integration tests")
    pytest.skip("requires OpenBao (bao) binary on PATH")


def _reserve_ports(count: int) -> list[int]:
    sockets = []
    ports = []
    try:
        for _ in range(count):
            sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            sock.bind(("127.0.0.1", 0))
            sockets.append(sock)
            ports.append(sock.getsockname()[1])
    finally:
        for sock in sockets:
            sock.close()
    return ports


def _b64url(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _ec_jwk(key: ec.EllipticCurvePrivateKey, kid: str) -> dict[str, str]:
    numbers = key.public_key().public_numbers()
    return {
        "kty": "EC",
        "kid": kid,
        "crv": "P-256",
        "alg": "ES256",
        "use": "sig",
        "x": _b64url(numbers.x.to_bytes(32, "big")),
        "y": _b64url(numbers.y.to_bytes(32, "big")),
    }


def _sign_es256_jwt(
    key: ec.EllipticCurvePrivateKey,
    kid: str,
    claims: dict[str, object],
) -> str:
    header = {"alg": "ES256", "typ": "JWT", "kid": kid}
    encoded_header = _b64url(json.dumps(header, separators=(",", ":")).encode())
    encoded_claims = _b64url(json.dumps(claims, separators=(",", ":")).encode())
    signing_input = f"{encoded_header}.{encoded_claims}"
    der_sig = key.sign(signing_input.encode("ascii"), ec.ECDSA(hashes.SHA256()))
    r_int, s_int = utils.decode_dss_signature(der_sig)
    raw_sig = r_int.to_bytes(32, "big") + s_int.to_bytes(32, "big")
    return f"{signing_input}.{_b64url(raw_sig)}"


class _LiveRaftCluster:
    """Manage three real local OpenBao Raft server processes over verified TLS."""

    def __init__(self, bao_bin: str, base_dir: Path, ports: Sequence[int]) -> None:
        self.bao_bin = bao_bin
        self.base_dir = base_dir
        self.api_ports = [ports[0], ports[2], ports[4]]
        self.cluster_ports = [ports[1], ports[3], ports[5]]
        self.tls_dir = base_dir / "tls"
        self.tls_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
        self.procs: list[subprocess.Popen[bytes]] = []
        self.ca_pem = ""

    def write_tls_and_configs(self, tls_bundle: dict[str, str], audit_dir: Path) -> None:
        self.ca_pem = tls_bundle["ca.crt"]
        (self.tls_dir / "tls.crt").write_text(tls_bundle["tls.crt"])
        (self.tls_dir / "tls.key").write_text(tls_bundle["tls.key"])
        (self.tls_dir / "ca.crt").write_text(tls_bundle["ca.crt"])
        for ordinal in range(3):
            data_dir = self.base_dir / f"raft-{ordinal}"
            data_dir.mkdir(mode=0o700, exist_ok=True)
            audit_log_path = str(audit_dir / "audit.log")
            cfg = {
                "ui": False,
                "api_addr": f"https://localhost:{self.api_ports[ordinal]}",
                "cluster_addr": f"https://localhost:{self.cluster_ports[ordinal]}",
                "audit": [
                    {
                        "file": {
                            "file": {
                                "description": "Local hashed file audit device.",
                                "options": {
                                    "file_path": audit_log_path,
                                    "hmac_accessor": "true",
                                    "log_raw": "false",
                                    "mode": "0600",
                                },
                            }
                        }
                    }
                ],
                "listener": [
                    {
                        "tcp": {
                            "address": f"127.0.0.1:{self.api_ports[ordinal]}",
                            "cluster_address": f"127.0.0.1:{self.cluster_ports[ordinal]}",
                            "tls_disable": False,
                            "tls_min_version": "tls13",
                            "tls_cert_file": str(self.tls_dir / "tls.crt"),
                            "tls_key_file": str(self.tls_dir / "tls.key"),
                            "tls_client_ca_file": str(self.tls_dir / "ca.crt"),
                            "disable_unauthed_generate_root_endpoints": "false",
                        }
                    }
                ],
                "storage": {
                    "raft": {
                        "path": str(data_dir),
                        "node_id": f"openbao-{ordinal}",
                    }
                },
            }
            (self.base_dir / f"config-{ordinal}.json").write_text(json.dumps(cfg))

    @property
    def endpoints(self) -> list[OpenbaoEndpoint]:
        return [OpenbaoEndpoint(f"https://localhost:{port}", self.ca_pem) for port in self.api_ports]

    def start(self, client: OpenbaoClient) -> None:
        assert not self.procs
        for ordinal in range(3):
            log_handle = (self.base_dir / f"bao-{ordinal}.log").open("ab")
            proc = subprocess.Popen(
                [self.bao_bin, "server", f"-config={self.base_dir / f'config-{ordinal}.json'}"],
                stdout=log_handle,
                stderr=subprocess.STDOUT,
                env={
                    "PATH": os.environ.get("PATH", ""),
                    "HOME": str(self.base_dir),
                    "BAO_DISABLE_TOKEN_HELPER": "true",
                },
            )
            log_handle.close()
            self.procs.append(proc)
        for ep in self.endpoints:
            for _ in range(80):
                try:
                    client.health(ep)
                    break
                except DeploymentInputError:
                    time.sleep(0.15)
            else:
                self.stop()
                pytest.fail(f"OpenBao server at {ep.url} did not become reachable over TLS")

    def stop(self) -> None:
        for proc in self.procs:
            if proc.poll() is None:
                proc.terminate()
        for proc in self.procs:
            try:
                proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait(timeout=5)
        self.procs.clear()


def _verify_identity_credentials(store: SecretStore, login: Callable[[str], str]) -> None:
    """Publish, resume, overlap, and retire client credentials that only their consumer can read."""
    old, new = ({"client_id": f"gateway-{n}", "client_secret": f"synthetic-{n}"} for n in (1, 2))
    assert store.publish("service-gateway", old, expected_version=0) == 1
    # A lost response resumes the identical write; another value is refused.
    assert store.publish("service-gateway", old, expected_version=0) == 1
    with pytest.raises(DeploymentInputError):
        store.publish("service-gateway", new, expected_version=0)
    assert store.publish("service-gateway", new, expected_version=1) == 2
    assert store.read("service-gateway", 1)["client_secret"] == "synthetic-1"
    assert store.read("service-gateway", 2)["client_secret"] == "synthetic-2"
    assert store.publish("browser", {"client_id": "browser-1", "client_secret": "synthetic"}, expected_version=0) == 1

    def read(consumer: str, duty: str, version: int) -> str:
        reader = replace(store, token=login(consumer))
        kv_duty, name = secret_location(duty)
        target = {"deployment_name": "synthetic", "duty": kv_duty, "name": name}
        return reader.client.read_kv(reader.endpoint, reader.token, **target, version=version)[0]["client_id"]

    assert read("identity-service-gateway", "service-gateway", 1) == "gateway-1"
    assert read("identity-service-gateway", "service-gateway", 2) == "gateway-2"
    assert read("identity-application", "browser", 1) == "browser-1"
    for consumer, duty in (("identity-service-gateway", "browser"), ("identity-application", "service-gateway")):
        with pytest.raises(DeploymentInputError):
            read(consumer, duty, 1)
    store.destroy("service-gateway", 1)
    with pytest.raises(DeploymentInputError):
        read("identity-service-gateway", "service-gateway", 1)
    assert read("identity-service-gateway", "service-gateway", 2) == "gateway-2"


def test_live_three_node_openbao_raft_sealed_recovery_jwt_denials_root_revocation_and_pki_overlap(
    tmp_path: Path,
) -> None:
    bao_bin = _require_bao_binary()
    raw_cfg = _openbao_root_dict()
    raw_cfg["settings"]["openbao"]["token_ttl_seconds"] = 60  # type: ignore[index]
    raw_cfg["settings"]["openbao"]["token_max_ttl_seconds"] = 120  # type: ignore[index]
    raw_cfg["settings"]["openbao"]["kv_max_versions"] = 2  # type: ignore[index]
    raw_cfg["settings"]["openbao"]["jwt_roles"].append(  # type: ignore[index]
        {
            "name": "messaging-runtime",
            "namespace": "shifter-platform",
            "service_account": "rabbitmq-server",
            "kv_read_duties": ["rabbitmq"],
            "pki_issue_roles": [],
        }
    )
    raw_cfg["settings"]["openbao"]["jwt_roles"].extend(  # type: ignore[index]
        {
            "name": name,
            "namespace": "shifter-platform",
            "service_account": name,
            "kv_read_duties": [name],
            "pki_issue_roles": [],
        }
        for name in ("identity-application", "identity-service-gateway")
    )
    settings = OnpremSettings.model_validate(raw_cfg["settings"])
    assert settings.openbao is not None

    state_dir = tmp_path / "state"
    state_dir.mkdir(mode=0o700)
    custody_dirs = [tmp_path / f"custodian-{i}" for i in range(3)]
    for directory in custody_dirs:
        directory.mkdir(mode=0o700)
    audit_dir = tmp_path / "audit"
    audit_dir.mkdir(mode=0o700)
    audit_log = audit_dir / "audit.log"

    root_key, root_cert, root_pem = _make_ca("Synthetic Offline Root CA")
    jwks_key_1 = ec.generate_private_key(ec.SECP256R1())
    jwks_key_2 = ec.generate_private_key(ec.SECP256R1())
    issuer = "https://192.0.2.17:6443"

    def make_jwt(
        ns: str,
        sa: str,
        aud: str,
        *,
        signing_key: ec.EllipticCurvePrivateKey = jwks_key_1,
        kid: str = "rke2-k1",
        iss: str = issuer,
        exp_offset_seconds: int = 300,
        nbf_offset_seconds: int = -5,
    ) -> str:
        now_ts = int(datetime.now(UTC).timestamp())
        return _sign_es256_jwt(
            signing_key,
            kid,
            {
                "iss": iss,
                "sub": f"system:serviceaccount:{ns}:{sa}",
                "aud": [aud],
                "iat": now_ts,
                "nbf": now_ts + nbf_offset_seconds,
                "exp": now_ts + exp_offset_seconds,
            },
        )

    tls_bundle_1, _, _ = issue_bootstrap_listener_bundle(
        state_dir,
        dns_names=["localhost"],
        ip_addresses=["127.0.0.1"],
    )
    cluster = _LiveRaftCluster(bao_bin, tmp_path / "live", _reserve_ports(6))
    cluster.write_tls_and_configs(tls_bundle_1, audit_dir)
    client = OpenbaoClient(DirectHttpsTransport(timeout=30.0))

    cluster.start(client)
    try:
        with foundation_state(state_dir, binding="a" * 64) as fstate:
            bao_state = OpenbaoCustodyState.load(fstate)

            # 1. Simulate an interrupted initial bootstrap leaving an orphaned initial root token on live OpenBao
            # (security-F2), then verify retry bootstrap sweeps and revokes EVERY root token before closing!
            def fail_after_init(ns: str, sa: str, aud: str) -> str:
                _ = (ns, sa, aud)
                raise DeploymentInputError("simulated interruption after initialization")

            with pytest.raises(DeploymentInputError, match="simulated interruption"):
                bootstrap_openbao_service(
                    endpoints=cluster.endpoints,
                    client=client,
                    bao_state=bao_state,
                    state_root=state_dir,
                    settings=settings,
                    deployment_name="synthetic",
                    issuer=issuer,
                    jwks_payload={"keys": [_ec_jwk(jwks_key_1, "rke2-k1")]},
                    mint_jwt=fail_after_init,
                    share_custody_dirs=custody_dirs,
                    root_ca_pem=root_pem,
                    audit_file_path=str(audit_log),
                    service_url=cluster.endpoints[0].url,
                )
            share_pair = [custody_dirs[0] / SHARE_FILENAME, custody_dirs[1] / SHARE_FILENAME]
            raw_shares = load_unseal_shares(
                share_pair,
                expected_share_sha256s=bao_state.value["share_sha256s"],
                installation_id=fstate.installation_id,
            )
            # Mint an extra orphaned pre-crash root token directly on live OpenBao to prove hard-crash accessor sweep:
            active_pre = next(ep for ep in cluster.endpoints if client.health(ep).get("standby") is False)
            orphaned_live_root = client.generate_emergency_root_token(active_pre, raw_shares)
            assert client.lookup_self(active_pre, orphaned_live_root)["policies"] == ["root"]

            boot = bootstrap_openbao_service(
                endpoints=cluster.endpoints,
                client=client,
                bao_state=bao_state,
                state_root=state_dir,
                settings=settings,
                deployment_name="synthetic",
                issuer=issuer,
                jwks_payload={"keys": [_ec_jwk(jwks_key_1, "rke2-k1")]},
                mint_jwt=lambda ns, sa, aud: make_jwt(ns, sa, aud),
                unseal_share_files=share_pair,
                root_ca_pem=root_pem,
                audit_file_path=str(audit_log),
                service_url=cluster.endpoints[0].url,
            )
            assert bao_state.value["root_token_revoked"] is True
            orphan_lookup = client.transport.request(
                active_pre,
                "GET",
                "/v1/auth/token/lookup-self",
                token=orphaned_live_root,
            )
            assert orphan_lookup.status == 403
            assert audit_log.is_file() and audit_log.stat().st_size > 0
            audit_text = audit_log.read_text(encoding="utf-8")
            assert all(share not in audit_text for share in raw_shares)

            active = next(ep for ep in cluster.endpoints if client.health(ep).get("standby") is False)
            op_jwt = make_jwt("bigrae-openbao", "openbao-foundation-admin", settings.openbao.jwt_audience)
            op_token, _, _ = client.login_jwt(active, role=FOUNDATION_OPERATOR_ROLE, jwt=op_jwt)
            assert client.raft_voters(active, op_token) == ["openbao-0", "openbao-1", "openbao-2"]

            _verify_identity_credentials(
                SecretStore(client, active, op_token, "synthetic"),
                lambda sa: client.login_jwt(
                    active, role=sa, jwt=make_jwt("shifter-platform", sa, settings.openbao.jwt_audience)
                )[0],
            )

            # Verify live foundation-operator token cannot rewrite JWT verifier or mint a root JWT role (security-F1):
            for esc_path, esc_payload in (
                ("/v1/auth/jwt/config", {"bound_issuer": "https://attacker.example.invalid"}),
                (
                    f"/v1/auth/jwt/role/{FOUNDATION_OPERATOR_ROLE}",
                    {"role_type": "jwt", "user_claim": "sub", "bound_audiences": ["x"], "token_policies": ["root"]},
                ),
                (
                    "/v1/auth/jwt/role/attacker-root",
                    {"role_type": "jwt", "user_claim": "sub", "bound_audiences": ["x"], "token_policies": ["root"]},
                ),
            ):
                esc_resp = client.transport.request(active, "POST", esc_path, token=op_token, payload=esc_payload)
                assert esc_resp.status == 403

            # 2. Expired, future-nbf, wrong-issuer, wrong-audience, wrong-subject, and wrong-role denials on OpenBao.
            for label, bad_role, bad_jwt in (
                (
                    "expired",
                    "database-operator",
                    make_jwt(
                        "shifter-platform",
                        "postgresql-cert-manager",
                        settings.openbao.jwt_audience,
                        exp_offset_seconds=-120,
                    ),
                ),
                (
                    "future-nbf",
                    "database-operator",
                    make_jwt(
                        "shifter-platform",
                        "postgresql-cert-manager",
                        settings.openbao.jwt_audience,
                        nbf_offset_seconds=300,
                    ),
                ),
                (
                    "wrong-issuer",
                    "database-operator",
                    make_jwt(
                        "shifter-platform",
                        "postgresql-cert-manager",
                        settings.openbao.jwt_audience,
                        iss="https://evil.invalid",
                    ),
                ),
                (
                    "wrong-audience",
                    "database-operator",
                    make_jwt("shifter-platform", "postgresql-cert-manager", "https://kubernetes.default.svc"),
                ),
                (
                    "wrong-subject",
                    "database-operator",
                    make_jwt("shifter-platform", "default", settings.openbao.jwt_audience),
                ),
                (
                    "wrong-role",
                    "messaging-runtime",
                    make_jwt("shifter-platform", "postgresql-cert-manager", settings.openbao.jwt_audience),
                ),
            ):
                denied = client.transport.request(
                    active,
                    "POST",
                    "/v1/auth/jwt/login",
                    payload={"role": bad_role, "jwt": bad_jwt},
                )
                assert denied.status >= 400, f"expected denial for {label}, got {denied.status}"

            # 3. JWKS signing-key overlap (publish [k1, k2] while k1 still signs, then cut over to k2 and retire k1)!
            bootstrap_openbao_service(
                endpoints=cluster.endpoints,
                client=client,
                bao_state=bao_state,
                state_root=state_dir,
                settings=settings,
                deployment_name="synthetic",
                issuer=issuer,
                jwks_payload={"keys": [_ec_jwk(jwks_key_1, "rke2-k1"), _ec_jwk(jwks_key_2, "rke2-k2")]},
                mint_jwt=lambda ns, sa, aud: make_jwt(ns, sa, aud, signing_key=jwks_key_1, kid="rke2-k1"),
                unseal_share_files=share_pair,
                root_ca_pem=root_pem,
                audit_file_path=str(audit_log),
                service_url=active.url,
            )
            # Both k1 and k2 succeed during overlap:
            client.login_jwt(
                active,
                role="database-operator",
                jwt=make_jwt(
                    "shifter-platform",
                    "postgresql-cert-manager",
                    settings.openbao.jwt_audience,
                    signing_key=jwks_key_1,
                    kid="rke2-k1",
                ),
            )
            client.login_jwt(
                active,
                role="database-operator",
                jwt=make_jwt(
                    "shifter-platform",
                    "postgresql-cert-manager",
                    settings.openbao.jwt_audience,
                    signing_key=jwks_key_2,
                    kid="rke2-k2",
                ),
            )
            # Retire k1 -> k1 is denied while k2 continues to work!
            bootstrap_openbao_service(
                endpoints=cluster.endpoints,
                client=client,
                bao_state=bao_state,
                state_root=state_dir,
                settings=settings,
                deployment_name="synthetic",
                issuer=issuer,
                jwks_payload={"keys": [_ec_jwk(jwks_key_2, "rke2-k2")]},
                mint_jwt=lambda ns, sa, aud: make_jwt(ns, sa, aud, signing_key=jwks_key_2, kid="rke2-k2"),
                unseal_share_files=share_pair,
                root_ca_pem=root_pem,
                audit_file_path=str(audit_log),
                service_url=active.url,
            )
            retired_k1 = client.transport.request(
                active,
                "POST",
                "/v1/auth/jwt/login",
                payload={
                    "role": "database-operator",
                    "jwt": make_jwt(
                        "shifter-platform",
                        "postgresql-cert-manager",
                        settings.openbao.jwt_audience,
                        signing_key=jwks_key_1,
                        kid="rke2-k1",
                    ),
                },
            )
            assert retired_k1.status >= 400

            # 4. Offline-root intermediate signing, PKI SAN policy enforcement, and real-TLS certificate overlap!
            op_token, _, _ = client.login_jwt(
                active,
                role=FOUNDATION_OPERATOR_ROLE,
                jwt=make_jwt(
                    "bigrae-openbao",
                    "openbao-foundation-admin",
                    settings.openbao.jwt_audience,
                    signing_key=jwks_key_2,
                    kid="rke2-k2",
                ),
            )
            csr_1 = Path(str(boot["csr_path"])).read_text()
            signed_int_1, _ = _sign_intermediate_csr(csr_1, root_key, root_cert)
            trust_1 = activate_signed_intermediate(
                endpoint=active,
                client=client,
                operator_token=op_token,
                bao_state=bao_state,
                state_root=state_dir,
                settings=settings,
                csr_pem=csr_1,
                signed_intermediate_pem=signed_int_1,
                root_ca_pem=root_pem,
                service_url=active.url,
            )
            assert "BEGIN CERTIFICATE" in trust_1

            # Workload token can issue allowed SAN/IP for postgresql-server, while OpenBao ACL denies unauthorized IP.
            db_wl_token, db_ttl, _ = client.login_jwt(
                active,
                role="database-operator",
                jwt=make_jwt(
                    "shifter-platform",
                    "postgresql-cert-manager",
                    settings.openbao.jwt_audience,
                    signing_key=jwks_key_2,
                    kid="rke2-k2",
                ),
            )
            assert db_ttl <= 60
            # Renewal caps at token_max_ttl_seconds (120s) even if caller requests 7200s!
            capped_ttl = client.renew_self(active, db_wl_token, increment_seconds=7200)
            assert capped_ttl <= 125

            bad_ip_issue = client.transport.request(
                active,
                "POST",
                "/v1/pki_int/issue/postgresql-server",
                token=db_wl_token,
                payload={"common_name": "pg-rw.shifter-platform.svc.cluster.local", "ip_sans": "10.41.0.99"},
            )
            assert bad_ip_issue.status == 403

            good_wl_issue = client.transport.request(
                active,
                "POST",
                "/v1/pki_int/issue/postgresql-server",
                token=db_wl_token,
                payload={"common_name": "pg-rw.shifter-platform.svc.cluster.local", "ip_sans": "10.41.0.20"},
            )
            assert good_wl_issue.status == 200

            # Three-phase leaf rotation with real TLS handshakes, failed-adoption hold, and CRL revocation:
            live_tls: dict[str, str] = {}
            cert_a = rotate_certificate_with_overlap(
                endpoint=active,
                client=client,
                operator_token=op_token,
                bao_state=bao_state,
                settings=settings,
                role_name="postgresql-server",
                common_name="pg-rw.shifter-platform.svc.cluster.local",
                ip_sans=["10.41.0.20"],
                root_ca_pem=root_pem,
                previous_serial=None,
                deliver_candidate=lambda c, k, ca: live_tls.update(cert=c, key=k, ca=ca),
                verify_consumer_adoption=lambda trust, host: _tls_probe(live_tls["cert"], live_tls["key"], trust, host),
            )
            old_cert, old_key, old_serial = live_tls["cert"], live_tls["key"], cert_a.active_serial

            # Discover issuer_1's exact keyed default issuer reference before activating intermediate 2:
            issuer_1_ref = client.default_pki_issuer_ref(active, op_token)

            # Rotate intermediate CA to a second offline-signed intermediate AND rotate leaf with overlap!
            csr_2 = client.generate_intermediate_csr(
                active,
                op_token,
                common_name="BigRAE Dedicated Intermediate Authority Gen 2",
                ttl_hours=settings.openbao.pki.intermediate_ttl_hours,
            )
            signed_int_2, _ = _sign_intermediate_csr(csr_2, root_key, root_cert)
            overlapping_ca_bundle = activate_signed_intermediate(
                endpoint=active,
                client=client,
                operator_token=op_token,
                bao_state=bao_state,
                state_root=state_dir,
                settings=settings,
                csr_pem=csr_2,
                signed_intermediate_pem=signed_int_2,
                root_ca_pem=root_pem,
                service_url=active.url,
            )
            # Old leaf (issued by intermediate 1) STILL validates under overlapping_ca_bundle!
            assert (
                _tls_probe(old_cert, old_key, overlapping_ca_bundle, "pg-rw.shifter-platform.svc.cluster.local")
                == old_serial
            )

            # Failed adoption holds rotation without revoking old_serial:
            with pytest.raises(DeploymentInputError, match="older certificate serial"):
                rotate_certificate_with_overlap(
                    endpoint=active,
                    client=client,
                    operator_token=op_token,
                    bao_state=bao_state,
                    settings=settings,
                    role_name="postgresql-server",
                    common_name="pg-rw.shifter-platform.svc.cluster.local",
                    root_ca_pem=root_pem,
                    previous_serial=old_serial,
                    previous_issuing_ca_pem=signed_int_1,
                    previous_issuer_ref=issuer_1_ref,
                    deliver_candidate=lambda c, k, ca: None,
                    verify_consumer_adoption=lambda trust, host: _tls_probe(
                        old_cert, old_key, overlapping_ca_bundle, host
                    ),
                )

            # Successful adoption under new intermediate revokes old_serial on intermediate 1's CRL:
            cert_b = rotate_certificate_with_overlap(
                endpoint=active,
                client=client,
                operator_token=op_token,
                bao_state=bao_state,
                settings=settings,
                role_name="postgresql-server",
                common_name="pg-rw.shifter-platform.svc.cluster.local",
                root_ca_pem=root_pem,
                previous_serial=old_serial,
                previous_issuing_ca_pem=signed_int_1,
                previous_issuer_ref=issuer_1_ref,
                deliver_candidate=lambda c, k, ca: live_tls.update(cert=c, key=k, ca=ca),
                verify_consumer_adoption=lambda trust, host: _tls_probe(live_tls["cert"], live_tls["key"], trust, host),
            )
            assert cert_b.crl_pem is not None
            assert crl_contains_serial(cert_b.crl_pem, old_serial, signed_int_1)

            # 5. KV v2 secret rotation with CAS, workload scoped read, sibling denial, and old-version destruction:
            v1 = rotate_kv_secret_with_overlap(
                endpoint=active,
                client=client,
                operator_token=op_token,
                bao_state=bao_state,
                deployment_name="synthetic",
                duty="postgresql",
                name="app",
                new_secret_data={"password": "live-db-password-v1"},
                verify_consumer_adoption=lambda ver: ver == 1,
            )
            assert v1 == 1
            # messaging-runtime token CANNOT read postgresql secret!
            msg_token, _, _ = client.login_jwt(
                active,
                role="messaging-runtime",
                jwt=make_jwt(
                    "shifter-platform",
                    "rabbitmq-server",
                    settings.openbao.jwt_audience,
                    signing_key=jwks_key_2,
                    kid="rke2-k2",
                ),
            )
            cross_duty = client.transport.request(
                active, "GET", "/v1/secret/data/synthetic/postgresql/app", token=msg_token
            )
            assert cross_duty.status == 403

            # With kv_max_versions=2 (core-F2), failed adoption of v2 holds in Held, and attempting a changed v3
            # replacement is refused so v1 is NOT evicted by OpenBao's 2-version ring buffer!
            with pytest.raises(DeploymentInputError, match="did not adopt"):
                rotate_kv_secret_with_overlap(
                    endpoint=active,
                    client=client,
                    operator_token=op_token,
                    bao_state=bao_state,
                    deployment_name="synthetic",
                    duty="postgresql",
                    name="app",
                    new_secret_data={"password": "live-db-password-v2"},
                    verify_consumer_adoption=lambda ver: False,
                )
            with pytest.raises(DeploymentInputError, match="pending KV v2 rotation"):
                rotate_kv_secret_with_overlap(
                    endpoint=active,
                    client=client,
                    operator_token=op_token,
                    bao_state=bao_state,
                    deployment_name="synthetic",
                    duty="postgresql",
                    name="app",
                    new_secret_data={"password": "live-db-password-v3"},
                    verify_consumer_adoption=lambda ver: True,
                )
            still_v1, still_ver = client.read_kv(
                active, db_wl_token, deployment_name="synthetic", duty="postgresql", name="app", version=1
            )
            assert still_ver == 1 and still_v1["password"] == "live-db-password-v1"

            v2 = rotate_kv_secret_with_overlap(
                endpoint=active,
                client=client,
                operator_token=op_token,
                bao_state=bao_state,
                deployment_name="synthetic",
                duty="postgresql",
                name="app",
                new_secret_data={"password": "live-db-password-v2"},
                verify_consumer_adoption=lambda ver: ver == 2,
            )
            assert v2 == 2
            with pytest.raises(DeploymentInputError):
                client.read_kv(
                    active, db_wl_token, deployment_name="synthetic", duty="postgresql", name="app", version=1
                )

            # Ambiguous KV CAS write (core-F1): server commits v3 under kv_max_versions=2, then caller drops before
            # Published checkpoint; retry reconciles v3 without writing v4 or evicting active v2!
            real_live_write = client.write_kv_cas

            def live_write_then_drop(*args: object, **kwargs: object) -> int:
                real_live_write(*args, **kwargs)  # type: ignore[arg-type]
                raise RuntimeError("dropped response after live OpenBao v3 commit")

            client.write_kv_cas = live_write_then_drop  # type: ignore[method-assign]
            with pytest.raises(RuntimeError, match="dropped response"):
                rotate_kv_secret_with_overlap(
                    endpoint=active,
                    client=client,
                    operator_token=op_token,
                    bao_state=bao_state,
                    deployment_name="synthetic",
                    duty="postgresql",
                    name="app",
                    new_secret_data={"password": "live-db-password-v3"},
                    verify_consumer_adoption=lambda ver: True,
                )
            client.write_kv_cas = real_live_write  # type: ignore[method-assign]

            with pytest.raises(DeploymentInputError, match="did not adopt"):
                rotate_kv_secret_with_overlap(
                    endpoint=active,
                    client=client,
                    operator_token=op_token,
                    bao_state=bao_state,
                    deployment_name="synthetic",
                    duty="postgresql",
                    name="app",
                    new_secret_data={"password": "live-db-password-v3"},
                    verify_consumer_adoption=lambda ver: False,
                )
            still_v2, still_v2_num = client.read_kv(
                active, db_wl_token, deployment_name="synthetic", duty="postgresql", name="app", version=2
            )
            assert still_v2_num == 2 and still_v2["password"] == "live-db-password-v2"

            v3 = rotate_kv_secret_with_overlap(
                endpoint=active,
                client=client,
                operator_token=op_token,
                bao_state=bao_state,
                deployment_name="synthetic",
                duty="postgresql",
                name="app",
                new_secret_data={"password": "live-db-password-v3"},
                verify_consumer_adoption=lambda ver: ver == 3,
            )
            assert v3 == 3

            # 6. Cold sealed restart + listener TLS renewal WHILE SEALED + Shamir 2-of-3 unseal recovery!
            cluster.stop()
            tls_bundle_2, _, _ = issue_bootstrap_listener_bundle(
                state_dir,
                dns_names=["localhost"],
                ip_addresses=["127.0.0.1"],
            )
            assert tls_bundle_2["tls.crt"] != tls_bundle_1["tls.crt"]
            cluster.write_tls_and_configs(tls_bundle_2, audit_dir)
            cluster.start(client)

            for ep in cluster.endpoints:
                h = client.health(ep)
                assert h["initialized"] is True and h["sealed"] is True

            recovery_shares = load_unseal_shares(
                [custody_dirs[1] / SHARE_FILENAME, custody_dirs[2] / SHARE_FILENAME],
                expected_share_sha256s=bao_state.value["share_sha256s"],
                installation_id=fstate.installation_id,
            )
            for ep in cluster.endpoints:
                client.unseal_member(ep, recovery_shares)

            recovered_leader = _wait_for_active_leader(client, cluster.endpoints)

            post_unseal_db_token, _, _ = client.login_jwt(
                recovered_leader,
                role="database-operator",
                jwt=make_jwt(
                    "shifter-platform",
                    "postgresql-cert-manager",
                    settings.openbao.jwt_audience,
                    signing_key=jwks_key_2,
                    kid="rke2-k2",
                ),
            )
            recovered_secret, recovered_ver = client.read_kv(
                recovered_leader,
                post_unseal_db_token,
                deployment_name="synthetic",
                duty="postgresql",
                name="app",
            )
            assert recovered_ver == 3
            assert recovered_secret["password"] == "live-db-password-v3"
    finally:
        cluster.stop()


def _tls_probe(cert_pem: str, key_pem: str, trust_pem: str, hostname: str) -> str:
    with _local_tls_server(cert_pem, key_pem) as port:
        return probe_tls_handshake("127.0.0.1", port, server_hostname=hostname, trust_pem=trust_pem)
