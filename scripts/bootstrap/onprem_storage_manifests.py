"""Deterministic Rook/Ceph CRs, StorageClasses, TLS Secrets, and NetworkPolicies."""

from __future__ import annotations

import copy
from collections.abc import Mapping
from ipaddress import IPv4Address

from installation.settings_onprem import OnpremSettings

from gcp_inputs import DeploymentInputError
from onprem_kube import default_deny
from onprem_policy import _IMAGE
from onprem_storage_tls import OBJECT_STORE_NAME, STORAGE_NAMESPACE
from onprem_types import JsonObject

BLOCK_POOL_NAME = "dedicated-rbd"
BLOCK_STORAGE_CLASS = "dedicated-ceph-block"
RGW_TLS_SECRET = f"rook-ceph-rgw-{OBJECT_STORE_NAME}-tls"
RGW_CA_SECRET = f"rook-ceph-rgw-{OBJECT_STORE_NAME}-ca"
RGW_CONSUMER_LABEL = "bigrae.io/rgw-consumer"
_CEPH_API_VERSION = "ceph.rook.io/v1"
_NETPOL_API_VERSION = "networking.k8s.io/v1"
_RGW_APP_NAME = "rook-ceph-rgw"


def rook_operator_values(configuration: JsonObject) -> JsonObject:
    """Enforce RBD-only CSI, no discovery daemon, no sub-operator, and no unreviewed telemetry."""
    base = copy.deepcopy(configuration.get("operator_values", {}))
    csi = copy.deepcopy(base.get("csi", {})) if isinstance(base.get("csi"), dict) else {}
    csi.update(
        rookUseCsiOperator=False,
        enableRbdDriver=True,
        enableCephfsDriver=False,
        enableNFSDriver=False,
        enableCSIAddons=False,
        enableRBDSnapshotter=False,
        enableCephfsSnapshotter=False,
        enableNFSSnapshotter=False,
        enableVolumeGroupSnapshot=False,
    )
    return {
        **base,
        "currentNamespaceOnly": True,
        "disableDeviceHotplug": True,
        "enableDiscoveryDaemon": False,
        "monitoring": {"enabled": False},
        "csi": csi,
    }


def rgw_tls_secrets(ca_pem: str, cert_pem: str, key_pem: str) -> list[JsonObject]:
    """Render Rook-compatible Opaque Secrets for the RGW server TLS chain and CA bundle."""
    combined_cert = key_pem.rstrip() + "\n" + cert_pem.lstrip()
    return [
        {
            "apiVersion": "v1",
            "kind": "Secret",
            "metadata": {"name": RGW_CA_SECRET, "namespace": STORAGE_NAMESPACE},
            "type": "Opaque",
            "stringData": {"cabundle": ca_pem},
        },
        {
            "apiVersion": "v1",
            "kind": "Secret",
            "metadata": {"name": RGW_TLS_SECRET, "namespace": STORAGE_NAMESPACE},
            "type": "Opaque",
            "stringData": {"cert": combined_cert},
        },
    ]


def _replicated_pool_spec(*, max_bytes: int | None = None) -> JsonObject:
    """Build Rook's canonical 3-replica host-separated pool specification."""
    spec: JsonObject = {
        "application": "",
        "erasureCoded": {"codingChunks": 0, "dataChunks": 0},
        "failureDomain": "host",
        "mirroring": {},
        "replicated": {"size": 3, "requireSafeReplicaSize": True},
        "parameters": {"min_size": "2", "compression_mode": "none"},
        "statusCheck": {"mirror": {}},
    }
    if max_bytes is not None:
        spec["quotas"] = {"maxBytes": max_bytes}
    else:
        spec["quotas"] = {}
    return spec


