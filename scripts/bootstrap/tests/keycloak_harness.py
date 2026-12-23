"""Run a synthetic Keycloak and PostgreSQL with the installer's own SQL, options, and realm.

The bootstrap live test and the application native test both use this harness.
It proves protocol and database behavior. It does not prove cluster isolation.
"""

from __future__ import annotations

import base64
import datetime
import hashlib
import hmac
import html
import ipaddress
import json
import os
import re
import secrets
import shutil
import socket
import ssl
import struct
import subprocess
import sys
import tempfile
import time
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field, replace
from pathlib import Path
from urllib.parse import parse_qs, urlencode, urlsplit

import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID

from gcp_process import ProcessResult
from onprem_database_duties import (
    build_duty_reconciliation_statements,
    build_pg_hba_rules,
    build_privilege_verification_sql,
    compute_scram_sha256_verifier,
)
from onprem_keycloak_client import (
    BROWSER_DUTY,
    STATUS_DUTY,
    ClientRecord,
    KeycloakAdmin,
    KeycloakEndpoint,
    KeycloakTransport,
    RealmPlan,
    realm_document,
    realm_plan,
)
from onprem_keycloak_kube import DATA_MOUNT, bootstrap_arguments, database_url, runtime_environment, server_environment
from tests.test_onprem_keycloak import identity_settings

KEYCLOAK_IMAGE = "quay.io/keycloak/keycloak@sha256:d6fa62cdbf02f731d58ecc23d26dc90d3696a7bd839d6452189ad19b454bb165"
POSTGRES_IMAGE = "postgres@sha256:cf78e76683b9ca8c5733cbbdce6c9262b45b6767934dd0a95e671f9a0fc20685"
PASSWORDS = {
    "realm_administrator": "synthetic-initial-realm-1",
    "application_administrator": "synthetic-initial-user-1",
}


def docker(*arguments: str, input_text: str | None = None, check: bool = True, timeout: int = 180) -> ProcessResult:
    """Run one Docker command with a bounded time."""
    done = subprocess.run(
        ["docker", *arguments], input=input_text, capture_output=True, text=True, check=False, timeout=timeout
    )
    if check and done.returncode != 0:
        raise AssertionError(f"docker {arguments[0]} failed: {done.stderr[-1500:]}{done.stdout[-1500:]}")
    return ProcessResult(done.returncode, done.stdout, done.stderr)


def local_run(argv: list[str], *, input_text: str | None = None, check: bool = True) -> ProcessResult:
    """Run the installer's HTTPS relay locally."""
    done = subprocess.run(argv, input=input_text, capture_output=True, text=True, check=check, timeout=60)
    return ProcessResult(done.returncode, done.stdout, done.stderr)


def _general_name(host: str) -> x509.GeneralName:
    """Return one DNS or address name."""
    try:
        return x509.IPAddress(ipaddress.ip_address(host))
    except ValueError:
        return x509.DNSName(host)


def _certificates(directory: Path, names: dict[str, list[str]]) -> None:
    """Create one synthetic CA and a server certificate for each name set."""
    now = datetime.datetime.now(datetime.UTC)

    def build(subject: str, issuer: x509.Name | None, public: ec.EllipticCurvePublicKey) -> x509.CertificateBuilder:
        name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, subject)])
        builder = x509.CertificateBuilder().subject_name(name).issuer_name(issuer or name).public_key(public)
        builder = builder.serial_number(x509.random_serial_number())
        return builder.not_valid_before(now - datetime.timedelta(hours=1)).not_valid_after(
            now + datetime.timedelta(days=2)
        )

    ca_key = ec.generate_private_key(ec.SECP256R1())
    authority = build("Synthetic Identity CA", None, ca_key.public_key())
    authority = authority.add_extension(x509.BasicConstraints(ca=True, path_length=None), critical=True)
    ca_identifier = x509.SubjectKeyIdentifier.from_public_key(ca_key.public_key())
    authority = authority.add_extension(ca_identifier, critical=False)
    usage = dict.fromkeys(
        (
            "digital_signature",
            "content_commitment",
            "key_encipherment",
            "data_encipherment",
            "key_agreement",
            "encipher_only",
            "decipher_only",
        ),
        False,
    )
    authority = authority.add_extension(x509.KeyUsage(**usage, key_cert_sign=True, crl_sign=True), critical=True)
    ca = authority.sign(ca_key, hashes.SHA256())
    (directory / "ca.crt").write_bytes(ca.public_bytes(serialization.Encoding.PEM))
    for label, hosts in names.items():
        key = ec.generate_private_key(ec.SECP256R1())
        leaf = build(label, ca.subject, key.public_key())
        leaf = leaf.add_extension(x509.SubjectAlternativeName([_general_name(host) for host in hosts]), critical=False)
        leaf = leaf.add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
        leaf = leaf.add_extension(x509.ExtendedKeyUsage([ExtendedKeyUsageOID.SERVER_AUTH]), critical=False)
        issuer_identifier = x509.AuthorityKeyIdentifier.from_issuer_subject_key_identifier(ca_identifier)
        leaf = leaf.add_extension(issuer_identifier, critical=False)
        target = directory / label
        target.mkdir()
        (target / "tls.crt").write_bytes(leaf.sign(ca_key, hashes.SHA256()).public_bytes(serialization.Encoding.PEM))
        (target / "tls.key").write_bytes(
            key.private_bytes(
                serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()
            )
        )
        # The synthetic key must be readable by the unprivileged container user.
        (target / "tls.key").chmod(0o644)


