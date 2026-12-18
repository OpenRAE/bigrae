"""Full scripted Rook/Ceph installation, contract convergence, rerun, and refusal tests."""

from __future__ import annotations

import base64
import copy
import hashlib
import io
import json
import shlex
import subprocess
import sys
import tarfile
from pathlib import Path

import pytest
import yaml

from gcp_inputs import DeploymentInputError
from gcp_process import ProcessResult
from onprem_contract_custody import ContractCustody
from onprem_policy import DUTIES
from onprem_state import foundation_state
from onprem_storage_custody import StorageContractCustody, StorageCustody, read_storage_recovery
from onprem_storage_policy import STORAGE_DUTIES
from tests.test_onprem_storage import LocalRgwTlsServer, _storage_settings, _tls_pem_files, closed_ephemeral_port

ROOT = Path(__file__).resolve().parents[3]
KUBECTL = "/var/lib/rancher/rke2/bin/kubectl"


def _img(name: str, ch: str) -> str:
    return f"registry.example.invalid/{name}@sha256:" + ch * 64


STORAGE_IMAGES = {
    "rook-operator": [_img("rook", "1")],
    "csi-rbdplugin": [_img("cephcsi", "2"), _img("registrar", "3")],
    "csi-rbdplugin-provisioner": [_img("cephcsi", "2"), _img("provisioner", "4")],
    "rook-ceph-detect-version": [_img("rook", "1"), _img("ceph", "5")],
    "rook-ceph-mon-canary": [_img("ceph", "5")],
    "rook-ceph-mon": [_img("ceph", "5")],
    "rook-ceph-mgr": [_img("ceph", "5")],
    "rook-ceph-osd-prepare": [_img("rook", "1"), _img("ceph", "5")],
    "rook-ceph-osd": [_img("ceph", "5")],
    "rook-ceph-rgw": [_img("ceph", "5")],
}


def _complete_foundation(state) -> None:
    custody = ContractCustody(state)
    for duty, (ns, account, controller) in DUTIES.items():
        spec: dict[str, object] = {
            "serviceAccountName": account,
            "containers": [{"name": duty, "image": _img(duty, "a")}],
        }
        if duty == "kube-vip":
            spec["automountServiceAccountToken"] = False
        custody.retain(duty, [{"component": duty, "namespace": ns, "controller": controller, "spec": spec}])
    custody.finish()
    state.checkpoint("ready")


def _storage_workload_templates() -> dict[str, list[dict]]:
    templates: dict[str, list[dict]] = {}
    for duty, (_, sa, _) in STORAGE_DUTIES.items():
        if duty == "rook-operator":
            continue
        if duty == "rook-ceph-detect-version":
            templates[duty] = [
                {
                    "serviceAccountName": sa,
                    "initContainers": [{"name": "init-copy-binaries", "image": STORAGE_IMAGES[duty][0]}],
                    "containers": [
                        {
                            "name": "cmd-reporter",
                            "image": STORAGE_IMAGES[duty][1],
                            "args": ["--config-map-name", cm_name],
                        }
                    ],
                }
                for cm_name in ("rook-ceph-detect-version", "ceph-object-controller-detect-version")
            ]
        elif duty == "csi-rbdplugin":
            templates[duty] = [
                {
                    "serviceAccountName": sa,
                    "hostNetwork": True,
                    "hostPID": True,
                    "containers": [{"name": "csi-rbdplugin", "image": STORAGE_IMAGES[duty][0]}],
                }
            ]
        elif duty == "rook-ceph-mon-canary":
            templates[duty] = [
                {
                    "serviceAccountName": sa,
                    "containers": [{"name": "mon-canary", "image": STORAGE_IMAGES[duty][0], "args": ["{{MON_ID}}"]}],
                }
            ]
        elif duty == "rook-ceph-mon":
            templates[duty] = [
                {
                    "serviceAccountName": sa,
                    "nodeSelector": {"kubernetes.io/hostname": "{{HOST_NAME}}"},
                    "containers": [
                        {
                            "name": "mon",
                            "image": STORAGE_IMAGES[duty][0],
                            "args": ["--id={{MON_ID}}", "--fsid={{FSID}}", "--public-addr={{MON_PUBLIC_IP}}"],
                        }
                    ],
                }
            ]
        elif duty == "rook-ceph-mgr":
            templates[duty] = [
                {
                    "serviceAccountName": sa,
                    "containers": [
                        {
                            "name": "mgr",
                            "image": STORAGE_IMAGES[duty][0],
                            "args": ["--id={{MGR_ID}}", "--fsid={{FSID}}"],
                        }
                    ],
                }
            ]
        elif duty == "rook-ceph-osd-prepare":
            templates[duty] = [
                {
                    "serviceAccountName": sa,
                    "hostIPC": True,
                    "nodeSelector": {"kubernetes.io/hostname": "{{HOST_NAME}}"},
                    "containers": [
                        {
                            "name": "provision",
                            "image": STORAGE_IMAGES[duty][0],
                            "args": ["--device={{DEVICE_PATH}}", "--fsid={{FSID}}"],
                        }
                    ],
                }
            ]
        elif duty == "rook-ceph-osd":
            templates[duty] = [
                {
                    "serviceAccountName": sa,
                    "hostIPC": True,
                    "nodeSelector": {"kubernetes.io/hostname": "{{HOST_NAME}}"},
                    "containers": [
                        {
                            "name": "osd",
                            "image": STORAGE_IMAGES[duty][0],
                            "args": [
                                "--id={{OSD_ID}}",
                                "--osd-uuid={{OSD_UUID}}",
                                "--block={{OSD_BLOCK_PATH}}",
                                "--class={{OSD_DEVICE_CLASS}}",
                                "--fsid={{FSID}}",
                            ],
                        }
                    ],
                }
            ]
        elif duty == "rook-ceph-rgw":
            templates[duty] = [
                {
                    "serviceAccountName": sa,
                    "containers": [{"name": "rgw", "image": STORAGE_IMAGES[duty][0], "args": ["--fsid={{FSID}}"]}],
                }
            ]
        else:
            templates[duty] = [
                {
                    "serviceAccountName": sa,
                    "containers": [{"name": duty, "image": STORAGE_IMAGES[duty][0]}],
                }
            ]
    return templates


