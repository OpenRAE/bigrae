"""Restricted Keycloak workload, admission, network rules, and the cluster deployment lease."""

from __future__ import annotations

import base64
import json
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime

from installation.settings_onprem import KEYCLOAK_NAMESPACE, OnpremSettings

from gcp_inputs import DeploymentInputError
from onprem_access import HostAccess
from onprem_database_tls import DATABASE_CLUSTER_NAME, DATABASE_NAMESPACE, READ_WRITE_SERVICE
from onprem_kube import default_deny, namespace
from onprem_types import JsonObject

SERVER_NAME = "keycloak"
MIGRATION_LABEL = "keycloak-migration"
HTTPS_PORT = 8443
MANAGEMENT_PORT = 9000
PEER_PORTS = (7800, 57800)
OWNER_LABEL = "bigrae.io/installation-id"
CLIENT_NAMESPACE_LABEL = "bigrae.io/identity-client"
DATABASE_CLIENT_LABEL = "bigrae.io/db-client"
SERVER_TLS_SECRET = "keycloak-server-tls"  # nosec B105 # noqa: S105
DATABASE_CA_SECRET = "keycloak-database-ca"  # nosec B105 # noqa: S105
RUNTIME_DATABASE_SECRET = "keycloak-runtime-database"  # nosec B105 # noqa: S105
MIGRATION_SECRET = "keycloak-migration"  # nosec B105 # noqa: S105
_APP_LABEL = "app.kubernetes.io/name"
_NS_LABEL = "kubernetes.io/metadata.name"
DATA_MOUNT = "/opt/keycloak/data"
_TLS_MOUNT = "/etc/keycloak/tls"
_CA_MOUNT = "/etc/keycloak/database-ca"
# A mount point in the container for an emptyDir that only one Pod can use, not a shared directory.
_TMP_MOUNT = "/tmp"  # noqa: S108  # nosec B108  # NOSONAR
_POD_POLICY = "dedicated-identity-pods"
_ADMISSION_VERSION = "admissionregistration.k8s.io/v1"


def database_url(host: str, database: str) -> str:
    """Return the JDBC URL that verifies the server name against the mounted CA."""
    return f"jdbc:postgresql://{host}:5432/{database}?sslmode=verify-full&sslrootcert={_CA_MOUNT}/ca.crt"


def server_environment(*, base_url: str, jdbc_url: str, login: str) -> dict[str, str]:
    """Return the fixed runtime options without any credential."""
    return {
        "KC_DB_URL": jdbc_url,
        "KC_DB_USERNAME": login,
        "KC_DB_POOL_MAX_SIZE": "20",
        "KC_HOSTNAME": base_url,
        "KC_HOSTNAME_BACKCHANNEL_DYNAMIC": "false",
        "KC_HTTP_ENABLED": "false",
        "KC_HTTPS_PORT": str(HTTPS_PORT),
        "KC_HTTPS_CERTIFICATE_FILE": f"{_TLS_MOUNT}/tls.crt",
        "KC_HTTPS_CERTIFICATE_KEY_FILE": f"{_TLS_MOUNT}/tls.key",
        "KC_HTTP_MAX_QUEUED_REQUESTS": "1000",
    }


def runtime_environment(*, base_url: str, jdbc_url: str, login: str) -> dict[str, str]:
    """Add schema validation, because the runtime login cannot change the schema."""
    return {
        **server_environment(base_url=base_url, jdbc_url=jdbc_url, login=login),
        "KC_SPI_CONNECTIONS_JPA__QUARKUS__MIGRATION_STRATEGY": "validate",
    }


def bootstrap_arguments(client_id: str) -> list[str]:
    """Return the native recovery command that also applies the pinned schema."""
    return [
        "bootstrap-admin",
        "service",
        "--optimized",
        "--client-id",
        client_id,
        "--client-secret:env=BOOTSTRAP_CLIENT_SECRET",
    ]


def _secret(name: str, installation_id: str, values: dict[str, str], kind: str = "Opaque") -> JsonObject:
    """Render one Secret for an apply request on stdin."""
    return {
        "apiVersion": "v1",
        "kind": "Secret",
        "type": kind,
        "metadata": {"name": name, "namespace": KEYCLOAK_NAMESPACE, "labels": {OWNER_LABEL: installation_id}},
        "data": {key: base64.b64encode(value.encode()).decode() for key, value in values.items()},
    }


