"""Identity and storage refusal tests at the host observation boundary."""

from __future__ import annotations

from copy import deepcopy
from pathlib import Path

import pytest
import yaml
from installation.settings_onprem import OnpremSettings

from gcp_inputs import DeploymentInputError

ROOT = __import__("pathlib").Path(__file__).resolve().parents[3]


@pytest.fixture
def host_intent():
    settings = yaml.safe_load((ROOT / "shifter/installation/examples/onprem.yaml").read_text())["settings"]
    for index, host in enumerate(settings["inventory"]["platform_hosts"]):
        host.update(platform_address=f"192.0.2.{18 + index}", platform_interface="enp2s0")
    return OnpremSettings.model_validate(settings)


@pytest.fixture
def observed():
    return {
        "hardware_id": "synthetic-platform-1",
        "os_id": "ubuntu",
        "os_version": "24.04",
        "architecture": "x86_64",
        "boot_serials": ["platform-1-boot"],
        "sensitive_paths": {
            path: [["lvm", "crypt", "part", "crypto_LUKS", "disk"]]
            for path in ("/", "/var/lib", "/var/log", "/etc", "/usr/local", "/root", "/home", "/tmp", "/var/tmp")  # noqa: S108 - observation fixture
        },
        "swap_paths": [],
        "nested_mounts": {},
        "disks": [
            {
                "serial": "platform-1-data",
                "type": "disk",
                "fstype": None,
                "mountpoints": [],
                "children": [],
                "signatures": [],
            }
        ],
        "interfaces": [{"name": "enp2s0", "addresses": ["192.0.2.18"], "mtu": 1500}],
        "machine_id": "a" * 32,
        "owner": None,
        "rke2_present": False,
        "foreign_rke2_inputs": False,
        "rke2_unit_drop_ins": {},
        "token_present": False,
        "cluster_initialized": False,
        "clock_synced": True,
        "tools_ready": True,
        "kernel": "6.8.0",
    }


def test_host_readback_accepts_declared_encrypted_boot_and_reserved_disk(host_intent, observed):
    from onprem_hosts import verify_host

    verify_host(host_intent.inventory.platform_hosts[0], observed, installation_id="b" * 32, mtu=1500)


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("hardware_id", "another-host"),
        ("os_id", "debian"),
        ("clock_synced", False),
        ("tools_ready", False),
        ("foreign_rke2_inputs", True),
        ("token_present", True),
        ("kernel", "4.15.0"),
        ("os_version", "22.04"),
        ("architecture", "aarch64"),
        ("boot_serials", ["another-boot"]),
        ("boot_serials", ["platform-1-boot", "another-boot"]),
        ("disks", []),
        ("nested_mounts", {"/var/lib/rancher/rke2": [["part", "disk"]]}),
        ("interfaces", [{"name": "enp3s0", "addresses": ["192.0.2.18"], "mtu": 1500}]),
        ("rke2_present", True),
        ("owner", {"installation_id": "foreign"}),
    ],
)
def test_mismatched_host_refused(host_intent, observed, field, value):
    from onprem_hosts import verify_host

    observed[field] = value
    with pytest.raises(DeploymentInputError):
        verify_host(host_intent.inventory.platform_hosts[0], observed, installation_id="b" * 32, mtu=1500)


@pytest.mark.parametrize("path", ["/", "/var/lib", "/var/log", "/etc", "/root", "/home", "/tmp", "/var/tmp"])  # noqa: S108 - observation fixture
def test_every_sensitive_path_requires_encryption(host_intent, observed, path):
    from onprem_hosts import verify_host

    observed["sensitive_paths"][path] = [["lvm", "part", "disk"]]
    with pytest.raises(DeploymentInputError):
        verify_host(host_intent.inventory.platform_hosts[0], observed, installation_id="b" * 32, mtu=1500)


def test_one_encrypted_ancestor_does_not_cover_another_plaintext_backing_device(host_intent, observed):
    from onprem_hosts import verify_host

    observed["sensitive_paths"]["/"] = [["lvm", "crypt", "crypto_LUKS", "disk"], ["lvm", "part", "disk"]]
    with pytest.raises(DeploymentInputError):
        verify_host(host_intent.inventory.platform_hosts[0], observed, installation_id="b" * 32, mtu=1500)


@pytest.mark.parametrize(
    "change",
    [{"fstype": "ext4"}, {"children": [{"type": "part"}]}, {"mountpoints": ["/data"]}, {"signatures": ["gpt"]}],
)
def test_reserved_data_disk_must_be_unused(host_intent, observed, change):
    from onprem_hosts import verify_host

    observed["disks"][0].update(change)
    with pytest.raises(DeploymentInputError):
        verify_host(host_intent.inventory.platform_hosts[0], observed, installation_id="b" * 32, mtu=1500)