def _build_release_dir(directory: Path, source_revision: str) -> tuple[Path, str]:
    release_dir = directory / "release"
    release_dir.mkdir(mode=0o700, exist_ok=True)
    chart_archive = release_dir / "rook-ceph.tgz"
    chart_files = {
        "rook-ceph/Chart.yaml": b"apiVersion: v2\nname: rook-ceph\nversion: 1.16.0\n",
        "rook-ceph/values.yaml": b"{}\n",
    }
    with tarfile.open(chart_archive, "w:gz") as tar:
        for name, data in chart_files.items():
            info = tarfile.TarInfo(name)
            info.size = len(data)
            tar.addfile(info, io.BytesIO(data))
    images_archive = release_dir / "storage-images.tar.zst"
    images_archive.write_bytes(b"synthetic-zstd-image-bundle")
    config_file = release_dir / "storage-configuration.json"
    config_file.write_text(
        json.dumps(
            {
                "images": STORAGE_IMAGES,
                "operator_values": {"image": {"repository": "rook"}},
                "workload_templates": _storage_workload_templates(),
            },
            sort_keys=True,
        )
    )

    base_manifest = json.loads((ROOT / "shifter/installation/examples/onprem-release.json").read_text())
    base_manifest["source_revision"] = source_revision
    base_manifest["components"]["rook"].update(
        version="1.16.0",
        digest="sha256:" + hashlib.sha256(chart_archive.read_bytes()).hexdigest(),
    )
    base_manifest["components"]["ceph"].update(
        version="19.2.0",
        origin="oci://registry.example.invalid/ceph",
        digest="sha256:" + "5" * 64,
    )
    probe_pin = {
        "architecture": "amd64",
        "version": "1.0.0",
        "origin": "oci://registry.example.invalid/probe",
        "digest": "sha256:" + "9" * 64,
    }
    base_manifest["foundation"] = {
        "rke2_images": copy.deepcopy(probe_pin),
        "system_configuration": copy.deepcopy(probe_pin),
        "probe_image": copy.deepcopy(probe_pin),
        "coredns_chart": copy.deepcopy(probe_pin),
    }
    base_manifest["storage"] = {
        "rook_chart": {
            "architecture": "amd64",
            "version": "1.16.0",
            "origin": "https://releases.example.invalid/rook-ceph.tgz",
            "digest": "sha256:" + hashlib.sha256(chart_archive.read_bytes()).hexdigest(),
        },
        "storage_images": {
            "architecture": "amd64",
            "version": "19.2.0",
            "origin": "https://releases.example.invalid/storage-images.tar.zst",
            "digest": "sha256:" + hashlib.sha256(images_archive.read_bytes()).hexdigest(),
        },
        "storage_configuration": {
            "architecture": "amd64",
            "version": "1.16.0",
            "origin": "https://releases.example.invalid/storage-configuration.json",
            "digest": "sha256:" + hashlib.sha256(config_file.read_bytes()).hexdigest(),
        },
    }
    from installation.onprem_release import parse_release_manifest, render_release_manifest

    manifest_text = render_release_manifest(parse_release_manifest(json.dumps(base_manifest)))
    (release_dir / "onprem-release.json").write_text(manifest_text)
    (release_dir / "onprem-release.sigstore.json").write_text("{}")
    manifest_digest = "sha256:" + hashlib.sha256(manifest_text.encode()).hexdigest()
    return release_dir, manifest_digest