def server_secrets(
    installation_id: str, *, ca_pem: str, certificate_pem: str, key_pem: str, runtime_password: str
) -> list[JsonObject]:
    """Render the server certificate, database trust, and runtime credential."""
    tls = {"tls.crt": certificate_pem, "tls.key": key_pem}
    return [
        _secret(SERVER_TLS_SECRET, installation_id, tls, "kubernetes.io/tls"),
        _secret(DATABASE_CA_SECRET, installation_id, {"ca.crt": ca_pem}),
        _secret(RUNTIME_DATABASE_SECRET, installation_id, {"password": runtime_password}),
    ]


def migration_secret(installation_id: str, *, password: str, client_secret: str) -> JsonObject:
    """Render the credentials that exist only while one migration Job runs."""
    return _secret(MIGRATION_SECRET, installation_id, {"password": password, "client-secret": client_secret})


def identity_namespace(installation_id: str) -> JsonObject:
    """Render the restricted namespace with its owner and database client labels."""
    value = namespace(KEYCLOAK_NAMESPACE)
    value["metadata"]["labels"] |= {OWNER_LABEL: installation_id, DATABASE_CLIENT_LABEL: "true"}
    return value


def _secret_variable(name: str, secret: str, key: str) -> JsonObject:
    """Render one environment variable that reads a Secret key."""
    return {"name": name, "valueFrom": {"secretKeyRef": {"name": secret, "key": key}}}


def _pod_spec(image: str, account: str, arguments: list[str], environment: list[JsonObject]) -> JsonObject:
    """Render the common restricted Pod for the server and its migration."""
    return {
        "serviceAccountName": account,
        "automountServiceAccountToken": False,
        "enableServiceLinks": False,
        "securityContext": {
            "runAsNonRoot": True,
            "runAsUser": 1000,
            "runAsGroup": 1000,
            "fsGroup": 1000,
            "seccompProfile": {"type": "RuntimeDefault"},
        },
        "containers": [
            {
                "name": SERVER_NAME,
                "image": image,
                "imagePullPolicy": "Never",
                "args": arguments,
                "env": environment,
                "securityContext": {
                    "allowPrivilegeEscalation": False,
                    "readOnlyRootFilesystem": True,
                    "runAsNonRoot": True,
                    "capabilities": {"drop": ["ALL"]},
                },
                "resources": {
                    "requests": {"cpu": "500m", "memory": "1Gi"},
                    "limits": {"cpu": "2", "memory": "2Gi"},
                },
                "volumeMounts": [
                    {"name": "tls", "mountPath": _TLS_MOUNT, "readOnly": True},
                    {"name": "database-ca", "mountPath": _CA_MOUNT, "readOnly": True},
                    {"name": "tmp", "mountPath": _TMP_MOUNT},
                    # The transaction manager needs a writable object store under a read-only root.
                    {"name": "data", "mountPath": DATA_MOUNT},
                ],
            }
        ],
        "volumes": [
            {"name": "tls", "secret": {"secretName": SERVER_TLS_SECRET, "defaultMode": 0o440}},
            {"name": "database-ca", "secret": {"secretName": DATABASE_CA_SECRET, "defaultMode": 0o444}},
            {"name": "tmp", "emptyDir": {"sizeLimit": "256Mi"}},
            {"name": "data", "emptyDir": {"sizeLimit": "256Mi"}},
        ],
    }


def _binding(settings: OnpremSettings, duty: str) -> tuple[str, str]:
    """Return the login and service account of one declared identity database duty."""
    if settings.database is None:
        raise DeploymentInputError("identity installation requires database settings")
    found = next(item for item in settings.database.workload_bindings if item.duty == duty)
    return found.login, found.service_account


def _public_url(settings: OnpremSettings) -> str:
    """Return the public HTTPS origin of the identity service."""
    if settings.identity is None:
        raise DeploymentInputError("identity installation requires explicit identity settings")
    return f"https://{settings.identity.public_hostname}"


def _jdbc(settings: OnpremSettings) -> str:
    """Return the verified TLS address of the identity database."""
    if settings.database is None:
        raise DeploymentInputError("identity installation requires database settings")
    host = f"{READ_WRITE_SERVICE}.{DATABASE_NAMESPACE}.svc.cluster.local"
    return database_url(host, settings.database.identity_database)


