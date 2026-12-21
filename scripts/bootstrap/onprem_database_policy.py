"""Fail-closed admission policies and default-deny NetworkPolicies for CloudNativePG."""

from __future__ import annotations

from installation.settings_onprem import DatabaseSettings

from onprem_database_duties import build_pg_hba_rules
from onprem_database_tls import (
    BACKUP_CREDENTIALS_SECRET_NAME,
    CA_BUNDLE_SECRET_NAME,
    CNPG_OPERATOR_NAMESPACE,
    DATABASE_CLUSTER_NAME,
    DATABASE_NAMESPACE,
    REPLICATION_TLS_SECRET_NAME,
    SERVER_TLS_SECRET_NAME,
)
from onprem_storage_manifests import BLOCK_STORAGE_CLASS
from onprem_types import JsonObject

DATABASE_OPERATOR_DUTIES: dict[str, tuple[str, str, str]] = {
    "cnpg-controller-manager": (CNPG_OPERATOR_NAMESPACE, "cnpg-manager", "replicaset-controller"),
}
DATABASE_WORKLOAD_DUTIES: dict[str, tuple[str, str, str]] = {
    "postgres-instance": (DATABASE_NAMESPACE, DATABASE_CLUSTER_NAME, "cnpg-operator"),
    "postgres-initdb": (DATABASE_NAMESPACE, DATABASE_CLUSTER_NAME, "job-controller"),
    "postgres-join": (DATABASE_NAMESPACE, DATABASE_CLUSTER_NAME, "job-controller"),
    "postgres-backup": (DATABASE_NAMESPACE, DATABASE_CLUSTER_NAME, "cnpg-operator"),
}

DATABASE_POD_POLICY_NAME = "dedicated-database-system-pods"
DATABASE_INPUT_POLICY_NAME = "dedicated-database-operator-inputs"
_ADMISSION_API_VERSION = "admissionregistration.k8s.io/v1"
RGW_CONSUMER_LABEL = "bigrae.io/rgw-consumer"


def _cel_string_list(values: list[str] | tuple[str, ...]) -> str:
    """Render a closed tuple of validated strings as a CEL list literal."""
    return "[" + ", ".join("'" + item.replace("\\", "\\\\").replace("'", "\\'") + "'" for item in values) + "]"