class ScriptedStorageCluster:
    """Models three platform hosts, Helm template rendering, Rook operator reconciliation, and Ceph CLI."""

    def __init__(self, settings, installation_id: str, inputs_dir: Path | None = None):
        self.settings = settings
        self.installation_id = installation_id
        self.inputs_dir = inputs_dir
        self.base_env: dict[str, str] = {}
        self.disks_encrypted = False
        self.fsid = "11111111-2222-3333-4444-555555555555"
        self.objects: dict[tuple[str, str, str], dict] = {}
        self.forged_workload = False
        self.tampered_initial_osd_prepare = False
        self.drift_on_rerun = False
        self.unlabeled_probe_succeeds = False
        self.host_luks_overrides: dict[str, str] = {}
        self.policy_actions_history: list[tuple[str, list[str]]] = []
        self.operator_applied_after_deny = False
        for app_ns in ("shifter-platform", "shifter-jobs", "shifter-plugins", "shifter-acquisition"):
            self._store(
                {
                    "kind": "Namespace",
                    "metadata": {"name": app_ns, "labels": {"pod-security.kubernetes.io/enforce": "restricted"}},
                }
            )

    def _store(self, item: dict) -> None:
        import uuid

        meta = item.setdefault("metadata", {})
        uid_seed = f"{item['kind'].lower()}:{meta.get('namespace', '')}:{meta['name']}"
        meta.setdefault("uid", str(uuid.uuid5(uuid.NAMESPACE_OID, uid_seed)))
        self.objects[(item["kind"].lower(), meta.get("namespace", ""), meta["name"])] = copy.deepcopy(item)

    def run(self, argv, *, input_text=None, env=None, sensitive=False, timeout=None, check=True):
        if argv[0] == "ssh-keyscan":
            addr = argv[-1]
            key_b64 = base64.b64encode(b"\x00" * 32).decode()
            return ProcessResult(0, f"{addr} ssh-ed25519 {key_b64}\n", "")
        if argv[0] == "helm" and argv[1] == "template":
            return ProcessResult(0, self._rendered_operator_chart(), "")
        if argv[0] == "scp":
            return ProcessResult(0, "", "")
        if argv[0] == "ssh":
            remote_cmd = argv[-1]
            if "mktemp -d" in remote_cmd:
                return ProcessResult(0, "/home/installer/stage.123\n", "")
            host_name = argv[3]
            parts = shlex.split(remote_cmd)
            assert parts[:2] == ["sudo", "-n"]
            cmd = parts[2:]
            if cmd[0] == KUBECTL:
                return self._kubectl(cmd[3:], input_text, check=check)
            return self._host_cmd(host_name, cmd)
        raise AssertionError(argv)

    def _rendered_operator_chart(self) -> str:
        docs = [
            {
                "apiVersion": "apiextensions.k8s.io/v1",
                "kind": "CustomResourceDefinition",
                "metadata": {"name": f"{plural}.ceph.rook.io"},
            }
            for plural in ("cephclusters", "cephblockpools", "cephobjectstores", "cephobjectstoreusers")
        ]
        docs.extend(
            [
                {
                    "apiVersion": "v1",
                    "kind": "ServiceAccount",
                    "metadata": {"name": "rook-ceph-system", "namespace": "rook-ceph"},
                },
                {
                    "apiVersion": "rbac.authorization.k8s.io/v1",
                    "kind": "ClusterRole",
                    "metadata": {"name": "rook-ceph-global"},
                    "rules": [
                        {
                            "apiGroups": ["ceph.rook.io"],
                            "resources": ["*"],
                            "verbs": ["*"],
                        },
                        {
                            "apiGroups": ["storage.k8s.io"],
                            "resources": ["storageclasses", "csidrivers"],
                            "verbs": ["get", "list", "watch", "create", "update", "delete"],
                        },
                    ],
                },
                {
                    "apiVersion": "rbac.authorization.k8s.io/v1",
                    "kind": "Role",
                    "metadata": {"name": "rook-ceph-osd", "namespace": "rook-ceph"},
                    "rules": [
                        {
                            "apiGroups": ["ceph.rook.io"],
                            "resources": ["cephclusters", "cephclusters/finalizers"],
                            "verbs": ["get", "list", "create", "update", "delete"],
                        }
                    ],
                },
                {
                    "apiVersion": "rbac.authorization.k8s.io/v1",
                    "kind": "Role",
                    "metadata": {"name": "rook-ceph-mgr", "namespace": "rook-ceph"},
                    "rules": [
                        {
                            "apiGroups": ["ceph.rook.io"],
                            "resources": ["cephclusters", "cephblockpools", "cephobjectstores", "cephobjectstoreusers"],
                            "verbs": ["get", "list", "watch", "create", "update", "delete", "patch"],
                        }
                    ],
                },
            ]
        )
        docs.append(
            {
                "apiVersion": "apps/v1",
                "kind": "Deployment",
                "metadata": {"name": "rook-ceph-operator", "namespace": "rook-ceph"},
                "spec": {
                    "replicas": 1,
                    "template": {
                        "spec": {
                            "serviceAccountName": "rook-ceph-system",
                            "containers": [{"name": "rook-ceph-operator", "image": STORAGE_IMAGES["rook-operator"][0]}],
                        }
                    },
                },
            }
        )
        return yaml.safe_dump_all(docs)

    def _host_cmd(self, host_name: str, cmd: list[str]) -> ProcessResult:
        if cmd[:2] == ["python3", "-"]:
            host_obj = next(h for h in self.settings.inventory.platform_hosts if h.name == host_name)
            idx = sorted(h.name for h in self.settings.inventory.platform_hosts).index(host_name)
            disk: dict[str, object] = (
                {
                    "name": "vdb",
                    "serial": host_obj.data_disk_serial,
                    "type": "disk",
                    "fstype": "crypto_LUKS",
                    "luks_uuid": self.host_luks_overrides.get(host_name, f"11111111-2222-3333-4444-55555555550{idx}"),
                    "mountpoints": [],
                    "children": [{"name": f"osd-crypt-{idx}", "type": "crypt", "mountpoints": []}],
                    "signatures": [{"type": "crypto_LUKS"}],
                }
                if self.disks_encrypted
                else {
                    "name": "vdb",
                    "serial": host_obj.data_disk_serial,
                    "type": "disk",
                    "fstype": None,
                    "mountpoints": [],
                    "children": [],
                    "signatures": [],
                }
            )
            obs = {
                "hardware_id": host_obj.hardware_id,
                "os_id": "ubuntu",
                "os_version": "24.04",
                "architecture": "x86_64",
                "boot_serials": [host_obj.boot_disk_serial],
                "sensitive_paths": {
                    p: [["lvm", "crypt", "part", "crypto_LUKS", "disk"]]
                    for p in ("/", "/var/lib", "/var/log", "/etc", "/usr/local", "/root", "/home", "/tmp", "/var/tmp")  # noqa: S108
                },
                "swap_paths": [],
                "nested_mounts": {},
                "disks": [disk],
                "interfaces": [{"name": "enp2s0", "addresses": [str(host_obj.platform_address)], "mtu": 1500}],
                "machine_id": f"{idx}" * 32,
                "owner": {"installation_id": self.installation_id, "hardware_id": host_obj.hardware_id},
                "rke2_present": True,
                "foreign_rke2_inputs": False,
                "rke2_unit_drop_ins": {},
                "token_present": True,
                "cluster_initialized": True,
                "clock_synced": True,
                "tools_ready": True,
                "kernel": "6.8.0",
            }
            return ProcessResult(0, json.dumps(obs), "")
        if cmd[0] in {"python3", "rm", "sh"}:
            return ProcessResult(0, "", "")
        raise AssertionError((host_name, cmd))

    def _spawn_rook_workloads(self) -> None:
        self.disks_encrypted = True
        op_uid = self.objects[("deployment", "rook-ceph", "rook-ceph-operator")]["metadata"]["uid"]
        cluster_uid = self.objects[("cephcluster", "rook-ceph", "rook-ceph")]["metadata"]["uid"]
        store_uid = self.objects[("cephobjectstore", "rook-ceph", "dedicated-store")]["metadata"]["uid"]
        owner_op = [
            {"kind": "Deployment", "name": "rook-ceph-operator", "uid": "forged" if self.forged_workload else op_uid}
        ]
        owner_cl = [{"kind": "CephCluster", "name": "rook-ceph", "uid": cluster_uid}]
        owner_st = [{"kind": "CephObjectStore", "name": "dedicated-store", "uid": store_uid}]
        hosts = sorted(h.name for h in self.settings.inventory.platform_hosts)

        self._store(
            {
                "kind": "Secret",
                "metadata": {"name": "rook-ceph-mon", "namespace": "rook-ceph"},
                "data": {"fsid": base64.b64encode(self.fsid.encode()).decode()},
            }
        )

        def add_wl(
            kind: str,
            name: str,
            duty: str,
            owners: list[dict],
            spec: dict,
            status: dict | None = None,
        ):
            self._store(
                {
                    "kind": kind,
                    "metadata": {"name": name, "namespace": "rook-ceph", "ownerReferences": owners},
                    "spec": {"replicas": 1, "template": {"spec": spec}},
                    "status": status or {"readyReplicas": 1},
                }
            )

        add_wl(
            "DaemonSet",
            "csi-rbdplugin",
            "csi-rbdplugin",
            owner_op,
            {
                "serviceAccountName": STORAGE_DUTIES["csi-rbdplugin"][1],
                "hostNetwork": True,
                "hostPID": True,
                "containers": [{"name": "csi-rbdplugin", "image": STORAGE_IMAGES["csi-rbdplugin"][0]}],
            },
            {"desiredNumberScheduled": 3, "numberReady": 3},
        )
        add_wl(
            "Deployment",
            "csi-rbdplugin-provisioner",
            "csi-rbdplugin-provisioner",
            owner_op,
            {
                "serviceAccountName": STORAGE_DUTIES["csi-rbdplugin-provisioner"][1],
                "containers": [
                    {"name": "csi-rbdplugin-provisioner", "image": STORAGE_IMAGES["csi-rbdplugin-provisioner"][0]}
                ],
            },
        )
        for idx, letter in enumerate(("a", "b", "c")):
            host_name = hosts[idx]
            cluster_ip = f"10.41.0.{10 + idx}"
            self._store(
                {
                    "kind": "Service",
                    "metadata": {"name": f"rook-ceph-mon-{letter}", "namespace": "rook-ceph"},
                    "spec": {"clusterIP": cluster_ip},
                }
            )
            add_wl(
                "Deployment",
                f"rook-ceph-mon-{letter}",
                "rook-ceph-mon",
                owner_cl,
                {
                    "serviceAccountName": STORAGE_DUTIES["rook-ceph-mon"][1],
                    "nodeSelector": {"kubernetes.io/hostname": host_name},
                    "containers": [
                        {
                            "name": "mon",
                            "image": STORAGE_IMAGES["rook-ceph-mon"][0],
                            "args": [f"--id={letter}", f"--fsid={self.fsid}", f"--public-addr={cluster_ip}"],
                        }
                    ],
                },
            )
            prep_container: dict[str, object] = {
                "name": "provision",
                "image": STORAGE_IMAGES["rook-ceph-osd-prepare"][0],
                "args": ["--device=/dev/vdb", f"--fsid={self.fsid}"],
            }
            if self.tampered_initial_osd_prepare and idx == 0:
                prep_container["command"] = ["/bin/sh", "-c", "wipe-disk"]
            add_wl(
                "Job",
                f"rook-ceph-osd-prepare-{host_name}",
                "rook-ceph-osd-prepare",
                owner_cl,
                {
                    "serviceAccountName": STORAGE_DUTIES["rook-ceph-osd-prepare"][1],
                    "hostIPC": True,
                    "nodeSelector": {"kubernetes.io/hostname": host_name},
                    "containers": [prep_container],
                },
            )
            osd_uuid = f"99999999-8888-7777-6666-55555555550{idx}"
            self._store(
                {
                    "kind": "ConfigMap",
                    "metadata": {"name": f"rook-ceph-osd-{host_name}-status", "namespace": "rook-ceph"},
                    "data": {
                        "status": json.dumps(
                            {
                                "status": "completed",
                                "osds": [
                                    {
                                        "id": idx,
                                        "uuid": osd_uuid,
                                        "block-path": "/dev/vdb",
                                        "device-class": "hdd",
                                    }
                                ],
                            }
                        )
                    },
                }
            )
            add_wl(
                "Deployment",
                f"rook-ceph-osd-{idx}",
                "rook-ceph-osd",
                owner_cl,
                {
                    "serviceAccountName": STORAGE_DUTIES["rook-ceph-osd"][1],
                    "hostIPC": True,
                    "nodeSelector": {"kubernetes.io/hostname": host_name},
                    "containers": [
                        {
                            "name": "osd",
                            "image": STORAGE_IMAGES["rook-ceph-osd"][0],
                            "args": [
                                f"--id={idx}",
                                f"--osd-uuid={osd_uuid}",
                                "--block=/dev/vdb",
                                "--class=hdd",
                                f"--fsid={self.fsid}",
                            ],
                        }
                    ],
                },
            )
        for letter in ("a", "b"):
            add_wl(
                "Deployment",
                f"rook-ceph-mgr-{letter}",
                "rook-ceph-mgr",
                owner_cl,
                {
                    "serviceAccountName": STORAGE_DUTIES["rook-ceph-mgr"][1],
                    "containers": [
                        {
                            "name": "mgr",
                            "image": STORAGE_IMAGES["rook-ceph-mgr"][0],
                            "args": [f"--id={letter}", f"--fsid={self.fsid}"],
                        }
                    ],
                },
            )
        rgw_container: dict[str, object] = {
            "name": "rgw",
            "image": STORAGE_IMAGES["rook-ceph-rgw"][0],
            "args": [f"--fsid={self.fsid}"],
        }
        if self.drift_on_rerun:
            rgw_container["command"] = ["/bin/tampered"]
        add_wl(
            "Deployment",
            "rook-ceph-rgw-dedicated-store-a",
            "rook-ceph-rgw",
            owner_st,
            {
                "serviceAccountName": STORAGE_DUTIES["rook-ceph-rgw"][1],
                "containers": [rgw_container],
            },
        )

        self._store(
            {
                "kind": "Pod",
                "metadata": {
                    "name": "rook-ceph-operator-pod",
                    "namespace": "rook-ceph",
                    "labels": {"app": "rook-ceph-operator"},
                },
                "status": {"conditions": [{"type": "Ready", "status": "True"}]},
            }
        )
        for bucket in self.settings.storage.buckets:
            self._store(
                {
                    "kind": "Secret",
                    "metadata": {
                        "name": f"rook-ceph-object-user-dedicated-store-dedicated-bucket-{bucket.duty}",
                        "namespace": "rook-ceph",
                    },
                    "data": {
                        "AccessKey": base64.b64encode(f"AK-{bucket.duty}".encode()).decode(),
                        "SecretKey": base64.b64encode(f"SK-{bucket.duty}".encode()).decode(),
                    },
                }
            )

    def _kubectl_apply(self, input_text: str | None) -> ProcessResult:
        payload = json.loads(input_text or "{}")
        items = payload.get("items", [payload]) if payload.get("kind") == "List" else [payload]
        for item in items:
            if item.get("kind") == "ValidatingAdmissionPolicyBinding":
                actions = list(item.get("spec", {}).get("validationActions", []))
                assert actions == ["Deny"], f"Storage admission binding must always be Deny, got {actions}"
                self.policy_actions_history.append((item["metadata"]["name"], actions))
            if item.get("kind") == "Deployment" and item.get("metadata", {}).get("name") == "rook-ceph-operator":
                pod_bind = self.objects.get(("validatingadmissionpolicybinding", "", "dedicated-storage-system-pods"))
                assert pod_bind is not None and pod_bind["spec"]["validationActions"] == ["Deny"]
                self.operator_applied_after_deny = True
            self._store(item)
            if item.get("kind") == "CephObjectStore":
                self._spawn_rook_workloads()
        return ProcessResult(0, "applied\n", "")

    def _kubectl(self, args: list[str], input_text: str | None, *, check: bool) -> ProcessResult:
        ns = next((args[i + 1] for i, a in enumerate(args) if a == "-n" or a.startswith("--namespace=")), "")
        if "--namespace=" in " ".join(args):
            ns = next(a.split("=", 1)[1] for a in args if a.startswith("--namespace="))
        verb = args[0]
        if verb == "apply":
            return self._kubectl_apply(input_text)
        if verb == "create" and "--dry-run=server" in args:
            obj = json.loads(input_text or "{}")
            if obj.get("metadata", {}).get("name") == "storage-denial-probe":
                res = ProcessResult(1, "", "denied by dedicated-storage-system-pods")
            elif obj.get("metadata", {}).get("name") == "tampered-probe":
                res = ProcessResult(1, "", "denied by dedicated-storage-operator-inputs")
            else:
                res = ProcessResult(0, json.dumps(obj), "")
            if check and res.returncode:
                raise AssertionError(res.stderr)
            return res
        if verb == "get":
            return self._kubectl_get(args, ns, check=check)
        if verb in {"wait", "rollout", "delete"}:
            if verb == "delete" and args[1] == "namespace":
                target_ns = args[2]
                self.objects = {
                    k: v
                    for k, v in self.objects.items()
                    if k[1] != target_ns and not (k[0] == "namespace" and k[2] == target_ns)
                }
            return ProcessResult(0, "", "")
        if verb == "auth":
            return ProcessResult(0, "no\n", "")
        if verb == "exec":
            return self._kubectl_exec(args, input_text=input_text)
        raise AssertionError(args)

    def _kubectl_get(self, args: list[str], ns: str, *, check: bool) -> ProcessResult:
        kind = args[1].lower()
        if kind == "mutatingwebhookconfigurations":
            return ProcessResult(0, json.dumps({"items": []}), "")
        plural_map = {
            "deployments": "deployment",
            "daemonsets": "daemonset",
            "jobs": "job",
            "pods": "pod",
        }
        if kind in plural_map:
            singular = plural_map[kind]
            matched = [v for (k, item_ns, _), v in self.objects.items() if k == singular and item_ns == ns]
            return ProcessResult(0, json.dumps({"items": matched}), "")
        name = args[2]
        found = self.objects.get((kind, ns, name)) or self.objects.get((kind, "", name))
        if found is None:
            res = ProcessResult(1, "", f"NotFound: {kind} {name}")
            if check:
                raise AssertionError(res.stderr)
            return res
        return ProcessResult(0, json.dumps(found), "")

    def _kubectl_exec(self, args: list[str], *, input_text: str | None = None) -> ProcessResult:
        sep = args.index("--")
        cmd = [item for item in args[sep + 1 :] if not item.startswith(("--conf=", "--keyring="))]
        if cmd[:2] == ["ceph", "status"]:
            return ProcessResult(
                0,
                json.dumps(
                    {
                        "fsid": self.fsid,
                        "health": {"status": "HEALTH_OK"},
                        "quorum_names": ["a", "b", "c"],
                        "osdmap": {"num_osds": 3, "num_up_osds": 3, "num_in_osds": 3, "full": False, "nearfull": False},
                        "pgmap": {"pgs_by_state": [{"state_name": "active+clean", "count": 96}]},
                    }
                ),
                "",
            )
        if cmd[:3] == ["ceph", "osd", "dump"]:
            stg = self.settings.storage
            pools = [
                {
                    "pool_name": "dedicated-rbd",
                    "size": 3,
                    "min_size": 2,
                    "quota_max_bytes": stg.block_pool_quota_gib * 1024**3,
                },
                {
                    "pool_name": "dedicated-store.rgw.buckets.data",
                    "size": 3,
                    "min_size": 2,
                    "quota_max_bytes": stg.object_pool_quota_gib * 1024**3,
                },
                {"pool_name": "dedicated-store.rgw.buckets.index", "size": 3, "min_size": 2, "quota_max_bytes": 0},
                {"pool_name": "dedicated-store.rgw.meta", "size": 3, "min_size": 2, "quota_max_bytes": 0},
            ]
            osds = [{"osd": i, "uuid": f"99999999-8888-7777-6666-55555555550{i}"} for i in range(3)]
            return ProcessResult(0, json.dumps({"pools": pools, "osds": osds, "flags": "sortbitwise"}), "")
        if cmd[:3] == ["ceph", "osd", "tree"]:
            hosts = sorted(h.name for h in self.settings.inventory.platform_hosts)
            nodes = [
                *[{"id": -(i + 2), "name": h, "type": "host", "children": [i]} for i, h in enumerate(hosts)],
                *[{"id": i, "name": f"osd.{i}", "type": "osd", "status": "up"} for i in range(3)],
            ]
            return ProcessResult(0, json.dumps({"nodes": nodes}), "")
        if cmd[:3] == ["ceph", "osd", "metadata"]:
            meta = [{"id": i, "osd_fsid": f"99999999-8888-7777-6666-55555555550{i}"} for i in range(3)]
            return ProcessResult(0, json.dumps(meta), "")
        if cmd[:3] == ["ceph", "config-key", "get"]:
            return ProcessResult(0, f"synthetic-dmcrypt-key-for-{cmd[3]}\n", "")
        if cmd[0] == "ceph" and "ratio" in cmd[2]:
            return ProcessResult(0, "", "")
        if cmd[0] == "radosgw-admin":
            if cmd[1:3] == ["bucket", "stats"]:
                bname = cmd[3].split("=", 1)[1]
                bcfg = next(b for b in self.settings.storage.buckets if b.name == bname)
                return ProcessResult(
                    0,
                    json.dumps(
                        {
                            "bucket_quota": {
                                "enabled": True,
                                "max_size": bcfg.max_size_gib * 1024**3,
                                "max_objects": bcfg.max_objects,
                            }
                        }
                    ),
                    "",
                )
            return ProcessResult(0, "", "")
        if cmd[0] == "python3" and cmd[1:2] == ["-c"]:
            assert self.inputs_dir is not None
            payload = json.loads(input_text or "{}")
            users = {f"AK-{b.duty}": f"SK-{b.duty}" for b in self.settings.storage.buckets}
            cert_path = self.inputs_dir / "trust/rgw-cert.pem"
            key_path = self.inputs_dir / "trust/rgw-key.pem"
            with LocalRgwTlsServer(cert_path, key_path, users) as srv:
                payload["endpoint"] = f"https://localhost:{srv.port}"
                payload["plaintext_port"] = closed_ephemeral_port()
                proc = subprocess.run(
                    [sys.executable, "-c", cmd[2]],
                    input=json.dumps(payload),
                    text=True,
                    capture_output=True,
                    timeout=30,
                )
            return ProcessResult(proc.returncode, proc.stdout, proc.stderr)
        if cmd[0] == "/bin/nc":
            return ProcessResult(0 if self.unlabeled_probe_succeeds else 1, "", "timed out")
        raise AssertionError(cmd)


