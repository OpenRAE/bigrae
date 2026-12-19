"""Dedicated P02 bootstrap through the existing deployment command boundary."""

from __future__ import annotations

import hashlib
import json
import re
import shlex
import tarfile
import tempfile
import time
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

import yaml
from installation.loader import load_root_config
from installation.onprem_inventory import PlatformHost
from installation.onprem_release import OnpremReleaseManifest, _unique_mapping
from installation.schema import RootConfig
from installation.settings_onprem import OnpremSettings

from bootstrap_core import get_repo_root
from gcp_inputs import DeploymentInputError, private_workdir, write_private_file
from gcp_process import ProcessRunner, isolated_env, minimal_env
from onprem_access import HostAccess, authenticated_access
from onprem_artifacts import stage_artifacts, verified_manifest
from onprem_config import RKE2_FIREWALL_DEPENDENCY, firewall_configuration, pod_security_configuration, rke2_config
from onprem_hosts import verify_all_hosts, verify_platform_routes
from onprem_policy import _IMAGE
from onprem_state import FoundationState, canonical_binding_dump, foundation_state
from onprem_types import JsonObject

_STATIC_IMAGES = {
    "kube-apiserver-image",
    "kube-controller-manager-image",
    "kube-scheduler-image",
    "kube-proxy-image",
    "etcd-image",
    "pause-image",
    "helm-job-image",
}
_NATIVE_IMAGE_DUTIES = {"cilium", "cilium-operator", "coredns", "coredns-autoscaler", "helm-cilium", "helm-coredns"}
RKE2_ARCHIVE = "rke2.tar.gz"
# No runtime-image override: RKE2 finds its runtime image in a local archive only
# by the tag compiled into the verified binary, never by digest.
# systemd-timesyncd and systemd-resolved run as their own users, so only each service group can read its file.
_SERVICE_DROP_INS = {
    "/etc/systemd/timesyncd.conf.d/bigrae.conf": "systemd-timesync",
    "/etc/systemd/resolved.conf.d/bigrae.conf": "systemd-resolve",
}
_FIREWALL_UNIT = """[Unit]
Description=Dedicated platform host firewall
Before=rke2-server.service
After=network-online.target
[Service]
Type=oneshot
ExecStart=/usr/sbin/nft --file /etc/bigrae/foundation.nft
RemainAfterExit=yes
[Install]
WantedBy=multi-user.target
"""


def binary_digest(archive: Path) -> str:
    """Validate the tar namespace before the remote Ansible extraction."""
    return release_files(archive)["/usr/local/bin/rke2"]


def _safe_entry(item: tarfile.TarInfo, names: set[str]) -> bool:
    """Admit only new regular files and directories below bin, lib, or share, with no set-ID bits."""
    path = PurePosixPath(item.name)
    return (
        not path.is_absolute()
        and ".." not in path.parts
        and bool(path.parts)
        and path.parts[0] in {"bin", "lib", "share"}
        and (item.isfile() or item.isdir())
        and not item.mode & 0o6000
        and str(path) not in names
    )


def release_files(archive: Path) -> dict[str, str]:
    """Bind every executable, systemd input and CIS setting to the release."""
    with tarfile.open(archive, "r:gz") as payload:
        members = payload.getmembers()
        names: set[str] = set()
        for item in members:
            if not _safe_entry(item, names):
                raise DeploymentInputError("RKE2 tarball contains an unsafe installation entry")
            names.add(str(PurePosixPath(item.name)))
        if not any(PurePosixPath(item.name) == PurePosixPath("bin/rke2") and item.isfile() for item in members):
            raise DeploymentInputError("RKE2 tarball has no server executable")
        result = {}
        for item in members:
            if item.isfile():
                with payload.extractfile(item) as handle:
                    result[str(PurePosixPath("/usr/local") / item.name)] = hashlib.file_digest(
                        handle, "sha256"
                    ).hexdigest()
        return result


def _image(value: object) -> bool:
    """Accept only an image reference that is pinned by digest."""
    return isinstance(value, str) and _IMAGE.fullmatch(value) is not None