def test_duplicate_serial_is_ambiguous(host_intent, observed):
    from onprem_hosts import verify_host

    observed["disks"].append(deepcopy(observed["disks"][0]))
    with pytest.raises(DeploymentInputError):
        verify_host(host_intent.inventory.platform_hosts[0], observed, installation_id="b" * 32, mtu=1500)


def test_owned_rerun_is_admitted_without_changing_identity(host_intent, observed):
    from onprem_hosts import verify_host

    observed.update(owner={"installation_id": "b" * 32, "hardware_id": "synthetic-platform-1"}, rke2_present=True)
    verify_host(host_intent.inventory.platform_hosts[0], observed, installation_id="b" * 32, mtu=1500)


@pytest.mark.parametrize("bad_route", [{"gateway": "192.0.2.1"}, {"dev": "wrong"}, {"prefsrc": "192.0.2.99"}])
def test_platform_route_cannot_use_a_router_or_another_interface(host_intent, bad_route):
    import json
    from types import SimpleNamespace

    from onprem_hosts import verify_platform_routes

    class Access:
        def run(self, argv, **kwargs):
            route = {"dev": "enp2s0", "prefsrc": "192.0.2.18", **bad_route}
            return SimpleNamespace(stdout=json.dumps([route]))

    access = {host.name: Access() for host in host_intent.inventory.platform_hosts}
    with pytest.raises(DeploymentInputError, match="layer-two"):
        verify_platform_routes(host_intent, access, vip_retained=False)