def _setup_inputs_and_foundation(tmp_path: Path, monkeypatch):
    import gcp_deploy
    import onprem_storage

    tmp_path.mkdir(mode=0o700, parents=True, exist_ok=True)
    inputs = tmp_path / "inputs"
    inputs.mkdir(mode=0o700)
    _tls_pem_files(inputs)
    key_file = inputs / "ssh-key"
    key_file.write_text("-----BEGIN OPENSSH PRIVATE KEY-----\nsynthetic\n-----END OPENSSH PRIVATE KEY-----\n")
    key_file.chmod(0o600)
    rec_file = inputs / "recovery.key"
    rec_file.write_text("offline-custodian-recovery-secret-material-0123456789\n")
    rec_file.chmod(0o600)

    source_rev = "a" * 40
    release_dir, manifest_digest = _build_release_dir(tmp_path, source_rev)

    raw_cfg = yaml.safe_load((ROOT / "shifter/installation/examples/onprem.yaml").read_text())
    expected_fp = "SHA256:" + base64.b64encode(hashlib.sha256(b"\x00" * 32).digest()).decode().rstrip("=")
    for index, host in enumerate(raw_cfg["settings"]["inventory"]["platform_hosts"]):
        host.update(
            platform_address=f"192.0.2.{18 + index}",
            platform_interface="enp2s0",
            ssh_host_key_sha256=expected_fp,
        )
    raw_cfg["secrets"] = {"operator_ssh_key": "file:ssh-key", "recovery_material": "file:recovery.key"}
    raw_cfg["settings"]["release_manifest_digest"] = manifest_digest
    raw_cfg["settings"]["foundation"] = {
        "operator_user": "installer",
        "operator_cidrs": ["192.0.2.0/28"],
        "dns_servers": ["192.0.2.6"],
        "time_servers": ["192.0.2.7"],
        "mtu": 1500,
    }

    # First create completed P02 foundation journal WITHOUT storage settings!
    (inputs / "bigrae.yaml").write_text(yaml.safe_dump(raw_cfg))
    from installation.loader import load_root_config

    p02_loaded = load_root_config(inputs / "bigrae.yaml")
    p02_binding = hashlib.sha256(json.dumps(p02_loaded.model_dump(mode="json"), sort_keys=True).encode()).hexdigest()
    state_root = tmp_path / "state"
    with foundation_state(state_root, binding=p02_binding) as state:
        installation_id = state.installation_id
        _complete_foundation(state)

    # Now add storage settings to bigrae.yaml (exercising the predecessor transition!).
    raw_cfg["settings"]["storage"] = _storage_settings().model_dump(mode="json")["storage"]
    (inputs / "bigrae.yaml").write_text(yaml.safe_dump(raw_cfg))

    from installation.onprem_release import parse_release_manifest

    manifest_obj = parse_release_manifest((release_dir / "onprem-release.json").read_text())
    monkeypatch.setattr(onprem_storage, "verified_manifest", lambda *a, **kw: manifest_obj)
    monkeypatch.setattr(gcp_deploy, "check_tooling_revision", lambda *a, **kw: None)

    settings_obj = _storage_settings()
    cluster = ScriptedStorageCluster(settings_obj, installation_id, inputs_dir=inputs)
    return inputs, release_dir, state_root, cluster, installation_id


