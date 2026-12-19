"""Pure configuration rendering and one-time private credential custody for P06 messaging."""

from __future__ import annotations

import base64
import hashlib
import json
import re
import secrets
import string
from dataclasses import dataclass
from pathlib import Path

from installation.settings_onprem import MessagingSettings, RabbitmqQueueDuty, RabbitmqSettings, RedisSettings

from gcp_inputs import DeploymentInputError
from onprem_state import FoundationState, MessagingCustodyState, read_private_bytes, write_private_bytes

_URI_SAFE_ALPHABET = string.ascii_letters + string.digits + "-_"
CREDENTIALS_FILENAME = "messaging-credentials.json"
CREDENTIALS_SCHEMA = "bigrae.messaging-credentials.v1"

RABBITMQ_AMQPS_PORT = 5671
RABBITMQ_MGMT_TLS_PORT = 15671
RABBITMQ_PROMETHEUS_TLS_PORT = 15691
RABBITMQ_DIST_PORT = 25672
RABBITMQ_EPMD_PORT = 4369
REDIS_TLS_PORT = 6379

RABBITMQ_UID = 999
RABBITMQ_GID = 999
REDIS_UID = 999
REDIS_GID = 999


def generate_uri_safe_secret(length: int = 40) -> str:
    """Generate a high-entropy secret using only RFC 3986 unreserved characters.

    This guarantees safe interpolation into ``config/_redis.py``'s ``rediss://``
    URL builder without percent-encoding drift.
    """
    if length < 32:
        raise DeploymentInputError("generated messaging credential must be at least 32 characters")
    return "".join(secrets.choice(_URI_SAFE_ALPHABET) for _ in range(length))


def sha256_hex(value: str) -> str:
    """Return a deterministic slow PBKDF2-HMAC-SHA256 hex digest for custody drift checks."""
    return hashlib.pbkdf2_hmac(
        "sha256",
        value.encode("utf-8"),
        b"bigrae-p06-custody-digest-v1",
        210_000,
    ).hex()


@dataclass(frozen=True)
class MessagingCredentials:
    """One-time winning credentials persisted under protected ``0600`` operator custody."""

    erlang_cookie: str
    rabbitmq_admin_user: str
    rabbitmq_admin_password: str
    rabbitmq_probe_user: str
    rabbitmq_probe_password: str
    rabbitmq_publisher_passwords: dict[str, str]
    rabbitmq_consumer_passwords: dict[str, str]
    redis_password: str
    generation: int

    def public_digests(self) -> dict[str, str]:
        """Return value-free SHA-256 digests safe for ``messaging-state.json``."""
        return {
            "erlang_cookie_sha256": sha256_hex(self.erlang_cookie),
            "rabbitmq_admin_secret_sha256": sha256_hex(self.rabbitmq_admin_password),
            "redis_password_sha256": sha256_hex(self.redis_password),
            "credential_set_sha256": self.full_set_digest(),
        }

    def full_set_digest(self) -> str:
        """Return a deterministic SHA-256 digest binding every credential in this generation."""
        canonical = json.dumps(
            {
                "erlang_cookie": self.erlang_cookie,
                "rabbitmq_admin_user": self.rabbitmq_admin_user,
                "rabbitmq_admin_password": self.rabbitmq_admin_password,
                "rabbitmq_probe_user": self.rabbitmq_probe_user,
                "rabbitmq_probe_password": self.rabbitmq_probe_password,
                "rabbitmq_publisher_passwords": self.rabbitmq_publisher_passwords,
                "rabbitmq_consumer_passwords": self.rabbitmq_consumer_passwords,
                "redis_password": self.redis_password,
            },
            sort_keys=True,
        )
        return sha256_hex(canonical)

    def secret_sentinels(self) -> tuple[str, ...]:
        """Return all raw secret strings for leak/sanitization assertions."""
        return (
            self.erlang_cookie,
            self.rabbitmq_admin_password,
            self.rabbitmq_probe_password,
            self.redis_password,
            *self.rabbitmq_publisher_passwords.values(),
            *self.rabbitmq_consumer_passwords.values(),
        )