def server_objects(settings: OnpremSettings, installation_id: str, image: str) -> list[JsonObject]:
    """Render the server Deployment, Service, and disruption limit."""
    if settings.identity is None:
        raise DeploymentInputError("identity installation requires explicit identity settings")
    login, account = _binding(settings, "keycloak_runtime")
    environment = runtime_environment(base_url=_public_url(settings), jdbc_url=_jdbc(settings), login=login)
    selector = {_APP_LABEL: SERVER_NAME}
    labels = {**selector, OWNER_LABEL: installation_id}
    metadata = {"name": SERVER_NAME, "namespace": KEYCLOAK_NAMESPACE, "labels": labels}
    spec = _pod_spec(
        image,
        account,
        ["start", "--optimized"],
        [
            *({"name": key, "value": value} for key, value in environment.items()),
            _secret_variable("KC_DB_PASSWORD", RUNTIME_DATABASE_SECRET, "password"),
        ],
    )

    def probe(path: str, failures: int) -> JsonObject:
        """Render one HTTPS probe of the private management port."""
        target = {"path": path, "port": MANAGEMENT_PORT, "scheme": "HTTPS"}
        return {"httpGet": target, "periodSeconds": 5, "timeoutSeconds": 5, "failureThreshold": failures}

    spec["containers"][0] |= {
        "ports": [{"name": "https", "containerPort": HTTPS_PORT}],
        "startupProbe": probe("/health/started", 60),
        "readinessProbe": probe("/health/ready", 3),
        "livenessProbe": probe("/health/live", 6),
    }
    spec["affinity"] = {
        "podAntiAffinity": {
            "requiredDuringSchedulingIgnoredDuringExecution": [
                {"labelSelector": {"matchLabels": selector}, "topologyKey": "kubernetes.io/hostname"}
            ]
        }
    }
    return [
        {
            "apiVersion": "v1",
            "kind": "Service",
            "metadata": metadata,
            "spec": {"selector": selector, "ports": [{"name": "https", "port": 443, "targetPort": HTTPS_PORT}]},
        },
        {
            "apiVersion": "policy/v1",
            "kind": "PodDisruptionBudget",
            "metadata": metadata,
            "spec": {"maxUnavailable": 1, "selector": {"matchLabels": selector}},
        },
        {
            "apiVersion": "apps/v1",
            "kind": "Deployment",
            "metadata": metadata,
            "spec": {
                "replicas": settings.identity.replicas,
                "revisionHistoryLimit": 2,
                "selector": {"matchLabels": selector},
                "strategy": {"type": "RollingUpdate", "rollingUpdate": {"maxSurge": 0, "maxUnavailable": 1}},
                "template": {"metadata": {"labels": labels}, "spec": spec},
            },
        },
    ]


def migration_job(settings: OnpremSettings, installation_id: str, image: str, client_id: str) -> JsonObject:
    """Render one bounded Job for the schema and this run's temporary administrator."""
    login, account = _binding(settings, "keycloak_migrator")
    environment = server_environment(base_url=_public_url(settings), jdbc_url=_jdbc(settings), login=login)
    spec = _pod_spec(
        image,
        account,
        bootstrap_arguments(client_id),
        [
            *({"name": key, "value": value} for key, value in environment.items()),
            _secret_variable("KC_DB_PASSWORD", MIGRATION_SECRET, "password"),
            _secret_variable("BOOTSTRAP_CLIENT_SECRET", MIGRATION_SECRET, "client-secret"),
        ],
    )
    labels = {_APP_LABEL: MIGRATION_LABEL, OWNER_LABEL: installation_id}
    return {
        "apiVersion": "batch/v1",
        "kind": "Job",
        "metadata": {"name": client_id, "namespace": KEYCLOAK_NAMESPACE, "labels": labels},
        "spec": {
            "backoffLimit": 1,
            "activeDeadlineSeconds": 600,
            "template": {"metadata": {"labels": labels}, "spec": {**spec, "restartPolicy": "Never"}},
        },
    }


def _network_policy(name: str, selector: JsonObject, **rules: list[JsonObject]) -> JsonObject:
    """Render one NetworkPolicy in the identity namespace."""
    return {
        "apiVersion": "networking.k8s.io/v1",
        "kind": "NetworkPolicy",
        "metadata": {"name": name, "namespace": KEYCLOAK_NAMESPACE},
        "spec": {"podSelector": selector, "policyTypes": [key.capitalize() for key in rules], **rules},
    }