def test_full_storage_install_predecessor_transition_recovery_and_rerun(tmp_path, monkeypatch):
    from onprem_hosts import verify_all_hosts
    from onprem_storage import run_storage
    from onprem_storage_custody import retained_storage_disks

    inputs, release_dir, state_root, cluster, installation_id = _setup_inputs_and_foundation(tmp_path, monkeypatch)

    # Missing --confirm-disks on raw disks refuses before preparing disks.
    with pytest.raises(DeploymentInputError, match="confirm-disks"):
        run_storage(inputs, release_dir, state_root, runner=cluster)
    assert cluster.disks_encrypted is False

    # Initial install with matching --confirm-disks succeeds and records custody + offline recovery keys.
    run_storage(inputs, release_dir, state_root, confirm_disks="synthetic", runner=cluster)
    assert cluster.disks_encrypted is True
    assert cluster.operator_applied_after_deny is True
    assert cluster.policy_actions_history and all(acts == ["Deny"] for _, acts in cluster.policy_actions_history)

    journal = json.loads((state_root / "journal.json").read_text())
    assert journal["installation_id"] == installation_id
    assert journal["stage"] == "ready"

    recovered = read_storage_recovery(
        state_root,
        installation_id=installation_id,
        fsid=cluster.fsid,
        recovery_material="offline-custodian-recovery-secret-material-0123456789",
    )
    assert set(recovered) == {"0", "1", "2"}

    # Rerun WITHOUT --confirm-disks succeeds against retained LUKS/FSID custody without relearning.
    run_storage(inputs, release_dir, state_root, runner=cluster)

    # Foundation host verification (P02 rerun) also accepts the retained LUKS OSD disks.
    with foundation_state(state_root, binding=journal["binding"]) as state:
        assert StorageContractCustody(state).value["complete"] is True
        assert StorageCustody(state).value["fsid"] == cluster.fsid
        observations = {
            h.name: json.loads(cluster._host_cmd(h.name, ["python3", "-"]).stdout)
            for h in cluster.settings.inventory.platform_hosts
        }
        verify_all_hosts(
            cluster.settings,
            observations,
            installation_id=installation_id,
            retained_disks=retained_storage_disks(state),
        )

    # Drifted live workload on rerun is refused without relearning.
    cluster.drift_on_rerun = True
    with pytest.raises(DeploymentInputError, match="drifted"):
        run_storage(inputs, release_dir, state_root, runner=cluster)


