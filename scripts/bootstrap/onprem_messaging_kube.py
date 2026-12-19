"""Restricted Pod Security Kubernetes manifest renderers for P06 RabbitMQ and Redis."""

from __future__ import annotations

import json

from installation.settings_onprem import MessagingSettings, RabbitmqSettings, RedisSettings

from onprem_messaging_config import (
    RABBITMQ_AMQPS_PORT,
    RABBITMQ_DIST_PORT,
    RABBITMQ_EPMD_PORT,
    RABBITMQ_GID,
    RABBITMQ_MGMT_TLS_PORT,
    RABBITMQ_PROMETHEUS_TLS_PORT,
    RABBITMQ_UID,
    REDIS_GID,
    REDIS_TLS_PORT,
    REDIS_UID,
    MessagingCredentials,
    render_rabbitmq_conf,
    render_rabbitmq_definitions,
    render_rabbitmq_enabled_plugins,
    render_rabbitmq_inter_node_tls_config,
    render_rabbitmq_topology,
    render_redis_acl,
    render_redis_conf,
)
from onprem_types import JsonObject

RABBITMQ_APP = "bigrae-rabbitmq"
RABBITMQ_SA = "rabbitmq"
RABBITMQ_PEER_SERVICE = "rabbitmq-nodes"
RABBITMQ_CLIENT_SERVICE = "rabbitmq"
RABBITMQ_TLS_SECRET = "rabbitmq-tls"  # noqa: S105  # nosec B105
RABBITMQ_SECRET = "rabbitmq-credentials"  # noqa: S105  # nosec B105
RABBITMQ_CONFIGMAP = "rabbitmq-config"

REDIS_APP = "bigrae-redis"
REDIS_SA = "redis"
REDIS_SERVICE = "redis"
REDIS_TLS_SECRET = "redis-tls"  # noqa: S105  # nosec B105
REDIS_SECRET = "redis-credentials"  # noqa: S105  # nosec B105
REDIS_CONFIGMAP = "redis-config"


def _restricted_pod_security(uid: int, gid: int) -> JsonObject:
    """Return a pod-level securityContext compliant with Kubernetes ``restricted`` PSS."""
    return {
        "runAsNonRoot": True,
        "runAsUser": uid,
        "runAsGroup": gid,
        "fsGroup": gid,
        "seccompProfile": {"type": "RuntimeDefault"},
    }


def _restricted_container_security() -> JsonObject:
    """Return a container-level securityContext compliant with ``restricted`` PSS."""
    return {
        "allowPrivilegeEscalation": False,
        "readOnlyRootFilesystem": True,
        "capabilities": {"drop": ["ALL"]},
    }


def _restricted_namespace(name: str, component: str) -> JsonObject:
    """Render a namespace enforcing the ``restricted`` Pod Security Standard."""
    return {
        "apiVersion": "v1",
        "kind": "Namespace",
        "metadata": {
            "name": name,
            "labels": {
                "app.kubernetes.io/part-of": "bigrae",
                "app.kubernetes.io/component": component,
                "pod-security.kubernetes.io/enforce": "restricted",
                "pod-security.kubernetes.io/audit": "restricted",
                "pod-security.kubernetes.io/warn": "restricted",
            },
        },
    }


def _service_account(namespace: str, name: str) -> JsonObject:
    """Render a service account with Kubernetes API token automounting disabled."""
    return {
        "apiVersion": "v1",
        "kind": "ServiceAccount",
        "metadata": {"name": name, "namespace": namespace},
        "automountServiceAccountToken": False,
    }


def _default_deny_network_policy(namespace: str, name: str) -> JsonObject:
    """Render a namespace-wide default-deny ingress and egress NetworkPolicy."""
    return {
        "apiVersion": "networking.k8s.io/v1",
        "kind": "NetworkPolicy",
        "metadata": {"name": name, "namespace": namespace},
        "spec": {"podSelector": {}, "policyTypes": ["Ingress", "Egress"]},
    }


def _dns_egress_rule() -> JsonObject:
    """Allow UDP/TCP DNS queries only to kube-dns inside ``kube-system``."""
    return {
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
    }