def _free_port() -> int:
    with socket.socket() as handle:
        handle.bind(("127.0.0.1", 0))
        return int(handle.getsockname()[1])


@dataclass
class KeycloakHarness:
    """Handles for one running synthetic identity service."""

    prefix: str
    directory: Path
    port: int
    plan: RealmPlan
    transport: KeycloakTransport
    client_secrets: dict[str, str]
    database_passwords: dict[str, str]
    logins: dict[str, str]
    otp_keys: dict[str, bytes] = field(default_factory=dict)
    otp_steps: dict[str, int] = field(default_factory=dict)
    passwords: dict[str, str] = field(default_factory=dict)
    admin: KeycloakAdmin | None = None

    @property
    def ca_file(self) -> Path:
        """Return the public CA that signs both servers."""
        return self.directory / "ca.crt"

    def sql(self, statement: str, *, database: str = "keycloak", login: str | None = None) -> ProcessResult:
        """Run SQL as the local owner, or through TLS with one duty login."""
        if login is None:
            command = ["exec", "-i", "-u", "postgres", f"{self.prefix}-pg", "psql", "-d", database]
        else:
            uri = f"host=postgres dbname={database} user={login} sslmode=verify-full sslrootcert=/tls/ca.crt"
            password = f"PGPASSWORD={self.database_passwords[login]}"
            command = ["exec", "-i", "-e", password, f"{self.prefix}-pg", "psql", uri]
        return docker(*command, "-v", "ON_ERROR_STOP=1", "-qAt", input_text=statement, check=False)

    def _environment(self, login: str, *, runtime: bool) -> list[str]:
        build = runtime_environment if runtime else server_environment
        values = build(base_url=self.plan.base_url, jdbc_url=database_url("postgres", "keycloak"), login=login)
        values["KC_DB_PASSWORD"] = self.database_passwords[login]
        return [item for key, value in values.items() for item in ("-e", f"{key}={value}")]

    def _hardening(self) -> list[str]:
        mounts = [
            f"{self.directory}/keycloak:/etc/keycloak/tls:ro",
            f"{self.directory}/ca.crt:/etc/keycloak/database-ca/ca.crt:ro",
        ]
        writable = ("/tmp", DATA_MOUNT)  # noqa: S108 - private tmpfs mounts inside the container
        limits = ["--read-only", "--cap-drop=ALL", "--security-opt=no-new-privileges"]
        limits += [item for path in writable for item in ("--tmpfs", path)]
        return [*limits, "--memory=2g", *(item for mount in mounts for item in ("-v", mount))]

    def create_temporary_administrator(self) -> KeycloakAdmin:
        """Run the migration duty with the installer's native command and return its client."""
        client_id, secret = f"bigrae-install-{uuid.uuid4().hex}", secrets.token_urlsafe(48)
        docker(
            "run",
            "--rm",
            f"--network={self.prefix}",
            *self._hardening(),
            *self._environment(self.logins["migrator"], runtime=False),
            "-e",
            f"BOOTSTRAP_CLIENT_SECRET={secret}",
            f"{self.prefix}-image",
            *bootstrap_arguments(client_id),
        )
        return KeycloakAdmin(self.transport, self.plan.realm, client_id, secret)

    def start_server(self) -> None:
        """Start the server with only its runtime login and wait for native readiness."""
        docker(
            "run",
            "-d",
            f"--name={self.prefix}-server",
            f"--network={self.prefix}",
            "-p",
            f"127.0.0.1:{self.port}:8443",
            *self._hardening(),
            *self._environment(self.logins["runtime"], runtime=True),
            f"{self.prefix}-image",
            "start",
            "--optimized",
        )
        deadline = time.monotonic() + 120
        while time.monotonic() < deadline:
            probe = "exec 3<>/dev/tcp/127.0.0.1/8443"
            if docker("exec", f"{self.prefix}-server", "bash", "-c", probe, check=False).returncode == 0:
                response = local_probe(self.transport, self.plan)
                if response == 200:
                    return
            time.sleep(1)
        raise AssertionError(docker("logs", "--tail=40", f"{self.prefix}-server", check=False).stdout)

    def stop_server(self) -> None:
        """Stop the server; the database keeps all identity state."""
        docker("rm", "-f", f"{self.prefix}-server", check=False)

    def browser(self) -> NativeBrowser:
        """Return one new browser without cookies."""
        return NativeBrowser(self)


