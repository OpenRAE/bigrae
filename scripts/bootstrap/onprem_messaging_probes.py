"""Native verification probe contracts for P06 RabbitMQ quorum queues and TLS Redis."""

from __future__ import annotations

import secrets
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Protocol

from installation.settings_onprem import MessagingSettings, RabbitmqQueueDuty

from gcp_inputs import DeploymentInputError


class MessagingProbeTransport(Protocol):
    """Injectable transport seam for unit testing and live cluster verification."""

    def get_queue_info(self, vhost: str, queue: str) -> Mapping[str, object]:
        """Return RabbitMQ management metadata for ``queue`` in ``vhost``."""

    def publish_confirmed(
        self, vhost: str, exchange: str, routing_key: str, payload: bytes, *, mandatory: bool = True
    ) -> tuple[bool, bool]:
        """Publish a persistent message; return ``(confirmed, routed)``."""

    def consume_one(self, vhost: str, queue: str, *, ack: bool) -> bytes | None:
        """Consume one message and acknowledge only when ``ack`` is True."""

    def auth_check_rabbitmq(self, user: str, password: str, vhost: str) -> bool:
        """Return True only when RabbitMQ admits ``user`` to ``vhost`` over TLS."""

    def redis_ping(self, db: int, *, password: str, use_tls: bool) -> bool:
        """Ping Redis logical database ``db``."""

    def redis_set(self, db: int, key: str, value: str, *, password: str) -> bool:
        """Write one key to Redis logical database ``db`` over TLS."""

    def redis_get(self, db: int, key: str, *, password: str) -> str | None:
        """Read back one key from Redis logical database ``db`` over TLS."""


@dataclass(frozen=True)
class ProbeReport:
    """Value-free probe verification results safe for ``messaging-state.json``."""

    results: dict[str, bool]

    def all_passed(self) -> bool:
        """Return True when every recorded probe succeeded."""
        return bool(self.results) and all(self.results.values())


def assert_no_secret_leak(output: str, sentinels: Sequence[str]) -> None:
    """Refuse any serialized probe output or error envelope containing a secret sentinel."""
    for secret in sentinels:
        if secret and secret in output:
            raise DeploymentInputError("messaging probe output exposed a secret value")


def verify_quorum_queue(transport: MessagingProbeTransport, duty: RabbitmqQueueDuty) -> bool:
    """Verify a declared queue is durable quorum replicated across three members with reject-publish."""
    info = transport.get_queue_info(duty.vhost, duty.queue_name)
    members = info.get("members")
    arguments = info.get("arguments")
    if (
        not isinstance(members, list)
        or len(members) != 3
        or not all(isinstance(m, str) and bool(m) for m in members)
        or len(set(members)) != 3
    ):
        return False
    if not isinstance(arguments, Mapping):
        return False
    return (
        info.get("durable") is True
        and info.get("type") == "quorum"
        and arguments.get("x-overflow") == "reject-publish"
        and arguments.get("x-dead-letter-exchange") == duty.dead_letter_exchange
        and arguments.get("x-dead-letter-routing-key") == duty.dead_letter_queue
        and arguments.get("x-max-length") == duty.max_length
        and arguments.get("x-max-length-bytes") == duty.max_length_bytes
        and arguments.get("x-delivery-limit") == duty.delivery_limit
    )


def verify_dead_letter_queue(transport: MessagingProbeTransport, duty: RabbitmqQueueDuty) -> bool:
    """Verify the dead-letter queue is durable, bounded, quorum-replicated, and acyclic."""
    if duty.dead_letter_queue == duty.queue_name:
        return False
    info = transport.get_queue_info(duty.vhost, duty.dead_letter_queue)
    members = info.get("members")
    arguments = info.get("arguments")
    if (
        not isinstance(members, list)
        or len(members) != 3
        or not all(isinstance(m, str) and bool(m) for m in members)
        or len(set(members)) != 3
        or not isinstance(arguments, Mapping)
    ):
        return False
    return (
        info.get("durable") is True
        and info.get("type") == "quorum"
        and arguments.get("x-overflow") == "reject-publish"
        and arguments.get("x-max-length") == duty.dead_letter_max_length
        and arguments.get("x-max-length-bytes") == duty.dead_letter_max_length_bytes
    )


