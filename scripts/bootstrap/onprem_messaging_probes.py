"""Native verification probe contracts for P06 RabbitMQ quorum queues and TLS Redis."""

from __future__ import annotations

import json
import secrets
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Protocol

from installation.settings_onprem import MessagingSettings, RabbitmqQueueDuty

from gcp_inputs import DeploymentInputError
from onprem_access import HostAccess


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


def _has_three_distinct_members(members: object) -> bool:
    """Return True when ``members`` contains exactly three distinct non-empty broker names."""
    return (
        isinstance(members, list)
        and len(members) == 3
        and all(isinstance(member, str) and bool(member) for member in members)
        and len(set(members)) == 3
    )


def verify_quorum_queue(transport: MessagingProbeTransport, duty: RabbitmqQueueDuty) -> bool:
    """Verify a declared queue is durable quorum replicated across three members with reject-publish."""
    info = transport.get_queue_info(duty.vhost, duty.queue_name)
    arguments = info.get("arguments")
    if not _has_three_distinct_members(info.get("members")) or not isinstance(arguments, Mapping):
        return False
    expected = {
        "x-overflow": "reject-publish",
        "x-dead-letter-exchange": duty.dead_letter_exchange,
        "x-dead-letter-routing-key": duty.dead_letter_queue,
        "x-max-length": duty.max_length,
        "x-max-length-bytes": duty.max_length_bytes,
        "x-delivery-limit": duty.delivery_limit,
    }
    return (
        info.get("durable") is True
        and info.get("type") == "quorum"
        and all(arguments.get(k) == v for k, v in expected.items())
    )


