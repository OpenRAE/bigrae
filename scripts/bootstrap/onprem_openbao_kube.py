"""Restricted Kubernetes manifests for dedicated three-member OpenBao Raft and local PVs."""

from __future__ import annotations

import base64
import json
from collections.abc import Mapping

from installation.onprem_release import OnpremReleaseManifest
from installation.settings_onprem import OnpremSettings

from gcp_inputs import DeploymentInputError
from onprem_kube import default_deny, namespace
from onprem_policy import _IMAGE
from onprem_types import JsonObject

OPENBAO_NAMESPACE = "bigrae-openbao"
OPENBAO_STORAGE_CLASS = "bigrae-openbao-local"
OPENBAO_SERVICE = "openbao"
OPENBAO_PEER_SERVICE = "openbao-internal"
OPENBAO_STATEFULSET = "openbao"
OPENBAO_LISTENER_SECRET = "openbao-listener-tls"  # noqa: S105  # nosec B105
OPENBAO_CONFIGMAP = "openbao-config"
OPENBAO_FOUNDATION_ADMIN_SA = "openbao-foundation-admin"
OPENBAO_AUTH_PROBE_SA = "openbao-auth-probe"
OPENBAO_RUNTIME_SA = "openbao"
OPENBAO_HOST_PRINCIPAL = "bigrae-openbao"
OPENBAO_UID = 64320
OPENBAO_GID = 64320


def openbao_image(manifest: OnpremReleaseManifest) -> str:
    """Resolve and validate the digest-pinned OCI image reference for OpenBao."""
    pin = manifest.components.openbao
    if not pin.origin.startswith("oci://"):
        raise DeploymentInputError("OpenBao requires an exact OCI image origin")
    image = pin.origin.removeprefix("oci://") + "@" + pin.digest
    if _IMAGE.fullmatch(image) is None:
        raise DeploymentInputError("OpenBao image reference must include an exact sha256 digest")
    return image


def peer_fqdn(ordinal: int) -> str:
    """Return the cluster-internal DNS name of one OpenBao Raft member."""
    return f"openbao-{ordinal}.{OPENBAO_PEER_SERVICE}.{OPENBAO_NAMESPACE}.svc.cluster.local"


def listener_dns_names() -> list[str]:
    """Return all service and per-member DNS SANs required by OpenBao listener and Raft TLS."""
    return [
        f"{OPENBAO_SERVICE}.{OPENBAO_NAMESPACE}.svc",
        f"{OPENBAO_SERVICE}.{OPENBAO_NAMESPACE}.svc.cluster.local",
        *(peer_fqdn(ordinal) for ordinal in range(3)),
    ]


