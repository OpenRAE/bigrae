"""Cluster configuration, readiness, admission, and network probes against a scripted platform host."""

from __future__ import annotations

import base64
import copy
import gzip
import hashlib
import json
import shlex
from ipaddress import IPv4Address
from pathlib import Path
from types import SimpleNamespace

import pytest
import yaml
from installation.settings_onprem import OnpremSettings

from gcp_inputs import DeploymentInputError
from gcp_process import ProcessResult
from onprem_access import HostAccess

ROOT = Path(__file__).resolve().parents[3]
KUBECTL = "/var/lib/rancher/rke2/bin/kubectl"
POLICY = "dedicated-foundation-system-pods"
SYSTEM_NAMESPACES = {"kube-system", "bigrae-system"}


def _image(name: str, digit: str) -> str:
    return f"registry.example.invalid/{name}@sha256:" + digit * 64


IMAGES = {
    "cilium": [_image("cilium", "1")],
    "cilium-operator": [_image("operator", "2")],
    "coredns": [_image("coredns", "3")],
    "coredns-autoscaler": [_image("autoscaler", "4")],
    "helm-cilium": [_image("helm", "5")],
    "helm-coredns": [_image("helm", "5")],
}
WORKLOADS = {
    "cilium": [
        ("DaemonSet", "cilium", "cilium", "cilium", {"hostNetwork": True}),
        ("Deployment", "cilium-operator", "cilium-operator", "cilium-operator", {}),
    ],
    "coredns": [
        ("Deployment", "rke2-coredns-rke2-coredns", "coredns", "coredns", {}),
        (
            "Deployment",
            "rke2-coredns-rke2-coredns-autoscaler",
            "rke2-coredns-rke2-coredns-autoscaler",
            "coredns-autoscaler",
            {},
        ),
    ],
}


@pytest.fixture
def settings():
    data = yaml.safe_load((ROOT / "shifter/installation/examples/onprem.yaml").read_text())["settings"]
    for index, host in enumerate(data["inventory"]["platform_hosts"]):
        host.update(platform_address=f"192.0.2.{18 + index}", platform_interface="enp2s0")
    data["foundation"] = {
        "operator_user": "installer",
        "operator_cidrs": ["192.0.2.0/28"],
        "dns_servers": ["192.0.2.6"],
        "time_servers": ["192.0.2.7"],
        "mtu": 1500,
    }
    return OnpremSettings.model_validate(data)


def _pin(content: bytes, version: str, origin: str = "oci://registry.example.invalid/chart") -> SimpleNamespace:
    return SimpleNamespace(digest="sha256:" + hashlib.sha256(content).hexdigest(), version=version, origin=origin)


@pytest.fixture
def manifest():
    return SimpleNamespace(
        components=SimpleNamespace(
            rke2=SimpleNamespace(version="1.36.7+rke2r1"),
            cilium=_pin(b"cilium chart", "1.20.503"),
            kube_vip=_pin(b"kube-vip image", "1.0.3", "oci://registry.example.invalid/kube-vip"),
        ),
        foundation=SimpleNamespace(
            coredns_chart=_pin(b"coredns chart", "1.50.804"),
            probe_image=_pin(b"probe image", "1.0.0", "oci://registry.example.invalid/probe"),
        ),
    )


@pytest.fixture
def configuration():
    return {
        "images": IMAGES,
        "static_images": {},
        "cilium_values": {"tunnelProtocol": "vxlan"},
        "coredns_values": {"replicaCount": 2},
    }


@pytest.fixture
def state(tmp_path):
    from onprem_state import foundation_state

    with foundation_state(tmp_path / "state", binding="a" * 64) as value:
        yield value


def _helm_release(name: str, version: str, values: dict, objects: list[dict]) -> dict:
    release = {
        "name": name,
        "namespace": "kube-system",
        "info": {"status": "deployed"},
        "chart": {"metadata": {"version": version}},
        "config": values,
        "manifest": yaml.safe_dump_all(objects),
    }
    encoded = base64.b64encode(base64.b64encode(gzip.compress(json.dumps(release).encode()))).decode()
    return {"type": "helm.sh/release.v1", "metadata": {"labels": {"status": "deployed"}}, "data": {"release": encoded}}