def test_storage_install_refuses_forged_workload_ownership_and_network_policy_breach(tmp_path, monkeypatch):
    from onprem_storage import run_storage

    inputs, release_dir, state_root, cluster, _ = _setup_inputs_and_foundation(tmp_path, monkeypatch)
    cluster.forged_workload = True
    with pytest.raises(DeploymentInputError, match="ownership"):
        run_storage(inputs, release_dir, state_root, confirm_disks="synthetic", runner=cluster)

    inputs2, release2, state2, cluster2, _ = _setup_inputs_and_foundation(tmp_path / "second", monkeypatch)
    cluster2.unlabeled_probe_succeeds = True
    with pytest.raises(DeploymentInputError, match="NetworkPolicy"):
        run_storage(inputs2, release2, state2, confirm_disks="synthetic", runner=cluster2)


def test_compromised_rook_operator_tampered_workload_is_never_admitted_or_learned(tmp_path, monkeypatch):
    from onprem_storage import run_storage

    inputs, release_dir, state_root, cluster, _ = _setup_inputs_and_foundation(tmp_path, monkeypatch)
    cluster.tampered_initial_osd_prepare = True
    with pytest.raises(DeploymentInputError, match="drifted"):
        run_storage(inputs, release_dir, state_root, confirm_disks="synthetic", runner=cluster)

    assert cluster.operator_applied_after_deny is True
    assert all(acts == ["Deny"] for _, acts in cluster.policy_actions_history)
    installed_pol = cluster.objects[("validatingadmissionpolicy", "", "dedicated-storage-system-pods")]
    assert "wipe-disk" not in json.dumps(installed_pol)
    custody_doc = json.loads((state_root / "storage-custody.json").read_text())
    contracts_sha = custody_doc["storage_contracts_sha256"]
    contracts_doc = json.loads((state_root / "storage-contracts" / f"{contracts_sha}.json").read_text())
    assert contracts_doc["complete"] is False
    assert "rook-ceph-osd-prepare" in contracts_doc["components"]
    assert "wipe-disk" not in json.dumps(contracts_doc)