def verify_confirmed_and_unroutable(transport: MessagingProbeTransport, duty: RabbitmqQueueDuty) -> bool:
    """Verify publisher confirms and unroutable detection through the isolated probe exchange."""
    probe_queue = f"{duty.queue_name}.p06-probe"
    probe_exchange = f"{duty.queue_name}.p06-probe.exchange"
    payload = f"bigrae-p06-probe-{secrets.token_hex(16)}".encode("ascii")
    confirmed, routed = transport.publish_confirmed(duty.vhost, probe_exchange, probe_queue, payload, mandatory=True)
    if not (confirmed and routed):
        return False
    # Drain stale probe messages from prior interrupted runs up to the queue bound.
    matched = False
    for _ in range(64):
        received = transport.consume_one(duty.vhost, probe_queue, ack=True)
        if received is None:
            break
        if received == payload:
            matched = True
            break
    if not matched:
        return False
    unroutable_confirmed, unroutable_routed = transport.publish_confirmed(
        duty.vhost, probe_exchange, f"unbound-{probe_queue}", payload, mandatory=True
    )
    return unroutable_confirmed and not unroutable_routed


def verify_rabbitmq_auth_denials(
    transport: MessagingProbeTransport,
    *,
    vhost: str,
    probe_user: str,
    probe_password: str,
) -> bool:
    """Confirm default guest, literal none/guest, and wrong credentials are denied."""
    guest_allowed = transport.auth_check_rabbitmq("guest", "guest", vhost)
    none_allowed = transport.auth_check_rabbitmq("none", "guest", vhost)
    wrong_allowed = transport.auth_check_rabbitmq(probe_user, "invalid-probe-password", vhost)
    probe_allowed = transport.auth_check_rabbitmq(probe_user, probe_password, vhost)
    return (not guest_allowed) and (not none_allowed) and (not wrong_allowed) and probe_allowed


def verify_redis_isolation_and_auth(transport: MessagingProbeTransport, *, password: str) -> bool:
    """Verify TLS auth, plaintext refusal, wrong-password denial, and true DB 0 / DB 1 separation."""
    auth_ok = (
        (not transport.redis_ping(0, password=password, use_tls=False))
        and (not transport.redis_ping(0, password="invalid-redis-password", use_tls=True))  # noqa: S106  # nosec B106
        and transport.redis_ping(0, password=password, use_tls=True)
        and transport.redis_ping(1, password=password, use_tls=True)
    )
    if not auth_ok:
        return False
    sentinel_key = "bigrae-p06-isolation-probe"
    # Write both DBs before reading either so a shared store fails this check.
    wrote = transport.redis_set(0, sentinel_key, "channels-db0", password=password) and transport.redis_set(
        1, sentinel_key, "admission-db1", password=password
    )
    return (
        wrote
        and transport.redis_get(0, sentinel_key, password=password) == "channels-db0"
        and transport.redis_get(1, sentinel_key, password=password) == "admission-db1"
    )


def run_messaging_probes(
    transport: MessagingProbeTransport,
    settings: MessagingSettings,
    *,
    probe_user: str,
    probe_password: str,
    redis_password: str,
) -> ProbeReport:
    """Execute the full P06 native probe suite and return value-free pass/fail metadata."""
    duties = settings.rabbitmq.queue_duties
    first = duties[0]
    results = {
        "rabbitmq_quorum_queues": all(verify_quorum_queue(transport, duty) for duty in duties),
        "rabbitmq_dead_letter_queues": all(verify_dead_letter_queue(transport, duty) for duty in duties),
        "rabbitmq_confirmed_and_unroutable": verify_confirmed_and_unroutable(transport, first),
        "rabbitmq_auth_denials": verify_rabbitmq_auth_denials(
            transport, vhost=first.vhost, probe_user=probe_user, probe_password=probe_password
        ),
        "redis_tls_auth_and_db_isolation": verify_redis_isolation_and_auth(transport, password=redis_password),
    }
    return ProbeReport(results=results)