def _workload(kind: str, name: str, account: str, component: str, extra: dict) -> dict:
    spec = {"serviceAccountName": account, "containers": [{"name": name, "image": IMAGES[component][0]}], **extra}
    return {
        "kind": kind,
        "metadata": {"name": name, "namespace": "kube-system"},
        "spec": {"template": {"spec": spec}},
    }


class FakePlatform:
    """A scripted platform host: an object store, admission, network policy, and container runtime."""

    def __init__(self, settings, manifest, configuration):
        from onprem_native import cilium_values

        self.settings = settings
        self.objects: dict[tuple[str, str, str], dict] = {}
        self.calls: list[list[str]] = []
        self.unavailable: set[str] = set()
        self.reachable = True
        self.mutating_webhooks: list[dict] = []
        values = {"cilium": cilium_values(settings, configuration), "coredns": configuration["coredns_values"]}
        pins = {"cilium": manifest.components.cilium, "coredns": manifest.foundation.coredns_chart}
        contents = {"cilium": b"cilium chart", "coredns": b"coredns chart"}
        for chart in ("cilium", "coredns"):
            name = "rke2-" + chart
            self._put(
                {
                    "kind": "HelmChart",
                    "metadata": {"name": name, "namespace": "kube-system", "uid": name + "-uid"},
                    "spec": {"chartContent": base64.b64encode(contents[chart]).decode()},
                }
            )
            self._put(
                {
                    "kind": "HelmChartConfig",
                    "metadata": {"name": name, "namespace": "kube-system"},
                    "spec": {"valuesContent": yaml.safe_dump(values[chart])},
                }
            )
            job_spec = {
                "serviceAccountName": "helm-" + name,
                "containers": [{"name": "helm", "image": IMAGES["helm-" + chart][0]}],
            }
            self._put(
                {
                    "kind": "Job",
                    "metadata": {
                        "name": "helm-install-" + name,
                        "namespace": "kube-system",
                        "ownerReferences": [{"kind": "HelmChart", "name": name, "uid": name + "-uid"}],
                    },
                    "spec": {"template": {"spec": job_spec}},
                }
            )
        self.releases = {
            "rke2-" + chart: _helm_release(
                "rke2-" + chart,
                pins[chart].version,
                values[chart],
                [_workload(*item) for item in WORKLOADS[chart]],
            )
            for chart in ("cilium", "coredns")
        }
        self._put(
            {
                "kind": "ConfigMap",
                "metadata": {"name": "cilium-config", "namespace": "kube-system"},
                "data": {"enable-encryption-strict-mode-ingress": "true"},
            }
        )

    @property
    def access(self) -> HostAccess:
        return HostAccess(self, Path("/private/ssh-config"), "platform-1")

    def _put(self, item: dict) -> None:
        metadata = item["metadata"]
        self.objects[(item["kind"].lower(), metadata.get("namespace", ""), metadata["name"])] = copy.deepcopy(item)

    def _find(self, kind: str, namespace: str, name: str) -> dict | None:
        kind = kind.lower()
        for (stored, ns, value), item in self.objects.items():
            if stored == kind and value == name and ns in {namespace, ""}:
                return item
        return None

    def run(self, argv, *, input_text=None, sensitive=False, timeout=None, check=True):
        assert argv[:2] == ["ssh", "-F"] and sensitive
        command = shlex.split(argv[-1])
        assert command[:2] == ["sudo", "-n"]
        command = command[2:]
        self.calls.append(command)
        if command[0] == KUBECTL:
            result = self._kubectl(command[3:], input_text)
        else:
            result = self._host(command)
        if check and result.returncode:
            raise AssertionError((command, result.stderr))
        return result

    def _host(self, command: list[str]) -> ProcessResult:
        if "ps" in command and "etcd" in command:
            return ProcessResult(0, json.dumps({"containers": [{"id": "etcd-container"}]}))
        if "exec" in command and "etcdctl" in command:
            hosts = self.settings.inventory.platform_hosts
            members = [{"clientURLs": [f"https://{host.platform_address}:2379"]} for host in hosts]
            return ProcessResult(0, json.dumps({"members": members}))
        raise AssertionError(command)

    def _kubectl(self, args: list[str], input_text: str | None) -> ProcessResult:
        if args[0].startswith("--server="):
            args = args[1:]
        namespace = next((args[i + 1] for i, arg in enumerate(args) if arg == "-n"), "")
        handler = {
            "apply": self._apply,
            "create": self._create,
            "get": self._get,
            "delete": self._delete,
            "rollout": self._rollout,
            "wait": self._wait,
            "auth": lambda *_: ProcessResult(0, "no\n"),
            "exec": self._exec,
        }[args[0]]
        return handler(args, namespace, input_text)

    def _apply(self, args, namespace, input_text):
        for item in json.loads(input_text)["items"]:
            self._put(item)
        return ProcessResult(0)

    def _admission(self, pod: dict) -> str | None:
        ns = pod["metadata"]["namespace"]
        if ns in SYSTEM_NAMESPACES and self._find("validatingadmissionpolicy", "", POLICY):
            return f'pods is forbidden: ValidatingAdmissionPolicy "{POLICY}" denied request'
        labels = (self._find("namespace", "", ns) or {"metadata": {}})["metadata"].get("labels", {})
        if labels.get("pod-security.kubernetes.io/enforce") == "restricted":
            spec = pod["spec"]
            context = spec["containers"][0].get("securityContext", {})
            if (
                spec.get("hostNetwork")
                or context.get("privileged")
                or any("hostPath" in v for v in spec.get("volumes", []))
            ):
                return 'pods is forbidden: violates PodSecurity "restricted:latest"'
        return None

    def _create(self, args, namespace, input_text):
        item = json.loads(input_text)
        if item["kind"] == "Pod":
            denial = self._admission(item)
            if denial:
                return ProcessResult(1, "", denial)
            if item["metadata"]["namespace"] == "bigrae-foundation-canonical":
                item["spec"] = {
                    **item["spec"],
                    "volumes": [*item["spec"].get("volumes", []), {"name": "kube-api-access-x1"}],
                }
        return ProcessResult(0, json.dumps(item))

    def _get(self, args, namespace, input_text):
        kind = args[1]
        if kind == "--raw":
            return ProcessResult(0, "ok")
        if kind == "mutatingwebhookconfigurations":
            return ProcessResult(0, json.dumps({"items": self.mutating_webhooks}))
        if kind == "secrets":
            name = args[args.index("-l") + 1].split("name=", 1)[1]
            return ProcessResult(0, json.dumps({"items": [self.releases[name]]}))
        if kind == "nodes":
            version = "v" + self.manifest_version
            nodes = [
                {"metadata": {"name": host.name}, "status": {"nodeInfo": {"kubeletVersion": version}}}
                for host in self.settings.inventory.platform_hosts
            ]
            return ProcessResult(0, json.dumps({"items": nodes}))
        if kind == "pod":
            index = int(args[2].rsplit("-", 1)[1])
            return ProcessResult(0, json.dumps({"status": {"podIP": f"10.40.{index}.10"}}))
        item = self._find(kind, namespace, args[2])
        if item is None:
            return ProcessResult(1, "", f'Error from server (NotFound): {kind} "{args[2]}" not found')
        return ProcessResult(0, json.dumps(item))

    def _delete(self, args, namespace, input_text):
        if args[1] == "namespace":
            self.objects = {key: value for key, value in self.objects.items() if key[1] != args[2]}
            self.objects.pop(("namespace", "", args[2]), None)
        else:
            self.objects.pop((args[1].lower(), namespace, args[2]), None)
        return ProcessResult(0)

    def _rollout(self, args, namespace, input_text):
        return ProcessResult(1 if args[2] in self.unavailable else 0)

    def _wait(self, args, namespace, input_text):
        return ProcessResult(0)

    def _exec(self, args, namespace, input_text):
        allowed = all(self._find("networkpolicy", namespace, name) for name in ("allow-server", "allow-client"))
        if allowed and self.reachable:
            return ProcessResult(0, "foundation-ok\n")
        return ProcessResult(1, "", "wget: download timed out\ncommand terminated with exit code 1")