def _new_credentials(messaging: MessagingSettings) -> MessagingCredentials:
    """Generate one initial winning credential set with separate publisher and consumer secrets."""
    pub_passwords = {duty.name: generate_uri_safe_secret() for duty in messaging.rabbitmq.queue_duties}
    sub_passwords = {duty.name: generate_uri_safe_secret() for duty in messaging.rabbitmq.queue_duties}
    return MessagingCredentials(
        erlang_cookie=generate_uri_safe_secret(48),
        rabbitmq_admin_user="bigrae-admin",
        rabbitmq_admin_password=generate_uri_safe_secret(),
        rabbitmq_probe_user="bigrae-probe",
        rabbitmq_probe_password=generate_uri_safe_secret(),
        rabbitmq_publisher_passwords=pub_passwords,
        rabbitmq_consumer_passwords=sub_passwords,
        redis_password=generate_uri_safe_secret(),
        generation=1,
    )


def _validate_loaded_credentials(
    data: object, installation_id: str, messaging: MessagingSettings
) -> MessagingCredentials:
    """Validate persisted private credential custody and require exact duty coverage."""
    if not isinstance(data, dict) or data.get("schema") != CREDENTIALS_SCHEMA:
        raise DeploymentInputError("messaging credentials custody is malformed")
    if data.get("installation_id") != installation_id:
        raise DeploymentInputError("messaging credentials custody belongs to another installation")
    pub_pw = data.get("rabbitmq_publisher_passwords")
    sub_pw = data.get("rabbitmq_consumer_passwords")
    expected_duties = {duty.name for duty in messaging.rabbitmq.queue_duties}
    if (
        not isinstance(pub_pw, dict)
        or set(pub_pw) != expected_duties
        or not isinstance(sub_pw, dict)
        or set(sub_pw) != expected_duties
    ):
        raise DeploymentInputError("persisted messaging credentials do not match declared queue duties")
    required_str_keys = (
        "erlang_cookie",
        "rabbitmq_admin_user",
        "rabbitmq_admin_password",
        "rabbitmq_probe_user",
        "rabbitmq_probe_password",
        "redis_password",
    )
    if any(not isinstance(data.get(key), str) or not data.get(key) for key in required_str_keys):
        raise DeploymentInputError("messaging credentials custody is missing required fields")
    if any(not isinstance(val, str) or not val for val in (*pub_pw.values(), *sub_pw.values())):
        raise DeploymentInputError("messaging credentials custody contains an empty duty password")
    generation = data.get("generation")
    if type(generation) is not int or generation < 1:
        raise DeploymentInputError("messaging credentials generation is invalid")
    return MessagingCredentials(
        erlang_cookie=data["erlang_cookie"],
        rabbitmq_admin_user=data["rabbitmq_admin_user"],
        rabbitmq_admin_password=data["rabbitmq_admin_password"],
        rabbitmq_probe_user=data["rabbitmq_probe_user"],
        rabbitmq_probe_password=data["rabbitmq_probe_password"],
        rabbitmq_publisher_passwords=dict(pub_pw),
        rabbitmq_consumer_passwords=dict(sub_pw),
        redis_password=data["redis_password"],
        generation=generation,
    )


def _verify_against_custody(creds: MessagingCredentials, custody: MessagingCustodyState) -> None:
    """Reject regenerated or replaced credentials when state custody already committed digests."""
    committed_gen = custody.value["credential_generation"]
    committed_digests = {
        "erlang_cookie_sha256": custody.value["erlang_cookie_sha256"],
        "rabbitmq_admin_secret_sha256": custody.value["rabbitmq_admin_secret_sha256"],
        "redis_password_sha256": custody.value["redis_password_sha256"],
        "credential_set_sha256": custody.value["credential_set_sha256"],
    }
    has_committed = committed_gen > 0 or any(value is not None for value in committed_digests.values())
    if not has_committed:
        return
    if creds.generation != committed_gen:
        raise DeploymentInputError("persisted messaging credentials generation does not match committed state")
    actual = creds.public_digests()
    if any(committed_digests[key] != actual[key] for key in committed_digests):
        raise DeploymentInputError("persisted messaging credentials do not match committed state digests")


