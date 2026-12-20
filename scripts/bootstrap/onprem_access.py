"""Narrow operator references and fingerprint-authenticated host transport."""

from __future__ import annotations

import base64
import hashlib
import os
import re
import shlex
import stat
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

from installation.onprem_inventory import Host
from installation.settings_onprem import ONPREM_REFERENCE_PATTERN, OnpremSettings

from gcp_inputs import DeploymentInputError, write_private_file
from gcp_process import ProcessResult, ProcessRunner

MAX_REFERENCE_BYTES = 65536
# Every bootstrap path must resolve inside this operator-declared directory.
OPERATOR_ROOT_VARIABLE = "BIGRAE_ONPREM_ROOT"


def operator_root() -> str:
    """Return the resolved operator root, which must be an existing absolute directory and not a link."""
    value = os.environ.get(OPERATOR_ROOT_VARIABLE, "")
    if not os.path.isabs(value) or os.path.islink(value) or not os.path.isdir(value):
        raise DeploymentInputError("BIGRAE_ONPREM_ROOT must name an existing absolute operator directory")
    return os.path.realpath(value)


def confined_path(value: str, root: str) -> Path:
    """Resolve one bootstrap path and refuse a link or any location outside the operator root."""
    if os.path.islink(value):
        raise DeploymentInputError("bootstrap paths must not be symbolic links")
    resolved = os.path.realpath(value)
    if resolved != root and not resolved.startswith(root + os.sep):
        raise DeploymentInputError("bootstrap paths must stay inside BIGRAE_ONPREM_ROOT")
    return Path(resolved)


def _environment_value(name: str) -> str:
    """Read a bounded, non-empty operator value from the environment."""
    value = os.environ.get(name, "")
    if value and len(value) <= MAX_REFERENCE_BYTES:
        return value
    raise DeploymentInputError("required operator reference is unavailable")


def _private_file_text(root: Path, parts: tuple[str, ...]) -> str:
    """Open each path part below root without following a link, then read one private regular file."""
    descriptors = []
    try:
        current = os.open(root, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        descriptors.append(current)
        for part in parts[:-1]:
            current = os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=current)
            descriptors.append(current)
        descriptor = os.open(parts[-1], os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=current)
        with os.fdopen(descriptor, encoding="utf-8") as handle:
            info = os.fstat(handle.fileno())
            if not stat.S_ISREG(info.st_mode) or info.st_mode & 0o077:
                raise DeploymentInputError("operator material must be a regular private file")
            value = handle.read(MAX_REFERENCE_BYTES + 1)
            if not value or len(value) > MAX_REFERENCE_BYTES:
                raise DeploymentInputError("operator material is empty or exceeds its bound")
            return value
    except (OSError, UnicodeError, IndexError):
        raise DeploymentInputError("operator reference is unavailable or unsafe") from None
    finally:
        for descriptor in reversed(descriptors):
            os.close(descriptor)


def reference_value(reference: str, root: Path) -> str:
    """Resolve only admitted references without symlinks or directory escapes."""
    if re.fullmatch(ONPREM_REFERENCE_PATTERN, reference) is None:
        raise DeploymentInputError("operator reference is not admitted")
    if reference.startswith("env:"):
        return _environment_value(reference[4:])
    if not reference.startswith("file:"):
        raise DeploymentInputError("bootstrap needs an explicit available operator reference")
    return _private_file_text(root, Path(reference[5:]).parts)


@dataclass(frozen=True)
class HostAccess:
    """A fixed SSH configuration; secrets never enter command arguments."""

    runner: ProcessRunner
    config: Path
    host: str

    def run(self, argv: list[str], *, input_text: str | None = None, check: bool = True) -> ProcessResult:
        """Run one command as root on the host through the fixed SSH configuration."""
        return self.runner.run(
            ["ssh", "-F", str(self.config), self.host, shlex.join(["sudo", "-n", *argv])],
            input_text=input_text,
            sensitive=True,
            timeout=900,
            check=check,
        )

    def kubectl(self, *argv: str, input_text: str | None = None, check: bool = True) -> ProcessResult:
        """Run kubectl on the host with the local RKE2 administrator configuration."""
        return self.run(
            ["/var/lib/rancher/rke2/bin/kubectl", "--kubeconfig", "/etc/rancher/rke2/rke2.yaml", *argv],
            input_text=input_text,
            check=check,
        )