@pytest.fixture
def platform(settings, manifest, configuration, monkeypatch):
    monkeypatch.setattr("time.sleep", lambda _: None)
    fake = FakePlatform(settings, manifest, configuration)
    fake.manifest_version = manifest.components.rke2.version
    return fake


def test_cluster_configuration_retains_every_reviewed_duty_and_readiness_passes(
    platform, settings, manifest, configuration, state
):
    from onprem_contract_custody import ContractCustody
    from onprem_kube import APPLICATION_NAMESPACES, configure_cluster, verify_cluster
    from onprem_policy import DUTIES

    configure_cluster(platform.access, settings, configuration, manifest, state)
    custody = ContractCustody(state)
    assert set(custody.value["components"]) == set(DUTIES)
    assert set(custody.value["sources"]) == {"rke2-cilium", "rke2-coredns"}
    assert platform._find("validatingadmissionpolicy", "", POLICY)
    assert platform._find("namespace", "", "bigrae-foundation-canonical") is None
    for name in APPLICATION_NAMESPACES:
        labels = platform._find("namespace", "", name)["metadata"]["labels"]
        assert labels["pod-security.kubernetes.io/enforce"] == "restricted"
        assert platform._find("networkpolicy", name, "foundation-default-deny")
    generated = [
        volume["name"]
        for profile in custody.profiles
        for volume in profile["spec"].get("volumes", [])
        if volume["name"].startswith("kube-api-access")
    ]
    assert generated == []

    verify_cluster(platform.access, settings, manifest)
    assert any(call[3:5] == ["exec", "-n"] for call in platform.calls)