def load_or_create_credentials(
    state: FoundationState,
    messaging: MessagingSettings,
    custody: MessagingCustodyState | None = None,
) -> MessagingCredentials:
    """Persist winning credentials once before use; never regenerate cookies or passwords on rerun."""
    path: Path = state.path.parent / CREDENTIALS_FILENAME
    has_committed = custody is not None and (
        custody.value["credential_generation"] > 0
        or custody.value["erlang_cookie_sha256"] is not None
        or custody.value["rabbitmq_admin_secret_sha256"] is not None
        or custody.value["redis_password_sha256"] is not None
    )
    if path.exists() or path.is_symlink():
        try:
            payload = json.loads(read_private_bytes(path, limit=65536))
        except (OSError, ValueError):
            raise DeploymentInputError("messaging credentials custody is unsafe or unreadable") from None
        creds = _validate_loaded_credentials(payload, state.installation_id, messaging)
        if custody is not None:
            _verify_against_custody(creds, custody)
        return creds
    if has_committed:
        raise DeploymentInputError(
            "messaging credentials custody file is missing after commitment; explicit recovery is required"
        )
    creds = _new_credentials(messaging)
    record = {
        "schema": CREDENTIALS_SCHEMA,
        "installation_id": state.installation_id,
        "generation": creds.generation,
        "erlang_cookie": creds.erlang_cookie,
        "rabbitmq_admin_user": creds.rabbitmq_admin_user,
        "rabbitmq_admin_password": creds.rabbitmq_admin_password,
        "rabbitmq_probe_user": creds.rabbitmq_probe_user,
        "rabbitmq_probe_password": creds.rabbitmq_probe_password,
        "rabbitmq_publisher_passwords": creds.rabbitmq_publisher_passwords,
        "rabbitmq_consumer_passwords": creds.rabbitmq_consumer_passwords,
        "redis_password": creds.redis_password,
    }
    write_private_bytes(path, (json.dumps(record, sort_keys=True) + "\n").encode("utf-8"))
    return creds


def rabbitmq_password_hash(password: str) -> str:
    """Hash a RabbitMQ password using the native salted SHA-256 format required by RabbitMQ."""
    salt = secrets.token_bytes(4)
    digest = hashlib.sha256(salt + password.encode("utf-8")).digest()
    return base64.b64encode(salt + digest).decode("ascii")