def _observer():
    import importlib.util

    path = Path(__file__).resolve().parents[1] / "onprem/observe_host.py"
    spec = importlib.util.spec_from_file_location("observe_host", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_observer_reads_signatures_only_from_disks(monkeypatch):
    """An empty optical or BMC virtual-media drive has no readable signatures."""
    import json

    observer = _observer()
    calls = []

    def command(*argv):
        calls.append(argv)
        if argv[0] == "lsblk":
            devices = [("sr0", "rom", "virtual-media"), ("vdb", "disk", "platform-1-data")]
            return json.dumps(
                {
                    "blockdevices": [
                        {"name": name, "type": kind, "serial": serial, "fstype": None, "mountpoints": [None]}
                        for name, kind, serial in devices
                    ]
                }
            )
        if argv[:2] == ("wipefs", "--json") and argv[-1] == "/dev/vdb":
            return json.dumps({"signatures": []})
        raise AssertionError(argv)

    monkeypatch.setattr(observer, "command", command)
    disks = observer.disk_inventory()
    assert [disk["signatures"] for disk in disks] == [None, []]
    assert all(disk["mountpoints"] == [] and disk["children"] == [] for disk in disks)


def test_observer_reads_swap_from_the_kernel_table():
    """Ubuntu 24.04 swapon has no JSON output; the kernel table is the stable source."""
    observer = _observer()
    text = (
        "Filename\t\t\t\tType\t\tSize\t\tUsed\t\tPriority\n"
        "/swap.img                               file\t\t4194300\t\t0\t\t-2\n"
        "/dev/dm-2                               partition\t1048572\t\t0\t\t-3\n"
        "/var/my\\040swap                        file\t\t1024\t\t0\t\t-4\n"
    )
    assert observer.swap_entries(text) == [
        {"name": "/swap.img", "type": "file"},
        {"name": "/dev/dm-2", "type": "partition"},
        {"name": "/var/my swap", "type": "file"},
    ]
    assert observer.swap_entries("Filename\tType\tSize\tUsed\tPriority\n") == []


@pytest.mark.parametrize(
    ("args", "admitted"),
    [
        (["--enable-admission-plugins=NodeRestriction"], True),
        (["--enable-admission-plugins=PodSecurity,NodeRestriction"], True),
        ([], False),
        (["--enable-admission-plugins=PodSecurity"], False),
        (["--enable-admission-plugins=NodeRestriction", "--disable-admission-plugins=NodeRestriction"], False),
    ],
)
def test_api_server_must_keep_node_restriction(args, admitted):
    """The system Pod policy leaves node mirror records to NodeRestriction."""
    from onprem_static import node_restriction_enabled

    manifest = {"spec": {"containers": [{"command": ["kube-apiserver"], "args": args}]}}
    assert node_restriction_enabled(manifest) is admitted


def _network(host_intent, holders, *, vip_interface="enp2s0"):
    """Model iproute2 JSON for each host; a holder has the VIP on vip_interface."""
    import json
    from types import SimpleNamespace

    vip = str(host_intent.network.platform_vip)

    class Host:
        def __init__(self, own, holds):
            self.own, self.holds = own, holds

        def run(self, argv, **kwargs):
            if argv[:3] == ["ip", "-json", "route"]:
                if self.holds and argv[-1] == vip:
                    route = {"type": "local", "dst": vip, "dev": "lo", "prefsrc": vip, "table": "local"}
                else:
                    route = {"dst": argv[-1], "dev": "enp2s0", "prefsrc": self.own}
                return SimpleNamespace(stdout=json.dumps([route]), returncode=0)
            if argv[:3] == ["ip", "-json", "address"]:
                addresses = [{"family": "inet", "local": self.own, "prefixlen": 28}]
                if self.holds and argv[-1] == vip_interface:
                    addresses.append({"family": "inet", "local": vip, "prefixlen": 32})
                return SimpleNamespace(stdout=json.dumps([{"ifname": argv[-1], "addr_info": addresses}]), returncode=0)
            if argv[0] == "arping":
                return SimpleNamespace(stdout="", returncode=1 if any(holders) else 0)
            raise AssertionError(argv)

    hosts = host_intent.inventory.platform_hosts
    return {host.name: Host(str(host.platform_address), host.name in holders) for host in hosts}


def test_rerun_accepts_the_retained_vip_on_its_declared_interface(host_intent):
    from onprem_hosts import verify_platform_routes

    verify_platform_routes(host_intent, _network(host_intent, {"platform-1"}), vip_retained=True)
    verify_platform_routes(host_intent, _network(host_intent, set()), vip_retained=True)


@pytest.mark.parametrize(
    ("holders", "retained", "interface"),
    [
        ({"platform-1"}, False, "enp2s0"),
        ({"platform-1"}, True, "enp9s0"),
        ({"platform-1", "platform-2"}, True, "enp2s0"),
    ],
)
def test_vip_holder_must_be_retained_single_and_on_the_platform_interface(host_intent, holders, retained, interface):
    from onprem_hosts import verify_platform_routes

    with pytest.raises(DeploymentInputError):
        verify_platform_routes(
            host_intent, _network(host_intent, holders, vip_interface=interface), vip_retained=retained
        )


def _cri(states):
    """Model crictl ps output: each call returns the next list of running container names."""
    import json
    from types import SimpleNamespace

    calls = iter(states)

    class Host:
        def run(self, argv, **kwargs):
            names = next(calls)
            containers = [{"id": str(index), "metadata": {"name": name}} for index, name in enumerate(names)]
            return SimpleNamespace(stdout=json.dumps({"containers": containers}), returncode=0)

    return Host()


def test_static_container_check_waits_through_boot_restart_backoff(monkeypatch):
    """At boot the controller manager can wait in restart backoff until the local API server starts."""
    import onprem_static

    monkeypatch.setattr(onprem_static.time, "sleep", lambda seconds: None)
    host = _cri([[], ["kube-controller-manager", "kube-controller-manager"], ["kube-controller-manager"]])
    assert onprem_static.running_container(host, "kube-controller-manager")["id"] == "0"


@pytest.mark.parametrize("names", [[], ["kube-scheduler", "kube-scheduler"]])
def test_static_container_check_is_bounded(monkeypatch, names):
    import onprem_static

    monkeypatch.setattr(onprem_static.time, "sleep", lambda seconds: None)
    host = _cri([names] * onprem_static.RUNNING_ATTEMPTS)
    with pytest.raises(DeploymentInputError):
        onprem_static.running_container(host, "kube-scheduler")


def test_static_contract_ignores_only_the_rotating_credential_file_hash():
    """RKE2 sets FILE_HASH to the digest of mounted credentials, which it reissues at each start."""
    from copy import deepcopy

    from onprem_static import static_spec_digest

    manifest = {
        "spec": {
            "containers": [
                {
                    "command": ["kube-proxy"],
                    "args": ["--proxy-mode=iptables"],
                    "env": [{"name": "FILE_HASH", "value": "a" * 64}, {"name": "NO_PROXY", "value": ".svc"}],
                }
            ]
        }
    }
    rotated = deepcopy(manifest)
    rotated["spec"]["containers"][0]["env"][0]["value"] = "b" * 64
    assert static_spec_digest(rotated) == static_spec_digest(manifest)
    for change in (
        lambda spec: spec["containers"][0]["args"].append("--v=9"),
        lambda spec: spec["containers"][0]["env"][1].update(value="*"),
        lambda spec: spec["containers"][0]["env"].append({"name": "FILE_HASH", "value": "c" * 64}),
        lambda spec: spec["containers"][0]["env"][0].update(name="OTHER"),
    ):
        changed = deepcopy(manifest)
        change(changed["spec"])
        assert static_spec_digest(changed) != static_spec_digest(manifest)


class _Workloads:
    """Model kubectl readbacks: rollouts in `unavailable` do not finish within the bound."""

    def __init__(self, unavailable=(), strict="true"):
        self.unavailable, self.strict, self.calls = set(unavailable), strict, []

    def kubectl(self, *args, check=True):
        import json
        from types import SimpleNamespace

        self.calls.append(args)
        if args[:2] == ("rollout", "status"):
            return SimpleNamespace(returncode=1 if args[2] in self.unavailable else 0, stdout="")
        if args[:3] == ("get", "configmap", "cilium-config"):
            data = {"enable-encryption-strict-mode-ingress": self.strict} if self.strict else {}
            return SimpleNamespace(returncode=0, stdout=json.dumps({"data": data}))
        raise AssertionError(args)


def test_readiness_waits_for_every_foundation_workload(host_intent):
    from onprem_kube import verify_foundation_workloads

    access = _Workloads()
    verify_foundation_workloads(access, host_intent)
    rollouts = {(args[2], args[4]) for args in access.calls if args[:2] == ("rollout", "status")}
    assert rollouts == {
        ("daemonset/cilium", "kube-system"),
        ("deployment/cilium-operator", "kube-system"),
        ("deployment/rke2-coredns-rke2-coredns", "kube-system"),
        ("deployment/rke2-coredns-rke2-coredns-autoscaler", "kube-system"),
        *{("daemonset/kube-vip-" + host.name, "bigrae-system") for host in host_intent.inventory.platform_hosts},
    }


@pytest.mark.parametrize(
    "workload",
    ["deployment/rke2-coredns-rke2-coredns", "deployment/cilium-operator", "daemonset/kube-vip-platform-3"],
)
def test_an_unavailable_foundation_workload_keeps_readiness_closed(host_intent, workload):
    from onprem_kube import verify_foundation_workloads

    with pytest.raises(DeploymentInputError, match="workload"):
        verify_foundation_workloads(_Workloads(unavailable={workload}), host_intent)


@pytest.mark.parametrize("strict", [None, "false"])
def test_readiness_requires_strict_encrypted_ingress(host_intent, strict):
    from onprem_kube import verify_foundation_workloads

    with pytest.raises(DeploymentInputError, match="encrypted"):
        verify_foundation_workloads(_Workloads(strict=strict), host_intent)


def _managed_drop_in():
    import hashlib

    from onprem_config import RKE2_FIREWALL_DEPENDENCY

    return {"bigrae.conf": hashlib.sha256(RKE2_FIREWALL_DEPENDENCY.encode()).hexdigest()}


def test_rerun_accepts_only_the_managed_rke2_unit_drop_in(host_intent, observed):
    from onprem_hosts import verify_host

    observed["rke2_unit_drop_ins"] = _managed_drop_in()
    verify_host(host_intent.inventory.platform_hosts[0], observed, installation_id="b" * 32, mtu=1500)


@pytest.mark.parametrize(
    "drop_ins",
    [
        None,
        {"bigrae.conf": "0" * 64},
        {"bigrae.conf": None},
        {**_managed_drop_in(), "override.conf": "0" * 64},
        {"override.conf": "0" * 64},
    ],
)
def test_unmanaged_rke2_unit_drop_in_is_refused(host_intent, observed, drop_ins):
    from onprem_hosts import verify_host

    observed["rke2_unit_drop_ins"] = drop_ins
    with pytest.raises(DeploymentInputError, match="unmanaged RKE2"):
        verify_host(host_intent.inventory.platform_hosts[0], observed, installation_id="b" * 32, mtu=1500)


def test_observer_digests_rke2_unit_drop_ins(tmp_path):
    import hashlib

    observer = _observer()
    assert observer.unit_drop_ins(tmp_path / "absent") == {}
    directory = tmp_path / "rke2-server.service.d"
    directory.mkdir()
    (directory / "bigrae.conf").write_text("[Unit]\n")
    (directory / "nested").mkdir()
    (directory / "link.conf").symlink_to(directory / "bigrae.conf")
    assert observer.unit_drop_ins(directory) == {
        "bigrae.conf": hashlib.sha256(b"[Unit]\n").hexdigest(),
        "nested": None,
        "link.conf": None,
    }
    linked = tmp_path / "linked.d"
    linked.symlink_to(directory)
    assert observer.unit_drop_ins(linked) is None