def test_cluster_configuration_rerun_keeps_the_retained_contracts(platform, settings, manifest, configuration, state):
    from onprem_kube import configure_cluster

    configure_cluster(platform.access, settings, configuration, manifest, state)
    digest = state.value["contracts_sha256"]
    configure_cluster(platform.access, settings, configuration, manifest, state)
    assert state.value["contracts_sha256"] == digest


def test_unexpected_mutating_webhook_stops_canonicalization(platform, settings, manifest, configuration, state):
    from onprem_kube import configure_cluster

    platform.mutating_webhooks = [{"metadata": {"name": "rewrites-pods"}}]
    with pytest.raises(DeploymentInputError, match="mutating webhooks"):
        configure_cluster(platform.access, settings, configuration, manifest, state)


def test_installed_admission_from_another_installation_is_refused(platform, settings, manifest, configuration, state):
    from onprem_kube import configure_cluster

    platform._put(
        {
            "kind": "ValidatingAdmissionPolicy",
            "metadata": {"name": POLICY, "annotations": {"bigrae.io/installation": "another"}},
            "spec": {},
        }
    )
    with pytest.raises(DeploymentInputError, match="another installation"):
        configure_cluster(platform.access, settings, configuration, manifest, state)
    assert platform._find("namespace", "", "bigrae-foundation-canonical") is None


def test_drifted_admission_is_refused(platform, settings, manifest, configuration, state):
    from onprem_kube import configure_cluster

    configure_cluster(platform.access, settings, configuration, manifest, state)
    platform._find("validatingadmissionpolicy", "", POLICY)["spec"]["failurePolicy"] = "Ignore"
    with pytest.raises(DeploymentInputError, match="drifted"):
        configure_cluster(platform.access, settings, configuration, manifest, state)


@pytest.mark.parametrize(
    ("change", "message"),
    [
        (lambda fake: fake.unavailable.add("deployment/cilium-operator"), "did not become available"),
        (lambda fake: setattr(fake, "reachable", False), "network-policy enforcement"),
        (lambda fake: setattr(fake, "manifest_version", "1.0.0"), "version does not match"),
    ],
)
def test_readiness_stays_closed_when_a_control_fails(
    platform, settings, manifest, configuration, state, change, message
):
    from onprem_kube import configure_cluster, verify_cluster

    configure_cluster(platform.access, settings, configuration, manifest, state)
    change(platform)
    with pytest.raises(DeploymentInputError, match=message):
        verify_cluster(platform.access, settings, manifest)