def build_database_input_policy(settings: DatabaseSettings, *, postgres_image: str) -> list[JsonObject]:
    """Build fail-closed CEL admission constraining Cluster, ScheduledBackup, and Backup CRs."""
    expected_bucket = settings.backup_bucket
    expected_hba_cel = _cel_string_list(build_pg_hba_rules(settings))
    policy: JsonObject = {
        "apiVersion": _ADMISSION_API_VERSION,
        "kind": "ValidatingAdmissionPolicy",
        "metadata": {"name": DATABASE_INPUT_POLICY_NAME},
        "spec": {
            "failurePolicy": "Fail",
            "matchConstraints": {
                "resourceRules": [
                    {
                        "apiGroups": ["postgresql.cnpg.io"],
                        "apiVersions": ["v1"],
                        "operations": ["CREATE", "UPDATE"],
                        "resources": [
                            "clusters",
                            "scheduledbackups",
                            "backups",
                            "databases",
                            "publications",
                            "subscriptions",
                        ],
                    },
                    {
                        "apiGroups": ["batch"],
                        "apiVersions": ["v1"],
                        "operations": ["CREATE", "UPDATE"],
                        "resources": ["jobs"],
                    },
                ]
            },
            "validations": [
                {
                    "expression": (
                        "object.kind != 'Cluster' || ("
                        "object.spec.instances == 3 && "
                        "(!has(object.spec.enableSuperuserAccess) || object.spec.enableSuperuserAccess == false) && "
                        f"has(object.spec.imageName) && object.spec.imageName == '{postgres_image}'"
                        ")"
                    ),
                    "message": "Cluster requires 3 instances, disabled superuser access, and the release image.",
                },
                {
                    "expression": (
                        "object.kind != 'Cluster' || ("
                        f"has(object.spec.storage) && object.spec.storage.storageClass == '{BLOCK_STORAGE_CLASS}' && "
                        f"has(object.spec.walStorage) && object.spec.walStorage.storageClass == '{BLOCK_STORAGE_CLASS}'"
                        ")"
                    ),
                    "message": f"Cluster data and WAL storage must use {BLOCK_STORAGE_CLASS}.",
                },
                {
                    "expression": (
                        "object.kind != 'Cluster' || ("
                        "has(object.spec.certificates) && "
                        f"object.spec.certificates.serverTLSSecret == '{SERVER_TLS_SECRET_NAME}' && "
                        f"object.spec.certificates.replicationTLSSecret == '{REPLICATION_TLS_SECRET_NAME}' && "
                        f"object.spec.certificates.serverCASecret == '{CA_BUNDLE_SECRET_NAME}' && "
                        f"object.spec.certificates.clientCASecret == '{CA_BUNDLE_SECRET_NAME}'"
                        ")"
                    ),
                    "message": "Cluster must reference the exact operator-provisioned TLS and CA secrets.",
                },
                {
                    "expression": (
                        "object.kind != 'Cluster' || ("
                        "has(object.spec.postgresql) && has(object.spec.postgresql.pg_hba) && "
                        f"object.spec.postgresql.pg_hba == {expected_hba_cel}"
                        ")"
                    ),
                    "message": "Cluster pg_hba must match the exact ordered TLS and SCRAM-SHA-256 contract.",
                },
                {
                    "expression": (
                        "object.kind != 'Cluster' || ("
                        "has(object.spec.postgresql) && has(object.spec.postgresql.parameters) && "
                        "object.spec.postgresql.parameters.ssl_min_protocol_version == 'TLSv1.3' && "
                        "object.spec.postgresql.parameters.password_encryption == 'scram-sha-256' && "
                        "(!has(object.spec.postgresql.parameters.log_statement) || "
                        "object.spec.postgresql.parameters.log_statement == 'none') && "
                        "(!has(object.spec.postgresql.parameters.log_parameter_max_length) || "
                        "object.spec.postgresql.parameters.log_parameter_max_length == '0') && "
                        "(!has(object.spec.postgresql.parameters.log_parameter_max_length_on_error) || "
                        "object.spec.postgresql.parameters.log_parameter_max_length_on_error == '0') && "
                        "(!has(object.spec.postgresql.parameters.log_min_duration_statement) || "
                        "object.spec.postgresql.parameters.log_min_duration_statement == '-1')"
                        ")"
                    ),
                    "message": "Cluster parameters must enforce TLSv1.3/SCRAM and block sensitive SQL logging.",
                },
                {
                    "expression": (
                        "object.kind != 'Cluster' || ("
                        "!has(object.spec.managed) && "
                        "!has(object.spec.externalClusters) && "
                        "!has(object.spec.plugins) && "
                        "!has(object.spec.env) && "
                        "!has(object.spec.envFrom) && "
                        "!has(object.spec.initContainers) && "
                        "!has(object.spec.volumes) && "
                        "!has(object.spec.projectedVolumeTemplate) && "
                        "(!has(object.spec.monitoring) || (!has(object.spec.monitoring.customQueriesSecret) && "
                        "(!has(object.spec.monitoring.customQueriesConfigMap) || "
                        "object.spec.monitoring.customQueriesConfigMap.all(q, "
                        "q.name == 'cnpg-default-monitoring')))) && "
                        "(!has(object.spec.bootstrap) || !has(object.spec.bootstrap.initdb) || ("
                        "!has(object.spec.bootstrap.initdb.postInitSQL) && "
                        "!has(object.spec.bootstrap.initdb.postInitApplicationSQL) && "
                        "!has(object.spec.bootstrap.initdb.postInitTemplateSQL) && "
                        "!has(object.spec.bootstrap.initdb.postInitSQLRefs) && "
                        "!has(object.spec.bootstrap.initdb.postInitApplicationSQLRefs) && "
                        "!has(object.spec.bootstrap.initdb.postInitTemplateSQLRefs)"
                        "))"
                        ")"
                    ),
                    "message": "Cluster cannot define managed roles, external clusters, plugins, or post-init SQL.",
                },
                {
                    "expression": (
                        "object.kind != 'Database' && object.kind != 'Publication' && object.kind != 'Subscription'"
                    ),
                    "message": "Unreviewed Database, Publication, and Subscription CRs are denied.",
                },
                {
                    "expression": (
                        "object.kind != 'Cluster' || ("
                        "!has(object.spec.minSyncReplicas) && "
                        "!has(object.spec.maxSyncReplicas) && "
                        "has(object.spec.postgresql) && has(object.spec.postgresql.synchronous) && "
                        f"object.spec.postgresql.synchronous.number >= {settings.synchronous_min}"
                        ")"
                    ),
                    "message": "Cluster synchronous replication minimum cannot drop below the declared setting.",
                },
                {
                    "expression": (
                        "object.kind != 'Cluster' || ("
                        "has(object.spec.backup) && has(object.spec.backup.barmanObjectStore) && "
                        "object.spec.backup.barmanObjectStore.destinationPath == "
                        f"'s3://{expected_bucket}/{settings.backup_prefix}' && "
                        "object.spec.backup.barmanObjectStore.endpointURL == "
                        "'https://rook-ceph-rgw-dedicated-store.rook-ceph.svc.cluster.local:8443' && "
                        "has(object.spec.backup.barmanObjectStore.endpointCA) && "
                        f"object.spec.backup.barmanObjectStore.endpointCA.name == '{CA_BUNDLE_SECRET_NAME}' && "
                        "object.spec.backup.barmanObjectStore.endpointCA.key == 'ca.crt' && "
                        "has(object.spec.backup.barmanObjectStore.s3Credentials) && "
                        "object.spec.backup.barmanObjectStore.s3Credentials.accessKeyId.name == "
                        f"'{BACKUP_CREDENTIALS_SECRET_NAME}' && "
                        "object.spec.backup.barmanObjectStore.s3Credentials.accessKeyId.key == 'ACCESS_KEY_ID' && "
                        "object.spec.backup.barmanObjectStore.s3Credentials.secretAccessKey.name == "
                        f"'{BACKUP_CREDENTIALS_SECRET_NAME}' && "
                        "object.spec.backup.barmanObjectStore.s3Credentials.secretAccessKey.key == 'SECRET_ACCESS_KEY'"
                        ")"
                    ),
                    "message": "Cluster backup must target the exact internal RGW endpoint, bucket, CA, and Secret.",
                },
                {
                    "expression": (
                        "(object.kind != 'ScheduledBackup' && object.kind != 'Backup') || ("
                        f"has(object.spec.cluster) && object.spec.cluster.name == '{DATABASE_CLUSTER_NAME}'"
                        ")"
                    ),
                    "message": "ScheduledBackup and Backup resources must target the declared Cluster.",
                },
                {
                    "expression": (
                        "object.kind != 'Job' || "
                        f"request.userInfo.username == 'system:serviceaccount:{CNPG_OPERATOR_NAMESPACE}:cnpg-manager'"
                    ),
                    "message": "Only the CloudNativePG operator may create or update Jobs in bigrae-database.",
                },
            ],
        },
    }
    binding: JsonObject = {
        "apiVersion": _ADMISSION_API_VERSION,
        "kind": "ValidatingAdmissionPolicyBinding",
        "metadata": {"name": f"{DATABASE_INPUT_POLICY_NAME}-binding"},
        "spec": {
            "policyName": DATABASE_INPUT_POLICY_NAME,
            "validationActions": ["Deny"],
            "matchResources": {
                "namespaceSelector": {"matchLabels": {"kubernetes.io/metadata.name": DATABASE_NAMESPACE}}
            },
        },
    }
    return [policy, binding]