def test_interrupted_partial_disk_custody_resumes_after_first_and_second_host(tmp_path, monkeypatch):
    from onprem_storage import run_storage

    inputs, release_dir, state_root, cluster, installation_id = _setup_inputs_and_foundation(tmp_path, monkeypatch)
    orig_record_disk = StorageCustody.record_disk
    commit_limit = 1
    commits_this_attempt = 0

    def interrupting_record_disk(self, host_name: str, **kwargs) -> None:
        nonlocal commits_this_attempt
        was_present = host_name in self.value["hosts"]
        orig_record_disk(self, host_name, **kwargs)
        if not was_present:
            commits_this_attempt += 1
            if commits_this_attempt == commit_limit:
                raise RuntimeError("simulated interruption mid-disk-custody")

    monkeypatch.setattr(StorageCustody, "record_disk", interrupting_record_disk)

    # Attempt 1: interrupted right after recording platform-1 (1 of 3 hosts recorded, disks already encrypted).
    with pytest.raises(RuntimeError, match="simulated interruption"):
        run_storage(inputs, release_dir, state_root, confirm_disks="synthetic", runner=cluster)
    custody1 = json.loads((state_root / "storage-custody.json").read_text())
    assert list(custody1["hosts"]) == ["platform-1"]
    assert not (state_root / "storage-recovery.enc").exists()

    # Already-recorded platform-1 MUST still enforce exact retained LUKS UUID during resume!
    cluster.host_luks_overrides["platform-1"] = "ffffffff-eeee-dddd-cccc-bbbbbbbbbbbb"
    with pytest.raises(DeploymentInputError, match="data disk"):
        run_storage(inputs, release_dir, state_root, confirm_disks="synthetic", runner=cluster)
    cluster.host_luks_overrides.clear()

    # Attempt 2: resumes from 1 recorded host and interrupts right after recording platform-2 (2 of 3 recorded).
    commits_this_attempt = 0
    commit_limit = 1
    with pytest.raises(RuntimeError, match="simulated interruption"):
        run_storage(inputs, release_dir, state_root, confirm_disks="synthetic", runner=cluster)
    custody2 = json.loads((state_root / "storage-custody.json").read_text())
    assert sorted(custody2["hosts"]) == ["platform-1", "platform-2"]
    assert not (state_root / "storage-recovery.enc").exists()

    # Attempt 3: resumes from 2 recorded hosts without clearing custody or re-preparing disks and finishes!
    monkeypatch.setattr(StorageCustody, "record_disk", orig_record_disk)
    run_storage(inputs, release_dir, state_root, confirm_disks="synthetic", runner=cluster)
    custody3 = json.loads((state_root / "storage-custody.json").read_text())
    assert sorted(custody3["hosts"]) == ["platform-1", "platform-2", "platform-3"]
    recovered = read_storage_recovery(
        state_root,
        installation_id=installation_id,
        fsid=cluster.fsid,
        recovery_material="offline-custodian-recovery-secret-material-0123456789",
    )
    assert set(recovered) == {"0", "1", "2"}

    # Subsequent rerun without --confirm-disks succeeds cleanly.
    run_storage(inputs, release_dir, state_root, runner=cluster)


def test_documented_prompt_to_file_recovery_material_transition(tmp_path, monkeypatch):
    from installation.loader import load_root_config
    from installation.onprem_release import parse_release_manifest

    import gcp_deploy
    import onprem_storage
    from onprem_storage import run_storage

    tmp_path.mkdir(mode=0o700, parents=True, exist_ok=True)
    inputs = tmp_path / "inputs"
    inputs.mkdir(mode=0o700)
    _tls_pem_files(inputs)
    (inputs / "ssh-key").write_text(
        "-----BEGIN OPENSSH PRIVATE KEY-----\nsynthetic\n-----END OPENSSH PRIVATE KEY-----\n"
    )
    (inputs / "ssh-key").chmod(0o600)
    (inputs / "recovery.key").write_text("offline-custodian-recovery-secret-material-0123456789\n")
    (inputs / "recovery.key").chmod(0o600)

    release_dir, manifest_digest = _build_release_dir(tmp_path, "a" * 40)
    raw_cfg = yaml.safe_load((ROOT / "shifter/installation/examples/onprem.yaml").read_text())
    expected_fp = "SHA256:" + base64.b64encode(hashlib.sha256(b"\x00" * 32).digest()).decode().rstrip("=")
    for index, host in enumerate(raw_cfg["settings"]["inventory"]["platform_hosts"]):
        host.update(
            platform_address=f"192.0.2.{18 + index}",
            platform_interface="enp2s0",
            ssh_host_key_sha256=expected_fp,
        )
    # Keep recovery_material: "prompt" from examples/onprem.yaml during P02 foundation bootstrap!
    raw_cfg["secrets"] = {"operator_ssh_key": "file:ssh-key", "recovery_material": "prompt"}
    raw_cfg["settings"]["release_manifest_digest"] = manifest_digest
    raw_cfg["settings"]["foundation"] = {
        "operator_user": "installer",
        "operator_cidrs": ["192.0.2.0/28"],
        "dns_servers": ["192.0.2.6"],
        "time_servers": ["192.0.2.7"],
        "mtu": 1500,
    }
    (inputs / "bigrae.yaml").write_text(yaml.safe_dump(raw_cfg))
    p02_loaded = load_root_config(inputs / "bigrae.yaml")
    p02_binding = hashlib.sha256(json.dumps(p02_loaded.model_dump(mode="json"), sort_keys=True).encode()).hexdigest()
    state_root = tmp_path / "state"
    with foundation_state(state_root, binding=p02_binding) as state:
        installation_id = state.installation_id
        _complete_foundation(state)

    manifest_obj = parse_release_manifest((release_dir / "onprem-release.json").read_text())
    monkeypatch.setattr(onprem_storage, "verified_manifest", lambda *a, **kw: manifest_obj)
    monkeypatch.setattr(gcp_deploy, "check_tooling_revision", lambda *a, **kw: None)
    cluster = ScriptedStorageCluster(_storage_settings(), installation_id, inputs_dir=inputs)

    # Documented P03 step: add settings.storage AND set secrets.recovery_material to file:recovery.key.
    p03_cfg = copy.deepcopy(raw_cfg)
    p03_cfg["secrets"]["recovery_material"] = "file:recovery.key"
    p03_cfg["settings"]["storage"] = _storage_settings().model_dump(mode="json")["storage"]

    # Unrelated non-storage drift (inventory or SSH key) alongside prompt -> file: MUST still be refused!
    tampered_inv = copy.deepcopy(p03_cfg)
    tampered_inv["settings"]["foundation"]["mtu"] = 1450
    (inputs / "bigrae.yaml").write_text(yaml.safe_dump(tampered_inv))
    with pytest.raises(DeploymentInputError, match="different inventory or release inputs"):
        run_storage(inputs, release_dir, state_root, confirm_disks="synthetic", runner=cluster)

    # Exact documented prompt -> file:recovery.key + settings.storage transition succeeds!
    (inputs / "bigrae.yaml").write_text(yaml.safe_dump(p03_cfg))
    run_storage(inputs, release_dir, state_root, confirm_disks="synthetic", runner=cluster)
    journal = json.loads((state_root / "journal.json").read_text())
    assert journal["installation_id"] == installation_id
    assert journal["stage"] == "ready"
    assert journal["binding"] != p02_binding
    with foundation_state(state_root, binding=journal["binding"]) as rebound_state:
        assert ContractCustody(rebound_state).value["complete"] is True

    # Once bound to P03, changing secrets.recovery_material again is refused!
    monkeypatch.setenv("ANOTHER_RECOVERY_SECRET", "different-custodian-recovery-secret-material-9876543210")
    changed_rec = copy.deepcopy(p03_cfg)
    changed_rec["secrets"]["recovery_material"] = "env:ANOTHER_RECOVERY_SECRET"
    (inputs / "bigrae.yaml").write_text(yaml.safe_dump(changed_rec))
    with pytest.raises(DeploymentInputError, match="different inventory or release inputs"):
        run_storage(inputs, release_dir, state_root, runner=cluster)

    global_crole = cluster.objects[("clusterrole", "", "rook-ceph-global")]
    osd_role = cluster.objects[("role", "rook-ceph", "rook-ceph-osd")]
    mgr_role = cluster.objects[("role", "rook-ceph", "rook-ceph-mgr")]
    assert global_crole["rules"] == [
        {
            "apiGroups": ["ceph.rook.io"],
            "resources": ["*"],
            "verbs": ["get", "list", "watch", "update", "patch"],
        },
        {
            "apiGroups": ["storage.k8s.io"],
            "resources": ["csidrivers"],
            "verbs": ["get", "list", "watch", "create", "update", "delete"],
        },
        {
            "apiGroups": ["storage.k8s.io"],
            "resources": ["storageclasses"],
            "verbs": ["get", "list", "watch"],
        },
    ]
    assert osd_role["rules"] == [
        {"apiGroups": ["ceph.rook.io"], "resources": ["cephclusters"], "verbs": ["get", "list"]},
        {"apiGroups": ["ceph.rook.io"], "resources": ["cephclusters/finalizers"], "verbs": ["get", "list", "update"]},
    ]
    assert mgr_role["rules"] == [
        {
            "apiGroups": ["ceph.rook.io"],
            "resources": ["cephclusters", "cephblockpools", "cephobjectstores", "cephobjectstoreusers"],
            "verbs": ["get", "list", "watch"],
        }
    ]