def test_probe_destination_must_be_inside_the_pod_network(platform, settings, manifest, configuration, state):
    from onprem_kube import configure_cluster
    from onprem_probes import verify_network

    configure_cluster(platform.access, settings, configuration, manifest, state)
    narrow = settings.model_copy(
        update={
            "network": settings.network.model_copy(
                update={"pod_cidr": __import__("ipaddress").ip_network("10.41.0.0/16")}
            )
        }
    )
    with pytest.raises(DeploymentInputError, match="outside the declared Pod network"):
        verify_network(platform.access, narrow, manifest.foundation.probe_image)
    assert not any(key[1].startswith("bigrae-probe-") for key in platform.objects)


def test_network_probe_requires_an_immutable_oci_image(platform, settings):
    from onprem_probes import verify_network

    with pytest.raises(DeploymentInputError, match="immutable probe image"):
        verify_network(
            platform.access, settings, SimpleNamespace(origin="https://x.invalid", digest="sha256:" + "a" * 64)
        )


def test_kube_vip_requires_an_oci_image(settings, manifest):
    from onprem_kube import vip_objects

    manifest.components.kube_vip.origin = "https://releases.example.invalid/kube-vip"
    with pytest.raises(DeploymentInputError, match="OCI image"):
        vip_objects(settings, manifest)


def test_datastore_membership_must_be_the_three_admitted_servers(platform, settings):
    from onprem_static import verify_etcd_members

    verify_etcd_members(platform.access, settings)
    wrong = settings.model_copy(
        update={
            "inventory": settings.inventory.model_copy(
                update={
                    "platform_hosts": [
                        host.model_copy(update={"platform_address": IPv4Address("192.0.2.30")}) if index == 0 else host
                        for index, host in enumerate(settings.inventory.platform_hosts)
                    ]
                }
            )
        }
    )
    with pytest.raises(DeploymentInputError, match="membership"):
        verify_etcd_members(platform.access, wrong)


STATIC_COMPONENTS = ("etcd", "kube-apiserver", "kube-controller-manager", "kube-scheduler", "kube-proxy")
TOKEN = "K10" + "a" * 64 + "::server:" + "b" * 32
SENSITIVE = ("/", "/var/lib", "/var/log", "/etc", "/usr/local", "/root", "/home", "/tmp", "/var/tmp")  # noqa: S108


def _observation(host, *, initialized: bool, owner: dict | None) -> dict:
    return {
        "hardware_id": host.hardware_id,
        "os_id": "ubuntu",
        "os_version": "24.04",
        "architecture": "x86_64",
        "boot_serials": [host.boot_disk_serial],
        "sensitive_paths": {path: [["lvm", "crypt", "part", "crypto_LUKS", "disk"]] for path in SENSITIVE},
        "swap_paths": [],
        "nested_mounts": {},
        "disks": [
            {
                "serial": host.data_disk_serial,
                "type": "disk",
                "fstype": None,
                "mountpoints": [],
                "children": [],
                "signatures": [],
            }
        ],
        "interfaces": [{"name": host.platform_interface, "addresses": [str(host.platform_address)], "mtu": 1500}],
        "machine_id": hashlib.md5(host.name.encode(), usedforsecurity=False).hexdigest(),
        "owner": owner,
        "rke2_present": initialized,
        "foreign_rke2_inputs": False,
        "rke2_unit_drop_ins": {},
        "token_present": initialized,
        "cluster_initialized": initialized,
        "clock_synced": True,
        "tools_ready": True,
        "kernel": "6.8.0",
    }