def _container_policy_expr(field: str, allowed_images_cel: str) -> str:
    """Return a CEL predicate checking image allowlist, secret env denial, and restricted securityContext."""
    return (
        f"(!has(object.spec.{field}) || object.spec.{field}.all(c, "
        f"c.image in {allowed_images_cel} && "
        "!has(c.envFrom) && "
        "(!has(c.env) || c.env.all(e, !has(e.valueFrom) || !has(e.valueFrom.secretKeyRef))) && "
        "has(c.securityContext) && "
        "c.securityContext.allowPrivilegeEscalation == false && "
        "c.securityContext.runAsNonRoot == true && "
        "has(c.securityContext.capabilities) && "
        "c.securityContext.capabilities.drop.exists(d, d == 'ALL')"
        "))"
    )


def build_database_pod_policy(
    *,
    allowed_images: tuple[str, ...],
    operator_image: str | None = None,
) -> list[JsonObject]:
    """Build fail-closed CEL admission binding controller identity, ownerReferences, volumes, and containers."""
    allowed_cel = _cel_string_list(allowed_images)
    op_image = operator_image if operator_image is not None else allowed_images[0]
    allowed_db_secrets = _cel_string_list(
        (
            SERVER_TLS_SECRET_NAME,
            REPLICATION_TLS_SECRET_NAME,
            CA_BUNDLE_SECRET_NAME,
            BACKUP_CREDENTIALS_SECRET_NAME,
        )
    )
    policy: JsonObject = {
        "apiVersion": _ADMISSION_API_VERSION,
        "kind": "ValidatingAdmissionPolicy",
        "metadata": {"name": DATABASE_POD_POLICY_NAME},
        "spec": {
            "failurePolicy": "Fail",
            "matchConstraints": {
                "resourceRules": [
                    {
                        "apiGroups": [""],
                        "apiVersions": ["v1"],
                        "operations": ["CREATE", "UPDATE"],
                        "resources": ["pods", "pods/ephemeralcontainers"],
                    }
                ]
            },
            "validations": [
                {
                    "expression": (
                        "(!has(object.spec.hostNetwork) || !object.spec.hostNetwork) && "
                        "(!has(object.spec.hostPID) || !object.spec.hostPID) && "
                        "(!has(object.spec.hostIPC) || !object.spec.hostIPC)"
                    ),
                    "message": "Database and operator Pods cannot use hostNetwork, hostPID, or hostIPC.",
                },
                {
                    "expression": (
                        "!has(object.spec.volumes) || object.spec.volumes.all(v, "
                        "!has(v.hostPath) && "
                        "(!has(v.projected) || ("
                        "v.name.startsWith('kube-api-access-') && "
                        "has(v.projected.sources) && size(v.projected.sources) > 0 && "
                        "v.projected.sources.all(s, "
                        "(has(s.serviceAccountToken) && !has(s.configMap) && !has(s.secret) && !has(s.downwardAPI)) || "
                        "(has(s.downwardAPI) && !has(s.configMap) && !has(s.secret) && !has(s.serviceAccountToken)) || "
                        "(has(s.configMap) && s.configMap.name == 'kube-root-ca.crt' && "
                        "!has(s.secret) && !has(s.serviceAccountToken) && !has(s.downwardAPI))"
                        "))) && "
                        f"(!has(v.secret) || "
                        f"(object.metadata.namespace == '{CNPG_OPERATOR_NAMESPACE}' && "
                        "v.secret.secretName == 'cnpg-webhook-cert') || "
                        f"(object.metadata.namespace == '{DATABASE_NAMESPACE}' && "
                        f"v.secret.secretName in {allowed_db_secrets})))"
                    ),
                    "message": "Pods cannot mount hostPath, unapproved projected, or unapproved Secret volumes.",
                },
                {
                    "expression": (
                        f"(object.metadata.namespace == '{CNPG_OPERATOR_NAMESPACE}' && "
                        "request.userInfo.username == 'system:serviceaccount:kube-system:replicaset-controller' && "
                        "object.spec.serviceAccountName == 'cnpg-manager' && "
                        "size(object.spec.containers) == 1 && "
                        "object.spec.containers[0].name == 'manager' && "
                        f"object.spec.containers[0].image == '{op_image}' && "
                        "!has(object.spec.containers[0].command) && "
                        "(!has(object.spec.containers[0].terminationMessagePath) || "
                        "object.spec.containers[0].terminationMessagePath == '/dev/termination-log') && "
                        "(!has(object.spec.initContainers) || size(object.spec.initContainers) == 0) && "
                        "(!has(object.spec.volumes) || object.spec.volumes.all(v, !has(v.configMap))) && "
                        "has(object.metadata.ownerReferences) && object.metadata.ownerReferences.exists(o, "
                        "o.apiVersion == 'apps/v1' && o.kind == 'ReplicaSet' && o.controller == true && "
                        "o.name.startsWith('cloudnative-pg-controller-manager-'))) || "
                        f"(object.metadata.namespace == '{DATABASE_NAMESPACE}' && "
                        "request.userInfo.username == "
                        f"'system:serviceaccount:{CNPG_OPERATOR_NAMESPACE}:cnpg-manager' && "
                        f"object.spec.serviceAccountName == '{DATABASE_CLUSTER_NAME}' && "
                        "has(object.metadata.ownerReferences) && object.metadata.ownerReferences.exists(o, "
                        "o.apiVersion == 'postgresql.cnpg.io/v1' && o.kind == 'Cluster' && "
                        f"o.name == '{DATABASE_CLUSTER_NAME}' && o.controller == true)) || "
                        f"(object.metadata.namespace == '{DATABASE_NAMESPACE}' && "
                        "request.userInfo.username == 'system:serviceaccount:kube-system:job-controller' && "
                        f"object.spec.serviceAccountName == '{DATABASE_CLUSTER_NAME}' && "
                        f"has(object.metadata.labels) && "
                        f"object.metadata.labels['cnpg.io/cluster'] == '{DATABASE_CLUSTER_NAME}' && "
                        "object.metadata.labels['cnpg.io/jobRole'] in ['initdb', 'join'] && "
                        "has(object.metadata.ownerReferences) && object.metadata.ownerReferences.exists(o, "
                        "o.apiVersion == 'batch/v1' && o.kind == 'Job' && o.controller == true) && "
                        "(!has(object.spec.volumes) || object.spec.volumes.all(v, "
                        f"!has(v.secret) || v.secret.secretName != '{BACKUP_CREDENTIALS_SECRET_NAME}')))"
                    ),
                    "message": "Pods must match the owning controller, ownerReference, and service account.",
                },
                {
                    "expression": _container_policy_expr("containers", allowed_cel),
                    "message": "Database containers require release-pinned images and restricted securityContext.",
                },
                {
                    "expression": _container_policy_expr("initContainers", allowed_cel),
                    "message": "Database initContainers require release-pinned images and restricted securityContext.",
                },
                {
                    "expression": "!has(object.spec.ephemeralContainers) || size(object.spec.ephemeralContainers) == 0",
                    "message": "Ephemeral debug containers are prohibited in database and operator namespaces.",
                },
            ],
        },
    }
    binding: JsonObject = {
        "apiVersion": _ADMISSION_API_VERSION,
        "kind": "ValidatingAdmissionPolicyBinding",
        "metadata": {"name": f"{DATABASE_POD_POLICY_NAME}-binding"},
        "spec": {
            "policyName": DATABASE_POD_POLICY_NAME,
            "validationActions": ["Deny"],
            "matchResources": {
                "namespaceSelector": {
                    "matchExpressions": [
                        {
                            "key": "kubernetes.io/metadata.name",
                            "operator": "In",
                            "values": [CNPG_OPERATOR_NAMESPACE, DATABASE_NAMESPACE],
                        }
                    ]
                }
            },
        },
    }
    return [policy, binding]