_SAFE_SSH_ALIAS = re.compile(r"^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?$")
_SAFE_POSIX_USER = re.compile(r"^[a-z_][a-z0-9_-]{0,31}$")


def _select_ssh_targets(
    settings: OnpremSettings, hosts: Sequence[Host] | None, operator_user: str | None
) -> tuple[Sequence[Host], str]:
    """Resolve explicit or default platform SSH targets and validate alias and username safety."""
    if hosts is None:
        foundation = settings.foundation
        assert foundation is not None
        selected_hosts: Sequence[Host] = settings.inventory.platform_hosts
        selected_user = operator_user if operator_user is not None else foundation.operator_user
    else:
        if operator_user is None:
            raise DeploymentInputError("explicit host selection requires an explicit operator user")
        selected_hosts, selected_user = hosts, operator_user
    if not selected_hosts or _SAFE_POSIX_USER.fullmatch(selected_user) is None:
        raise DeploymentInputError("SSH operator user or host selection is invalid")
    if any(_SAFE_SSH_ALIAS.fullmatch(host.name) is None for host in selected_hosts):
        raise DeploymentInputError("host name is not a safe SSH configuration alias")
    return selected_hosts, selected_user


def _verify_host_key(host: Host, runner: ProcessRunner) -> str:
    """Scan one host's ed25519 key and return its known_hosts line only on exact fingerprint match."""
    result = runner.run(
        ["ssh-keyscan", "-T", "5", "-t", "ed25519", str(host.management_address)], sensitive=True, timeout=15
    )
    candidates = [line.split() for line in result.stdout.splitlines() if not line.startswith("#")]
    if len(candidates) != 1 or len(candidates[0]) != 3 or candidates[0][1] != "ssh-ed25519":
        raise DeploymentInputError("host has no unambiguous SSH identity")
    address, kind, encoded = candidates[0]
    try:
        fingerprint = "SHA256:" + base64.b64encode(
            hashlib.sha256(base64.b64decode(encoded, validate=True)).digest()
        ).decode().rstrip("=")
    except ValueError:
        raise DeploymentInputError("host SSH identity is malformed") from None
    if address != str(host.management_address) or fingerprint != host.ssh_host_key_sha256:
        raise DeploymentInputError("host SSH identity does not match the admitted fingerprint")
    return f"{address} {kind} {encoded}"


def authenticated_access(
    settings: OnpremSettings,
    root: Path,
    workdir: Path,
    key_reference: str,
    runner: ProcessRunner,
    *,
    hosts: Sequence[Host] | None = None,
    operator_user: str | None = None,
) -> dict[str, HostAccess]:
    """A scan supplies a candidate key; only its declared fingerprint grants trust."""
    if any(character in str(workdir) for character in ('"', "\\", "\n", "\r")):
        raise DeploymentInputError("operator custody path is unsafe for the fixed SSH configuration")
    selected_hosts, selected_user = _select_ssh_targets(settings, hosts, operator_user)
    key = write_private_file(workdir / "operator-key", reference_value(key_reference, root))
    known = [_verify_host_key(host, runner) for host in selected_hosts]
    known_hosts = write_private_file(workdir / "known-hosts", "\n".join(known) + "\n")
    body = "\n".join(
        f"Host {host.name}\n  HostName {host.management_address}\n  User {selected_user}\n" for host in selected_hosts
    )
    body += (
        "Host *\n  BatchMode yes\n  IdentitiesOnly yes\n  StrictHostKeyChecking yes\n  PasswordAuthentication no\n"
        f'  IdentityFile "{key}"\n  UserKnownHostsFile "{known_hosts}"\n  GlobalKnownHostsFile /dev/null\n'
    )
    config = write_private_file(workdir / "ssh-config", body)
    return {host.name: HostAccess(runner, config, host.name) for host in selected_hosts}