def network_policies() -> list[JsonObject]:
    """Permit only DNS, the primary database, server peers, and labelled client namespaces."""
    server = {"matchLabels": {_APP_LABEL: SERVER_NAME}}
    peers = [{"protocol": "TCP", "port": port} for port in PEER_PORTS]
    database = {
        "namespaceSelector": {"matchLabels": {_NS_LABEL: DATABASE_NAMESPACE}},
        "podSelector": {"matchLabels": {"cnpg.io/cluster": DATABASE_CLUSTER_NAME}},
    }
    dns = {"namespaceSelector": {"matchLabels": {_NS_LABEL: "kube-system"}}}
    clients = {"namespaceSelector": {"matchLabels": {CLIENT_NAMESPACE_LABEL: "true"}}}
    return [
        default_deny(KEYCLOAK_NAMESPACE),
        _network_policy(
            "allow-dns-and-database",
            {},
            egress=[
                {"to": [dns], "ports": [{"protocol": "UDP", "port": 53}, {"protocol": "TCP", "port": 53}]},
                {"to": [database], "ports": [{"protocol": "TCP", "port": 5432}]},
            ],
        ),
        _network_policy(
            "allow-server-peers-and-clients",
            server,
            ingress=[
                {"from": [{"podSelector": server}], "ports": peers},
                {"from": [clients], "ports": [{"protocol": "TCP", "port": HTTPS_PORT}]},
            ],
            egress=[{"to": [{"podSelector": server}], "ports": peers}],
        ),
    ]


def pod_policy(settings: OnpremSettings, image: str) -> list[JsonObject]:
    """Admit only the two declared duties with the release image and restricted settings."""
    _, runtime = _binding(settings, "keycloak_runtime")
    _, migrator = _binding(settings, "keycloak_migrator")
    controller = "request.userInfo.username == 'system:serviceaccount:kube-system:{}-controller'"
    container = "object.spec.containers[0]"
    secrets = f"['{SERVER_TLS_SECRET}', '{DATABASE_CA_SECRET}']"
    # A finalizer update on a Pod of the previous release must not block its deletion.
    unchanged = "(request.operation == 'UPDATE' && object.spec == oldObject.spec)"
    rules = [
        (
            f"({controller.format('replicaset')} && object.spec.serviceAccountName == '{runtime}' && "
            f"object.metadata.labels['{_APP_LABEL}'] == '{SERVER_NAME}' && "
            f"{container}.args == ['start', '--optimized']) || "
            f"({controller.format('job')} && object.spec.serviceAccountName == '{migrator}' && "
            f"object.metadata.labels['{_APP_LABEL}'] == '{MIGRATION_LABEL}' && "
            f"{container}.args[0] == 'bootstrap-admin')",
            "Identity Pods must match their controller, service account, and fixed command.",
        ),
        (
            "size(object.spec.containers) == 1 && "
            "(!has(object.spec.initContainers) || size(object.spec.initContainers) == 0) && "
            "(!has(object.spec.ephemeralContainers) || size(object.spec.ephemeralContainers) == 0) && "
            f"{container}.image == '{image}' && !has({container}.command) && !has({container}.envFrom) && "
            f"{container}.env.all(e, !has(e.valueFrom) || (has(e.valueFrom.secretKeyRef) && "
            f"((object.spec.serviceAccountName == '{runtime}' && "
            f"e.valueFrom.secretKeyRef.name == '{RUNTIME_DATABASE_SECRET}') || "
            f"(object.spec.serviceAccountName == '{migrator}' && "
            f"e.valueFrom.secretKeyRef.name == '{MIGRATION_SECRET}'))))",
            "Identity Pods must run one release container with only the credential of their duty.",
        ),
        (
            f"has({container}.securityContext) && {container}.securityContext.readOnlyRootFilesystem == true && "
            f"{container}.securityContext.allowPrivilegeEscalation == false && "
            f"{container}.securityContext.runAsNonRoot == true && "
            f"{container}.securityContext.capabilities.drop == ['ALL'] && "
            f"!has({container}.securityContext.capabilities.add) && "
            "object.spec.automountServiceAccountToken == false && "
            "(!has(object.spec.hostNetwork) || !object.spec.hostNetwork) && "
            "(!has(object.spec.hostPID) || !object.spec.hostPID) && "
            "(!has(object.spec.hostIPC) || !object.spec.hostIPC) && "
            "object.spec.volumes.all(v, has(v.emptyDir) || "
            f"(has(v.secret) && v.secret.secretName in {secrets}))",
            "Identity Pods must keep the restricted security settings and approved volumes.",
        ),
    ]
    return [
        {
            "apiVersion": _ADMISSION_VERSION,
            "kind": "ValidatingAdmissionPolicy",
            "metadata": {"name": _POD_POLICY},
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
                    {"expression": f"{unchanged} || ({expression})", "message": message, "reason": "Forbidden"}
                    for expression, message in rules
                ],
            },
        },
        {
            "apiVersion": _ADMISSION_VERSION,
            "kind": "ValidatingAdmissionPolicyBinding",
            "metadata": {"name": f"{_POD_POLICY}-binding"},
            "spec": {
                "policyName": _POD_POLICY,
                "validationActions": ["Deny"],
                "matchResources": {"namespaceSelector": {"matchLabels": {_NS_LABEL: KEYCLOAK_NAMESPACE}}},
            },
        },
    ]