def local_probe(transport: KeycloakTransport, plan: RealmPlan) -> int:
    """Return the master discovery status without raising during startup."""
    from gcp_inputs import DeploymentInputError

    try:
        return transport.request("GET", "/realms/master/.well-known/openid-configuration").status
    except DeploymentInputError:
        return 0


class NativeBrowser:
    """Drive the real Keycloak login pages with one cookie jar."""

    def __init__(self, harness: KeycloakHarness) -> None:
        import requests

        self.harness = harness
        self.http = requests.Session()
        self.http.verify = str(harness.ca_file)
        self.steps: list[str] = []

    def _otp(self, user: str) -> str:
        """Return an unused time step, because Keycloak refuses a repeated OTP."""
        step = max(int(time.time()) // 30, self.harness.otp_steps.get(user, 0) + 1)
        if step > int(time.time()) // 30 + 1:
            time.sleep((step - 1) * 30 - time.time() + 0.5)
        self.harness.otp_steps[user] = step
        digest = hmac.new(self.harness.otp_keys[user], struct.pack(">Q", step), "sha1").digest()
        offset = digest[-1] & 15
        return f"{(struct.unpack('>I', digest[offset : offset + 4])[0] & 0x7FFFFFFF) % 10**6:06d}"

    def follow(self, url: str, user: str, *, stop_before_otp: bool = False) -> str:
        """Complete each page until the application redirect, and return that redirect URL."""
        application = self.harness.plan.application_url
        response = self.http.get(url, allow_redirects=False, timeout=30)
        for _ in range(12):
            if response.status_code in (302, 303):
                target = response.headers["Location"]
                if target.startswith(application):
                    return target
                response = self.http.get(target, allow_redirects=False, timeout=30)
                continue
            action = re.search(r'action="([^"]+)"', response.text)
            if action is None or response.status_code != 200:
                raise AssertionError(f"login stopped with status {response.status_code} after {self.steps}")
            page = response.text
            if stop_before_otp and 'name="otp"' in page:
                self.steps.append("otp")
                return ""
            response = self.http.post(
                html.unescape(action.group(1)), data=self._answer(page, user), allow_redirects=False, timeout=30
            )
        raise AssertionError(f"login did not finish: {self.steps}")

    def _answer(self, page: str, user: str) -> dict[str, str]:
        """Fill one native page."""
        if "totpSecret" in page:
            match = re.search(r'name="totpSecret"[^>]*value="([^"]+)"', page)
            assert match is not None
            self.harness.otp_keys[user] = match.group(1).encode()
            self.steps.append("enroll")
            return {"totpSecret": match.group(1), "totp": self._otp(user), "userLabel": "synthetic"}
        if 'name="password-new"' in page:
            self.harness.passwords[user] = "synthetic-replaced-" + secrets.token_urlsafe(8)
            self.steps.append("replace-password")
            value = self.harness.passwords[user]
            return {"password-new": value, "password-confirm": value}
        if 'name="password"' in page:
            self.steps.append("password")
            return {"username": user, "password": self.harness.passwords[user]}
        assert 'name="otp"' in page
        self.steps.append("otp")
        return {"otp": self._otp(user)}

    def login(self, user: str = "first-admin", **parameters: str) -> dict[str, object]:
        """Complete one PKCE code flow and return the token response."""
        plan = self.harness.plan
        verifier = secrets.token_urlsafe(48)
        challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
        callback = f"{plan.application_url}/oidc/callback/"
        query = {
            "client_id": plan.clients[BROWSER_DUTY].client_id,
            "response_type": "code",
            "scope": "openid email",
            "redirect_uri": callback,
            "state": "synthetic",
            "nonce": "synthetic",
            "code_challenge": challenge,
            "code_challenge_method": "S256",
            **parameters,
        }
        target = self.follow(f"{plan.issuer}/protocol/openid-connect/auth?{urlencode(query)}", user)
        form = {
            "grant_type": "authorization_code",
            "code": parse_qs(urlsplit(target).query)["code"][0],
            "redirect_uri": callback,
            "client_id": plan.clients[BROWSER_DUTY].client_id,
            "client_secret": self.harness.client_secrets[BROWSER_DUTY],
            "code_verifier": verifier,
        }
        response = self.http.post(f"{plan.issuer}/protocol/openid-connect/token", data=form, timeout=30)
        assert response.status_code == 200, response.text
        return response.json()


def claims(token: object) -> dict[str, object]:
    """Decode claims for an assertion only."""
    payload = str(token).split(".")[1]
    return json.loads(base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4)))