def _member_server_config(ordinal: int) -> str:
    """Render deterministic JSON server configuration for one non-root OpenBao 2.x Raft member."""
    fqdn = peer_fqdn(ordinal)
    retry_join = [
        {
            "leader_api_addr": f"https://{peer_fqdn(peer)}:8200",
            "leader_ca_cert_file": "/openbao/tls/ca.crt",
            "leader_tls_servername": peer_fqdn(peer),
        }
        for peer in range(3)
        if peer != ordinal
    ]
    payload = {
        "ui": False,
        "api_addr": f"https://{fqdn}:8200",
        "cluster_addr": f"https://{fqdn}:8201",
        "audit": [
            {
                "file": {
                    "file": {
                        "description": "Local hashed file audit device on encrypted storage.",
                        "options": {
                            "file_path": "/openbao/audit/audit.log",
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
                    "address": "0.0.0.0:8200",
                    "cluster_address": "0.0.0.0:8201",
                    "tls_disable": False,
                    "tls_min_version": "tls13",
                    "tls_cert_file": "/openbao/tls/tls.crt",
                    "tls_key_file": "/openbao/tls/tls.key",
                    "tls_client_ca_file": "/openbao/tls/ca.crt",
                    "disable_unauthed_generate_root_endpoints": "false",
                }
            }
        ],
        "storage": {
            "raft": {
                "path": "/openbao/data",
                "node_id": f"openbao-{ordinal}",
                "retry_join": retry_join,
            }
        },
    }
    return json.dumps(payload, indent=2, sort_keys=True) + "\n"


def openbao_client_ingress_policy(settings: OnpremSettings) -> JsonObject:
    """Render the workload-client ingress NetworkPolicy applied only after bootstrap root revocation."""
    assert settings.openbao is not None
    client_namespaces = sorted({role.namespace for role in settings.openbao.jwt_roles})
    labels = {"app.kubernetes.io/name": "openbao"}
    return {
        "apiVersion": "networking.k8s.io/v1",
        "kind": "NetworkPolicy",
        "metadata": {"name": "openbao-declared-clients", "namespace": OPENBAO_NAMESPACE},
        "spec": {
            "podSelector": {"matchLabels": labels},
            "policyTypes": ["Ingress"],
            "ingress": [
                {
                    "from": [
                        {
                            "namespaceSelector": {
                                "matchExpressions": [
                                    {
                                        "key": "kubernetes.io/metadata.name",
                                        "operator": "In",
                                        "values": client_namespaces,
                                    }
                                ]
                            },
                            "podSelector": {"matchLabels": {"bigrae.io/openbao-client": "true"}},
                        }
                    ],
                    "ports": [{"protocol": "TCP", "port": 8200}],
                }
            ],
        },
    }


def _network_policies(settings: OnpremSettings, *, include_client_ingress: bool) -> list[JsonObject]:
    """Enforce default deny, peer Raft/API mesh + CoreDNS egress, and post-revocation client ingress."""
    assert settings.openbao is not None
    labels = {"app.kubernetes.io/name": "openbao"}
    policies: list[JsonObject] = [
        default_deny(OPENBAO_NAMESPACE),
        {
            "apiVersion": "networking.k8s.io/v1",
            "kind": "NetworkPolicy",
            "metadata": {"name": "openbao-peer-and-dns", "namespace": OPENBAO_NAMESPACE},
            "spec": {
                "podSelector": {"matchLabels": labels},
                "policyTypes": ["Ingress", "Egress"],
                "ingress": [
                    {
                        "from": [{"podSelector": {"matchLabels": labels}}],
                        "ports": [
                            {"protocol": "TCP", "port": 8200},
                            {"protocol": "TCP", "port": 8201},
                        ],
                    }
                ],
                "egress": [
                    {
                        "to": [{"podSelector": {"matchLabels": labels}}],
                        "ports": [
                            {"protocol": "TCP", "port": 8200},
                            {"protocol": "TCP", "port": 8201},
                        ],
                    },
                    {
                        "to": [
                            {
                                "namespaceSelector": {"matchLabels": {"kubernetes.io/metadata.name": "kube-system"}},
                                "podSelector": {"matchLabels": {"k8s-app": "kube-dns"}},
                            }
                        ],
                        "ports": [
                            {"protocol": "UDP", "port": 53},
                            {"protocol": "TCP", "port": 53},
                        ],
                    },
                ],
            },
        },
    ]
    if include_client_ingress:
        policies.append(openbao_client_ingress_policy(settings))
    return policies


def _local_storage_objects(settings: OnpremSettings) -> list[JsonObject]:
    """Bind each Raft member's data and audit PVCs deterministically to one LUKS platform host."""
    assert settings.openbao is not None
    hosts = sorted(settings.inventory.platform_hosts, key=lambda item: item.name)
    objects: list[JsonObject] = [
        {
            "apiVersion": "storage.k8s.io/v1",
            "kind": "StorageClass",
            "metadata": {"name": OPENBAO_STORAGE_CLASS},
            "provisioner": "kubernetes.io/no-provisioner",
            "volumeBindingMode": "WaitForFirstConsumer",
            "reclaimPolicy": "Retain",
        }
    ]
    for ordinal, host in enumerate(hosts):
        for duty, gib in (("data", settings.openbao.data_size_gib), ("audit", settings.openbao.audit_size_gib)):
            objects.append(
                {
                    "apiVersion": "v1",
                    "kind": "PersistentVolume",
                    "metadata": {
                        "name": f"openbao-{duty}-{ordinal}",
                        "labels": {"app.kubernetes.io/name": "openbao", "bigrae.io/duty": duty},
                    },
                    "spec": {
                        "capacity": {"storage": f"{gib}Gi"},
                        "volumeMode": "Filesystem",
                        "accessModes": ["ReadWriteOnce"],
                        "persistentVolumeReclaimPolicy": "Retain",
                        "storageClassName": OPENBAO_STORAGE_CLASS,
                        "claimRef": {
                            "namespace": OPENBAO_NAMESPACE,
                            "name": f"{duty}-{OPENBAO_STATEFULSET}-{ordinal}",
                        },
                        "local": {"path": f"/var/lib/bigrae/openbao/{duty}"},
                        "nodeAffinity": {
                            "required": {
                                "nodeSelectorTerms": [
                                    {
                                        "matchExpressions": [
                                            {
                                                "key": "kubernetes.io/hostname",
                                                "operator": "In",
                                                "values": [host.name],
                                            }
                                        ]
                                    }
                                ]
                            }
                        },
                    },
                }
            )
    return objects


def listener_tls_secret(tls_bundle: Mapping[str, str]) -> JsonObject:
    """Build the private listener TLS Secret without exposing private material in ConfigMaps."""
    if set(tls_bundle) != {"tls.crt", "tls.key", "ca.crt"} or not all(
        isinstance(value, str) and value for value in tls_bundle.values()
    ):
        raise DeploymentInputError("OpenBao listener TLS Secret requires tls.crt, tls.key, and ca.crt")
    return {
        "apiVersion": "v1",
        "kind": "Secret",
        "metadata": {"name": OPENBAO_LISTENER_SECRET, "namespace": OPENBAO_NAMESPACE},
        "type": "Opaque",
        "data": {key: base64.b64encode(value.encode()).decode() for key, value in sorted(tls_bundle.items())},
    }


def public_ca_configmap(name: str, target_namespace: str, ca_pem: str) -> JsonObject:
    """Publish public CA certificates only; refuse any private key marker."""
    if not ca_pem or "PRIVATE KEY" in ca_pem or "BEGIN CERTIFICATE" not in ca_pem:
        raise DeploymentInputError("public CA ConfigMap accepts only public PEM certificates")
    return {
        "apiVersion": "v1",
        "kind": "ConfigMap",
        "metadata": {
            "name": name,
            "namespace": target_namespace,
            "labels": {"app.kubernetes.io/part-of": "shifter"},
        },
        "data": {"ca.crt": ca_pem},
    }


def openbao_pod_template_spec(image: str) -> JsonObject:
    """Build the restricted PodSpec for the OpenBao StatefulSet."""
    labels = {"app.kubernetes.io/name": "openbao"}
    return {
        "serviceAccountName": OPENBAO_RUNTIME_SA,
        "automountServiceAccountToken": False,
        "enableServiceLinks": False,
        "terminationGracePeriodSeconds": 30,
        "securityContext": {
            "runAsNonRoot": True,
            "runAsUser": OPENBAO_UID,
            "runAsGroup": OPENBAO_GID,
            "fsGroup": OPENBAO_GID,
            "fsGroupChangePolicy": "OnRootMismatch",
            "seccompProfile": {"type": "RuntimeDefault"},
        },
        "affinity": {
            "podAntiAffinity": {
                "requiredDuringSchedulingIgnoredDuringExecution": [
                    {
                        "labelSelector": {"matchLabels": labels},
                        "topologyKey": "kubernetes.io/hostname",
                    }
                ]
            }
        },
        "containers": [
            {
                "name": "openbao",
                "image": image,
                "imagePullPolicy": "IfNotPresent",
                "args": ["server", "-config=/openbao/config/$(POD_NAME).json"],
                "env": [
                    {
                        "name": "POD_NAME",
                        "valueFrom": {"fieldRef": {"apiVersion": "v1", "fieldPath": "metadata.name"}},
                    },
                    {"name": "HOME", "value": "/tmp"},  # noqa: S108  # nosec B108 - bounded Pod emptyDir mount
                    {"name": "BAO_DISABLE_TOKEN_HELPER", "value": "true"},
                ],
                "ports": [
                    {"name": "https", "containerPort": 8200, "protocol": "TCP"},
                    {"name": "https-internal", "containerPort": 8201, "protocol": "TCP"},
                ],
                "readinessProbe": {
                    "httpGet": {
                        "path": "/v1/sys/health?standbyok=true&sealedcode=503&uninitcode=503",
                        "port": 8200,
                        "scheme": "HTTPS",
                    },
                    "initialDelaySeconds": 5,
                    "periodSeconds": 5,
                    "timeoutSeconds": 3,
                    "failureThreshold": 3,
                },
                "securityContext": {
                    "allowPrivilegeEscalation": False,
                    "readOnlyRootFilesystem": True,
                    "capabilities": {"drop": ["ALL"]},
                },
                "resources": {
                    "requests": {"cpu": "250m", "memory": "512Mi"},
                    "limits": {"cpu": "1000m", "memory": "1Gi"},
                },
                "volumeMounts": [
                    {"name": "data", "mountPath": "/openbao/data"},
                    {"name": "audit", "mountPath": "/openbao/audit"},
                    {"name": "config", "mountPath": "/openbao/config", "readOnly": True},
                    {"name": "listener-tls", "mountPath": "/openbao/tls", "readOnly": True},
                    {
                        "name": "tmp",
                        "mountPath": "/tmp",  # noqa: S108  # nosec B108 - bounded Pod emptyDir mount
                    },
                ],
            }
        ],
        "volumes": [
            {"name": "config", "configMap": {"name": OPENBAO_CONFIGMAP, "defaultMode": 292}},
            {"name": "listener-tls", "secret": {"secretName": OPENBAO_LISTENER_SECRET, "defaultMode": 288}},
            {"name": "tmp", "emptyDir": {"sizeLimit": "16Mi"}},
        ],
    }


def render_openbao_manifests(
    settings: OnpremSettings,
    manifest: OnpremReleaseManifest,
    *,
    tls_bundle: Mapping[str, str],
    include_client_ingress: bool = False,
) -> list[JsonObject]:
    """Render all Kubernetes objects for the restricted three-member OpenBao cluster."""
    if settings.openbao is None or settings.foundation is None:
        raise DeploymentInputError("OpenBao manifest rendering requires foundation and OpenBao settings")
    image = openbao_image(manifest)
    labels = {"app.kubernetes.io/name": "openbao"}
    service_accounts = [
        {
            "apiVersion": "v1",
            "kind": "ServiceAccount",
            "metadata": {"name": account, "namespace": OPENBAO_NAMESPACE},
            "automountServiceAccountToken": False,
        }
        for account in (OPENBAO_RUNTIME_SA, OPENBAO_FOUNDATION_ADMIN_SA, OPENBAO_AUTH_PROBE_SA)
    ]
    config_map: JsonObject = {
        "apiVersion": "v1",
        "kind": "ConfigMap",
        "metadata": {"name": OPENBAO_CONFIGMAP, "namespace": OPENBAO_NAMESPACE},
        "data": {f"openbao-{ordinal}.json": _member_server_config(ordinal) for ordinal in range(3)},
    }
    services: list[JsonObject] = [
        {
            "apiVersion": "v1",
            "kind": "Service",
            "metadata": {"name": OPENBAO_PEER_SERVICE, "namespace": OPENBAO_NAMESPACE, "labels": labels},
            "spec": {
                "clusterIP": "None",
                "publishNotReadyAddresses": True,
                "selector": labels,
                "ports": [
                    {"name": "https", "port": 8200, "targetPort": 8200, "protocol": "TCP"},
                    {"name": "https-internal", "port": 8201, "targetPort": 8201, "protocol": "TCP"},
                ],
            },
        },
        {
            "apiVersion": "v1",
            "kind": "Service",
            "metadata": {"name": OPENBAO_SERVICE, "namespace": OPENBAO_NAMESPACE, "labels": labels},
            "spec": {
                "publishNotReadyAddresses": False,
                "selector": labels,
                "ports": [{"name": "https", "port": 8200, "targetPort": 8200, "protocol": "TCP"}],
            },
        },
    ]
    statefulset: JsonObject = {
        "apiVersion": "apps/v1",
        "kind": "StatefulSet",
        "metadata": {"name": OPENBAO_STATEFULSET, "namespace": OPENBAO_NAMESPACE, "labels": labels},
        "spec": {
            "serviceName": OPENBAO_PEER_SERVICE,
            "replicas": 3,
            "podManagementPolicy": "Parallel",
            "updateStrategy": {"type": "OnDelete"},
            "selector": {"matchLabels": labels},
            "template": {
                "metadata": {"labels": labels},
                "spec": openbao_pod_template_spec(image),
            },
            "volumeClaimTemplates": [
                {
                    "metadata": {"name": duty},
                    "spec": {
                        "accessModes": ["ReadWriteOnce"],
                        "storageClassName": OPENBAO_STORAGE_CLASS,
                        "resources": {"requests": {"storage": f"{gib}Gi"}},
                    },
                }
                for duty, gib in (
                    ("data", settings.openbao.data_size_gib),
                    ("audit", settings.openbao.audit_size_gib),
                )
            ],
        },
    }
    return [
        namespace(OPENBAO_NAMESPACE, "restricted"),
        *_network_policies(settings, include_client_ingress=include_client_ingress),
        *service_accounts,
        *_local_storage_objects(settings),
        listener_tls_secret(tls_bundle),
        config_map,
        *services,
        statefulset,
    ]
