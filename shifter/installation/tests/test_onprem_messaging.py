"""Dedicated P06 messaging installation settings and release contract tests."""

from __future__ import annotations

import json
from copy import deepcopy
from pathlib import Path

import jsonschema
import pytest
import yaml

from installation.errors import InstallationConfigError
from installation.loader import validate_root_config_data
from installation.onprem_release import OnpremReleaseManifest, parse_release_manifest, render_release_manifest
from installation.publication import check_publication


def _valid_messaging_block() -> dict[str, object]:
    return {
        "rotation_overlap_seconds": 3600,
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
            "storage_size_gib": 4,
        },
    }


@pytest.fixture
def messaging_config(examples_dir: Path) -> dict[str, object]:
    value = yaml.safe_load((examples_dir / "onprem.yaml").read_text())
    for index, host in enumerate(value["settings"]["inventory"]["platform_hosts"]):
        host.update(platform_address=f"192.0.2.{18 + index}", platform_interface="enp2s0")
    value["settings"]["foundation"] = {
        "operator_user": "installer",
        "operator_cidrs": ["192.0.2.0/28"],
        "dns_servers": ["192.0.2.6"],
        "time_servers": ["192.0.2.7"],
        "mtu": 1500,
    }
    value["settings"]["storage"] = {
        "rgw_hostname": "objects.example.invalid",
        "rgw_tls_cert_ref": "file:tls/rgw.crt",
        "rgw_tls_key_ref": "file:tls/rgw.key",
        "block_pool_quota_gib": 200,
        "object_pool_quota_gib": 200,
        "buckets": [
            {
                "duty": "uploads",
                "name": "bigrae-uploads",
                "max_size_gib": 100,
                "max_objects": 100000,
            }
        ],
    }
    value["settings"]["openbao"] = {
        "data_size_gib": 16,
        "audit_size_gib": 8,
        "jwt_audience": "https://openbao.bigrae.internal",
        "token_ttl_seconds": 900,
        "token_max_ttl_seconds": 3600,
        "kv_max_versions": 4,
        "pki": {
            "intermediate_common_name": "BigRAE Intermediate",
            "intermediate_ttl_hours": 26280,
            "leaf_ttl_hours": 720,
            "leaf_max_ttl_hours": 2160,
            "renew_before_hours": 168,
            "overlap_hours": 48,
            "roles": [
                {
                    "name": "messaging-server",
                    "allowed_dns_names": ["rabbitmq.example.invalid", "redis.example.invalid"],
                    "allowed_ip_sans": [],
                    "server_flag": True,
                    "client_flag": False,
                }
            ],
        },
        "jwt_roles": [
            {
                "name": "messaging-runtime",
                "namespace": "bigrae-rabbitmq",
                "service_account": "rabbitmq",
                "kv_read_duties": ["rabbitmq"],
                "pki_issue_roles": ["messaging-server"],
            }
        ],
    }
    # bigrae-rabbitmq is not forbidden; adjust jwt_role namespace to confirm non-system.
    value["settings"]["messaging"] = _valid_messaging_block()
    return value


def test_messaging_settings_validate_and_match_published_contract(messaging_config: dict[str, object]) -> None:
    config = validate_root_config_data(messaging_config)
    assert config.settings["messaging"]["rabbitmq"]["hostname"] == "rabbitmq.example.invalid"
    assert config.settings["messaging"]["redis"]["eviction_policy"] == "noeviction"
    assert check_publication() == []


def test_messaging_requires_foundation_storage_and_openbao(messaging_config: dict[str, object]) -> None:
    for dep in ("foundation", "storage", "openbao"):
        broken = deepcopy(messaging_config)
        broken["settings"].pop(dep)
        with pytest.raises(InstallationConfigError):
            validate_root_config_data(broken)


