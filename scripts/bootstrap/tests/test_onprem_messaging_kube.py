"""Restricted Pod Security and topology tests for P06 RabbitMQ and Redis manifests."""

from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "scripts/bootstrap"))
sys.path.insert(0, str(ROOT / "shifter"))

from installation.settings_onprem import MessagingSettings  # noqa: E402

from onprem_messaging_kube import render_messaging_manifests  # noqa: E402
from onprem_storage_manifests import BLOCK_STORAGE_CLASS  # noqa: E402


def _settings(*, redis_storage_gib: int | None = 4) -> MessagingSettings:
    return MessagingSettings.model_validate(
        {
            "rabbitmq": {
                "namespace": "bigrae-rabbitmq",
                "hostname": "rabbitmq.example.invalid",
                "storage_size_gib": 20,
                "max_message_bytes": 1048576,
                "max_connections": 256,
                "max_channels_per_connection": 64,
                "prefetch_count": 16,
                "memory_high_watermark_percent": 60,
                "disk_free_limit_gib": 5,
                "queue_duties": [
                    {
                        "name": "provision-launch",
                        "vhost": "bigrae",
                        "queue_name": "provision.launch",
                        "dead_letter_exchange": "provision.dlx",
                        "dead_letter_queue": "provision.launch.dlq",
                        "max_length": 10000,
                        "max_length_bytes": 104857600,
                        "delivery_limit": 5,
                        "dead_letter_max_length": 5000,
                        "dead_letter_max_length_bytes": 52428800,
                    }
                ],
            },
            "redis": {
                "namespace": "bigrae-redis",
                "hostname": "redis.example.invalid",
                "max_memory_mib": 512,
                "memory_limit_mib": 1024,
                "max_clients": 256,
                "eviction_policy": "noeviction",
                "storage_size_gib": redis_storage_gib,
            },
        }
    )


def test_all_namespaces_and_pods_meet_restricted_pod_security() -> None:
    manifests = render_messaging_manifests(
        _settings(),
        rabbitmq_image="rabbitmq@sha256:" + "a" * 64,
        redis_image="redis@sha256:" + "b" * 64,
        storage_class=BLOCK_STORAGE_CLASS,
    )
    namespaces = [m for m in manifests if m["kind"] == "Namespace"]
    assert len(namespaces) == 2
    for ns in namespaces:
        labels = ns["metadata"]["labels"]
        assert labels["pod-security.kubernetes.io/enforce"] == "restricted"
        assert labels["pod-security.kubernetes.io/audit"] == "restricted"
        assert labels["pod-security.kubernetes.io/warn"] == "restricted"

    service_accounts = [m for m in manifests if m["kind"] == "ServiceAccount"]
    assert all(sa["automountServiceAccountToken"] is False for sa in service_accounts)

    statefulsets = {m["metadata"]["name"]: m for m in manifests if m["kind"] == "StatefulSet"}
    assert set(statefulsets) == {"bigrae-rabbitmq", "bigrae-redis"}
    for sts in statefulsets.values():
        pod_spec = sts["spec"]["template"]["spec"]
        assert pod_spec["automountServiceAccountToken"] is False
        assert pod_spec["securityContext"]["runAsNonRoot"] is True
        assert pod_spec["securityContext"]["seccompProfile"]["type"] == "RuntimeDefault"
        assert sts["spec"]["updateStrategy"]["type"] == "OnDelete"
        for container in pod_spec["containers"]:
            sec = container["securityContext"]
            assert sec["allowPrivilegeEscalation"] is False
            assert sec["readOnlyRootFilesystem"] is True
            assert sec["capabilities"]["drop"] == ["ALL"]
            command_str = " ".join(container.get("command", []))
            assert "--requirepass" not in command_str
            assert "ERLANG_COOKIE" not in command_str