def _valid_native_images(images: object) -> bool:
    """Require a bounded list of pinned images for each reviewed native duty."""
    return (
        isinstance(images, dict)
        and set(images) == _NATIVE_IMAGE_DUTIES
        and all(isinstance(values, list) and 1 <= len(values) <= 16 for values in images.values())
        and all(_image(value) for values in images.values() for value in values)
    )


def _valid_system_configuration(data: JsonObject) -> bool:
    """Require exactly the reviewed template keys, pinned static images, and value mappings."""
    return (
        set(data) == {"images", "static_images", "cilium_values", "coredns_values"}
        and set(data["static_images"]) == _STATIC_IMAGES
        and all(_image(value) for value in data["static_images"].values())
        and isinstance(data["cilium_values"], dict)
        and isinstance(data["coredns_values"], dict)
        and _valid_native_images(data["images"])
    )


def load_system_configuration(path: Path) -> JsonObject:
    """Only a digest-verified release file can supply reviewed system templates."""
    try:
        if path.stat().st_size > 1024 * 1024:
            raise ValueError
        data = json.loads(path.read_text(), object_pairs_hook=_unique_mapping)
        if not _valid_system_configuration(data):
            raise ValueError
        return data
    except (OSError, ValueError, TypeError, KeyError, AttributeError):
        raise DeploymentInputError("foundation system templates are incomplete or malformed") from None


def _host_files(
    directory: Path,
    settings: OnpremSettings,
    host: PlatformHost,
    templates: JsonObject,
    token: str | None,
    joining: bool,
) -> list[dict[str, str]]:
    """Serialize files before Ansible; operator strings never become templates."""
    config = {**rke2_config(settings, host, joining=joining), **templates["static_images"]}
    files = {
        "/etc/rancher/rke2/config.yaml": yaml.safe_dump(config),
        "/etc/bigrae/pod-security.yaml": yaml.safe_dump(pod_security_configuration()),
        "/etc/bigrae/audit-policy.yaml": yaml.safe_dump(
            {
                "apiVersion": "audit.k8s.io/v1",
                "kind": "Policy",
                "rules": [{"level": "Metadata", "omitStages": ["RequestReceived"]}],
            }
        ),
        "/etc/bigrae/foundation.nft": firewall_configuration(settings, host),
        "/etc/systemd/system/bigrae-foundation-firewall.service": _FIREWALL_UNIT,
        "/etc/systemd/system/rke2-server.service.d/bigrae.conf": RKE2_FIREWALL_DEPENDENCY,
        "/etc/systemd/resolved.conf.d/bigrae.conf": (
            "[Resolve]\nDNS=" + " ".join(map(str, settings.foundation.dns_servers)) + "\nFallbackDNS=\n"
        ),
        "/etc/systemd/timesyncd.conf.d/bigrae.conf": (
            "[Time]\nNTP=" + " ".join(map(str, settings.foundation.time_servers)) + "\nFallbackNTP=\n"
        ),
    }
    from onprem_native import cilium_values

    cilium = cilium_values(settings, templates)
    for chart, values in (("cilium", cilium), ("coredns", templates["coredns_values"])):
        files[f"/var/lib/rancher/rke2/server/manifests/rke2-{chart}-config.yaml"] = yaml.safe_dump(
            {
                "apiVersion": "helm.cattle.io/v1",
                "kind": "HelmChartConfig",
                "metadata": {"name": f"rke2-{chart}", "namespace": "kube-system"},
                "spec": {"valuesContent": yaml.safe_dump(values)},
            }
        )
    if joining:
        files["/etc/bigrae/secure-join-token"] = token
    result = []
    for index, (destination, content) in enumerate(files.items()):
        source = write_private_file(directory / f"host-file-{index}", content)
        group = _SERVICE_DROP_INS.get(destination, "root")
        mode = "0600" if group == "root" else "0640"
        result.append({"src": str(source), "dest": destination, "mode": mode, "group": group})
    return result


