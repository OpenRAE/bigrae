"""Unit tests for P06 RabbitMQ and Redis config, secret custody, artifacts, and orchestrator."""

from __future__ import annotations

import hashlib
import json
import sys
from pathlib import Path
from urllib.parse import quote

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "scripts/bootstrap"))
sys.path.insert(0, str(ROOT / "shifter"))

from installation.onprem_release import parse_release_manifest  # noqa: E402
from installation.settings_onprem import MessagingSettings  # noqa: E402

from gcp_inputs import DeploymentInputError  # noqa: E402
from onprem_artifacts import stage_messaging_artifacts  # noqa: E402
from onprem_messaging import MessagingRunOptions, compute_messaging_bindings, run_messaging  # noqa: E402
from onprem_messaging_config import (  # noqa: E402
    CREDENTIALS_FILENAME,
    generate_uri_safe_secret,
    load_or_create_credentials,
    render_rabbitmq_conf,
    render_rabbitmq_definitions,
    render_rabbitmq_enabled_plugins,
    render_rabbitmq_inter_node_tls_config,
    render_rabbitmq_topology,
    render_redis_conf,
)
from onprem_messaging_probes import assert_no_secret_leak  # noqa: E402
from onprem_policy import DUTIES  # noqa: E402
from onprem_state import MessagingCustodyState, foundation_state, write_private_bytes  # noqa: E402