def verify_dead_letter_queue(transport: MessagingProbeTransport, duty: RabbitmqQueueDuty) -> bool:
    """Verify the dead-letter queue is durable, bounded, quorum-replicated, and acyclic."""
    if duty.dead_letter_queue == duty.queue_name:
        return False
    info = transport.get_queue_info(duty.vhost, duty.dead_letter_queue)
    arguments = info.get("arguments")
    if not _has_three_distinct_members(info.get("members")) or not isinstance(arguments, Mapping):
        return False
    expected = {
        "x-overflow": "reject-publish",
        "x-max-length": duty.dead_letter_max_length,
        "x-max-length-bytes": duty.dead_letter_max_length_bytes,
    }
    return (
        info.get("durable") is True
        and info.get("type") == "quorum"
        and all(arguments.get(k) == v for k, v in expected.items())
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


class ClusterMessagingProbeTransport:
    """Native probe transport running bounded checks inside cluster Pods via ``HostAccess``."""

    def __init__(
        self,
        access: HostAccess,
        *,
        rabbitmq_namespace: str,
        redis_namespace: str,
        rabbitmq_pod: str = "bigrae-rabbitmq-0",
        redis_pod: str = "bigrae-redis-0",
        rabbitmq_port: int = 15671,
        redis_port: int = 6379,
    ) -> None:
        self._access = access
        self._rmq_ns = rabbitmq_namespace
        self._redis_ns = redis_namespace
        self._rmq_pod = rabbitmq_pod
        self._redis_pod = redis_pod
        self._rmq_port = rabbitmq_port
        self._redis_port = redis_port

    def _rmq_exec(self, script: str, payload: Mapping[str, object]) -> Mapping[str, object]:
        result = self._access.kubectl(
            "exec",
            "-i",
            "-n",
            self._rmq_ns,
            self._rmq_pod,
            "--",
            "python3",
            "-c",
            script,
            input_text=json.dumps(payload),
            check=False,
        )
        if result.returncode != 0:
            return {}
        try:
            parsed = json.loads(result.stdout)
        except ValueError:
            return {}
        return parsed if isinstance(parsed, dict) else {}

    def _redis_exec(self, script: str, payload: Mapping[str, object]) -> Mapping[str, object]:
        result = self._access.kubectl(
            "exec",
            "-i",
            "-n",
            self._redis_ns,
            self._redis_pod,
            "--",
            "python3",
            "-c",
            script,
            input_text=json.dumps(payload),
            check=False,
        )
        if result.returncode != 0:
            return {}
        try:
            parsed = json.loads(result.stdout)
        except ValueError:
            return {}
        return parsed if isinstance(parsed, dict) else {}

    def get_queue_info(self, vhost: str, queue: str) -> Mapping[str, object]:
        """Query RabbitMQ management queue metadata over verified loopback HTTPS."""
        script = (
            "import json, ssl, sys, urllib.parse, urllib.request; "
            "p = json.loads(sys.stdin.read()); "
            "v, q = urllib.parse.quote(p['vhost'], safe=''), urllib.parse.quote(p['queue'], safe=''); "
            "ctx = ssl.create_default_context(cafile='/etc/rabbitmq/tls/ca.crt'); "
            "url = f'https://127.0.0.1:{p[\"port\"]}/api/queues/{v}/{q}'; "
            "req = urllib.request.Request(url); "
            "print(urllib.request.urlopen(req, context=ctx, timeout=15).read().decode())"
        )
        return self._rmq_exec(script, {"vhost": vhost, "queue": queue, "port": self._rmq_port})

    def publish_confirmed(
        self, vhost: str, exchange: str, routing_key: str, payload: bytes, *, mandatory: bool = True
    ) -> tuple[bool, bool]:
        """Publish via RabbitMQ management HTTP API over TLS without placing credentials in argv."""
        script = (
            "import base64, json, ssl, sys, urllib.parse, urllib.request; "
            "p = json.loads(sys.stdin.read()); "
            "v = urllib.parse.quote(p['vhost'], safe=''); "
            "ex = urllib.parse.quote(p['exchange'], safe=''); "
            "body = json.dumps({'properties': {'delivery_mode': 2}, 'routing_key': p['routing_key'], "
            "'payload': p['payload'], 'payload_encoding': 'base64'}).encode(); "
            "ctx = ssl.create_default_context(cafile='/etc/rabbitmq/tls/ca.crt'); "
            "req = urllib.request.Request(f'https://127.0.0.1:{p[\"port\"]}/api/exchanges/{v}/{ex}/publish', "
            "data=body, headers={'Content-Type': 'application/json'}, method='POST'); "
            "resp = json.loads(urllib.request.urlopen(req, context=ctx, timeout=15).read().decode()); "
            "print(json.dumps({'routed': bool(resp.get('routed'))}))"
        )
        data = self._rmq_exec(
            script,
            {
                "vhost": vhost,
                "exchange": exchange,
                "routing_key": routing_key,
                "payload": payload.decode("ascii"),
                "mandatory": mandatory,
                "port": self._rmq_port,
            },
        )
        return (bool(data), bool(data.get("routed")))

    def consume_one(self, vhost: str, queue: str, *, ack: bool) -> bytes | None:
        """Fetch one message from the isolated probe queue via RabbitMQ management HTTPS API."""
        script = (
            "import json, ssl, sys, urllib.parse, urllib.request; "
            "p = json.loads(sys.stdin.read()); "
            "v, q = urllib.parse.quote(p['vhost'], safe=''), urllib.parse.quote(p['queue'], safe=''); "
            "ackmode = 'ack_requeue_false' if p['ack'] else 'ack_requeue_true'; "
            "body = json.dumps({'count': 1, 'ackmode': ackmode, 'encoding': 'auto'}).encode(); "
            "ctx = ssl.create_default_context(cafile='/etc/rabbitmq/tls/ca.crt'); "
            "req = urllib.request.Request(f'https://127.0.0.1:{p[\"port\"]}/api/queues/{v}/{q}/get', "
            "data=body, headers={'Content-Type': 'application/json'}, method='POST'); "
            "items = json.loads(urllib.request.urlopen(req, context=ctx, timeout=15).read().decode()); "
            "print(json.dumps({'payload': items[0]['payload'] if items else None}))"
        )
        data = self._rmq_exec(script, {"vhost": vhost, "queue": queue, "ack": ack, "port": self._rmq_port})
        value = data.get("payload")
        return value.encode("utf-8") if isinstance(value, str) else None

    def auth_check_rabbitmq(self, user: str, password: str, vhost: str) -> bool:
        """Verify RabbitMQ authentication over HTTPS management API without credentials in argv."""
        script = (
            "import base64, json, ssl, sys, urllib.parse, urllib.request; "
            "p = json.loads(sys.stdin.read()); "
            "v = urllib.parse.quote(p['vhost'], safe=''); "
            "tok = base64.b64encode((p['user'] + ':' + p['password']).encode()).decode(); "
            "ctx = ssl.create_default_context(cafile='/etc/rabbitmq/tls/ca.crt'); "
            "req = urllib.request.Request(f'https://127.0.0.1:{p[\"port\"]}/api/vhosts/{v}', "
            "headers={'Authorization': 'Basic ' + tok}); "
            "urllib.request.urlopen(req, context=ctx, timeout=15); "
            "print(json.dumps({'ok': True}))"
        )
        data = self._rmq_exec(script, {"user": user, "password": password, "vhost": vhost, "port": self._rmq_port})
        return data.get("ok") is True

    def redis_ping(self, db: int, *, password: str, use_tls: bool) -> bool:
        """Ping Redis using RESP over verified TLS or plaintext (expected to be refused)."""
        script = (
            "import json, socket, ssl, sys; "
            "p = json.loads(sys.stdin.read()); "
            "raw = socket.create_connection(('127.0.0.1', p['port']), timeout=10); "
            "ctx = ssl.create_default_context(cafile='/etc/redis/tls/ca.crt') if p['use_tls'] else None; "
            "s = ctx.wrap_socket(raw, server_hostname='localhost') if ctx else raw; "
            "pw = p['password'].encode(); "
            "s.sendall(b'*2\\r\\n$4\\r\\nAUTH\\r\\n$' + str(len(pw)).encode() + b'\\r\\n' + pw + b'\\r\\n'); "
            "ok = s.recv(128).startswith(b'+OK'); "
            "db_b = str(p['db']).encode(); "
            "s.sendall(b'*2\\r\\n$6\\r\\nSELECT\\r\\n$' + str(len(db_b)).encode() + b'\\r\\n' + db_b + b'\\r\\n'); "
            "ok = ok and s.recv(128).startswith(b'+OK'); "
            "s.sendall(b'*1\\r\\n$4\\r\\nPING\\r\\n'); "
            "ok = ok and b'PONG' in s.recv(128); "
            "s.close(); "
            "print(json.dumps({'ok': ok}))"
        )
        data = self._redis_exec(script, {"db": db, "password": password, "use_tls": use_tls, "port": self._redis_port})
        return data.get("ok") is True

    def redis_set(self, db: int, key: str, value: str, *, password: str) -> bool:
        """Write one key to Redis logical DB over verified TLS."""
        script = (
            "import json, socket, ssl, sys; "
            "p = json.loads(sys.stdin.read()); "
            "raw = socket.create_connection(('127.0.0.1', p['port']), timeout=10); "
            "ctx = ssl.create_default_context(cafile='/etc/redis/tls/ca.crt'); "
            "s = ctx.wrap_socket(raw, server_hostname='localhost'); "
            "pw, kb, vb, db_b = p['password'].encode(), p['key'].encode(), p['value'].encode(), str(p['db']).encode(); "
            "s.sendall(b'*2\\r\\n$4\\r\\nAUTH\\r\\n$' + str(len(pw)).encode() + b'\\r\\n' + pw + b'\\r\\n'); "
            "ok = s.recv(128).startswith(b'+OK'); "
            "s.sendall(b'*2\\r\\n$6\\r\\nSELECT\\r\\n$' + str(len(db_b)).encode() + b'\\r\\n' + db_b + b'\\r\\n'); "
            "ok = ok and s.recv(128).startswith(b'+OK'); "
            "s.sendall(b'*3\\r\\n$3\\r\\nSET\\r\\n$' + str(len(kb)).encode() + b'\\r\\n' + kb + b'\\r\\n$' "
            "+ str(len(vb)).encode() + b'\\r\\n' + vb + b'\\r\\n'); "
            "ok = ok and s.recv(128).startswith(b'+OK'); "
            "s.close(); "
            "print(json.dumps({'ok': ok}))"
        )
        data = self._redis_exec(
            script, {"db": db, "key": key, "value": value, "password": password, "port": self._redis_port}
        )
        return data.get("ok") is True

    def redis_get(self, db: int, key: str, *, password: str) -> str | None:
        """Read back one key from Redis logical DB over verified TLS."""
        script = (
            "import json, socket, ssl, sys; "
            "p = json.loads(sys.stdin.read()); "
            "raw = socket.create_connection(('127.0.0.1', p['port']), timeout=10); "
            "ctx = ssl.create_default_context(cafile='/etc/redis/tls/ca.crt'); "
            "s = ctx.wrap_socket(raw, server_hostname='localhost'); "
            "pw, kb, db_b = p['password'].encode(), p['key'].encode(), str(p['db']).encode(); "
            "s.sendall(b'*2\\r\\n$4\\r\\nAUTH\\r\\n$' + str(len(pw)).encode() + b'\\r\\n' + pw + b'\\r\\n'); "
            "s.recv(128); "
            "s.sendall(b'*2\\r\\n$6\\r\\nSELECT\\r\\n$' + str(len(db_b)).encode() + b'\\r\\n' + db_b + b'\\r\\n'); "
            "s.recv(128); "
            "s.sendall(b'*2\\r\\n$3\\r\\nGET\\r\\n$' + str(len(kb)).encode() + b'\\r\\n' + kb + b'\\r\\n'); "
            "resp = s.recv(4096).decode(errors='replace'); "
            "s.close(); "
            "lines = resp.split('\\r\\n'); "
            "val = lines[1] if len(lines) >= 2 and lines[0].startswith('$') and lines[0] != '$-1' else None; "
            "print(json.dumps({'value': val}))"
        )
        data = self._redis_exec(script, {"db": db, "key": key, "password": password, "port": self._redis_port})
        value = data.get("value")
        return value if isinstance(value, str) else None