def service_accounts(settings: OnpremSettings) -> list[JsonObject]:
    """Render both declared accounts without API tokens."""
    return [
        {
            "apiVersion": "v1",
            "kind": "ServiceAccount",
            "metadata": {"name": _binding(settings, duty)[1], "namespace": KEYCLOAK_NAMESPACE},
            "automountServiceAccountToken": False,
        }
        for duty in ("keycloak_runtime", "keycloak_migrator")
    ]


def owned_namespace(access: HostAccess, installation_id: str) -> None:
    """Create the namespace once, and refuse one that another installation owns."""
    found = access.kubectl("get", "namespace", KEYCLOAK_NAMESPACE, "--ignore-not-found", "-o", "json").stdout.strip()
    document = json.dumps(identity_namespace(installation_id))
    if not found:
        access.kubectl("create", "-f", "-", input_text=document)
        return
    labels = json.loads(found).get("metadata", {}).get("labels", {})
    if labels.get(OWNER_LABEL) != installation_id:
        raise DeploymentInputError("the identity namespace belongs to another installation")
    access.kubectl("apply", "--server-side", "-f", "-", input_text=document)


def _now() -> str:
    """Return the current time in the Kubernetes microsecond format."""
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


@dataclass
class DeploymentLease:
    """One Kubernetes Lease; the resource version makes each renewal exclusive."""

    access: HostAccess
    holder: str
    duration_seconds: int = 300
    clock: Callable[[], float] = time.monotonic
    sleep: Callable[[float], None] = time.sleep
    value: JsonObject = field(default_factory=dict)

    def _read(self) -> JsonObject | None:
        result = self.access.kubectl(
            "get", "lease", SERVER_NAME, "-n", KEYCLOAK_NAMESPACE, "--ignore-not-found", "-o", "json"
        )
        return json.loads(result.stdout) if result.stdout.strip() else None

    def _write(self, verb: str, metadata: JsonObject, holder: str) -> None:
        document = {
            "apiVersion": "coordination.k8s.io/v1",
            "kind": "Lease",
            "metadata": {"name": SERVER_NAME, "namespace": KEYCLOAK_NAMESPACE, **metadata},
            "spec": {"holderIdentity": holder, "leaseDurationSeconds": self.duration_seconds, "renewTime": _now()},
        }
        result = self.access.kubectl(verb, "-f", "-", "-o", "json", input_text=json.dumps(document), check=False)
        if result.returncode != 0:
            raise DeploymentInputError("the identity deployment lease changed; another operation is active")
        self.value = json.loads(result.stdout)

    def _replace(self, current: JsonObject, holder: str) -> None:
        self._write("replace", {"resourceVersion": current["metadata"]["resourceVersion"]}, holder)

    def acquire(self) -> None:
        """Take a free lease, or one that stayed unchanged for its complete duration."""
        current = self._read()
        if current is None:
            self._write("create", {}, self.holder)
            return
        if current["spec"].get("holderIdentity"):
            # Local elapsed time avoids a comparison between two unsynchronized clocks.
            deadline = self.clock() + float(current["spec"].get("leaseDurationSeconds", self.duration_seconds))
            while self.clock() < deadline:
                self.sleep(10)
                observed = self._read()
                if observed is None or not observed["spec"].get("holderIdentity"):
                    current = observed
                    break
                if observed["metadata"]["resourceVersion"] != current["metadata"]["resourceVersion"]:
                    raise DeploymentInputError("another identity operation holds the deployment lease")
        # The write names the last checked version, so a later change by another operator makes it fail.
        if current is None:
            self._write("create", {}, self.holder)
        else:
            self._replace(current, self.holder)

    def renew(self) -> None:
        """Compare holder and version, then extend the lease before one change."""
        if self.value.get("spec", {}).get("holderIdentity") != self.holder:
            raise DeploymentInputError("this operation does not hold the identity deployment lease")
        self._replace(self.value, self.holder)

    def release(self) -> None:
        """Give up a held lease so that the next run starts without a delay."""
        if self.value.get("spec", {}).get("holderIdentity") == self.holder:
            self._replace(self.value, "")
