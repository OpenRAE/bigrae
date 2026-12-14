"""The per-build WinRM certificate lets Packer verify the builder it talks to (#3063).

Each test runs scripts/bake/winrm-tls.sh, serves its certificate from a local TLS
server, and connects with the trust bundle the script writes. A client that
verifies like Packer's WinRM client accepts only the names the build requested.
"""

from __future__ import annotations

import base64
import os
import shutil
import socket
import ssl
import subprocess
import threading
from pathlib import Path

import pytest

SCRIPT = Path(__file__).parent.parent / "scripts" / "bake" / "winrm-tls.sh"
PASSWORD = "per-build-password-0"
BASH = shutil.which("bash")
OPENSSL = shutil.which("openssl")
pytestmark = pytest.mark.skipif(not (BASH and OPENSSL), reason="the certificate script needs Bash and OpenSSL")


def _issue(out: Path, *names: str, password: str = PASSWORD) -> subprocess.CompletedProcess:
    return subprocess.run(  # noqa: S603  # checked-in build script
        [BASH, str(SCRIPT), str(out), *names],
        env={"PATH": os.environ["PATH"], "WINRM_TLS_PFX_PASSWORD": password},
        capture_output=True,
        text=True,
        check=False,
        timeout=120,
    )


def _server_files(out: Path, tmp_path: Path, password: str = PASSWORD) -> tuple[Path, Path]:
    """Unpack the PKCS#12 file the way the builder imports it: with the build password."""
    pfx = tmp_path / "server.pfx"
    pfx.write_bytes(base64.b64decode((out / "winrm.pfx.b64").read_text()))
    key, cert = tmp_path / "server.key", tmp_path / "server.crt"
    for target, flag in ((key, "-nocerts"), (cert, "-nokeys")):
        subprocess.run(  # noqa: S603  # OpenSSL reads the test's own file
            [OPENSSL, "pkcs12", "-in", str(pfx), flag, "-nodes", "-passin", f"pass:{password}", "-out", str(target)],
            check=True,
            capture_output=True,
        )
    return key, cert


def _handshake(key: Path, cert: Path, trust: Path, server_name: str) -> None:
    """Serve `cert` on a local port; connect as a verifying client that dials `server_name`."""
    server_context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    server_context.minimum_version = ssl.TLSVersion.TLSv1_2
    server_context.load_cert_chain(cert, key)
    listener = socket.create_server(("127.0.0.1", 0))
    port = listener.getsockname()[1]

    def serve():
        connection, _ = listener.accept()
        try:
            with server_context.wrap_socket(connection, server_side=True):
                pass
        except (ssl.SSLError, OSError):
            pass

    thread = threading.Thread(target=serve, daemon=True)
    thread.start()
    client_context = ssl.create_default_context(cafile=str(trust))
    client_context.minimum_version = ssl.TLSVersion.TLSv1_2
    try:
        with (
            socket.create_connection(("127.0.0.1", port), timeout=10) as raw,
            client_context.wrap_socket(raw, server_hostname=server_name),
        ):
            pass
    finally:
        thread.join(timeout=10)
        listener.close()


@pytest.fixture
def issued(tmp_path):
    def issue(*names):
        out = tmp_path / "out"
        result = _issue(out, *names)
        assert result.returncode == 0, result.stderr
        key, cert = _server_files(out, tmp_path)
        return key, cert, out / "trust.pem"

    return issue


def test_gcp_builder_certificate_verifies_for_the_iap_tunnel_host(issued):
    _handshake(*issued("localhost"), "localhost")


@pytest.mark.parametrize(
    "dialed", ["ec2-3-14-1-2.us-east-2.compute.amazonaws.com", "ec2-18-1-2-3.us-east-2.compute.amazonaws.com"]
)
def test_aws_builder_certificate_verifies_for_its_region_public_dns(issued, dialed):
    _handshake(*issued("*.us-east-2.compute.amazonaws.com"), dialed)


@pytest.mark.parametrize(
    ("names", "dialed"),
    [
        (("localhost",), "attacker.example"),
        (("*.us-east-2.compute.amazonaws.com",), "ec2.us-east-2.amazonaws.com"),
        (("*.us-east-2.compute.amazonaws.com",), "ec2-1-2-3-4.us-west-2.compute.amazonaws.com"),
    ],
)
def test_certificate_does_not_verify_for_another_host(issued, names, dialed):
    with pytest.raises(ssl.SSLCertVerificationError):
        _handshake(*issued(*names), dialed)


def test_another_build_cannot_impersonate_this_builder(tmp_path):
    """A certificate from a different run does not chain to this run's CA."""
    this_run, other_run = tmp_path / "this", tmp_path / "other"
    assert _issue(this_run, "localhost").returncode == 0
    assert _issue(other_run, "localhost").returncode == 0
    other_key, other_cert = _server_files(other_run, tmp_path)
    with pytest.raises(ssl.SSLCertVerificationError):
        _handshake(other_key, other_cert, this_run / "trust.pem", "localhost")


def test_build_ca_is_limited_to_the_requested_names(tmp_path):
    """The one-build CA carries critical name constraints, so it cannot vouch for another host."""
    out = tmp_path / "out"
    assert _issue(out, "localhost").returncode == 0
    bundle = (out / "trust.pem").read_text()
    build_ca = bundle[bundle.rindex("-----BEGIN CERTIFICATE-----") :]
    text = subprocess.run(  # noqa: S603  # OpenSSL reads the test's own certificate
        [OPENSSL, "x509", "-noout", "-ext", "nameConstraints,basicConstraints"],
        input=build_ca,
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    words = " ".join(text.split())
    assert "Name Constraints: critical Permitted: DNS:localhost Excluded: IP:0.0.0.0/0.0.0.0" in words
    assert "CA:TRUE, pathlen:0" in words


def test_output_holds_no_ca_key(tmp_path):
    out = tmp_path / "out"
    assert _issue(out, "localhost").returncode == 0
    assert sorted(path.name for path in out.iterdir()) == ["trust.pem", "winrm.pfx.b64"]


def test_pfx_opens_only_with_the_build_password(tmp_path):
    out = tmp_path / "out"
    assert _issue(out, "localhost").returncode == 0
    with pytest.raises(subprocess.CalledProcessError):
        _server_files(out, tmp_path, password="wrong-password")


@pytest.mark.parametrize(("names", "password"), [((), PASSWORD), (("localhost",), ""), (("bad name",), PASSWORD)])
def test_missing_or_invalid_input_fails(tmp_path, names, password):
    result = _issue(tmp_path / "out", *names, password=password)
    assert result.returncode != 0
    assert not (tmp_path / "out" / "winrm.pfx.b64").exists()
