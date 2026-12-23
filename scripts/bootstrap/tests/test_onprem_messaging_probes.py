"""Unit tests for P06 native RabbitMQ and Redis verification probes."""

from __future__ import annotations

import sys
from collections.abc import Mapping
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "scripts/bootstrap"))
sys.path.insert(0, str(ROOT / "shifter"))

from installation.settings_onprem import MessagingSettings  # noqa: E402

from onprem_messaging_probes import run_messaging_probes  # noqa: E402


class FakeMessagingTransport:
    """In-memory synthetic broker/cache transport implementing P06 probe contracts."""

    def __init__(self, *, probe_password: str, redis_password: str) -> None:
        self.probe_password = probe_password
        self.redis_password = redis_password
        self.queues: dict[tuple[str, str], list[bytes]] = {
            ("bigrae", "provision.launch"): [b"existing-application-job"],
            ("bigrae", "provision.launch.p06-probe"): [],
        }
        self.redis_dbs: dict[int, dict[str, str]] = {0: {}, 1: {}}
        self.degrade_quorum = False
        self.allow_plaintext_redis = False
        self.allow_none_user = False
        self.share_redis_dbs = False

    def get_queue_info(self, vhost: str, queue: str) -> Mapping[str, object]:
        members = ["rabbit@n0", "rabbit@n1"] if self.degrade_quorum else ["rabbit@n0", "rabbit@n1", "rabbit@n2"]
        if queue.endswith(".dlq"):
            return {
                "durable": True,
                "type": "quorum",
                "members": members,
                "arguments": {
                    "x-overflow": "reject-publish",
                    "x-max-length": 5000,
                    "x-max-length-bytes": 52428800,
                },
            }
        return {
            "durable": True,
            "type": "quorum",
            "members": members,
            "arguments": {
                "x-overflow": "reject-publish",
                "x-dead-letter-exchange": "provision.dlx",
                "x-dead-letter-routing-key": "provision.launch.dlq",
                "x-max-length": 10000,
                "x-max-length-bytes": 104857600,
                "x-delivery-limit": 5,
            },
        }

    def publish_confirmed(
        self, vhost: str, exchange: str, routing_key: str, payload: bytes, *, mandatory: bool = True
    ) -> tuple[bool, bool]:
        key = (vhost, routing_key)
        if key not in self.queues:
            return (True, False) if mandatory else (True, True)
        self.queues[key].append(payload)
        return (True, True)

    def consume_one(self, vhost: str, queue: str, *, ack: bool) -> bytes | None:
        items = self.queues.get((vhost, queue), [])
        if not items:
            return None
        return items.pop(0) if ack else items[0]

    def auth_check_rabbitmq(self, user: str, password: str, vhost: str) -> bool:
        if user == "none" and password == "guest":
            return self.allow_none_user
        return user == "bigrae-probe" and password == self.probe_password and vhost == "bigrae"

    def redis_ping(self, db: int, *, password: str, use_tls: bool) -> bool:
        if not use_tls and not self.allow_plaintext_redis:
            return False
        return password == self.redis_password and db in (0, 1)

    def redis_set(self, db: int, key: str, value: str, *, password: str) -> bool:
        if password != self.redis_password:
            return False
        target = 0 if self.share_redis_dbs else db
        self.redis_dbs[target][key] = value
        return True

    def redis_get(self, db: int, key: str, *, password: str) -> str | None:
        if password != self.redis_password:
            return None
        target = 0 if self.share_redis_dbs else db
        return self.redis_dbs[target].get(key)


def _settings() -> MessagingSettings:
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
                "storage_size_gib": 4,
            },
        }
    )


def test_all_probes_pass_and_preserve_application_backlog() -> None:
    transport = FakeMessagingTransport(
        probe_password="good-probe-password-1234",
        redis_password="good-redis-password-1234",
    )
    report = run_messaging_probes(
        transport,
        _settings(),
        probe_user="bigrae-probe",
        probe_password="good-probe-password-1234",
        redis_password="good-redis-password-1234",
    )
    assert report.all_passed() is True
    # Existing application message must remain untouched.
    assert transport.queues[("bigrae", "provision.launch")] == [b"existing-application-job"]


def test_probe_recovers_from_stale_interrupted_message() -> None:
    transport = FakeMessagingTransport(
        probe_password="good-probe-password-1234",
        redis_password="good-redis-password-1234",
    )
    transport.queues[("bigrae", "provision.launch.p06-probe")] = [b"stale-interrupted-probe"]
    report = run_messaging_probes(
        transport,
        _settings(),
        probe_user="bigrae-probe",
        probe_password="good-probe-password-1234",
        redis_password="good-redis-password-1234",
    )
    assert report.results["rabbitmq_confirmed_and_unroutable"] is True
    assert transport.queues[("bigrae", "provision.launch.p06-probe")] == []


def test_probes_detect_quorum_loss_none_user_shared_redis_and_plaintext() -> None:
    transport = FakeMessagingTransport(
        probe_password="good-probe-password-1234",
        redis_password="good-redis-password-1234",
    )
    transport.degrade_quorum = True
    transport.allow_plaintext_redis = True
    transport.allow_none_user = True
    transport.share_redis_dbs = True
    report = run_messaging_probes(
        transport,
        _settings(),
        probe_user="bigrae-probe",
        probe_password="good-probe-password-1234",
        redis_password="good-redis-password-1234",
    )
    assert report.all_passed() is False
    assert report.results["rabbitmq_quorum_queues"] is False
    assert report.results["rabbitmq_dead_letter_queues"] is False
    assert report.results["rabbitmq_auth_denials"] is False
    assert report.results["redis_tls_auth_and_db_isolation"] is False


def test_probe_detects_shared_redis_db_store() -> None:
    transport = FakeMessagingTransport(
        probe_password="good-probe-password-1234",
        redis_password="good-redis-password-1234",
    )
    transport.share_redis_dbs = True
    report = run_messaging_probes(
        transport,
        _settings(),
        probe_user="bigrae-probe",
        probe_password="good-probe-password-1234",
        redis_password="good-redis-password-1234",
    )
    assert report.results["redis_tls_auth_and_db_isolation"] is False