def build_database_network_policies() -> list[JsonObject]:
    """Build default-deny plus explicit operator, client, kube-apiserver, and RGW NetworkPolicies."""
    default_deny_and_dns: list[JsonObject] = [
        {
            "apiVersion": "networking.k8s.io/v1",
            "kind": "NetworkPolicy",
            "metadata": {"name": "foundation-default-deny", "namespace": namespace},
            "spec": {"podSelector": {}, "policyTypes": ["Ingress", "Egress"]},
        }
        for namespace in (CNPG_OPERATOR_NAMESPACE, DATABASE_NAMESPACE)
    ] + [
        {
            "apiVersion": "networking.k8s.io/v1",
            "kind": "NetworkPolicy",
            "metadata": {"name": "allow-dns-egress", "namespace": namespace},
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
        }
        for namespace in (CNPG_OPERATOR_NAMESPACE, DATABASE_NAMESPACE)
    ]
    apiserver_cilium: list[JsonObject] = [
        {
            "apiVersion": "cilium.io/v2",
            "kind": "CiliumNetworkPolicy",
            "metadata": {"name": "allow-kube-apiserver-egress", "namespace": namespace},
            "spec": {
                "endpointSelector": {},
                "egress": [{"toEntities": ["kube-apiserver"]}],
            },
        }
        for namespace in (CNPG_OPERATOR_NAMESPACE, DATABASE_NAMESPACE)
    ]
    operator_webhook_ingress: JsonObject = {
        "apiVersion": "cilium.io/v2",
        "kind": "CiliumNetworkPolicy",
        "metadata": {"name": "allow-kube-apiserver-webhook-ingress", "namespace": CNPG_OPERATOR_NAMESPACE},
        "spec": {
            "endpointSelector": {},
            "ingress": [
                {
                    "fromEntities": ["kube-apiserver"],
                    "toPorts": [{"ports": [{"port": "9443", "protocol": "TCP"}]}],
                }
            ],
        },
    }
    operator_egress: JsonObject = {
        "apiVersion": "networking.k8s.io/v1",
        "kind": "NetworkPolicy",
        "metadata": {"name": "allow-cnpg-operator-to-instances", "namespace": CNPG_OPERATOR_NAMESPACE},
        "spec": {
            "podSelector": {},
            "policyTypes": ["Egress"],
            "egress": [
                {
                    "to": [{"namespaceSelector": {"matchLabels": {"kubernetes.io/metadata.name": DATABASE_NAMESPACE}}}],
                    "ports": [{"protocol": "TCP", "port": 8000}],
                }
            ],
        },
    }
    db_policy: JsonObject = {
        "apiVersion": "networking.k8s.io/v1",
        "kind": "NetworkPolicy",
        "metadata": {"name": "allow-postgres-replication-and-clients", "namespace": DATABASE_NAMESPACE},
        "spec": {
            "podSelector": {"matchLabels": {"cnpg.io/cluster": DATABASE_CLUSTER_NAME}},
            "policyTypes": ["Ingress", "Egress"],
            "ingress": [
                {
                    "from": [{"podSelector": {"matchLabels": {"cnpg.io/cluster": DATABASE_CLUSTER_NAME}}}],
                    "ports": [
                        {"protocol": "TCP", "port": 5432},
                        {"protocol": "TCP", "port": 8000},
                        {"protocol": "TCP", "port": 9187},
                    ],
                },
                {
                    "from": [
                        {"namespaceSelector": {"matchLabels": {"kubernetes.io/metadata.name": CNPG_OPERATOR_NAMESPACE}}}
                    ],
                    "ports": [{"protocol": "TCP", "port": 8000}],
                },
                {
                    "from": [{"namespaceSelector": {"matchLabels": {"bigrae.io/db-client": "true"}}}],
                    "ports": [{"protocol": "TCP", "port": 5432}],
                },
            ],
            "egress": [
                {
                    "to": [{"podSelector": {"matchLabels": {"cnpg.io/cluster": DATABASE_CLUSTER_NAME}}}],
                    "ports": [
                        {"protocol": "TCP", "port": 5432},
                        {"protocol": "TCP", "port": 8000},
                    ],
                },
                {
                    "to": [{"namespaceSelector": {"matchLabels": {"kubernetes.io/metadata.name": "rook-ceph"}}}],
                    "ports": [{"protocol": "TCP", "port": 8443}],
                },
            ],
        },
    }
    return [*default_deny_and_dns, *apiserver_cilium, operator_webhook_ingress, operator_egress, db_policy]