class FakeHosts(FakePlatform):
    """Three scripted platform hosts that share one cluster."""

    def __init__(self, settings, manifest, configuration):
        super().__init__(settings, manifest, configuration)
        self.static_images = configuration["static_images"]
        self.initialized: set[str] = set()
        self.owners: dict[str, dict] = {}
        self.vip_holder: str | None = None
        self.target = ""

    def accesses(self) -> dict[str, HostAccess]:
        return {
            host.name: HostAccess(self, Path("/private/ssh-config"), host.name)
            for host in self.settings.inventory.platform_hosts
        }

    def run(self, argv, **kwargs):
        self.target = argv[3]
        return super().run(argv, **kwargs)

    def _host_by_name(self):
        return next(host for host in self.settings.inventory.platform_hosts if host.name == self.target)

    def _manifest(self, name: str) -> str:
        command = (
            ["kube-apiserver", "--enable-admission-plugins=NodeRestriction"] if name == "kube-apiserver" else [name]
        )
        container = {"name": name, "image": self.static_images[name + "-image"], "command": command}
        return yaml.safe_dump({"kind": "Pod", "spec": {"containers": [container]}})

    def _host(self, command):
        host = self._host_by_name()
        if command == ["python3", "-"]:
            owner = self.owners.get(host.name)
            return ProcessResult(
                0, json.dumps(_observation(host, initialized=host.name in self.initialized, owner=owner))
            )
        if command[:3] == ["ip", "-json", "route"]:
            address = command[-1]
            if address == str(self.settings.network.platform_vip) and self.vip_holder == host.name:
                return ProcessResult(0, json.dumps([{"type": "local", "dev": "lo"}]))
            route = {"dev": host.platform_interface, "prefsrc": str(host.platform_address)}
            return ProcessResult(0, json.dumps([route]))
        if command[:3] == ["ip", "-json", "address"]:
            vip = str(self.settings.network.platform_vip)
            return ProcessResult(0, json.dumps([{"addr_info": [{"family": "inet", "local": vip, "prefixlen": 32}]}]))
        if command[0] == "arping":
            return ProcessResult(0)
        if command == ["cat", "/var/lib/rancher/rke2/server/token"]:
            return ProcessResult(0, TOKEN + "\n")
        if command[:2] == ["python3", "-c"]:
            return ProcessResult(0, hashlib.sha256(TOKEN.encode()).hexdigest() + "\n")
        if command == ["systemctl", "restart", "rke2-server"]:
            return ProcessResult(0)
        if command[0] == "ls":
            return ProcessResult(0, "\n".join(name + ".yaml" for name in STATIC_COMPONENTS) + "\n")
        if command[0] == "stat":
            return ProcessResult(0, "0:600:regular file\n")
        if command[0] == "cat":
            return ProcessResult(0, self._manifest(Path(command[1]).stem))
        if "inspecti" in command:
            return ProcessResult(0, json.dumps({"status": {"id": "sha256:local", "repoDigests": [command[-1]]}}))
        if "ps" in command:
            name = command[command.index("--name") + 1]
            image = self.static_images[name + "-image"]
            running = {"id": name + "-container", "metadata": {"name": name}, "imageRef": image}
            return ProcessResult(0, json.dumps({"containers": [running]}))
        return super()._host(command)


class FakeRunner:
    """The local process boundary: it records each Ansible run and marks the host installed."""

    def __init__(self, hosts: FakeHosts, ansible_version: str = "2.19.15"):
        self.hosts = hosts
        self.base_env = {"PATH": "/usr/bin"}
        self.playbooks: list[dict] = []
        self.ansible_version = ansible_version

    def run(self, argv, *, env=None, sensitive=False, timeout=None, check=True, input_text=None):
        assert sensitive
        if argv[:2] == ["ansible-playbook", "--version"]:
            return ProcessResult(0, f"ansible-playbook [core {self.ansible_version}]\n")
        assert argv[0] == "ansible-playbook" and env["HOME"] and env["ANSIBLE_CONFIG"].endswith("onprem/ansible.cfg")
        inventory = json.loads(Path(argv[2]).read_text())["platform"]["hosts"]
        ((name, variables),) = inventory.items()
        self.playbooks.append({name: variables})
        self.hosts.initialized.add(name)
        self.hosts.owners[name] = variables["foundation_owner"]
        return ProcessResult(0)


@pytest.fixture
def hosts(settings, manifest, configuration, monkeypatch):
    monkeypatch.setattr("time.sleep", lambda _: None)
    configuration["static_images"] = {
        name + "-image": _image(name, "6")
        for name in (
            "kube-apiserver",
            "kube-controller-manager",
            "kube-scheduler",
            "kube-proxy",
            "etcd",
            "pause",
            "helm-job",
        )
    }
    fake = FakeHosts(settings, manifest, configuration)
    fake.manifest_version = manifest.components.rke2.version
    return fake