def render_rabbitmq_definitions(settings: RabbitmqSettings, creds: MessagingCredentials) -> dict[str, object]:
    """Render least-privilege RabbitMQ definitions replacing default accounts before listeners open."""
    vhosts = sorted({duty.vhost for duty in settings.queue_duties})
    users: list[dict[str, object]] = [
        {
            "name": creds.rabbitmq_admin_user,
            "password_hash": rabbitmq_password_hash(creds.rabbitmq_admin_password),
            "hashing_algorithm": "rabbit_password_hashing_sha256",
            "tags": ["administrator"],
        },
        {
            "name": creds.rabbitmq_probe_user,
            "password_hash": rabbitmq_password_hash(creds.rabbitmq_probe_password),
            "hashing_algorithm": "rabbit_password_hashing_sha256",
            "tags": ["monitoring"],
        },
    ]
    permissions: list[dict[str, object]] = [
        {"user": creds.rabbitmq_admin_user, "vhost": vhost, "configure": ".*", "write": ".*", "read": ".*"}
        for vhost in vhosts
    ]
    queues: list[dict[str, object]] = []
    exchanges: list[dict[str, object]] = []
    bindings: list[dict[str, object]] = []
    for duty in settings.queue_duties:
        probe_queue = f"{duty.queue_name}.p06-probe"
        probe_exchange = f"{duty.queue_name}.p06-probe.exchange"
        duty_exchange = f"{duty.queue_name}.exchange"
        esc_probe = re.escape(probe_queue)
        esc_probe_exchange = re.escape(probe_exchange)
        esc_queue = re.escape(duty.queue_name)
        esc_duty_exchange = re.escape(duty_exchange)
        permissions.append(
            {
                "user": creds.rabbitmq_probe_user,
                "vhost": duty.vhost,
                "configure": f"^{esc_probe}$",
                "write": f"^{esc_probe_exchange}$",
                "read": f"^{esc_probe}$",
            }
        )
        # Separate publisher (write-only to dedicated exchange, no amq.default) and consumer (read-only).
        pub_user = f"pub-{duty.name}"
        users.append(
            {
                "name": pub_user,
                "password_hash": rabbitmq_password_hash(creds.rabbitmq_publisher_passwords[duty.name]),
                "hashing_algorithm": "rabbit_password_hashing_sha256",
                "tags": [],
            }
        )
        permissions.append(
            {
                "user": pub_user,
                "vhost": duty.vhost,
                "configure": "^$",
                "write": f"^{esc_duty_exchange}$",
                "read": "^$",
            }
        )
        sub_user = f"sub-{duty.name}"
        users.append(
            {
                "name": sub_user,
                "password_hash": rabbitmq_password_hash(creds.rabbitmq_consumer_passwords[duty.name]),
                "hashing_algorithm": "rabbit_password_hashing_sha256",
                "tags": [],
            }
        )
        permissions.append(
            {
                "user": sub_user,
                "vhost": duty.vhost,
                "configure": "^$",
                "write": "^$",
                "read": f"^{esc_queue}$",
            }
        )
        topology = _duty_topology(duty)
        queues.append(topology["queue"])  # type: ignore[arg-type]
        queues.append(topology["dead_letter_queue"])  # type: ignore[arg-type]
        # Declare isolated probe queue with bounded TTL so interrupted probes self-expire.
        queues.append(
            {
                "name": probe_queue,
                "vhost": duty.vhost,
                "durable": True,
                "auto_delete": False,
                "arguments": {
                    "x-queue-type": "quorum",
                    "x-overflow": "reject-publish",
                    "x-max-length": 64,
                    "x-max-length-bytes": 65536,
                    "x-message-ttl": 300000,
                },
            }
        )
        exchanges.append(
            {
                "name": duty_exchange,
                "vhost": duty.vhost,
                "type": "direct",
                "durable": True,
                "auto_delete": False,
            }
        )
        exchanges.append(
            {
                "name": probe_exchange,
                "vhost": duty.vhost,
                "type": "direct",
                "durable": True,
                "auto_delete": False,
            }
        )
        exchanges.append(topology["dead_letter_exchange"])  # type: ignore[arg-type]
        bindings.append(
            {
                "source": duty_exchange,
                "vhost": duty.vhost,
                "destination": duty.queue_name,
                "destination_type": "queue",
                "routing_key": duty.queue_name,
                "arguments": {},
            }
        )
        bindings.append(
            {
                "source": probe_exchange,
                "vhost": duty.vhost,
                "destination": probe_queue,
                "destination_type": "queue",
                "routing_key": probe_queue,
                "arguments": {},
            }
        )
        bindings.append(
            {
                "source": duty.dead_letter_exchange,
                "vhost": duty.vhost,
                "destination": duty.dead_letter_queue,
                "destination_type": "queue",
                "routing_key": duty.dead_letter_queue,
                "arguments": {},
            }
        )
    return {
        "vhosts": [{"name": vhost} for vhost in vhosts],
        "users": users,
        "permissions": permissions,
        "exchanges": exchanges,
        "queues": queues,
        "bindings": bindings,
    }


def render_rabbitmq_enabled_plugins() -> str:
    """Enable management, Prometheus, and Kubernetes peer discovery plugins before first boot."""
    return "[rabbitmq_management,rabbitmq_prometheus,rabbitmq_peer_discovery_k8s].\n"


def render_rabbitmq_inter_node_tls_config() -> str:
    """Render Erlang distribution mutual-TLS config so inter-node quorum replication is encrypted."""
    return (
        "[\n"
        "  {server, [\n"
        '    {certfile, "/etc/rabbitmq/tls/tls.crt"},\n'
        '    {keyfile, "/etc/rabbitmq/tls/tls.key"},\n'
        '    {cacertfile, "/etc/rabbitmq/tls/ca.crt"},\n'
        "    {secure_renegotiate, true},\n"
        "    {verify, verify_peer},\n"
        "    {fail_if_no_peer_cert, true}\n"
        "  ]},\n"
        "  {client, [\n"
        '    {certfile, "/etc/rabbitmq/tls/tls.crt"},\n'
        '    {keyfile, "/etc/rabbitmq/tls/tls.key"},\n'
        '    {cacertfile, "/etc/rabbitmq/tls/ca.crt"},\n'
        "    {secure_renegotiate, true},\n"
        "    {verify, verify_peer}\n"
        "  ]}\n"
        "].\n"
    )