def require_docker() -> None:
    """Skip a local run without Docker, but never skip in CI."""
    if shutil.which("docker") and docker("info", check=False).returncode == 0:
        return
    if os.environ.get("CI") == "true":
        pytest.fail("Docker must be available in CI for native Keycloak tests")
    pytest.skip("requires Docker for native Keycloak tests")


@contextmanager
def keycloak_harness(*, install_realm: bool = True) -> Iterator[KeycloakHarness]:
    """Start the database and server, install the realm, and remove everything afterwards."""
    prefix = f"bigrae-kc-{uuid.uuid4().hex[:10]}"
    settings = identity_settings()
    assert settings.database is not None
    with tempfile.TemporaryDirectory(prefix=f"{prefix}-") as temporary:
        directory = Path(temporary)
        directory.chmod(0o755)
        _certificates(directory, {"keycloak": ["localhost", "127.0.0.1"], "postgres": ["postgres"]})
        port = _free_port()
        ca_pem = (directory / "ca.crt").read_text()
        ssl.create_default_context(cadata=ca_pem)
        base_url = f"https://localhost:{port}"
        records = {
            duty: ClientRecord(name, str(uuid.uuid4()))
            for duty, name in ((BROWSER_DUTY, "browser-1"), (STATUS_DUTY, "status-1"), ("service-gateway", "gateway-1"))
        }
        identifiers = {
            name: str(uuid.uuid4()) for name in ("realm", "realm_administrator", "application_administrator")
        }
        plan = replace(realm_plan(settings, "portal.example.invalid", identifiers, records), base_url=base_url)
        logins = {
            item.duty.removeprefix("keycloak_"): item.login
            for item in settings.database.workload_bindings
            if item.duty.startswith("keycloak_")
        }
        harness = KeycloakHarness(
            prefix=prefix,
            directory=directory,
            port=port,
            plan=plan,
            transport=KeycloakTransport(local_run, KeycloakEndpoint(base_url, "127.0.0.1", port, ca_pem)),
            client_secrets={duty: secrets.token_urlsafe(48) for duty in records},
            database_passwords={item.login: secrets.token_urlsafe(24) for item in settings.database.workload_bindings},
            logins=logins,
            passwords={
                "realm-admin": PASSWORDS["realm_administrator"],
                "first-admin": PASSWORDS["application_administrator"],
            },
        )
        try:
            _start(harness, settings)
            admin = harness.admin = harness.create_temporary_administrator()
            harness.start_server()
            if install_realm:
                assert admin.ensure_realm(plan, realm_document(plan, harness.client_secrets, PASSWORDS)) is True
                admin.verify_realm(plan)
            yield harness
        finally:
            docker("rm", "-f", "-v", f"{prefix}-server", f"{prefix}-pg", check=False)
            docker("network", "rm", prefix, check=False)
            docker("rmi", f"{prefix}-image", check=False)