def _staged(tmp_path: Path) -> dict[str, Path]:
    import io
    import tarfile

    archive = tmp_path / "rke2.tar.gz"
    with tarfile.open(archive, "w:gz") as payload:
        for name, content in (("bin/rke2", b"server"), ("lib/systemd/system/rke2-server.service", b"[Unit]\n")):
            info = tarfile.TarInfo(name)
            info.size = len(content)
            info.mode = 0o755
            payload.addfile(info, io.BytesIO(content))
    return {"rke2.tar.gz": archive, "rke2-images.tar.zst": tmp_path / "images.tar.zst"}


def _install(hosts, settings, manifest, configuration, state, tmp_path):
    from onprem_bootstrap import HostInstall, _admitted_hosts, _install_foundation

    access = hosts.accesses()
    workdir = tmp_path / "work"
    workdir.mkdir(mode=0o700, exist_ok=True)
    runner = FakeRunner(hosts)
    admitted = _admitted_hosts(settings, access, state)
    install = HostInstall(settings, configuration, state, workdir, _staged(tmp_path), runner)
    _install_foundation(install, access, admitted, manifest, state.path.parent)
    return runner


def test_bootstrap_installs_each_host_in_order_and_reaches_ready(
    hosts, settings, manifest, configuration, state, tmp_path
):
    runner = _install(hosts, settings, manifest, configuration, state, tmp_path)
    assert [next(iter(item)) for item in runner.playbooks] == ["platform-1", "platform-2", "platform-3"]
    first, second = runner.playbooks[0]["platform-1"], runner.playbooks[1]["platform-2"]
    assert "/etc/bigrae/secure-join-token" not in {item["dest"] for item in first["foundation_files"]}
    assert "/etc/bigrae/secure-join-token" in {item["dest"] for item in second["foundation_files"]}
    assert first["foundation_owner"] == {
        "installation_id": state.installation_id,
        "hardware_id": "synthetic-platform-1",
    }
    assert state.stage == "ready"
    assert (state.path.parent / "secure-join-token").read_text() == TOKEN
    restarts = [call for call in hosts.calls if call == ["systemctl", "restart", "rke2-server"]]
    assert len(restarts) == 3


def test_bootstrap_rerun_keeps_the_retained_cluster_and_vip(hosts, settings, manifest, configuration, state, tmp_path):
    _install(hosts, settings, manifest, configuration, state, tmp_path)
    digest = state.value["contracts_sha256"]
    hosts.vip_holder = "platform-1"
    hosts.calls.clear()
    runner = _install(hosts, settings, manifest, configuration, state, tmp_path)
    assert state.stage == "ready" and state.value["contracts_sha256"] == digest
    assert not any(call[0] == "arping" for call in hosts.calls)
    assert not any(call == ["systemctl", "restart", "rke2-server"] for call in hosts.calls)
    assert len(runner.playbooks) == 3


def test_a_member_from_another_retained_cluster_is_refused(hosts, settings, manifest, configuration, state, tmp_path):
    _install(hosts, settings, manifest, configuration, state, tmp_path)
    (state.path.parent / "secure-join-token").unlink()
    from onprem_state import write_private_bytes

    write_private_bytes(state.path.parent / "secure-join-token", (TOKEN + "x").encode())
    hosts.vip_holder = "platform-1"
    with pytest.raises(DeploymentInputError, match="different retained cluster"):
        _install(hosts, settings, manifest, configuration, state, tmp_path)


def test_lost_recovery_custody_is_refused(hosts, settings, manifest, configuration, state, tmp_path):
    _install(hosts, settings, manifest, configuration, state, tmp_path)
    (state.path.parent / "secure-join-token").unlink()
    hosts.vip_holder = "platform-1"
    with pytest.raises(DeploymentInputError, match="lost independent recovery custody"):
        _install(hosts, settings, manifest, configuration, state, tmp_path)