@dataclass(frozen=True)
class HostInstall:
    """The verified inputs that every platform host installation shares."""

    settings: OnpremSettings
    templates: JsonObject
    state: FoundationState
    workdir: Path
    staged: Mapping[str, Path]
    runner: ProcessRunner


def configure_host(install: HostInstall, host: PlatformHost, access: HostAccess, *, token: str | None = None) -> None:
    """One host at a time; the retained cluster identity is never replaced."""
    settings, templates, state = install.settings, install.templates, install.state
    workdir, staged, runner = install.workdir, install.staged, install.runner
    directory = private_workdir(workdir / host.name)
    owner = {"installation_id": state.installation_id, "hardware_id": host.hardware_id}
    owner_file = write_private_file(directory / "owner.json", json.dumps(owner))
    variables = {
        "ansible_host": str(host.management_address),
        "ansible_user": settings.foundation.operator_user,
        "ansible_ssh_common_args": shlex.join(["-F", str(access.config)]),
        "foundation_hardware_id": host.hardware_id,
        "foundation_owner": owner,
        "foundation_owner_file": str(owner_file),
        "foundation_rke2_archive": str(staged[RKE2_ARCHIVE]),
        "foundation_rke2_images": str(staged["rke2-images.tar.zst"]),
        "foundation_release_files": release_files(staged[RKE2_ARCHIVE]),
        "foundation_files": _host_files(directory, settings, host, templates, token, token is not None),
    }
    inventory = write_private_file(
        directory / "inventory.json", json.dumps({"platform": {"hosts": {host.name: variables}}})
    )
    source = get_repo_root() / "scripts/bootstrap/onprem"
    env = ansible_environment(workdir, runner)
    state.checkpoint("starting-" + host.name)
    runner.run(
        ["ansible-playbook", "-i", str(inventory), str(source / "platform.yaml")],
        env=isolated_env(runner.base_env, env),
        sensitive=True,
        timeout=1800,
    )
    state.checkpoint("configured-" + host.name)


def ansible_environment(workdir: Path, runner: ProcessRunner) -> dict[str, str | None]:
    """Do not load operator home configuration, collections or plugins."""
    source = get_repo_root() / "scripts/bootstrap/onprem"
    return {
        **minimal_env(runner.base_env),
        "HOME": str(private_workdir(workdir / "ansible-home")),
        "ANSIBLE_CONFIG": str(source / "ansible.cfg"),
        "ANSIBLE_ROLES_PATH": str(source / "roles"),
        "ANSIBLE_COLLECTIONS_PATH": str(workdir / "collections"),
        "ANSIBLE_LOCAL_TEMP": str(private_workdir(workdir / "ansible-tmp")),
        "ANSIBLE_NOCOLOR": "1",
        "ANSIBLE_STDOUT_CALLBACK": "default",
    }


def _retain_secure_token(primary: HostAccess, state_root: Path) -> str:
    """Keep the RKE2 secure join token as independent recovery custody."""
    from onprem_state import read_private_bytes, write_private_bytes

    token = primary.run(["cat", "/var/lib/rancher/rke2/server/token"]).stdout.strip()
    if re.fullmatch(r"K10[0-9a-f]{64}::server:[A-Za-z0-9]+", token) is None:
        raise DeploymentInputError("RKE2 did not supply a cluster-bound secure join token")
    retained = state_root / "secure-join-token"
    if retained.exists() or retained.is_symlink():
        if read_private_bytes(retained).decode() != token:
            raise DeploymentInputError("retained RKE2 recovery identity changed")
    else:
        write_private_bytes(retained, token.encode())
    return token