def test_messaging_rejects_cyclic_and_overlapping_dlq(messaging_config: dict[str, object]) -> None:
    self_cycle = deepcopy(messaging_config)
    self_cycle["settings"]["messaging"]["rabbitmq"]["queue_duties"][0]["dead_letter_queue"] = "provision.launch"
    with pytest.raises(InstallationConfigError):
        validate_root_config_data(self_cycle)

    cross_cycle = deepcopy(messaging_config)
    duties = cross_cycle["settings"]["messaging"]["rabbitmq"]["queue_duties"]
    duties.append(
        {
            "name": "second-duty",
            "vhost": "bigrae",
            "queue_name": "provision.launch.dlq",
            "dead_letter_exchange": "second.dlx",
            "dead_letter_queue": "second.dlq",
            "max_length": 100,
            "max_length_bytes": 102400,
            "delivery_limit": 3,
            "dead_letter_max_length": 100,
            "dead_letter_max_length_bytes": 102400,
        }
    )
    with pytest.raises(InstallationConfigError):
        validate_root_config_data(cross_cycle)

    shared_dlx = deepcopy(messaging_config)
    shared_dlx["settings"]["messaging"]["rabbitmq"]["queue_duties"].append(
        {
            "name": "second-dlx",
            "vhost": "bigrae",
            "queue_name": "other.queue",
            "dead_letter_exchange": "provision.dlx",
            "dead_letter_queue": "other.dlq",
            "max_length": 100,
            "max_length_bytes": 102400,
            "delivery_limit": 3,
            "dead_letter_max_length": 100,
            "dead_letter_max_length_bytes": 102400,
        }
    )
    with pytest.raises(InstallationConfigError):
        validate_root_config_data(shared_dlx)

    probe_collision = deepcopy(messaging_config)
    probe_collision["settings"]["messaging"]["rabbitmq"]["queue_duties"][0]["dead_letter_queue"] = (
        "provision.launch.p06-probe"
    )
    with pytest.raises(InstallationConfigError):
        validate_root_config_data(probe_collision)

    dlx_pub_collision = deepcopy(messaging_config)
    dlx_pub_collision["settings"]["messaging"]["rabbitmq"]["queue_duties"][0]["dead_letter_exchange"] = (
        "provision.launch.exchange"
    )
    with pytest.raises(InstallationConfigError):
        validate_root_config_data(dlx_pub_collision)

    dlx_probe_collision = deepcopy(messaging_config)
    dlx_probe_collision["settings"]["messaging"]["rabbitmq"]["queue_duties"][0]["dead_letter_exchange"] = (
        "provision.launch.p06-probe.exchange"
    )
    with pytest.raises(InstallationConfigError):
        validate_root_config_data(dlx_probe_collision)


def test_messaging_rejects_namespace_and_hostname_collisions(messaging_config: dict[str, object]) -> None:
    same_ns = deepcopy(messaging_config)
    same_ns["settings"]["messaging"]["redis"]["namespace"] = "bigrae-rabbitmq"
    with pytest.raises(InstallationConfigError):
        validate_root_config_data(same_ns)

    system_ns = deepcopy(messaging_config)
    system_ns["settings"]["messaging"]["rabbitmq"]["namespace"] = "kube-system"
    with pytest.raises(InstallationConfigError):
        validate_root_config_data(system_ns)

    rgw_collision = deepcopy(messaging_config)
    rgw_collision["settings"]["messaging"]["redis"]["hostname"] = "objects.example.invalid"
    with pytest.raises(InstallationConfigError):
        validate_root_config_data(rgw_collision)


def test_messaging_rejects_invalid_redis_memory_and_unknown_keys(messaging_config: dict[str, object]) -> None:
    bad_mem = deepcopy(messaging_config)
    bad_mem["settings"]["messaging"]["redis"]["memory_limit_mib"] = 512
    with pytest.raises(InstallationConfigError):
        validate_root_config_data(bad_mem)

    extra_key = deepcopy(messaging_config)
    extra_key["settings"]["messaging"]["unexpected"] = True
    with pytest.raises(InstallationConfigError):
        validate_root_config_data(extra_key)

    bad_disk = deepcopy(messaging_config)
    bad_disk["settings"]["messaging"]["rabbitmq"]["disk_free_limit_gib"] = 20
    with pytest.raises(InstallationConfigError):
        validate_root_config_data(bad_disk)


def test_messaging_release_manifest_matches_published_schema(examples_dir: Path) -> None:
    manifest_data = json.loads((examples_dir / "onprem-release.json").read_text())
    pin = {
        "architecture": "amd64",
        "digest": "sha256:" + "b" * 64,
        "origin": "https://releases.example.invalid/synthetic",
        "version": "1.0.0",
    }
    manifest_data["messaging"] = {
        "rabbitmq_image_archive": pin,
        "redis_image_archive": pin,
        "configuration": pin,
    }
    parsed = parse_release_manifest(json.dumps(manifest_data))
    assert parsed.messaging is not None
    rendered = render_release_manifest(parsed)
    schema_path = examples_dir.parent / "published_contract/onprem-release.schema.json"
    schema = json.loads(schema_path.read_text())
    jsonschema.validate(instance=json.loads(rendered), schema=schema)
    assert schema == OnpremReleaseManifest.model_json_schema(by_alias=True)