def test_interrupted_after_custody_finish_before_final_policy_publish_resumes_and_rejects_drift(tmp_path, monkeypatch):
    import onprem_storage_kube
    from onprem_storage import run_storage
    from onprem_storage_custody import StorageContractCustody

    inputs, release_dir, state_root, cluster, _ = _setup_inputs_and_foundation(tmp_path, monkeypatch)
    real_publish = onprem_storage_kube._publish_storage_policies
    fail_final_once = {"armed": True}

    def fail_on_completed_publish(access, profiles, *, ceph_image, installation_id, contract_digest):
        if fail_final_once["armed"] and contract_digest is not None:
            contracts_doc = json.loads((state_root / "storage-contracts" / f"{contract_digest}.json").read_text())
            if contracts_doc["complete"] is True:
                fail_final_once["armed"] = False
                raise RuntimeError("interrupted after custody.finish() before final policy apply")
        return real_publish(
            access,
            profiles,
            ceph_image=ceph_image,
            installation_id=installation_id,
            contract_digest=contract_digest,
        )

    monkeypatch.setattr(onprem_storage_kube, "_publish_storage_policies", fail_on_completed_publish)
    with pytest.raises(RuntimeError, match=r"interrupted after custody\.finish"):
        run_storage(inputs, release_dir, state_root, confirm_disks="synthetic", runner=cluster)

    journal_doc = json.loads((state_root / "journal.json").read_text())
    with foundation_state(state_root, binding=journal_doc["binding"]) as interrupted_state:
        custody = StorageContractCustody(interrupted_state)
        assert custody.value["complete"] is True
        completed_digest = custody.storage.value["storage_contracts_sha256"]
    installed_pol = cluster.objects[("validatingadmissionpolicy", "", "dedicated-storage-system-pods")]
    predecessor_digest = installed_pol["metadata"]["annotations"]["bigrae.io/storage-contract"]
    assert predecessor_digest != completed_digest

    # Live drift on the installed predecessor policy during this window MUST be refused!
    monkeypatch.setattr(onprem_storage_kube, "_publish_storage_policies", real_publish)
    saved_pol = copy.deepcopy(installed_pol)
    installed_pol["spec"]["validations"][0]["message"] = "tampered-live-policy"
    with pytest.raises(DeploymentInputError, match="drifted from retained contracts"):
        run_storage(inputs, release_dir, state_root, confirm_disks="synthetic", runner=cluster)

    # Restoring the verified retained predecessor policy allows clean reconciliation to steady-state digest!
    cluster.objects[("validatingadmissionpolicy", "", "dedicated-storage-system-pods")] = saved_pol
    run_storage(inputs, release_dir, state_root, confirm_disks="synthetic", runner=cluster)
    final_pol = cluster.objects[("validatingadmissionpolicy", "", "dedicated-storage-system-pods")]
    assert final_pol["metadata"]["annotations"]["bigrae.io/storage-contract"] == completed_digest
    assert json.loads((state_root / "journal.json").read_text())["stage"] == "ready"
    # Post-completion rerun without --confirm-disks also succeeds!
    run_storage(inputs, release_dir, state_root, runner=cluster)


def test_osd_deployment_scalars_accept_ceph_volume_batch_lvm_path_and_reject_undeclared_disk():
    from onprem_storage_kube import _osd_deployment_scalars

    cluster_uid = "22222222-3333-4444-5555-666666666666"
    osd_uuid = "99999999-8888-7777-6666-555555555555"
    batch_lvm_path = "/dev/ceph-aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee/osd-block-12121212-3434-5656-7878-909090909090"

    class _FakeAccess:
        def __init__(self, block_path: str):
            self._block_path = block_path

        def kubectl(self, *args: str, check: bool = True):
            name = args[2]
            if name != "rook-ceph-osd-0":
                return ProcessResult(1, "", "not found")
            doc = {
                "metadata": {"ownerReferences": [{"uid": cluster_uid}]},
                "spec": {
                    "template": {
                        "spec": {
                            "nodeSelector": {"kubernetes.io/hostname": "platform-1"},
                            "containers": [
                                {
                                    "name": "osd",
                                    "env": [
                                        {"name": "ROOK_OSD_UUID", "value": osd_uuid},
                                        {"name": "ROOK_BLOCK_PATH", "value": self._block_path},
                                        {"name": "ROOK_OSD_DEVICE_CLASS", "value": "hdd"},
                                    ],
                                    "args": [],
                                }
                            ],
                        }
                    }
                },
            }
            return ProcessResult(0, json.dumps(doc), "")

    scalars = _osd_deployment_scalars(
        _FakeAccess(batch_lvm_path), cluster_uid, {"platform-1"}, {"platform-1": "/dev/vdb"}
    )
    assert scalars["platform-1"]["block-path"] == batch_lvm_path
    assert scalars["platform-1"]["uuid"] == osd_uuid

    with pytest.raises(DeploymentInputError, match="OSD block path"):
        _osd_deployment_scalars(_FakeAccess("/dev/sda"), cluster_uid, {"platform-1"}, {"platform-1": "/dev/vdb"})