def _converge_servers(
    access: Mapping[str, HostAccess],
    hosts: Sequence[PlatformHost],
    settings: OnpremSettings,
    configuration: JsonObject,
    state: FoundationState,
) -> None:
    """Restart each server once, in order, before the static Pod contracts are retained."""
    from onprem_contract_custody import ContractCustody
    from onprem_static import verify_etcd_members, verify_static_pods

    primary = access[hosts[0].name]
    primary.kubectl("wait", "nodes", "--all", "--for=condition=Ready", "--timeout=600s")
    verify_etcd_members(primary, settings)
    if not ContractCustody(state).value["complete"]:
        for host in hosts:
            target = access[host.name]
            state.checkpoint("converging-" + host.name)
            target.run(["systemctl", "restart", "rke2-server"])
            for _ in range(120):
                result = target.kubectl("get", "--raw", "/readyz", check=False)
                if result.returncode == 0 and result.stdout.strip() == "ok":
                    break
                time.sleep(1)
            else:
                raise DeploymentInputError("a platform server did not recover during serialized convergence")
            verify_etcd_members(target, settings)
    for host in hosts:
        verify_static_pods(access[host.name], configuration, state, host.name, retain=True)


def _member_token_digest(access: HostAccess) -> str:
    """Return the SHA-256 of a member's server token without moving the token off the host."""
    command = (
        "import hashlib,pathlib; "
        "data=pathlib.Path('/var/lib/rancher/rke2/server/token').read_bytes().strip(); "
        "print(hashlib.sha256(data).hexdigest())"
    )
    return access.run(["python3", "-c", command]).stdout.strip()


def _verify_retained_cluster(
    state: FoundationState,
    observations: Mapping[str, JsonObject],
    access: Mapping[str, HostAccess],
    hosts: Sequence[PlatformHost],
) -> None:
    """Refuse a member that lost its datastore or belongs to another retained cluster."""
    from onprem_contract_custody import ContractCustody
    from onprem_state import read_private_bytes

    custody = ContractCustody(state)
    retained = state.path.parent / "secure-join-token"
    for host in hosts:
        if (
            "node/" + host.name in custody.value["sources"]
            and observations[host.name].get("cluster_initialized") is not True
        ):
            raise DeploymentInputError("an initialized platform member lost datastore state; recovery is required")
    primary = hosts[0]
    if retained.exists() or retained.is_symlink():
        if observations[primary.name].get("cluster_initialized") is not True:
            raise DeploymentInputError("refusing to recreate the retained platform cluster")
        expected = hashlib.sha256(read_private_bytes(retained)).hexdigest()
        initialized = [host for host in hosts if observations[host.name].get("cluster_initialized")]
        if any(_member_token_digest(access[host.name]) != expected for host in initialized):
            raise DeploymentInputError("a platform member belongs to a different retained cluster")
    elif custody.value["sources"]:
        raise DeploymentInputError("initialized foundation contracts lost independent recovery custody")
    elif observations[primary.name].get("cluster_initialized"):
        _retain_secure_token(access[primary.name], state.path.parent)


def _dedicated_settings(inputs: Path) -> tuple[RootConfig, OnpremSettings, str]:
    """Load the dedicated installation contract and bind the journal to its exact content."""
    config = load_root_config(inputs / "bigrae.yaml")
    if config.backend != "onprem" or config.deployment.profile != "dedicated":
        raise DeploymentInputError("foundation bootstrap requires the dedicated on-prem installation contract")
    settings = OnpremSettings.model_validate(config.settings)
    if settings.foundation is None:
        raise DeploymentInputError("foundation bootstrap requires explicit platform and operator bindings")
    binding = hashlib.sha256(
        json.dumps(canonical_binding_dump(config.model_dump(mode="json")), sort_keys=True).encode()
    ).hexdigest()
    return config, settings, binding