def _start(harness: KeycloakHarness, settings: object) -> None:
    """Build the optimized image and prepare PostgreSQL with the generated duty contract."""
    dockerfile = f"FROM {KEYCLOAK_IMAGE}\nRUN /opt/keycloak/bin/kc.sh build --db=postgres --health-enabled=true\n"
    docker("build", "-q", "-t", f"{harness.prefix}-image", "-", input_text=dockerfile, timeout=600)
    docker("network", "create", harness.prefix)
    database = settings.database  # type: ignore[attr-defined]
    (harness.directory / "hba.conf").write_text("\n".join(build_pg_hba_rules(database)) + "\n")
    prepare = "install -m600 -o postgres /tls/postgres/tls.key /run/server.key && exec docker-entrypoint.sh postgres"
    options = {
        "ssl": "on",
        "ssl_cert_file": "/tls/postgres/tls.crt",
        "ssl_key_file": "/run/server.key",
        "ssl_min_protocol_version": "TLSv1.3",
        "hba_file": "/tls/hba.conf",
        "password_encryption": "scram-sha-256",
    }
    flags = " ".join(f"-c {key}={value}" for key, value in options.items())
    docker(
        "run",
        "-d",
        f"--name={harness.prefix}-pg",
        f"--network={harness.prefix}",
        "--network-alias=postgres",
        "--entrypoint=bash",
        "-e",
        f"POSTGRES_PASSWORD={secrets.token_urlsafe(24)}",
        "-v",
        f"{harness.directory}:/tls:ro",
        POSTGRES_IMAGE,
        "-c",
        f"{prepare} {flags}",
    )
    deadline = time.monotonic() + 60
    ready = ["exec", f"{harness.prefix}-pg", "pg_isready", "-q", "-h", "postgres"]
    while docker(*ready, check=False).returncode != 0:
        if time.monotonic() > deadline:
            raise AssertionError(docker("logs", f"{harness.prefix}-pg", check=False).stderr)
        time.sleep(0.5)
    verifiers = {login: compute_scram_sha256_verifier(value) for login, value in harness.database_passwords.items()}
    script = "\n".join(build_duty_reconciliation_statements(database, scram_verifiers=verifiers)) + "\n"
    applied = harness.sql(script, database="postgres")
    assert applied.returncode == 0, applied.stderr
    violations = harness.sql(build_privilege_verification_sql(database), database="postgres")
    assert violations.returncode == 0 and violations.stdout == "", violations


def _serve_operation(
    harness: KeycloakHarness, browsers: dict[str, NativeBrowser], command: dict[str, object]
) -> object:
    """Run one request of another test process."""
    operation = command["op"]
    if operation == "follow":
        browser = browsers.setdefault(str(command["browser"]), harness.browser())
        browser.steps.clear()
        return {"url": browser.follow(str(command["url"]), str(command["user"])), "steps": browser.steps}
    if operation == "admin":
        assert harness.admin is not None
        path = f"/admin/realms/{harness.plan.realm}{command['path']}"
        token = harness.admin._access_token()
        response = harness.transport.request(str(command["method"]), path, token=token, payload=command.get("payload"))
        return {"status": response.status, "data": response.data}
    if operation == "reset-password":
        assert harness.admin is not None
        user = str(command["user"])
        value = "synthetic-reset-" + secrets.token_urlsafe(12)
        path = f"/admin/realms/{harness.plan.realm}/users/{harness.plan.application_administrator.uuid}/reset-password"
        payload = {"type": "password", "value": value, "temporary": True}
        response = harness.transport.request("PUT", path, token=harness.admin._access_token(), payload=payload)
        assert response.status == 204, response
        harness.passwords[user] = value
        return None
    if operation == "rotate":
        assert harness.admin is not None
        duty = str(command["duty"])
        record = ClientRecord(f"{harness.plan.clients[duty].client_id}-next", str(uuid.uuid4()))
        plan, secret = harness.plan.with_client(duty, record), secrets.token_urlsafe(48)
        harness.admin.create_client(plan, duty, secret)
        return {"client_id": record.client_id, "secret": secret}
    if operation == "stop":
        docker("stop", "-t", "5", f"{harness.prefix}-server")
        return None
    raise AssertionError(f"unknown harness operation {operation}")


def serve(descriptor: int) -> None:
    """Serve one harness over a private inherited socket, because a reply can contain a client secret."""
    with socket.socket(fileno=descriptor) as channel, channel.makefile() as requests, keycloak_harness() as harness:
        plan = harness.plan
        facts = {
            "issuer": plan.issuer,
            "internal_url": f"https://127.0.0.1:{harness.port}",
            "ca_file": str(harness.ca_file),
            "portal_url": plan.application_url,
            "service_audience": plan.service_audience,
            "administrator": plan.application_administrator.uuid,
            "clients": {duty: [item.client_id, harness.client_secrets[duty]] for duty, item in plan.clients.items()},
        }
        channel.sendall(json.dumps(facts).encode() + b"\n")
        browsers: dict[str, NativeBrowser] = {}
        for line in requests:
            channel.sendall(json.dumps(_serve_operation(harness, browsers, json.loads(line))).encode() + b"\n")


if __name__ == "__main__":
    serve(int(sys.argv[1]))
