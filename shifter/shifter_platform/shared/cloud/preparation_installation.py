"""Operator-rendered preparation add-on for an existing GKE tenant.

Rendering grants no authority. Installation verification must read back these
resources and the separately provisioned cloud IAM before activating a grant.
Private adapter/image changes are runtime installations, not platform releases.
"""

from typing import Any

from shared.cloud.preparation_installation_spec import SECRET_ENV, PreparationInstallation, _resource
from shared.cloud.preparation_policy import preparation_policy

_NAMESPACE_LABEL = "kubernetes.io/metadata.name"

CONTROLLER = "preparation-controller"


def render_preparation_installation(configuration: PreparationInstallation) -> list[dict[str, Any]]:
    """Render a closed post-setup add-on; no platform or provisioner authority is widened."""
    grant = configuration.grant
    controller = configuration.controller_name
    namespace = _resource("Namespace", grant.namespace)
    namespace["metadata"]["labels"].update(
        {
            _NAMESPACE_LABEL: grant.namespace,
            "pod-security.kubernetes.io/enforce": "restricted",
            "pod-security.kubernetes.io/enforce-version": "v1.31",
        }
    )
    resources = [namespace]
    for role in ("builder", "verifier", "cleanup", "controller"):
        name = controller if role == "controller" else getattr(grant, role + "_service_account")
        scope = configuration.platform_namespace if role == "controller" else grant.namespace
        account = _resource("ServiceAccount", name, scope, automountServiceAccountToken=False)
        account["metadata"]["annotations"] = {"iam.gke.io/gcp-service-account": configuration.service_accounts[role]}
        resources.append(account)
    resources.extend(
        [
            _resource(
                "ConfigMap",
                "preparation-installation",
                grant.namespace,
                data={
                    "installation.json": configuration.model_dump_json(),
                    "installation_digest": configuration.digest,
                    "grant_digest": grant.digest,
                },
            ),
            _resource(
                "Role",
                CONTROLLER,
                grant.namespace,
                api="rbac.authorization.k8s.io/v1",
                rules=[
                    {
                        "apiGroups": ["batch"],
                        "resources": ["jobs"],
                        "verbs": ["create", "get", "list", "watch", "delete"],
                    },
                    {"apiGroups": ["batch"], "resources": ["jobs/status"], "verbs": ["get"]},
                    {"apiGroups": [""], "resources": ["pods"], "verbs": ["get", "list", "watch", "delete"]},
                    {"apiGroups": [""], "resources": ["secrets"], "verbs": ["create", "get", "patch", "delete"]},
                ],
            ),
            _resource(
                "RoleBinding",
                CONTROLLER,
                grant.namespace,
                api="rbac.authorization.k8s.io/v1",
                roleRef={"apiGroup": "rbac.authorization.k8s.io", "kind": "Role", "name": CONTROLLER},
                subjects=[
                    {"kind": "ServiceAccount", "name": controller, "namespace": configuration.platform_namespace}
                ],
            ),
            _resource(
                "ResourceQuota",
                "preparation-budget",
                grant.namespace,
                spec={
                    "hard": {
                        "pods": str(2 * grant.max_concurrent_operations),
                        "count/jobs.batch": str(2 * grant.max_concurrent_operations),
                        "requests.cpu": str(2 * grant.max_concurrent_operations),
                        "requests.memory": f"{grant.max_concurrent_operations}Gi",
                        "limits.cpu": str(2 * grant.max_concurrent_operations),
                        "limits.memory": f"{grant.max_concurrent_operations}Gi",
                    }
                },
            ),
            preparation_policy(configuration),
            _resource(
                "ValidatingAdmissionPolicyBinding",
                grant.namespace,
                api="admissionregistration.k8s.io/v1",
                spec={
                    "policyName": grant.namespace,
                    "validationActions": ["Deny"],
                    "matchResources": {"namespaceSelector": {"matchLabels": {_NAMESPACE_LABEL: grant.namespace}}},
                },
            ),
            _controller(configuration),
        ]
    )
    resources.extend(_network_policies(configuration))
    return resources