def _ceph_cluster_cr(ceph_image: str, host_names: list[str], host_devices: Mapping[str, str]) -> JsonObject:
    """Render the Go-canonical CephCluster custom resource with encrypted msgr2 and explicit disks."""
    return {
        "apiVersion": _CEPH_API_VERSION,
        "kind": "CephCluster",
        "metadata": {"name": "rook-ceph", "namespace": STORAGE_NAMESPACE},
        "spec": {
            "cephVersion": {"image": ceph_image},
            "cleanupPolicy": {"sanitizeDisks": {}},
            "crashCollector": {"disable": True},
            "csi": {"cephfs": {}, "readAffinity": {"enabled": False}},
            "dashboard": {},
            "dataDirHostPath": "/var/lib/rook",
            "disruptionManagement": {},
            "external": {},
            "healthCheck": {"daemonHealth": {"mon": {}, "osd": {}, "status": {}}},
            "logCollector": {},
            "mgr": {"count": 2},
            "mon": {"count": 3},
            "monitoring": {"metricsDisabled": True},
            "network": {
                "connections": {
                    "encryption": {"enabled": True},
                    "requireMsgr2": True,
                },
                "multiClusterService": {},
            },
            "security": {"keyRotation": {"enabled": False}, "kms": {}},
            "storage": {
                "config": {"encryptedDevice": "true"},
                "flappingRestartIntervalHours": 0,
                "migration": {},
                "nodes": [
                    {"name": name, "devices": [{"name": host_devices[name]}], "resources": {}} for name in host_names
                ],
                "store": {},
                "useAllDevices": False,
            },
        },
    }


def _ceph_object_store_cr(object_pool_quota_gib: int) -> JsonObject:
    """Render the Go-canonical CephObjectStore custom resource with HTTPS-only RGW and anti-affinity."""
    return {
        "apiVersion": _CEPH_API_VERSION,
        "kind": "CephObjectStore",
        "metadata": {"name": OBJECT_STORE_NAME, "namespace": STORAGE_NAMESPACE},
        "spec": {
            "auth": {},
            "preservePoolsOnDelete": True,
            "metadataPool": _replicated_pool_spec(),
            "dataPool": _replicated_pool_spec(max_bytes=object_pool_quota_gib * 1024**3),
            "gateway": {
                "securePort": 8443,
                "instances": 2,
                "resources": {},
                "sslCertificateRef": RGW_TLS_SECRET,
                "caBundleRef": RGW_CA_SECRET,
                "placement": {
                    "podAntiAffinity": {
                        "requiredDuringSchedulingIgnoredDuringExecution": [
                            {
                                "labelSelector": {
                                    "matchLabels": {"app": _RGW_APP_NAME, "rook_object_store": OBJECT_STORE_NAME}
                                },
                                "topologyKey": "kubernetes.io/hostname",
                            }
                        ]
                    }
                },
            },
            "healthCheck": {},
            "protocols": {"swift": None},
            "sharedPools": {"preserveRadosNamespaceDataOnDelete": False},
            "zone": {"name": ""},
        },
    }


def storage_cr_objects(
    settings: OnpremSettings,
    *,
    ceph_image: str,
    host_devices: Mapping[str, str],
) -> list[JsonObject]:
    """Build closed CephCluster, CephBlockPool, Retain StorageClass, CephObjectStore, and user CRs."""
    if settings.storage is None or _IMAGE.fullmatch(ceph_image) is None:
        raise DeploymentInputError(
            "storage manifest generation requires typed storage settings and a pinned Ceph image"
        )
    host_names = sorted(host.name for host in settings.inventory.platform_hosts)
    if set(host_devices) != set(host_names) or any(not host_devices[name] for name in host_names):
        raise DeploymentInputError("every platform host requires one verified reserved block device path")

    storage_cfg = settings.storage
    cluster = _ceph_cluster_cr(ceph_image, host_names, host_devices)
    block_pool: JsonObject = {
        "apiVersion": _CEPH_API_VERSION,
        "kind": "CephBlockPool",
        "metadata": {"name": BLOCK_POOL_NAME, "namespace": STORAGE_NAMESPACE},
        "spec": _replicated_pool_spec(max_bytes=storage_cfg.block_pool_quota_gib * 1024**3),
    }
    storage_class: JsonObject = {
        "apiVersion": "storage.k8s.io/v1",
        "kind": "StorageClass",
        "metadata": {
            "name": BLOCK_STORAGE_CLASS,
            "annotations": {"storageclass.kubernetes.io/is-default-class": "true"},
        },
        "provisioner": "rook-ceph.rbd.csi.ceph.com",
        "reclaimPolicy": "Retain",
        "allowVolumeExpansion": True,
        "volumeBindingMode": "WaitForFirstConsumer",
        "parameters": {
            "clusterID": STORAGE_NAMESPACE,
            "pool": BLOCK_POOL_NAME,
            "imageFormat": "2",
            "imageFeatures": "layering",
            "mapOptions": "ms_mode=secure",
            "csi.storage.k8s.io/provisioner-secret-name": "rook-csi-rbd-provisioner",
            "csi.storage.k8s.io/provisioner-secret-namespace": STORAGE_NAMESPACE,
            "csi.storage.k8s.io/controller-expand-secret-name": "rook-csi-rbd-provisioner",
            "csi.storage.k8s.io/controller-expand-secret-namespace": STORAGE_NAMESPACE,
            "csi.storage.k8s.io/node-stage-secret-name": "rook-csi-rbd-node",
            "csi.storage.k8s.io/node-stage-secret-namespace": STORAGE_NAMESPACE,
            "csi.storage.k8s.io/fstype": "ext4",
        },
    }
    object_store = _ceph_object_store_cr(storage_cfg.object_pool_quota_gib)
    users: list[JsonObject] = [
        {
            "apiVersion": _CEPH_API_VERSION,
            "kind": "CephObjectStoreUser",
            "metadata": {"name": f"dedicated-bucket-{bucket.duty}", "namespace": STORAGE_NAMESPACE},
            "spec": {
                "store": OBJECT_STORE_NAME,
                "displayName": f"Dedicated {bucket.duty} bucket consumer",
                "quotas": {
                    "maxBuckets": 1,
                    "maxSize": f"{bucket.max_size_gib}G",
                    "maxObjects": bucket.max_objects,
                },
            },
        }
        for bucket in storage_cfg.buckets
    ]
    return [cluster, block_pool, storage_class, object_store, *users]