def render_rabbitmq_conf(settings: RabbitmqSettings, *, node_service: str) -> str:
    """Render TLS-only RabbitMQ configuration with bounded memory, disk, and connections."""
    watermark = round(settings.memory_high_watermark_percent / 100, 2)
    disk_bytes = settings.disk_free_limit_gib * 1024 * 1024 * 1024
    lines = [
        "# Managed by BigRAE P06 onprem-messaging; do not edit manually.",
        "listeners.tcp = none",
        f"listeners.ssl.default = {RABBITMQ_AMQPS_PORT}",
        "ssl_options.cacertfile = /etc/rabbitmq/tls/ca.crt",
        "ssl_options.certfile = /etc/rabbitmq/tls/tls.crt",
        "ssl_options.keyfile = /etc/rabbitmq/tls/tls.key",
        "ssl_options.verify = verify_peer",
        "ssl_options.fail_if_no_peer_cert = false",
        "ssl_options.versions.1 = tlsv1.3",
        "ssl_options.versions.2 = tlsv1.2",
        f"management.ssl.port = {RABBITMQ_MGMT_TLS_PORT}",
        "management.ssl.cacertfile = /etc/rabbitmq/tls/ca.crt",
        "management.ssl.certfile = /etc/rabbitmq/tls/tls.crt",
        "management.ssl.keyfile = /etc/rabbitmq/tls/tls.key",
        f"prometheus.ssl.port = {RABBITMQ_PROMETHEUS_TLS_PORT}",
        "prometheus.ssl.cacertfile = /etc/rabbitmq/tls/ca.crt",
        "prometheus.ssl.certfile = /etc/rabbitmq/tls/tls.crt",
        "prometheus.ssl.keyfile = /etc/rabbitmq/tls/tls.key",
        "loopback_users.guest = true",
        "definitions.import_backend = local_filesystem",
        "definitions.local.path = /etc/rabbitmq/definitions/definitions.json",
        f"max_message_size = {settings.max_message_bytes}",
        f"channel_max = {settings.max_channels_per_connection}",
        f"connection_max = {settings.max_connections}",
        f"vm_memory_high_watermark.relative = {watermark}",
        f"disk_free_limit.absolute = {disk_bytes}",
        "cluster_formation.peer_discovery_backend = rabbit_peer_discovery_k8s",
        "cluster_formation.k8s.host = kubernetes.default.svc.cluster.local",
        "cluster_formation.k8s.address_type = hostname",
        f"cluster_formation.k8s.service_name = {node_service}",
        "cluster_formation.k8s.hostname_suffix = ." + node_service + "." + settings.namespace + ".svc.cluster.local",
        "cluster_formation.node_cleanup.only_log_warning = true",
        "cluster_partition_handling = pause_minority",
        "quorum_queue.property_equivalence.relaxed_checks_on_redeclaration = false",
    ]
    return "\n".join(lines) + "\n"


def _duty_topology(duty: RabbitmqQueueDuty) -> dict[str, object]:
    """Return declarative quorum queue, DLX, and bounded DLQ topology for one duty."""
    return {
        "name": duty.name,
        "vhost": duty.vhost,
        "queue": {
            "name": duty.queue_name,
            "vhost": duty.vhost,
            "durable": True,
            "auto_delete": False,
            "arguments": {
                "x-queue-type": "quorum",
                "x-overflow": "reject-publish",
                "x-max-length": duty.max_length,
                "x-max-length-bytes": duty.max_length_bytes,
                "x-delivery-limit": duty.delivery_limit,
                "x-dead-letter-exchange": duty.dead_letter_exchange,
                "x-dead-letter-routing-key": duty.dead_letter_queue,
                "x-dead-letter-strategy": "at-least-once",
            },
        },
        "dead_letter_exchange": {
            "name": duty.dead_letter_exchange,
            "vhost": duty.vhost,
            "type": "direct",
            "durable": True,
            "auto_delete": False,
        },
        "dead_letter_queue": {
            "name": duty.dead_letter_queue,
            "vhost": duty.vhost,
            "durable": True,
            "auto_delete": False,
            "arguments": {
                "x-queue-type": "quorum",
                "x-overflow": "reject-publish",
                "x-max-length": duty.dead_letter_max_length,
                "x-max-length-bytes": duty.dead_letter_max_length_bytes,
            },
        },
    }