def _controller(configuration: PreparationInstallation) -> dict[str, Any]:
    """Handle controller."""
    labels = {
        "app.kubernetes.io/part-of": "shifter",
        "app.kubernetes.io/component": CONTROLLER,
        "shifter.io/preparation-scope": configuration.grant.scope_digest[-12:],
    }
    security = {
        "runAsNonRoot": True,
        "runAsUser": 10001,
        "runAsGroup": 10001,
        "allowPrivilegeEscalation": False,
        "readOnlyRootFilesystem": True,
        "capabilities": {"drop": ["ALL"]},
    }
    return _resource(
        "Deployment",
        configuration.controller_name,
        configuration.platform_namespace,
        api="apps/v1",
        spec={
            "replicas": 1,
            "selector": {"matchLabels": labels},
            "template": {
                "metadata": {"labels": labels},
                "spec": {
                    "serviceAccountName": configuration.controller_name,
                    "nodeSelector": {"iam.gke.io/gke-metadata-server-enabled": "true"},
                    "automountServiceAccountToken": True,
                    "securityContext": {"seccompProfile": {"type": "RuntimeDefault"}, "fsGroup": 10001},
                    "containers": [
                        {
                            "name": CONTROLLER,
                            "image": configuration.controller_image,
                            "args": [
                                "python",
                                "manage.py",
                                "reconcile_artifact_preparation",
                                "--loop",
                                "--scope-digest",
                                configuration.grant.scope_digest,
                            ],
                            "envFrom": [{"configMapRef": {"name": "platform-runtime"}}],
                            "env": [
                                {"name": "SKIP_MIGRATIONS", "value": "1"},
                                *[
                                    {
                                        "name": key,
                                        "value": _controller_secret_ref(configuration, key),
                                    }
                                    for key in SECRET_ENV
                                ],
                            ],
                            "securityContext": security,
                            "volumeMounts": [
                                {"name": "tmp", "mountPath": "/tmp"}  # noqa: S108  # nosec B108  # NOSONAR
                            ],
                            "resources": {
                                "requests": {"cpu": "100m", "memory": "512Mi"},
                                "limits": {"cpu": "1", "memory": "1Gi"},
                            },
                            "livenessProbe": {
                                "exec": {
                                    "command": [
                                        "python",
                                        "-c",
                                        "import os,time; "
                                        "assert time.time()-os.stat('/tmp/worker-preparation-heartbeat').st_mtime<900",
                                    ]
                                },
                                "initialDelaySeconds": 120,
                                "periodSeconds": 30,
                            },
                        }
                    ],
                    "volumes": [{"name": "tmp", "emptyDir": {"medium": "Memory", "sizeLimit": "128Mi"}}],
                },
            },
        },
    )


def _controller_secret_ref(configuration: PreparationInstallation, key: str) -> str:
    """Return a fully qualified controller secret reference when configured."""
    if key not in configuration.controller_secret_ids:
        return ""
    return f"projects/{configuration.grant.project_id}/secrets/{configuration.controller_secret_ids[key]}"


def _network_policies(configuration: PreparationInstallation) -> list[dict[str, Any]]:
    """Handle network policies."""
    dns = {
        "to": [
            {
                "namespaceSelector": {"matchLabels": {_NAMESPACE_LABEL: "kube-system"}},
                "podSelector": {"matchLabels": {"k8s-app": "kube-dns"}},
            }
        ],
        "ports": [{"protocol": protocol, "port": 53} for protocol in ("TCP", "UDP")],
    }
    metadata = [
        {"to": [{"ipBlock": {"cidr": cidr}}], "ports": [{"protocol": "TCP", "port": port}]}
        # GKE metadata-server link-local endpoints required for Workload Identity.
        for cidr, port in (
            ("169.254.169.254/32", 80),  # NOSONAR
            ("169.254.169.252/32", 988),  # NOSONAR
        )
    ]
    worker = _resource(
        "NetworkPolicy",
        "preparation-workers",
        configuration.grant.namespace,
        api="networking.k8s.io/v1",
        spec={
            "podSelector": {},
            "policyTypes": ["Ingress", "Egress"],
            "ingress": [],
            "egress": [
                dns,
                *metadata,
                {
                    "to": [
                        {
                            "ipBlock": {
                                "cidr": "0.0.0.0/0",
                                # Deny RFC 1918 and link-local destinations while allowing
                                # the public package/image endpoints selected by the grant.
                                "except": [
                                    "10.0.0.0/8",  # NOSONAR
                                    "172.16.0.0/12",  # NOSONAR
                                    "192.168.0.0/16",  # NOSONAR
                                    "169.254.0.0/16",  # NOSONAR
                                ],
                            }
                        }
                    ],
                    "ports": [{"protocol": "TCP", "port": 443}],
                },
            ],
        },
    )
    controller = _resource(
        "NetworkPolicy",
        configuration.controller_name,
        configuration.platform_namespace,
        api="networking.k8s.io/v1",
        spec={
            "podSelector": {"matchLabels": {"shifter.io/preparation-scope": configuration.grant.scope_digest[-12:]}},
            "policyTypes": ["Ingress", "Egress"],
            "ingress": [],
            "egress": [
                dns,
                *metadata,
                {
                    "to": [{"ipBlock": {"cidr": "0.0.0.0/0"}}],
                    "ports": [{"protocol": "TCP", "port": port} for port in (443, 5432, 6379)],
                },
            ],
        },
    )
    return [worker, controller]