def build_rgw_append_only_bucket_policy(bucket_name: str, user_id: str) -> JsonObject:
    """Build an S3 bucket policy denying object/version deletion and policy tampering to a backup writer."""
    return {
        "Version": "2012-10-17",
        "Statement": [
            {
                "Sid": "DenyBackupDeletionAndPolicyChanges",
                "Effect": "Deny",
                "Principal": {"AWS": [f"arn:aws:iam:::user/{user_id}"]},
                "Action": [
                    "s3:DeleteObject",
                    "s3:DeleteObjectVersion",
                    "s3:DeleteBucket",
                    "s3:PutBucketPolicy",
                    "s3:DeleteBucketPolicy",
                    "s3:PutBucketAcl",
                    "s3:PutObjectAcl",
                    "s3:PutObjectVersionAcl",
                    "s3:PutLifecycleConfiguration",
                ],
                "Resource": [f"arn:aws:s3:::{bucket_name}", f"arn:aws:s3:::{bucket_name}/*"],
            }
        ],
    }


def _cilium_storage_network_policies() -> list[JsonObject]:
    """Build Cilium L3/L4 entity policies for kube-apiserver egress and host krbd ingress."""
    return [
        {
            "apiVersion": "cilium.io/v2",
            "kind": "CiliumNetworkPolicy",
            "metadata": {"name": "allow-storage-kube-api-cilium", "namespace": STORAGE_NAMESPACE},
            "spec": {
                "endpointSelector": {
                    "matchExpressions": [{"key": "app", "operator": "NotIn", "values": [_RGW_APP_NAME]}]
                },
                "egress": [
                    {
                        "toEntities": ["kube-apiserver"],
                        "toPorts": [
                            {
                                "ports": [
                                    {"port": "443", "protocol": "TCP"},
                                    {"port": "6443", "protocol": "TCP"},
                                ]
                            }
                        ],
                    }
                ],
            },
        },
        {
            "apiVersion": "cilium.io/v2",
            "kind": "CiliumNetworkPolicy",
            "metadata": {"name": "allow-ceph-host-krbd-cilium", "namespace": STORAGE_NAMESPACE},
            "spec": {
                "endpointSelector": {},
                "ingress": [
                    {
                        "fromEntities": ["host", "remote-node"],
                        "toPorts": [
                            {
                                "ports": [
                                    {"port": "3300", "protocol": "TCP"},
                                    {"port": "6800", "endPort": 7568, "protocol": "TCP"},
                                ]
                            }
                        ],
                    }
                ],
            },
        },
    ]


