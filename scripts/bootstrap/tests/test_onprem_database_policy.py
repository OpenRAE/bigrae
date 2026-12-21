"""Tests for CloudNativePG admission policies and default-deny NetworkPolicies."""

from __future__ import annotations

from installation.settings_onprem import DatabaseSettings

from onprem_database_policy import (
    DATABASE_INPUT_POLICY_NAME,
    DATABASE_OPERATOR_DUTIES,
    DATABASE_POD_POLICY_NAME,
    DATABASE_WORKLOAD_DUTIES,
    RGW_CONSUMER_LABEL,
    build_database_input_policy,
    build_database_network_policies,
    build_database_pod_policy,
)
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

_PG_IMAGE = "registry.example.invalid/postgres@sha256:" + "a" * 64
_OP_IMAGE = "registry.example.invalid/cnpg-operator@sha256:" + "b" * 64


def _sample_database_settings() -> DatabaseSettings:
    return DatabaseSettings.model_validate(
        {
            "storage_size_gib": 40,
            "wal_size_gib": 10,
            "instances": 3,
            "synchronous_min": 1,
            "synchronous_max": 2,
            "max_connections": 200,
            "backup_bucket": "synthetic-db-backups",
            "backup_prefix": "postgres/v1",
            "backup_retention_days": 30,
            "application_database": "bigrae",
            "policy_database": "openfga",
            "identity_database": "keycloak",
            "remote_access_database": "guacamole",
            "server_pki_role": "postgres-server",
            "client_pki_role": "postgres-replication",
            "workload_bindings": [
                {
                    "duty": "portal_runtime",
                    "login": "portal_app_login",
                    "database": "bigrae",
                    "namespace": "bigrae-app",
                    "service_account": "portal",
                },
            ],
        }
    )


def test_duty_inventories_are_scoped_to_database_namespaces():
    assert RGW_CONSUMER_LABEL == "bigrae.io/rgw-consumer"
    assert set(DATABASE_OPERATOR_DUTIES) == {"cnpg-controller-manager"}
    assert all(ns == CNPG_OPERATOR_NAMESPACE for ns, _, _ in DATABASE_OPERATOR_DUTIES.values())
    assert all(ns == DATABASE_NAMESPACE for ns, _, _ in DATABASE_WORKLOAD_DUTIES.values())


def test_input_policy_enforces_exact_image_secrets_hba_and_backup_cr_rules():
    settings = _sample_database_settings()
    policy, binding = build_database_input_policy(settings, postgres_image=_PG_IMAGE)
    assert policy["metadata"]["name"] == DATABASE_INPUT_POLICY_NAME
    assert policy["spec"]["failurePolicy"] == "Fail"
    assert binding["spec"]["validationActions"] == ["Deny"]
    expressions = " ".join(v["expression"] for v in policy["spec"]["validations"])
    assert _PG_IMAGE in expressions
    assert "enableSuperuserAccess == false" in expressions
    assert BLOCK_STORAGE_CLASS in expressions
    assert SERVER_TLS_SECRET_NAME in expressions
    assert REPLICATION_TLS_SECRET_NAME in expressions
    assert CA_BUNDLE_SECRET_NAME in expressions
    assert "object.spec.postgresql.pg_hba ==" in expressions
    assert "!has(object.spec.minSyncReplicas)" in expressions
    assert "!has(object.spec.maxSyncReplicas)" in expressions
    assert "object.spec.postgresql.synchronous.number >=" in expressions
    assert "ssl_min_protocol_version == 'TLSv1.3'" in expressions
    assert "log_statement == 'none'" in expressions
    assert "log_parameter_max_length == '0'" in expressions
    assert "cnpg-default-monitoring" in expressions
    assert "parameters.ssl ==" not in expressions
    assert "password_encryption == 'scram-sha-256'" in expressions
    assert "!has(object.spec.managed)" in expressions
    assert "!has(object.spec.initContainers)" in expressions
    assert "!has(object.spec.volumes)" in expressions
    assert "postInitSQLRefs" in expressions
    assert "object.kind != 'Database'" in expressions
    assert "object.kind != 'Job'" in expressions
    assert "postInitSQL" in expressions
    assert "hostnossl all all 0.0.0.0/0 reject" in expressions
    assert "hostnossl all all ::/0 reject" in expressions
    assert f"s3://{settings.backup_bucket}/{settings.backup_prefix}" in expressions
    rgw_url = "https://rook-ceph-rgw-dedicated-store.rook-ceph.svc.cluster.local:8443"
    assert f"endpointURL == '{rgw_url}'" in expressions
    assert "endpointCA.name ==" in expressions
    assert f"object.spec.cluster.name == '{DATABASE_CLUSTER_NAME}'" in expressions