def _messaging_settings() -> MessagingSettings:
    return MessagingSettings.model_validate(
        {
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
    )


def _seed_completed_prerequisites(state_dir: Path, binding: str) -> str:
    """Create valid completed P02 contracts, P03 storage custody, and P04 OpenBao state."""
    from onprem_contract_custody import ContractCustody

    with foundation_state(state_dir, binding=binding) as state:
        installation_id = state.installation_id
        contracts = ContractCustody(state)
        for duty, (ns, account, controller) in DUTIES.items():
            spec: dict[str, object] = {
                "serviceAccountName": account,
                "containers": [{"name": duty, "image": f"registry.example.invalid/{duty}@sha256:" + "a" * 64}],
            }
            if duty == "kube-vip":
                spec["automountServiceAccountToken"] = False
            contracts.retain(duty, [{"component": duty, "namespace": ns, "controller": controller, "spec": spec}])
        contracts.finish()
        state.checkpoint("ready")
        write_private_bytes(
            state_dir / "storage-custody.json",
            json.dumps(
                {
                    "schema": "bigrae.storage-custody.v1",
                    "installation_id": installation_id,
                    "disks_confirmed": True,
                    "hosts": {"node-0": {"fsid": "00000000-0000-4000-8000-000000000001"}},
                },
                sort_keys=True,
            ).encode(),
        )
        write_private_bytes(
            state_dir / "openbao-state.json",
            json.dumps(
                {
                    "schema": "bigrae.openbao-state.v1",
                    "installation_id": installation_id,
                    "cluster_id": "cluster-1",
                    "share_sha256s": ["a" * 64, "b" * 64, "c" * 64],
                    "listener_ca_sha256": None,
                    "listener_cert_not_after": None,
                    "root_token_revoked": True,
                    "jwks_kids": [],
                    "csr_sha256": None,
                    "active_issuer_serial": "aa:bb:cc:dd",
                    "previous_issuer_serial": None,
                    "rotations": {},
                },
                sort_keys=True,
            ).encode(),
        )
    return installation_id


def _full_inputs_and_release(tmp_path: Path) -> tuple[Path, Path, object, tuple[str, ...]]:
    examples_dir = ROOT / "shifter/installation/examples"
    raw = yaml.safe_load((examples_dir / "onprem.yaml").read_text())
    for index, host in enumerate(raw["settings"]["inventory"]["platform_hosts"]):
        host.update(platform_address=f"192.0.2.{18 + index}", platform_interface="enp2s0")
    raw["settings"]["foundation"] = {
        "operator_user": "installer",
        "operator_cidrs": ["192.0.2.0/28"],
        "dns_servers": ["192.0.2.6"],
        "time_servers": ["192.0.2.7"],
        "mtu": 1500,
    }
    raw["settings"]["storage"] = {
        "rgw_hostname": "objects.example.invalid",
        "rgw_tls_cert_ref": "file:tls/rgw.crt",
        "rgw_tls_key_ref": "file:tls/rgw.key",
        "block_pool_quota_gib": 200,
        "object_pool_quota_gib": 200,
        "buckets": [{"duty": "uploads", "name": "bigrae-uploads", "max_size_gib": 100, "max_objects": 100000}],
    }
    raw["settings"]["openbao"] = {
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
    raw["settings"]["messaging"] = _messaging_settings().model_dump(mode="json")

    inputs_dir = tmp_path / "inputs"
    inputs_dir.mkdir()
    (inputs_dir / "bigrae.yaml").write_text(yaml.safe_dump(raw), encoding="utf-8")

    release_dir = tmp_path / "release"
    release_dir.mkdir()
    files = {
        "rabbitmq-images.tar.zst": b"rmq-archive",
        "redis-images.tar.zst": b"redis-archive",
        "messaging-configuration.json": b"{}\n",
    }
    manifest_data = json.loads((examples_dir / "onprem-release.json").read_text())
    pins = {}
    for name, content in files.items():
        (release_dir / name).write_bytes(content)
        pins[name] = {
            "architecture": "amd64",
            "digest": "sha256:" + hashlib.sha256(content).hexdigest(),
            "origin": "https://releases.example.invalid/synthetic",
            "version": "1.0.0",
        }
    manifest_data["components"]["rabbitmq"]["origin"] = "oci://registry.example.invalid/rabbitmq"
    manifest_data["components"]["redis"]["origin"] = "oci://registry.example.invalid/redis"
    manifest_data["messaging"] = {
        "rabbitmq_image_archive": pins["rabbitmq-images.tar.zst"],
        "redis_image_archive": pins["redis-images.tar.zst"],
        "configuration": pins["messaging-configuration.json"],
    }
    manifest = parse_release_manifest(json.dumps(manifest_data))
    _, _, _, predecessors = compute_messaging_bindings(inputs_dir)
    return inputs_dir, release_dir, manifest, predecessors


def test_generated_secrets_are_uri_safe() -> None:
    secret = generate_uri_safe_secret()
    assert len(secret) >= 32
    assert quote(secret, safe="-_") == secret


def test_credentials_persisted_once_and_missing_or_replaced_refused(tmp_path: Path) -> None:
    settings = _messaging_settings()
    binding = "a" * 64
    with foundation_state(tmp_path / "state", binding=binding) as state:
        custody = MessagingCustodyState.load(state)
        first = load_or_create_credentials(state, settings, custody)
        custody.update("messaging-credentials-ready", credential_generation=first.generation, **first.public_digests())
        second = load_or_create_credentials(state, settings, custody)
        assert first == second
        creds_path = state.path.parent / CREDENTIALS_FILENAME
        assert (creds_path.stat().st_mode & 0o777) == 0o600
        raw_state = custody.path.read_text(encoding="utf-8")
        for sentinel in first.secret_sentinels():
            assert sentinel not in raw_state

        # Deleting custody after commitment must fail closed instead of regenerating.
        original_bytes = creds_path.read_bytes()
        creds_path.unlink()
        with pytest.raises(DeploymentInputError, match="missing after commitment"):
            load_or_create_credentials(state, settings, custody)

        # Replacing custody with different secret values must also fail closed.
        tampered = json.loads(original_bytes)
        tampered["redis_password"] = generate_uri_safe_secret()
        write_private_bytes(creds_path, json.dumps(tampered).encode())
        with pytest.raises(DeploymentInputError, match="do not match committed state digests"):
            load_or_create_credentials(state, settings, custody)

        # Deleting metadata file after commitment must fail closed.
        custody.path.unlink()
        with pytest.raises(DeploymentInputError, match="metadata is missing after credential commitment"):
            MessagingCustodyState.load(state)


def test_rabbitmq_and_redis_configs_enforce_tls_and_no_known_accounts() -> None:
    settings = _messaging_settings()
    rmq_conf = render_rabbitmq_conf(settings.rabbitmq, node_service="rabbitmq-nodes")
    assert "listeners.tcp = none" in rmq_conf
    assert "listeners.ssl.default = 5671" in rmq_conf
    assert "management.ssl.port = 15671" in rmq_conf
    assert "loopback_users.guest = true" in rmq_conf
    assert "default_user = none" not in rmq_conf
    assert "definitions.import_backend = local_filesystem" in rmq_conf
    assert "cluster_partition_handling = pause_minority" in rmq_conf
    assert "rabbitmq_peer_discovery_k8s" in render_rabbitmq_enabled_plugins()
    inter_tls = render_rabbitmq_inter_node_tls_config()
    assert "{verify, verify_peer}" in inter_tls
    assert "{fail_if_no_peer_cert, true}" in inter_tls

    topology = render_rabbitmq_topology(settings.rabbitmq)
    assert topology["guest_disabled"] is True
    assert topology["quorum_members"] == 3
    duty = topology["duties"][0]
    assert duty["queue"]["arguments"]["x-queue-type"] == "quorum"
    assert duty["queue"]["arguments"]["x-overflow"] == "reject-publish"
    assert duty["dead_letter_queue"]["arguments"]["x-queue-type"] == "quorum"

    redis_conf = render_redis_conf(settings.redis)
    assert "port 0" in redis_conf
    assert "tls-port 6379" in redis_conf
    assert "tls-auth-clients no" in redis_conf
    assert "databases 2" in redis_conf
    assert "maxmemory-policy noeviction" in redis_conf
    assert "appendonly yes" in redis_conf
    for blocked in ("ACL", "SHUTDOWN", "MODULE", "CONFIG", "FLUSHALL", "REPLICAOF"):
        assert f'rename-command {blocked} ""' in redis_conf


def test_rabbitmq_definitions_seed_separate_escaped_principals_and_probe_queue(tmp_path: Path) -> None:
    settings = _messaging_settings()
    with foundation_state(tmp_path / "state", binding="b" * 64) as state:
        creds = load_or_create_credentials(state, settings)
    defs = render_rabbitmq_definitions(settings.rabbitmq, creds)
    usernames = {user["name"] for user in defs["users"]}  # type: ignore[index]
    assert "guest" not in usernames
    assert "none" not in usernames
    assert creds.rabbitmq_admin_user in usernames
    assert creds.rabbitmq_probe_user in usernames
    assert "pub-provision-launch" in usernames
    assert "sub-provision-launch" in usernames
    assert "duty-provision-launch" not in usernames

    perms = {p["user"]: p for p in defs["permissions"]}  # type: ignore[index]
    assert perms["pub-provision-launch"]["read"] == "^$"
    assert perms["pub-provision-launch"]["write"] == r"^provision\.launch\.exchange$"
    assert "amq" not in perms["pub-provision-launch"]["write"]
    assert "dlx" not in perms["pub-provision-launch"]["write"]
    assert perms["sub-provision-launch"]["write"] == "^$"
    assert perms["sub-provision-launch"]["read"] == r"^provision\.launch$"
    assert "dlq" not in perms["sub-provision-launch"]["read"]
    assert perms[creds.rabbitmq_probe_user]["write"] == r"^provision\.launch\.p06\-probe\.exchange$"
    assert "amq" not in perms[creds.rabbitmq_probe_user]["write"]
    assert r"provision\.launch\.p06\-probe" in perms[creds.rabbitmq_probe_user]["read"]

    queue_names = {q["name"] for q in defs["queues"]}  # type: ignore[index]
    assert "provision.launch.p06-probe" in queue_names

    raw_defs = json.dumps(defs)
    for sentinel in creds.secret_sentinels():
        assert sentinel not in raw_defs


def test_assert_no_secret_leak_rejects_sentinel() -> None:
    with pytest.raises(DeploymentInputError):
        assert_no_secret_leak("error with secret-value-12345", ("secret-value-12345",))
    assert_no_secret_leak("clean sanitized message", ("secret-value-12345",))


def test_stage_messaging_artifacts_verifies_digests(tmp_path: Path) -> None:
    examples_dir = ROOT / "shifter/installation/examples"
    data = json.loads((examples_dir / "onprem-release.json").read_text())
    release_dir = tmp_path / "release"
    release_dir.mkdir()
    files = {
        "rabbitmq-images.tar.zst": b"rmq-archive-bytes",
        "redis-images.tar.zst": b"redis-archive-bytes",
        "messaging-configuration.json": b'{"ok":true}\n',
    }
    pins = {}
    for filename, content in files.items():
        (release_dir / filename).write_bytes(content)
        digest = "sha256:" + hashlib.sha256(content).hexdigest()
        pins[filename] = {
            "architecture": "amd64",
            "digest": digest,
            "origin": "https://releases.example.invalid/synthetic",
            "version": "1.0.0",
        }
    data["messaging"] = {
        "rabbitmq_image_archive": pins["rabbitmq-images.tar.zst"],
        "redis_image_archive": pins["redis-images.tar.zst"],
        "configuration": pins["messaging-configuration.json"],
    }
    manifest = parse_release_manifest(json.dumps(data))
    staged = stage_messaging_artifacts(release_dir, tmp_path / "staged", manifest)
    assert set(staged) == set(files)
    (release_dir / "redis-images.tar.zst").write_bytes(b"corrupted")
    with pytest.raises(DeploymentInputError):
        stage_messaging_artifacts(release_dir, tmp_path / "staged-bad", manifest)


def test_run_messaging_requires_completed_prerequisites_and_apply_callback(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    inputs_dir, release_dir, manifest, predecessors = _full_inputs_and_release(tmp_path)
    monkeypatch.setattr("gcp_deploy.check_tooling_revision", lambda rev, repo_root=None: None)

    # Empty state directory must fail closed.
    with pytest.raises(DeploymentInputError, match="existing ready foundation journal"):
        run_messaging(
            MessagingRunOptions(inputs=inputs_dir, release=release_dir, state=tmp_path / "empty-state"),
            manifest_verifier=lambda src, wd, st: manifest,  # type: ignore[return-value]
            apply_manifests=lambda manifests, staged, creds: None,
        )

    state_dir = tmp_path / "state"
    _seed_completed_prerequisites(state_dir, predecessors[0])

    # Without apply callback, run_messaging must refuse to report success.
    with pytest.raises(DeploymentInputError, match="services were not installed"):
        run_messaging(
            MessagingRunOptions(inputs=inputs_dir, release=release_dir, state=state_dir),
            manifest_verifier=lambda src, wd, st: manifest,  # type: ignore[return-value]
        )

    applied: list[int] = []
    result = run_messaging(
        MessagingRunOptions(inputs=inputs_dir, release=release_dir, state=state_dir),
        manifest_verifier=lambda src, wd, st: manifest,  # type: ignore[return-value]
        apply_manifests=lambda manifests, staged, creds: applied.append(len(manifests)),
    )
    assert result["status"] == "ok"
    assert result["stage"] == "messaging-applied"
    assert len(result["rabbitmq_nodes"]) == 3
    assert applied == [result["manifest_count"]]

    # Non-OCI origin must be rejected instead of falling back to an unqualified image name.
    bad_data = manifest.model_dump(mode="json", by_alias=True, exclude_none=True)
    bad_data["components"]["rabbitmq"]["origin"] = "https://releases.example.invalid/rabbitmq"
    bad_manifest = parse_release_manifest(json.dumps(bad_data))
    with pytest.raises(DeploymentInputError, match="explicit oci:// repository"):
        run_messaging(
            MessagingRunOptions(inputs=inputs_dir, release=release_dir, state=state_dir),
            manifest_verifier=lambda src, wd, st: bad_manifest,  # type: ignore[return-value]
            apply_manifests=lambda manifests, staged, creds: None,
        )