def _verified_release(
    release: Path, workdir: Path, settings: OnpremSettings, runner: ProcessRunner
) -> tuple[OnpremReleaseManifest, dict[str, Path], JsonObject]:
    """Verify the signed release, the tooling revision, the staged payload, and the Ansible version."""
    from gcp_deploy import GcpDeployError, check_tooling_revision

    manifest = verified_manifest(release, workdir, settings)
    try:
        check_tooling_revision(manifest.source_revision, repo_root=get_repo_root())
    except GcpDeployError:
        raise DeploymentInputError(
            "foundation bootstrap requires unmodified tooling at the admitted release revision"
        ) from None
    foundation = manifest.foundation
    if foundation is None or foundation.probe_image is None or foundation.coredns_chart is None:
        raise DeploymentInputError("foundation release requires an exact network-probe image")
    staged = stage_artifacts(release, private_workdir(workdir / "release"), manifest)
    templates = load_system_configuration(staged["system-configuration.json"])
    binary_digest(staged[RKE2_ARCHIVE])
    version = runner.run(
        ["ansible-playbook", "--version"],
        env=isolated_env(runner.base_env, ansible_environment(workdir, runner)),
        sensitive=True,
        timeout=30,
    ).stdout
    if not version.startswith(f"ansible-playbook [core {manifest.components.ansible.version}]"):
        raise DeploymentInputError("Ansible does not match the admitted release version")
    return manifest, staged, templates


def _admitted_hosts(
    settings: OnpremSettings, access: Mapping[str, HostAccess], state: FoundationState
) -> list[PlatformHost]:
    """Observe every host, then refuse identity, storage, route, or retained-cluster mismatches."""
    from onprem_contract_custody import ContractCustody
    from onprem_storage_custody import retained_storage_disks

    observer = (get_repo_root() / "scripts/bootstrap/onprem/observe_host.py").read_text()
    observations = {
        name: json.loads(host.run(["python3", "-"], input_text=observer).stdout) for name, host in access.items()
    }
    verify_all_hosts(
        settings,
        observations,
        installation_id=state.installation_id,
        retained_disks=retained_storage_disks(state),
    )
    verify_platform_routes(settings, access, vip_retained="kube-vip" in ContractCustody(state).value["components"])
    hosts = sorted(settings.inventory.platform_hosts, key=lambda host: host.name)
    _verify_retained_cluster(state, observations, access, hosts)
    state.checkpoint("admitted")
    return hosts


def _install_foundation(
    install: HostInstall,
    access: Mapping[str, HostAccess],
    hosts: Sequence[PlatformHost],
    manifest: OnpremReleaseManifest,
    state_root: Path,
) -> None:
    """Install the first server and the cluster, join the other servers, then require readiness."""
    from onprem_contract_custody import ContractCustody
    from onprem_kube import APPLICATION_NAMESPACES, _publish_contract_policy, configure_cluster, verify_cluster
    from onprem_static import verify_static_pods

    settings, templates, state = install.settings, install.templates, install.state
    primary = access[hosts[0].name]
    configure_host(install, hosts[0], primary)
    token = _retain_secure_token(primary, state_root)
    verify_static_pods(primary, templates, state, hosts[0].name)
    configure_cluster(primary, settings, templates, manifest, state)
    for host in hosts[1:]:
        configure_host(install, host, access[host.name], token=token)
        verify_static_pods(access[host.name], templates, state, host.name)
    _converge_servers(access, hosts, settings, templates, state)
    verify_cluster(primary, settings, manifest)
    custody = ContractCustody(state)
    custody.finish()
    _publish_contract_policy(primary, custody, control_namespace=APPLICATION_NAMESPACES[0])
    state.checkpoint("ready")


def run_bootstrap(inputs: Path, release: Path, state_root: Path, *, runner: ProcessRunner | None = None) -> None:
    """Refuse incomplete authority before SSH; keep all temporary copies private."""
    runner = runner or ProcessRunner()
    config, settings, binding = _dedicated_settings(inputs)
    with (
        foundation_state(state_root, binding=binding) as state,
        tempfile.TemporaryDirectory(dir=state_root) as temporary,
    ):
        workdir = private_workdir(Path(temporary))
        manifest, staged, templates = _verified_release(release, workdir, settings, runner)
        access = authenticated_access(settings, inputs, workdir, config.secrets["operator_ssh_key"], runner)
        hosts = _admitted_hosts(settings, access, state)
        install = HostInstall(settings, templates, state, workdir, staged, runner)
        _install_foundation(install, access, hosts, manifest, state_root)