def test_rabbitmq_has_quorum_anti_affinity_pdb_definitions_and_tls_only_ports() -> None:
    manifests = render_messaging_manifests(
        _settings(),
        rabbitmq_image="rabbitmq@sha256:" + "a" * 64,
        redis_image="redis@sha256:" + "b" * 64,
        storage_class=BLOCK_STORAGE_CLASS,
    )
    rmq_sts = next(m for m in manifests if m["kind"] == "StatefulSet" and m["metadata"]["name"] == "bigrae-rabbitmq")
    assert rmq_sts["spec"]["replicas"] == 3
    anti = rmq_sts["spec"]["template"]["spec"]["affinity"]["podAntiAffinity"]
    assert anti["requiredDuringSchedulingIgnoredDuringExecution"][0]["topologyKey"] == "kubernetes.io/hostname"
    assert rmq_sts["spec"]["volumeClaimTemplates"][0]["spec"]["storageClassName"] == BLOCK_STORAGE_CLASS
    volume_names = {v["name"] for v in rmq_sts["spec"]["template"]["spec"]["volumes"]}
    assert "definitions" in volume_names
    env_map = {e["name"]: e.get("value", "") for e in rmq_sts["spec"]["template"]["spec"]["containers"][0]["env"]}
    assert "-proto_dist inet_tls" in env_map["SERVER_ADDITIONAL_ERL_ARGS"]
    assert "-proto_dist inet_tls" in env_map["RABBITMQ_CTL_ERL_ARGS"]
    rmq_cm = next(m for m in manifests if m["kind"] == "ConfigMap" and m["metadata"]["name"] == "rabbitmq-config")
    assert "inter_node_tls.config" in rmq_cm["data"]
    assert "rabbitmq_peer_discovery_k8s" in rmq_cm["data"]["enabled_plugins"]

    pdb = next(m for m in manifests if m["kind"] == "PodDisruptionBudget")
    assert pdb["spec"]["minAvailable"] == 2

    client_svc = next(m for m in manifests if m["kind"] == "Service" and m["metadata"]["name"] == "rabbitmq")
    ports = {p["port"] for p in client_svc["spec"]["ports"]}
    assert ports == {5671, 15671, 15691}
    assert 5672 not in ports
    assert 15672 not in ports


def test_default_deny_network_policies_present_and_optional_redis_pvc() -> None:
    with_pvc = render_messaging_manifests(
        _settings(redis_storage_gib=4),
        rabbitmq_image="rabbitmq@sha256:" + "a" * 64,
        redis_image="redis@sha256:" + "b" * 64,
        storage_class=BLOCK_STORAGE_CLASS,
    )
    deny_policies = [
        m for m in with_pvc if m["kind"] == "NetworkPolicy" and m["metadata"]["name"] == "default-deny-all"
    ]
    assert len(deny_policies) == 2
    redis_sts = next(m for m in with_pvc if m["kind"] == "StatefulSet" and m["metadata"]["name"] == "bigrae-redis")
    assert len(redis_sts["spec"]["volumeClaimTemplates"]) == 1
    assert redis_sts["spec"]["volumeClaimTemplates"][0]["spec"]["storageClassName"] == BLOCK_STORAGE_CLASS

    without_pvc = render_messaging_manifests(
        _settings(redis_storage_gib=None),
        rabbitmq_image="rabbitmq@sha256:" + "a" * 64,
        redis_image="redis@sha256:" + "b" * 64,
        storage_class=BLOCK_STORAGE_CLASS,
    )
    redis_no_pvc = next(
        m for m in without_pvc if m["kind"] == "StatefulSet" and m["metadata"]["name"] == "bigrae-redis"
    )
    assert "volumeClaimTemplates" not in redis_no_pvc["spec"]
    rendered_json = json.dumps(without_pvc)
    assert "redis-credentials" in rendered_json
    assert "--requirepass" not in rendered_json


def test_render_messaging_secrets_creates_all_four_required_secrets() -> None:
    from onprem_messaging_config import MessagingCredentials
    from onprem_messaging_kube import render_messaging_secrets

    creds = MessagingCredentials(
        erlang_cookie="c" * 48,
        rabbitmq_admin_user="bigrae-admin",
        rabbitmq_admin_password="a" * 40,
        rabbitmq_probe_user="bigrae-probe",
        rabbitmq_probe_password="p" * 40,
        rabbitmq_publisher_passwords={"provision-launch": "u" * 40},
        rabbitmq_consumer_passwords={"provision-launch": "s" * 40},
        redis_password="r" * 40,
        generation=1,
    )
    secrets = render_messaging_secrets(
        _settings(),
        creds,
        ca_pem="CA",
        rabbitmq_cert_pem="RMQ_CERT",
        rabbitmq_key_pem="RMQ_KEY",
        redis_cert_pem="REDIS_CERT",
        redis_key_pem="REDIS_KEY",
    )
    by_name = {obj["metadata"]["name"]: obj for obj in secrets}
    assert set(by_name) == {"rabbitmq-credentials", "rabbitmq-tls", "redis-credentials", "redis-tls"}
    assert "definitions.json" in by_name["rabbitmq-credentials"]["stringData"]
    assert "erlang-cookie" in by_name["rabbitmq-credentials"]["stringData"]
    assert "users.acl" in by_name["redis-credentials"]["stringData"]
    assert "auth.conf" in by_name["redis-credentials"]["stringData"]