def test_pod_policy_covers_all_container_types_service_accounts_and_exact_images():
    policy, binding = build_database_pod_policy(allowed_images=(_OP_IMAGE, _PG_IMAGE))
    assert policy["metadata"]["name"] == DATABASE_POD_POLICY_NAME
    assert policy["spec"]["failurePolicy"] == "Fail"
    assert binding["spec"]["validationActions"] == ["Deny"]
    expressions = " ".join(v["expression"] for v in policy["spec"]["validations"])
    assert "hostNetwork" in expressions
    assert "hostPID" in expressions
    assert "hostIPC" in expressions
    assert "hostPath" in expressions
    assert "kube-api-access-" in expressions
    assert "v.projected.sources.all(s," in expressions
    assert "s.configMap.name == 'kube-root-ca.crt'" in expressions
    assert "cnpg-webhook-cert" in expressions
    assert BACKUP_CREDENTIALS_SECRET_NAME in expressions
    assert "request.userInfo.username" in expressions
    assert "cloudnative-pg-controller-manager-" in expressions
    assert f"object.spec.containers[0].image == '{_OP_IMAGE}'" in expressions
    assert "!has(object.spec.containers[0].command)" in expressions
    assert "terminationMessagePath == '/dev/termination-log'" in expressions
    assert "size(object.spec.initContainers) == 0" in expressions
    assert "!has(v.configMap)" in expressions
    assert "o.kind == 'Cluster'" in expressions
    assert "cnpg.io/jobRole" in expressions
    assert "!has(c.envFrom)" in expressions
    assert "!has(e.valueFrom.secretKeyRef)" in expressions
    assert "object.spec.serviceAccountName == 'cnpg-manager'" in expressions
    assert f"object.spec.serviceAccountName == '{DATABASE_CLUSTER_NAME}'" in expressions
    assert "object.spec.containers" in expressions
    assert "object.spec.initContainers" in expressions
    assert "size(object.spec.ephemeralContainers) == 0" in expressions
    assert _OP_IMAGE in expressions
    assert _PG_IMAGE in expressions


def test_network_policies_include_apiserver_operator_client_and_rgw_flows():
    policies = build_database_network_policies()
    deny_namespaces = {
        p["metadata"]["namespace"] for p in policies if p["metadata"]["name"] == "foundation-default-deny"
    }
    assert deny_namespaces == {CNPG_OPERATOR_NAMESPACE, DATABASE_NAMESPACE}
    cilium_namespaces = {
        p["metadata"]["namespace"]
        for p in policies
        if p["kind"] == "CiliumNetworkPolicy" and p["metadata"]["name"] == "allow-kube-apiserver-egress"
    }
    assert cilium_namespaces == {CNPG_OPERATOR_NAMESPACE, DATABASE_NAMESPACE}
    webhook_ingress = next(p for p in policies if p["metadata"]["name"] == "allow-kube-apiserver-webhook-ingress")
    assert webhook_ingress["metadata"]["namespace"] == CNPG_OPERATOR_NAMESPACE
    op_egress = next(p for p in policies if p["metadata"]["name"] == "allow-cnpg-operator-to-instances")
    assert op_egress["metadata"]["namespace"] == CNPG_OPERATOR_NAMESPACE
    db_policy = next(p for p in policies if p["metadata"]["name"] == "allow-postgres-replication-and-clients")
    ingress_ports = {port["port"] for rule in db_policy["spec"]["ingress"] for port in rule["ports"]}
    assert ingress_ports == {5432, 8000, 9187}
    egress_ports = {port["port"] for rule in db_policy["spec"]["egress"] for port in rule["ports"]}
    assert egress_ports == {5432, 8000, 8443}