def render_rabbitmq_manifests(
    settings: RabbitmqSettings,
    *,
    image: str,
    storage_class: str,
    client_namespaces: tuple[str, ...] = ("shifter-platform",),
) -> list[JsonObject]:
    """Render restricted 3-member RabbitMQ quorum cluster manifests with Ceph PVCs and PDB."""
    ns = settings.namespace
    labels = {"app.kubernetes.io/name": RABBITMQ_APP}
    topology_json = json.dumps(render_rabbitmq_topology(settings), sort_keys=True, indent=2) + "\n"

    ingress_clients = [
        {"namespaceSelector": {"matchLabels": {"kubernetes.io/metadata.name": client_ns}}}
        for client_ns in client_namespaces
    ]
    return [
        _restricted_namespace(ns, "messaging"),
        _service_account(ns, RABBITMQ_SA),
        {
            "apiVersion": "v1",
            "kind": "ConfigMap",
            "metadata": {"name": RABBITMQ_CONFIGMAP, "namespace": ns},
            "data": {
                "rabbitmq.conf": render_rabbitmq_conf(settings, node_service=RABBITMQ_PEER_SERVICE),
                "enabled_plugins": render_rabbitmq_enabled_plugins(),
                "inter_node_tls.config": render_rabbitmq_inter_node_tls_config(),
                "topology.json": topology_json,
            },
        },
        {
            "apiVersion": "v1",
            "kind": "Service",
            "metadata": {"name": RABBITMQ_PEER_SERVICE, "namespace": ns, "labels": labels},
            "spec": {
                "clusterIP": "None",
                "publishNotReadyAddresses": True,
                "selector": labels,
                "ports": [
                    {"name": "epmd", "port": RABBITMQ_EPMD_PORT, "targetPort": RABBITMQ_EPMD_PORT},
                    {"name": "dist", "port": RABBITMQ_DIST_PORT, "targetPort": RABBITMQ_DIST_PORT},
                    {"name": "amqps", "port": RABBITMQ_AMQPS_PORT, "targetPort": RABBITMQ_AMQPS_PORT},
                ],
            },
        },
        {
            "apiVersion": "v1",
            "kind": "Service",
            "metadata": {"name": RABBITMQ_CLIENT_SERVICE, "namespace": ns, "labels": labels},
            "spec": {
                "type": "ClusterIP",
                "selector": labels,
                "ports": [
                    {"name": "amqps", "port": RABBITMQ_AMQPS_PORT, "targetPort": RABBITMQ_AMQPS_PORT},
                    {"name": "mgmt-tls", "port": RABBITMQ_MGMT_TLS_PORT, "targetPort": RABBITMQ_MGMT_TLS_PORT},
                    {
                        "name": "metrics-tls",
                        "port": RABBITMQ_PROMETHEUS_TLS_PORT,
                        "targetPort": RABBITMQ_PROMETHEUS_TLS_PORT,
                    },
                ],
            },
        },
        {
            "apiVersion": "policy/v1",
            "kind": "PodDisruptionBudget",
            "metadata": {"name": RABBITMQ_APP, "namespace": ns},
            "spec": {"minAvailable": 2, "selector": {"matchLabels": labels}},
        },
        _default_deny_network_policy(ns, "default-deny-all"),
        {
            "apiVersion": "networking.k8s.io/v1",
            "kind": "NetworkPolicy",
            "metadata": {"name": "rabbitmq-allow", "namespace": ns},
            "spec": {
                "podSelector": {"matchLabels": labels},
                "policyTypes": ["Ingress", "Egress"],
                "ingress": [
                    {
                        "from": [{"podSelector": {"matchLabels": labels}}],
                        "ports": [
                            {"protocol": "TCP", "port": RABBITMQ_EPMD_PORT},
                            {"protocol": "TCP", "port": RABBITMQ_DIST_PORT},
                            {"protocol": "TCP", "port": RABBITMQ_AMQPS_PORT},
                        ],
                    },
                    {
                        "from": ingress_clients,
                        "ports": [
                            {"protocol": "TCP", "port": RABBITMQ_AMQPS_PORT},
                            {"protocol": "TCP", "port": RABBITMQ_MGMT_TLS_PORT},
                            {"protocol": "TCP", "port": RABBITMQ_PROMETHEUS_TLS_PORT},
                        ],
                    },
                ],
                "egress": [
                    {
                        "to": [{"podSelector": {"matchLabels": labels}}],
                        "ports": [
                            {"protocol": "TCP", "port": RABBITMQ_EPMD_PORT},
                            {"protocol": "TCP", "port": RABBITMQ_DIST_PORT},
                            {"protocol": "TCP", "port": RABBITMQ_AMQPS_PORT},
                        ],
                    },
                    _dns_egress_rule(),
                ],
            },
        },
        {
            "apiVersion": "apps/v1",
            "kind": "StatefulSet",
            "metadata": {"name": RABBITMQ_APP, "namespace": ns, "labels": labels},
            "spec": {
                "replicas": 3,
                "serviceName": RABBITMQ_PEER_SERVICE,
                "podManagementPolicy": "Parallel",
                "updateStrategy": {"type": "OnDelete"},
                "selector": {"matchLabels": labels},
                "template": {
                    "metadata": {"labels": labels},
                    "spec": {
                        "serviceAccountName": RABBITMQ_SA,
                        "automountServiceAccountToken": False,
                        "securityContext": _restricted_pod_security(RABBITMQ_UID, RABBITMQ_GID),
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
                                "name": "rabbitmq",
                                "image": image,
                                "imagePullPolicy": "IfNotPresent",
                                "securityContext": _restricted_container_security(),
                                "ports": [
                                    {"name": "amqps", "containerPort": RABBITMQ_AMQPS_PORT},
                                    {"name": "mgmt-tls", "containerPort": RABBITMQ_MGMT_TLS_PORT},
                                    {"name": "metrics-tls", "containerPort": RABBITMQ_PROMETHEUS_TLS_PORT},
                                    {"name": "epmd", "containerPort": RABBITMQ_EPMD_PORT},
                                    {"name": "dist", "containerPort": RABBITMQ_DIST_PORT},
                                ],
                                "env": [
                                    {"name": "RABBITMQ_USE_LONGNAME", "value": "true"},
                                    {"name": "RABBITMQ_CONFIG_FILE", "value": "/etc/rabbitmq/conf/rabbitmq.conf"},
                                    {
                                        "name": "RABBITMQ_ENABLED_PLUGINS_FILE",
                                        "value": "/etc/rabbitmq/conf/enabled_plugins",
                                    },
                                    {"name": "RABBITMQ_MNESIA_BASE", "value": "/var/lib/rabbitmq/mnesia"},
                                    {
                                        "name": "SERVER_ADDITIONAL_ERL_ARGS",
                                        "value": (
                                            "-proto_dist inet_tls "
                                            "-ssl_dist_optfile /etc/rabbitmq/conf/inter_node_tls.config"
                                        ),
                                    },
                                    {
                                        "name": "RABBITMQ_CTL_ERL_ARGS",
                                        "value": (
                                            "-proto_dist inet_tls "
                                            "-ssl_dist_optfile /etc/rabbitmq/conf/inter_node_tls.config"
                                        ),
                                    },
                                    {
                                        "name": "RABBITMQ_ERLANG_COOKIE",
                                        "valueFrom": {
                                            "secretKeyRef": {"name": RABBITMQ_SECRET, "key": "erlang-cookie"}
                                        },
                                    },
                                ],
                                "volumeMounts": [
                                    {"name": "data", "mountPath": "/var/lib/rabbitmq"},
                                    {"name": "config", "mountPath": "/etc/rabbitmq/conf", "readOnly": True},
                                    {
                                        "name": "definitions",
                                        "mountPath": "/etc/rabbitmq/definitions",
                                        "readOnly": True,
                                    },
                                    {"name": "tls", "mountPath": "/etc/rabbitmq/tls", "readOnly": True},
                                    {"name": "tmp", "mountPath": "/tmp"},  # noqa: S108  # nosec B108
                                ],
                                "resources": {
                                    "requests": {"cpu": "500m", "memory": "1Gi"},
                                    "limits": {"cpu": "2", "memory": "4Gi"},
                                },
                                # Avoid aggressive liveness restarts during minority quorum loss.
                                "readinessProbe": {
                                    "tcpSocket": {"port": RABBITMQ_AMQPS_PORT},
                                    "initialDelaySeconds": 20,
                                    "periodSeconds": 15,
                                    "failureThreshold": 3,
                                },
                                "livenessProbe": {
                                    "tcpSocket": {"port": RABBITMQ_EPMD_PORT},
                                    "initialDelaySeconds": 60,
                                    "periodSeconds": 30,
                                    "failureThreshold": 6,
                                },
                            }
                        ],
                        "volumes": [
                            {"name": "config", "configMap": {"name": RABBITMQ_CONFIGMAP}},
                            {
                                "name": "definitions",
                                "secret": {
                                    "secretName": RABBITMQ_SECRET,
                                    "defaultMode": 0o400,
                                    "items": [{"key": "definitions.json", "path": "definitions.json"}],
                                },
                            },
                            {"name": "tls", "secret": {"secretName": RABBITMQ_TLS_SECRET, "defaultMode": 0o400}},
                            {"name": "tmp", "emptyDir": {"sizeLimit": "256Mi"}},
                        ],
                    },
                },
                "volumeClaimTemplates": [
                    {
                        "metadata": {"name": "data"},
                        "spec": {
                            "accessModes": ["ReadWriteOnce"],
                            "storageClassName": storage_class,
                            "resources": {"requests": {"storage": f"{settings.storage_size_gib}Gi"}},
                        },
                    }
                ],
            },
        },
    ]