def render_rabbitmq_topology(settings: RabbitmqSettings) -> dict[str, object]:
    """Render value-free RabbitMQ topology metadata (no credentials) for probes and ConfigMaps."""
    duties = [_duty_topology(duty) for duty in settings.queue_duties]
    vhosts = sorted({duty.vhost for duty in settings.queue_duties})
    return {
        "schema": "bigrae.rabbitmq-topology.v1",
        "vhosts": vhosts,
        "prefetch_count": settings.prefetch_count,
        "guest_disabled": True,
        "quorum_members": 3,
        "duties": duties,
    }


def render_redis_acl(redis_password: str) -> str:
    """Render a least-privilege password-only Redis ACL file compatible with ``config/_redis.py``.

    Restricts ``default`` to the commands, key prefixes, and Pub/Sub channels used by
    Django Channels (DB 0), ``launch_rate_limit`` (DB 1), and the P06 isolation probe.
    """
    return (
        f"user default on >{redis_password} "
        "~asgi:* ~*mc-launch-rl* ~bigrae-p06-isolation-probe "
        "&asgi:* "
        "-@all +@read +@write +@pubsub +@scripting +@connection +@fast "
        "-@dangerous -@admin -acl -scan -keys -config -debug -shutdown -module "
        "-slaveof -replicaof -save -bgsave -bgrewriteaof -migrate -restore -flushall -flushdb\n"
    )


def render_redis_conf(settings: RedisSettings) -> str:
    """Render authenticated TLS Redis config compatible with ``config/_redis.py``.

    Uses password-only auth backed by ``/etc/redis/auth/users.acl`` (no separate ACL
    username that password-only clients cannot send), TLS without mandatory client
    certificates, logical databases 0 (Channels) and 1 (admission cache), explicit
    ``maxmemory``, ``maxclients``, and eviction policy.
    """
    maxmem_bytes = settings.max_memory_mib * 1024 * 1024
    lines = [
        "# Managed by BigRAE P06 onprem-messaging; do not edit manually.",
        "port 0",
        f"tls-port {REDIS_TLS_PORT}",
        "tls-cert-file /etc/redis/tls/tls.crt",
        "tls-key-file /etc/redis/tls/tls.key",
        "tls-ca-cert-file /etc/redis/tls/ca.crt",
        "tls-auth-clients no",
        'tls-protocols "TLSv1.2 TLSv1.3"',
        "protected-mode yes",
        "aclfile /etc/redis/auth/users.acl",
        "databases 2",
        f"maxmemory {maxmem_bytes}",
        f"maxmemory-policy {settings.eviction_policy}",
        f"maxclients {settings.max_clients}",
        'rename-command FLUSHALL ""',
        'rename-command FLUSHDB ""',
        'rename-command CONFIG ""',
        'rename-command DEBUG ""',
        'rename-command ACL ""',
        'rename-command SHUTDOWN ""',
        'rename-command MODULE ""',
        'rename-command SLAVEOF ""',
        'rename-command REPLICAOF ""',
        'rename-command SAVE ""',
        'rename-command BGSAVE ""',
        'rename-command BGREWRITEAOF ""',
        'rename-command MIGRATE ""',
        'rename-command RESTORE ""',
        'rename-command KEYS ""',
    ]
    if settings.storage_size_gib is not None:
        lines.extend(["dir /data", "appendonly yes", "appendfsync everysec"])
    else:
        lines.extend(['save ""', "appendonly no"])
    return "\n".join(lines) + "\n"