def _daemon_mesh_network_policy(
    settings: OnpremSettings,
    host_ip_blocks: list[JsonObject],
    mesh_sources: list[JsonObject],
) -> JsonObject:
    """Build the Ceph daemon mesh NetworkPolicy for msgr2 and internal RGW traffic."""
    return {
        "apiVersion": _NETPOL_API_VERSION,
        "kind": "NetworkPolicy",
        "metadata": {"name": "allow-ceph-daemon-mesh", "namespace": STORAGE_NAMESPACE},
        "spec": {
            "podSelector": {},
            "policyTypes": ["Ingress", "Egress"],
            "ingress": [
                {
                    "from": mesh_sources,
                    "ports": [
                        {"protocol": "TCP", "port": 3300},
                        {"protocol": "TCP", "port": 6800, "endPort": 7568},
                    ],
                },
                {
                    "from": [{"podSelector": {}}],
                    "ports": [{"protocol": "TCP", "port": 8443}],
                },
            ],
            "egress": [
                {
                    "to": [
                        {"podSelector": {}},
                        {"ipBlock": {"cidr": str(settings.network.service_cidr)}},
                        *host_ip_blocks,
                    ],
                    "ports": [
                        {"protocol": "TCP", "port": 3300},
                        {"protocol": "TCP", "port": 6800, "endPort": 7568},
                        {"protocol": "TCP", "port": 8443},
                    ],
                }
            ],
        },
    }


def storage_network_policies(settings: OnpremSettings) -> list[JsonObject]:
    """Enforce default-deny in rook-ceph with explicit DNS, API, Ceph mesh/krbd, and RGW consumer rules."""
    kubernetes_service_ip = IPv4Address(int(settings.network.service_cidr.network_address) + 1)
    host_ip_blocks = [
        {"ipBlock": {"cidr": f"{host.platform_address}/32"}}
        for host in sorted(settings.inventory.platform_hosts, key=lambda item: item.name)
        if host.platform_address is not None
    ]
    api_destinations = [
        {"ipBlock": {"cidr": f"{settings.network.platform_vip}/32"}},
        *host_ip_blocks,
    ]
    mesh_sources = [
        {"podSelector": {}},
        *host_ip_blocks,
    ]
    return [
        default_deny(STORAGE_NAMESPACE),
        {
            "apiVersion": _NETPOL_API_VERSION,
            "kind": "NetworkPolicy",
            "metadata": {"name": "allow-storage-dns", "namespace": STORAGE_NAMESPACE},
            "spec": {
                "podSelector": {},
                "policyTypes": ["Egress"],
                "egress": [
                    {
                        "to": [{"namespaceSelector": {"matchLabels": {"kubernetes.io/metadata.name": "kube-system"}}}],
                        "ports": [
                            {"protocol": "UDP", "port": 53},
                            {"protocol": "TCP", "port": 53},
                        ],
                    }
                ],
            },
        },
        {
            "apiVersion": _NETPOL_API_VERSION,
            "kind": "NetworkPolicy",
            "metadata": {"name": "allow-storage-kube-api", "namespace": STORAGE_NAMESPACE},
            "spec": {
                "podSelector": {"matchExpressions": [{"key": "app", "operator": "NotIn", "values": [_RGW_APP_NAME]}]},
                "policyTypes": ["Egress"],
                "egress": [
                    {
                        "to": [{"ipBlock": {"cidr": f"{kubernetes_service_ip}/32"}}],
                        "ports": [{"protocol": "TCP", "port": 443}],
                    },
                    {"to": api_destinations, "ports": [{"protocol": "TCP", "port": 6443}]},
                ],
            },
        },
        _daemon_mesh_network_policy(settings, host_ip_blocks, mesh_sources),
        {
            "apiVersion": _NETPOL_API_VERSION,
            "kind": "NetworkPolicy",
            "metadata": {"name": "allow-rgw-consumers", "namespace": STORAGE_NAMESPACE},
            "spec": {
                "podSelector": {"matchLabels": {"app": _RGW_APP_NAME}},
                "policyTypes": ["Ingress"],
                "ingress": [
                    {
                        "from": [
                            {"podSelector": {}},
                            {"namespaceSelector": {"matchLabels": {RGW_CONSUMER_LABEL: "true"}}},
                        ],
                        "ports": [{"protocol": "TCP", "port": 8443}],
                    }
                ],
            },
        },
        *_cilium_storage_network_policies(),
    ]