def render_redis_manifests(
    settings: RedisSettings,
    *,
    image: str,
    storage_class: str,
    client_namespaces: tuple[str, ...] = ("shifter-platform",),
) -> list[JsonObject]:
    """Render restricted single-endpoint TLS Redis manifests (DB 0 Channels, DB 1 admission)."""
    ns = settings.namespace
    labels = {"app.kubernetes.io/name": REDIS_APP}
    ingress_clients = [
        {"namespaceSelector": {"matchLabels": {"kubernetes.io/metadata.name": client_ns}}}
        for client_ns in client_namespaces
    ]
    volume_mounts: list[JsonObject] = [
        {"name": "config", "mountPath": "/etc/redis", "readOnly": True},
        {"name": "tls", "mountPath": "/etc/redis/tls", "readOnly": True},
        {"name": "credentials", "mountPath": "/etc/redis/auth", "readOnly": True},
        {"name": "tmp", "mountPath": "/tmp"},  # noqa: S108  # nosec B108
    ]
    volumes: list[JsonObject] = [
        {"name": "config", "configMap": {"name": REDIS_CONFIGMAP}},
        {"name": "tls", "secret": {"secretName": REDIS_TLS_SECRET, "defaultMode": 0o400}},
        {"name": "credentials", "secret": {"secretName": REDIS_SECRET, "defaultMode": 0o400}},
        {"name": "tmp", "emptyDir": {"sizeLimit": "128Mi"}},
    ]
    volume_claim_templates: list[JsonObject] = []
    if settings.storage_size_gib is not None:
        volume_mounts.append({"name": "data", "mountPath": "/data"})
        volume_claim_templates.append(
            {
                "metadata": {"name": "data"},
                "spec": {
                    "accessModes": ["ReadWriteOnce"],
                    "storageClassName": storage_class,
                    "resources": {"requests": {"storage": f"{settings.storage_size_gib}Gi"}},
                },
            }
        )

    statefulset_spec: JsonObject = {
        "replicas": 1,
        "serviceName": REDIS_SERVICE,
        "updateStrategy": {"type": "OnDelete"},
        "selector": {"matchLabels": labels},
        "template": {
            "metadata": {"labels": labels},
            "spec": {
                "serviceAccountName": REDIS_SA,
                "automountServiceAccountToken": False,
                "securityContext": _restricted_pod_security(REDIS_UID, REDIS_GID),
                "containers": [
                    {
                        "name": "redis",
                        "image": image,
                        "imagePullPolicy": "IfNotPresent",
                        "securityContext": _restricted_container_security(),
                        # Pass password via mounted 0400 include file, never via process argv.
                        "command": ["redis-server", "/etc/redis/redis.conf", "--include", "/etc/redis/auth/auth.conf"],
                        "ports": [{"name": "redis-tls", "containerPort": REDIS_TLS_PORT}],
                        "volumeMounts": volume_mounts,
                        "resources": {
                            "requests": {"cpu": "250m", "memory": f"{settings.max_memory_mib}Mi"},
                            "limits": {"cpu": "1", "memory": f"{settings.memory_limit_mib}Mi"},
                        },
                        "readinessProbe": {
                            "tcpSocket": {"port": REDIS_TLS_PORT},
                            "initialDelaySeconds": 5,
                            "periodSeconds": 10,
                            "failureThreshold": 3,
                        },
                        "livenessProbe": {
                            "tcpSocket": {"port": REDIS_TLS_PORT},
                            "initialDelaySeconds": 15,
                            "periodSeconds": 20,
                            "failureThreshold": 6,
                        },
                    }
                ],
                "volumes": volumes,
            },
        },
    }
    if volume_claim_templates:
        statefulset_spec["volumeClaimTemplates"] = volume_claim_templates

    return [
        _restricted_namespace(ns, "advisory-cache"),
        _service_account(ns, REDIS_SA),
        {
            "apiVersion": "v1",
            "kind": "ConfigMap",
            "metadata": {"name": REDIS_CONFIGMAP, "namespace": ns},
            "data": {"redis.conf": render_redis_conf(settings)},
        },
        {
            "apiVersion": "v1",
            "kind": "Service",
            "metadata": {"name": REDIS_SERVICE, "namespace": ns, "labels": labels},
            "spec": {
                "type": "ClusterIP",
                "selector": labels,
                "ports": [{"name": "redis-tls", "port": REDIS_TLS_PORT, "targetPort": REDIS_TLS_PORT}],
            },
        },
        _default_deny_network_policy(ns, "default-deny-all"),
        {
            "apiVersion": "networking.k8s.io/v1",
            "kind": "NetworkPolicy",
            "metadata": {"name": "redis-allow", "namespace": ns},
            "spec": {
                "podSelector": {"matchLabels": labels},
                "policyTypes": ["Ingress", "Egress"],
                "ingress": [
                    {
                        "from": ingress_clients,
                        "ports": [{"protocol": "TCP", "port": REDIS_TLS_PORT}],
                    }
                ],
                "egress": [_dns_egress_rule()],
            },
        },
        {
            "apiVersion": "apps/v1",
            "kind": "StatefulSet",
            "metadata": {"name": REDIS_APP, "namespace": ns, "labels": labels},
            "spec": statefulset_spec,
        },
    ]