def test_a_member_that_lost_its_datastore_requires_recovery(hosts, settings, manifest, configuration, state, tmp_path):
    _install(hosts, settings, manifest, configuration, state, tmp_path)
    hosts.initialized.discard("platform-2")
    hosts.vip_holder = "platform-1"
    with pytest.raises(DeploymentInputError, match="lost datastore state"):
        _install(hosts, settings, manifest, configuration, state, tmp_path)


def test_operator_key_reference_and_host_fingerprints_authenticate_every_host(settings, tmp_path):
    from onprem_access import authenticated_access

    keys = {host.name: base64.b64encode(host.name.encode() * 4).decode() for host in settings.inventory.platform_hosts}

    def fingerprint(encoded: str) -> str:
        digest = hashlib.sha256(base64.b64decode(encoded)).digest()
        return "SHA256:" + base64.b64encode(digest).decode().rstrip("=")

    pinned = settings.model_copy(
        update={
            "inventory": settings.inventory.model_copy(
                update={
                    "platform_hosts": [
                        host.model_copy(update={"ssh_host_key_sha256": fingerprint(keys[host.name])})
                        for host in settings.inventory.platform_hosts
                    ]
                }
            )
        }
    )
    addresses = {str(host.management_address): host.name for host in settings.inventory.platform_hosts}

    class Scanner:
        def __init__(self, replace=None):
            self.replace = replace or {}

        def run(self, argv, **kwargs):
            assert argv[:2] == ["ssh-keyscan", "-T"]
            address = argv[-1]
            key = self.replace.get(address, keys[addresses[address]])
            return ProcessResult(0, f"# {address}:22 SSH-2.0\n{address} ssh-ed25519 {key}\n")

    inputs = tmp_path / "inputs"
    inputs.mkdir()
    (inputs / "operator-key").write_text("synthetic operator key\n")
    (inputs / "operator-key").chmod(0o600)
    workdir = tmp_path / "work"
    workdir.mkdir(mode=0o700)
    access = authenticated_access(pinned, inputs, workdir, "file:operator-key", Scanner())
    assert set(access) == {"platform-1", "platform-2", "platform-3"}
    config = (workdir / "ssh-config").read_text()
    assert "StrictHostKeyChecking yes" in config and "GlobalKnownHostsFile /dev/null" in config
    assert (workdir / "operator-key").read_text() == "synthetic operator key\n"
    assert len((workdir / "known-hosts").read_text().splitlines()) == 3

    other = tmp_path / "other"
    other.mkdir(mode=0o700)
    with pytest.raises(DeploymentInputError, match="does not match the admitted fingerprint"):
        authenticated_access(pinned, inputs, other, "file:operator-key", Scanner({"192.0.2.2": keys["platform-1"]}))
    with pytest.raises(DeploymentInputError, match="malformed"):
        authenticated_access(pinned, inputs, other, "file:operator-key", Scanner({"192.0.2.1": "not-base64*"}))


@pytest.mark.parametrize(
    ("reference", "message"),
    [
        ("file:../escape", "not admitted"),
        ("env:MISSING_OPERATOR_KEY", "unavailable"),
        ("file:missing-key", "unavailable or unsafe"),
        ("file:shared-key", "unavailable or unsafe"),
        ("file:empty-key", "empty or exceeds"),
    ],
)
def test_operator_references_refuse_unsafe_or_missing_material(tmp_path, monkeypatch, reference, message):
    from onprem_access import reference_value

    monkeypatch.delenv("MISSING_OPERATOR_KEY", raising=False)
    (tmp_path / "shared-key").mkdir()
    (tmp_path / "empty-key").write_text("")
    (tmp_path / "empty-key").chmod(0o600)
    with pytest.raises(DeploymentInputError, match=message):
        reference_value(reference, tmp_path)


def test_operator_reference_reads_an_environment_value(monkeypatch, tmp_path):
    from onprem_access import reference_value

    monkeypatch.setenv("SYNTHETIC_OPERATOR_KEY", "synthetic")
    assert reference_value("env:SYNTHETIC_OPERATOR_KEY", tmp_path) == "synthetic"