def render_messaging_secrets(
    settings: MessagingSettings,
    creds: MessagingCredentials,
    *,
    ca_pem: str,
    rabbitmq_cert_pem: str,
    rabbitmq_key_pem: str,
    redis_cert_pem: str,
    redis_key_pem: str,
) -> list[JsonObject]:
    """Render in-memory Kubernetes Secrets for RabbitMQ/Redis credentials, definitions, ACLs, and TLS."""
    rmq_ns = settings.rabbitmq.namespace
    redis_ns = settings.redis.namespace
    definitions_json = json.dumps(render_rabbitmq_definitions(settings.rabbitmq, creds), sort_keys=True) + "\n"
    return [
        {
            "apiVersion": "v1",
            "kind": "Secret",
            "metadata": {"name": RABBITMQ_SECRET, "namespace": rmq_ns},
            "type": "Opaque",
            "stringData": {
                "erlang-cookie": creds.erlang_cookie,
                "definitions.json": definitions_json,
            },
        },
        {
            "apiVersion": "v1",
            "kind": "Secret",
            "metadata": {"name": RABBITMQ_TLS_SECRET, "namespace": rmq_ns},
            "type": "Opaque",
            "stringData": {
                "ca.crt": ca_pem,
                "tls.crt": rabbitmq_cert_pem,
                "tls.key": rabbitmq_key_pem,
            },
        },
        {
            "apiVersion": "v1",
            "kind": "Secret",
            "metadata": {"name": REDIS_SECRET, "namespace": redis_ns},
            "type": "Opaque",
            "stringData": {
                "auth.conf": f"requirepass {creds.redis_password}\n",
                "users.acl": render_redis_acl(creds.redis_password),
            },
        },
        {
            "apiVersion": "v1",
            "kind": "Secret",
            "metadata": {"name": REDIS_TLS_SECRET, "namespace": redis_ns},
            "type": "Opaque",
            "stringData": {
                "ca.crt": ca_pem,
                "tls.crt": redis_cert_pem,
                "tls.key": redis_key_pem,
            },
        },
    ]


def render_messaging_manifests(
    settings: MessagingSettings,
    *,
    rabbitmq_image: str,
    redis_image: str,
    storage_class: str,
    client_namespaces: tuple[str, ...] = ("shifter-platform",),
) -> list[JsonObject]:
    """Render both RabbitMQ and Redis restricted manifests for P06 installation."""
    return [
        *render_rabbitmq_manifests(
            settings.rabbitmq,
            image=rabbitmq_image,
            storage_class=storage_class,
            client_namespaces=client_namespaces,
        ),
        *render_redis_manifests(
            settings.redis,
            image=redis_image,
            storage_class=storage_class,
            client_namespaces=client_namespaces,
        ),
    ]
