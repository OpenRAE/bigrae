"""Dedicated installation intent, independent of runtime bindings and release content."""

from __future__ import annotations

import re
from typing import Annotated, Literal

from pydantic import Field, SerializerFunctionWrapHandler, model_serializer, model_validator

from .contract import _ContractModel
from .onprem_inventory import Address, Network, OnpremInventory, OnpremNetwork, PositiveCount, _usable
from .schema import _validate_domain
from .settings_gcp_deploy import GcpReleaseTrustSettings, OperatorEmail

ONPREM_REFERENCE_PATTERN = (
    r"(?:env:[A-Z][A-Z0-9_]*|file:[A-Za-z0-9_-][A-Za-z0-9_.-]*(?:/[A-Za-z0-9_-][A-Za-z0-9_.-]*)*)"
)
Reference = Annotated[str, Field(pattern="^(?:" + ONPREM_REFERENCE_PATTERN + ")$")]
Digest = Annotated[str, Field(pattern=r"^sha256:[0-9a-f]{64}$")]
_SLUG = r"^[a-z][a-z0-9-]{1,62}$"
_KUBE_NAME = r"^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?$"
_DNS_HOSTNAME = r"^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?(?:\.[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?)+$"
DnsHostname = Annotated[str, Field(min_length=3, max_length=253, pattern=_DNS_HOSTNAME)]
Hostname = Annotated[str, Field(min_length=4, max_length=253, pattern=_DNS_HOSTNAME)]
DutyName = Annotated[str, Field(min_length=1, max_length=32, pattern=r"^[a-z](?:[a-z0-9-]{0,30}[a-z0-9])?$")]
BucketName = Annotated[str, Field(min_length=3, max_length=63, pattern=r"^[a-z0-9][a-z0-9-]{1,61}[a-z0-9]$")]
RatioPercent = Annotated[int, Field(strict=True, ge=50, le=95)]
_FORBIDDEN_JWT_AUDIENCES = frozenset(
    {
        "api",
        "kubernetes.default",
        "kubernetes.default.svc",
        "kubernetes.default.svc.cluster.local",
        "https://kubernetes.default",
        "https://kubernetes.default.svc",
        "https://kubernetes.default.svc.cluster.local",
    }
)
_FORBIDDEN_WORKLOAD_NAMESPACES = frozenset(
    {
        "default",
        "kube-node-lease",
        "kube-public",
        "kube-system",
        "bigrae-system",
        "bigrae-openbao",
        "bigrae-database",
        "cnpg-system",
        "bigrae-foundation-canonical",
        "rook-ceph",
    }
)
_DATABASE_IDENTIFIER = r"^[a-z][a-z0-9_]{0,62}$"
_BACKUP_PREFIX = r"^[a-z0-9](?:[a-z0-9/_-]{0,60}[a-z0-9])?$"
_RESERVED_DATABASE_LOGINS = frozenset(
    {
        "postgres",
        "streaming_replica",
        "portal_runtime",
        "provisioner_lambda",
        "shifter_openfga_owner",
        "shifter_openfga_runtime",
        "shifter_openfga_admin",
        "shifter_keycloak_owner",
        "shifter_keycloak_runtime",
    }
)
DatabaseDuty = Literal[
    "portal_runtime",
    "provisioner_lambda",
    "openfga_runtime",
    "openfga_admin",
    "openfga_migrator",
    "keycloak_runtime",
    "keycloak_migrator",
    "guacamole_admin",
    "application_migrator",
    "backup_recovery",
]
DatabaseIdentifier = Annotated[str, Field(pattern=_DATABASE_IDENTIFIER)]
BackupPrefix = Annotated[str, Field(pattern=_BACKUP_PREFIX)]


class StorageBucketSettings(_ContractModel):
    """One isolated RGW bucket duty with bounded byte and object quotas."""

    duty: DutyName
    name: BucketName
    max_size_gib: PositiveCount
    max_objects: PositiveCount


class StorageSettings(_ContractModel):
    """Typed Rook/Ceph block and RGW object storage intent, without inline secrets."""

    rgw_hostname: Hostname
    rgw_tls_cert_ref: Reference
    rgw_tls_key_ref: Reference
    block_pool_quota_gib: PositiveCount
    object_pool_quota_gib: PositiveCount
    nearfull_percent: RatioPercent = 85
    backfillfull_percent: RatioPercent = 90
    full_percent: RatioPercent = 95
    buckets: list[StorageBucketSettings] = Field(min_length=1, max_length=32)

    @model_validator(mode="after")
    def consistent_storage(self) -> StorageSettings:
        """Require valid DNS naming, ordered full ratios, distinct references, and bounded quotas."""
        _validate_domain(self.rgw_hostname)
        if not (self.nearfull_percent < self.backfillfull_percent < self.full_percent):
            raise ValueError("storage full ratios must satisfy nearfull < backfillfull < full")
        if self.rgw_tls_cert_ref == self.rgw_tls_key_ref:
            raise ValueError("RGW TLS certificate and private key references must differ")
        duties = [bucket.duty for bucket in self.buckets]
        names = [bucket.name for bucket in self.buckets]
        if len(set(duties)) != len(duties) or len(set(names)) != len(names):
            raise ValueError("storage bucket duties and bucket names must be unique")
        if sum(bucket.max_size_gib for bucket in self.buckets) > self.object_pool_quota_gib:
            raise ValueError("bucket size quotas cannot exceed object_pool_quota_gib")
        return self


class FoundationSettings(_ContractModel):
    """Bounded host access and infrastructure destinations, without credentials."""

    operator_user: str = Field(pattern=r"^[a-z_][a-z0-9_-]{0,31}$")
    operator_cidrs: list[Network] = Field(min_length=1, max_length=16)
    dns_servers: list[Address] = Field(min_length=1, max_length=4)
    time_servers: list[Address] = Field(min_length=1, max_length=4)
    mtu: int = Field(strict=True, ge=1280, le=9000)

    @model_validator(mode="after")
    def bounded_operator(self) -> FoundationSettings:
        """Require a non-root account and explicitly bounded management sources."""
        if self.operator_user == "root" or any(network.prefixlen < 8 for network in self.operator_cidrs):
            raise ValueError("foundation requires a non-root operator and bounded management sources")
        return self


class OpenbaoPkiRole(_ContractModel):
    """Exact SAN and key-usage bounds for one internal PKI certificate duty."""

    name: Annotated[str, Field(pattern=_SLUG)]
    allowed_dns_names: list[DnsHostname] = Field(min_length=1, max_length=16)
    allowed_ip_sans: list[Address] = Field(default_factory=list, max_length=16)
    server_flag: bool = Field(default=True, strict=True)
    client_flag: bool = Field(default=False, strict=True)

    @model_validator(mode="after")
    def require_usage_and_unique_sans(self) -> OpenbaoPkiRole:
        """Require at least one TLS key usage and distinct declared SANs."""
        if not self.server_flag and not self.client_flag:
            raise ValueError("PKI role requires server or client key usage")
        if len(set(self.allowed_dns_names)) != len(self.allowed_dns_names) or len(set(self.allowed_ip_sans)) != len(
            self.allowed_ip_sans
        ):
            raise ValueError("PKI role SAN declarations must be distinct")
        return self


class OpenbaoPkiSettings(_ContractModel):
    """Installation intermediate parameters beneath the external offline root."""

    intermediate_common_name: str = Field(min_length=3, max_length=128, pattern=r"^[A-Za-z0-9][A-Za-z0-9 ._-]*$")
    intermediate_ttl_hours: int = Field(strict=True, ge=168, le=87600)
    leaf_ttl_hours: int = Field(strict=True, ge=1, le=2160)
    leaf_max_ttl_hours: int = Field(strict=True, ge=1, le=4320)
    renew_before_hours: int = Field(strict=True, ge=1, le=720)
    overlap_hours: int = Field(strict=True, ge=1, le=720)
    roles: list[OpenbaoPkiRole] = Field(min_length=1, max_length=32)

    @model_validator(mode="after")
    def ordered_lifetimes_and_unique_roles(self) -> OpenbaoPkiSettings:
        """Keep leaf lifetimes below the intermediate and overlap inside lead time."""
        if not (
            self.overlap_hours <= self.renew_before_hours < self.leaf_ttl_hours <= self.leaf_max_ttl_hours
            and self.leaf_max_ttl_hours < self.intermediate_ttl_hours
        ):
            raise ValueError("PKI overlap, renewal lead, leaf TTL, max TTL, and intermediate TTL must be ordered")
        names = [role.name for role in self.roles]
        if len(set(names)) != len(names):
            raise ValueError("PKI role names must be distinct")
        return self


class OpenbaoJwtRole(_ContractModel):
    """Exact Kubernetes service-account binding and duty-scoped OpenBao grants."""

    name: Annotated[str, Field(pattern=_SLUG)]
    namespace: Annotated[str, Field(pattern=_KUBE_NAME)]
    service_account: Annotated[str, Field(pattern=_KUBE_NAME)]
    kv_read_duties: list[Annotated[str, Field(pattern=_SLUG)]] = Field(default_factory=list, max_length=16)
    pki_issue_roles: list[Annotated[str, Field(pattern=_SLUG)]] = Field(default_factory=list, max_length=16)

    @model_validator(mode="after")
    def narrow_workload_identity(self) -> OpenbaoJwtRole:
        """Refuse reserved operator names, default accounts, system namespaces, and empty grants."""
        if self.name == "foundation-operator":
            raise ValueError("foundation-operator is reserved for operator administration")
        if self.service_account == "default" or self.namespace in _FORBIDDEN_WORKLOAD_NAMESPACES:
            raise ValueError("workload JWT roles require a dedicated service account outside system namespaces")
        if not self.kv_read_duties and not self.pki_issue_roles:
            raise ValueError("workload JWT role requires at least one KV read duty or PKI issue role")
        if len(set(self.kv_read_duties)) != len(self.kv_read_duties) or len(set(self.pki_issue_roles)) != len(
            self.pki_issue_roles
        ):
            raise ValueError("workload JWT role grants must not repeat duties")
        return self


class OpenbaoSettings(_ContractModel):
    """Typed P04 OpenBao capacity, JWT authentication, KV version, and PKI bounds."""

    data_size_gib: int = Field(strict=True, ge=4, le=1024)
    audit_size_gib: int = Field(strict=True, ge=2, le=1024)
    jwt_audience: str = Field(pattern=r"^[a-z0-9][a-z0-9._:/-]{2,127}$")
    token_ttl_seconds: int = Field(strict=True, ge=60, le=3600)
    token_max_ttl_seconds: int = Field(strict=True, ge=120, le=14400)
    kv_max_versions: int = Field(strict=True, ge=2, le=16)
    pki: OpenbaoPkiSettings
    jwt_roles: list[OpenbaoJwtRole] = Field(min_length=1, max_length=32)

    @model_validator(mode="after")
    def consistent_roles_and_lifetimes(self) -> OpenbaoSettings:
        """Reject Kubernetes API audiences, inverted TTLs, and undeclared or duplicate role bindings."""
        normalized_audience = self.jwt_audience.rstrip("/")
        if normalized_audience in _FORBIDDEN_JWT_AUDIENCES or "kubernetes.default.svc" in normalized_audience:
            raise ValueError("OpenBao JWT audience must be distinct from Kubernetes API audiences")
        if self.token_max_ttl_seconds < self.token_ttl_seconds:
            raise ValueError("OpenBao token max TTL must be at least token TTL")
        names = [role.name for role in self.jwt_roles]
        subjects = [(role.namespace, role.service_account) for role in self.jwt_roles]
        if len(set(names)) != len(names) or len(set(subjects)) != len(subjects):
            raise ValueError("OpenBao JWT role names and workload subjects must be distinct")
        declared_pki = {role.name for role in self.pki.roles}
        if any(pki_role not in declared_pki for role in self.jwt_roles for pki_role in role.pki_issue_roles):
            raise ValueError("OpenBao JWT role references an undeclared PKI role")
        return self


class DatabaseDutyBinding(_ContractModel):
    """Exact workload identity bound to one separated PostgreSQL duty."""

    duty: DatabaseDuty
    login: DatabaseIdentifier
    database: DatabaseIdentifier
    namespace: Annotated[str, Field(pattern=_KUBE_NAME)]
    service_account: Annotated[str, Field(pattern=_KUBE_NAME)]

    @model_validator(mode="after")
    def narrow_database_binding(self) -> DatabaseDutyBinding:
        """Reject reserved logins, system namespaces, and default service accounts."""
        if self.login in _RESERVED_DATABASE_LOGINS or self.login.startswith(("pg_", "cnpg_", "rds_", "cloudsql")):
            raise ValueError("database workload login must not use a reserved PostgreSQL or group role name")
        if self.service_account == "default" or self.namespace in _FORBIDDEN_WORKLOAD_NAMESPACES:
            raise ValueError("database workload binding requires a dedicated service account outside system namespaces")
        return self


class DatabaseSettings(_ContractModel):
    """Typed P05 CloudNativePG capacity, quorum, database, PKI, and backup intent."""

    storage_size_gib: int = Field(strict=True, ge=20, le=8192)
    wal_size_gib: int = Field(strict=True, ge=5, le=2048)
    instances: Literal[3] = 3
    synchronous_min: int = Field(default=1, strict=True, ge=1, le=2)
    synchronous_max: int = Field(default=2, strict=True, ge=1, le=2)
    max_connections: int = Field(default=200, strict=True, ge=50, le=2000)
    backup_bucket: BucketName
    backup_prefix: BackupPrefix
    backup_retention_days: int = Field(default=30, strict=True, ge=7, le=365)
    application_database: DatabaseIdentifier = "bigrae"
    policy_database: DatabaseIdentifier = "openfga"
    identity_database: DatabaseIdentifier = "keycloak"
    remote_access_database: DatabaseIdentifier = "guacamole"
    server_pki_role: Annotated[str, Field(pattern=_SLUG)]
    client_pki_role: Annotated[str, Field(pattern=_SLUG)]
    workload_bindings: list[DatabaseDutyBinding] = Field(min_length=1, max_length=32)

    @model_validator(mode="after")
    def consistent_database(self) -> DatabaseSettings:
        """Require ordered sync quorum, distinct databases, safe backup prefixes, and valid duty bindings."""
        if not (self.synchronous_min <= self.synchronous_max <= self.instances - 1):
            raise ValueError("synchronous_min <= synchronous_max <= instances - 1 is required")
        if ".." in self.backup_prefix or "//" in self.backup_prefix:
            raise ValueError("backup_prefix must not contain traversal or empty segments")
        databases = (
            self.application_database,
            self.policy_database,
            self.identity_database,
            self.remote_access_database,
        )
        if len(set(databases)) != len(databases):
            raise ValueError("application, policy, identity, and remote-access database names must be distinct")
        if self.server_pki_role == self.client_pki_role:
            raise ValueError("database server and client PKI roles must be distinct")
        allowed_by_duty: dict[DatabaseDuty, str] = {
            "portal_runtime": self.application_database,
            "provisioner_lambda": self.application_database,
            "application_migrator": self.application_database,
            "openfga_runtime": self.policy_database,
            "openfga_admin": self.policy_database,
            "openfga_migrator": self.policy_database,
            "keycloak_runtime": self.identity_database,
            "keycloak_migrator": self.identity_database,
            "guacamole_admin": self.remote_access_database,
            "backup_recovery": self.application_database,
        }
        logins = [binding.login for binding in self.workload_bindings]
        subjects = [(binding.duty, binding.namespace, binding.service_account) for binding in self.workload_bindings]
        if len(set(logins)) != len(logins) or len(set(subjects)) != len(subjects):
            raise ValueError("database workload logins and duty bindings must be distinct")
        for binding in self.workload_bindings:
            if binding.database != allowed_by_duty[binding.duty]:
                raise ValueError("database workload binding targets a database outside its duty")
        return self


_QUEUE_NAME = r"^[a-z0-9][a-z0-9._-]{0,63}$"
_VHOST_NAME = r"^[a-z0-9][a-z0-9_-]{0,31}$"
QueueName = Annotated[str, Field(min_length=1, max_length=64, pattern=_QUEUE_NAME)]
VhostName = Annotated[str, Field(min_length=1, max_length=32, pattern=_VHOST_NAME)]
ByteQuota = Annotated[int, Field(strict=True, ge=1024, le=64 * 1024 * 1024 * 1024)]


class RabbitmqQueueDuty(_ContractModel):
    """One bounded quorum-queue duty with non-cyclic dead-letter protection."""

    name: DutyName
    vhost: VhostName
    queue_name: QueueName
    dead_letter_exchange: QueueName
    dead_letter_queue: QueueName
    max_length: PositiveCount
    max_length_bytes: ByteQuota
    delivery_limit: int = Field(strict=True, ge=1, le=20)
    dead_letter_max_length: PositiveCount
    dead_letter_max_length_bytes: ByteQuota

    @model_validator(mode="after")
    def reject_cyclic_dead_letter(self) -> RabbitmqQueueDuty:
        """Prevent a queue from dead-lettering directly back to itself."""
        if self.dead_letter_queue == self.queue_name:
            raise ValueError("dead_letter_queue must differ from queue_name")
        return self


class RabbitmqSettings(_ContractModel):
    """Typed P06 RabbitMQ quorum-queue capacity, limits, and duty declarations."""

    namespace: Annotated[str, Field(pattern=_KUBE_NAME)] = "bigrae-rabbitmq"
    hostname: Hostname
    storage_size_gib: int = Field(strict=True, ge=10, le=2048)
    max_message_bytes: int = Field(strict=True, ge=1024, le=16 * 1024 * 1024)
    max_connections: int = Field(strict=True, ge=16, le=4096)
    max_channels_per_connection: int = Field(strict=True, ge=1, le=256)
    prefetch_count: int = Field(strict=True, ge=1, le=256)
    memory_high_watermark_percent: int = Field(default=60, strict=True, ge=40, le=80)
    disk_free_limit_gib: int = Field(strict=True, ge=2, le=512)
    queue_duties: list[RabbitmqQueueDuty] = Field(min_length=1, max_length=16)

    @model_validator(mode="after")
    def consistent_queue_duties(self) -> RabbitmqSettings:
        """Require distinct duties, unique queue names per vhost, and acyclic DLQ routing."""
        _validate_domain(self.hostname)
        if self.namespace in _FORBIDDEN_WORKLOAD_NAMESPACES:
            raise ValueError("RabbitMQ namespace must be dedicated and outside system namespaces")
        if self.disk_free_limit_gib >= self.storage_size_gib:
            raise ValueError("RabbitMQ disk_free_limit_gib must be less than storage_size_gib")
        duty_names = [duty.name for duty in self.queue_duties]
        if len(set(duty_names)) != len(duty_names):
            raise ValueError("RabbitMQ queue duty names must be unique")
        active = {(duty.vhost, duty.queue_name) for duty in self.queue_duties}
        dead = {(duty.vhost, duty.dead_letter_queue) for duty in self.queue_duties}
        exchanges = {(duty.vhost, duty.dead_letter_exchange) for duty in self.queue_duties}
        generated_exchanges = {
            (duty.vhost, name)
            for duty in self.queue_duties
            for name in (f"{duty.queue_name}.exchange", f"{duty.queue_name}.p06-probe.exchange")
        }
        probes = {(duty.vhost, f"{duty.queue_name}.p06-probe") for duty in self.queue_duties}
        if len(active) != len(self.queue_duties) or len(dead) != len(self.queue_duties):
            raise ValueError("RabbitMQ queue and dead-letter names must be unique within each vhost")
        if len(exchanges) != len(self.queue_duties):
            raise ValueError("RabbitMQ dead-letter exchanges must be unique within each vhost")
        if exchanges & generated_exchanges:
            raise ValueError(
                "RabbitMQ dead-letter exchanges must not collide with derived publisher or probe exchanges"
            )
        if active & dead:
            raise ValueError("RabbitMQ dead-letter queues must not overlap active queues in the same vhost")
        if probes & (active | dead):
            raise ValueError("RabbitMQ active and dead-letter queues must not collide with derived .p06-probe queues")
        return self


class RedisSettings(_ContractModel):
    """Typed P06 authenticated TLS Redis advisory-cache bounds (DB 0 Channels, DB 1 admission)."""

    namespace: Annotated[str, Field(pattern=_KUBE_NAME)] = "bigrae-redis"
    hostname: Hostname
    max_memory_mib: int = Field(strict=True, ge=128, le=65536)
    memory_limit_mib: int = Field(strict=True, ge=256, le=131072)
    max_clients: int = Field(strict=True, ge=16, le=4096)
    eviction_policy: Literal["noeviction", "volatile-lru", "volatile-ttl"] = "noeviction"
    storage_size_gib: int | None = Field(default=None, strict=True, ge=2, le=512)

    @model_validator(mode="after")
    def consistent_redis_bounds(self) -> RedisSettings:
        """Require a dedicated namespace, valid DNS name, and headroom above maxmemory."""
        _validate_domain(self.hostname)
        if self.namespace in _FORBIDDEN_WORKLOAD_NAMESPACES:
            raise ValueError("Redis namespace must be dedicated and outside system namespaces")
        if self.memory_limit_mib <= self.max_memory_mib:
            raise ValueError("Redis memory_limit_mib must exceed max_memory_mib")
        return self


class MessagingSettings(_ContractModel):
    """Closed P06 RabbitMQ quorum-queue and authenticated TLS Redis settings."""

    rabbitmq: RabbitmqSettings
    redis: RedisSettings
    rotation_overlap_seconds: int = Field(default=3600, strict=True, ge=60, le=86400)

    @model_validator(mode="after")
    def distinct_services(self) -> MessagingSettings:
        """Keep RabbitMQ and Redis isolated in distinct namespaces and hostnames."""
        if self.rabbitmq.namespace == self.redis.namespace:
            raise ValueError("RabbitMQ and Redis must use distinct namespaces")
        if self.rabbitmq.hostname == self.redis.hostname:
            raise ValueError("RabbitMQ and Redis must use distinct hostnames")
        return self


_PVE_USER = r"^[a-z][a-z0-9._-]{1,31}@pve$"
_PVE_ID = r"^[a-zA-Z][a-zA-Z0-9_-]{1,31}$"
_ZFS_NAME = r"^[a-z][a-z0-9_-]{1,47}$"
_SDN_ID = r"^[a-z][a-z0-9]{1,5}$"
_RESERVED_PVE_USERS = frozenset({"root@pam", "root@pve"})


class RangeSettings(_ContractModel):
    """Typed P12 standalone Proxmox host, ZFS mirror, API identity, and slot bounds."""

    operator_user: str = Field(pattern=r"^[a-z_][a-z0-9_-]{0,31}$")
    operator_cidrs: list[Network] = Field(min_length=1, max_length=16)
    dns_servers: list[Address] = Field(min_length=1, max_length=4)
    time_servers: list[Address] = Field(min_length=1, max_length=4)
    mtu: int = Field(strict=True, ge=1280, le=9000)
    zfs_pool_name: str = Field(pattern=_ZFS_NAME)
    zfs_dataset_name: str = Field(pattern=_ZFS_NAME)
    storage_id: str = Field(pattern=_PVE_ID)
    template_storage_id: str = Field(pattern=_PVE_ID)
    vm_pool_id: str = Field(pattern=_PVE_ID)
    runtime_user: str = Field(pattern=_PVE_USER)
    runtime_token_id: str = Field(pattern=_PVE_ID)
    runtime_role_id: str = Field(pattern=_PVE_ID)
    api_port: int = Field(default=8006, strict=True, ge=1, le=65535)
    api_ca_bundle_ref: Reference
    api_tls_cert_ref: Reference | None = None
    api_tls_key_ref: Reference | None = None
    zfs_unlock_key_ref: Reference
    reserve_vcpu: PositiveCount
    reserve_memory_gib: PositiveCount
    reserve_storage_gib: PositiveCount
    min_free_storage_gib: PositiveCount
    zone_name: str = Field(pattern=r"^[a-z][a-z0-9]{1,7}$")
    vnet_prefix: str = Field(pattern=_SDN_ID)

    @model_validator(mode="after")
    def bounded_range_settings(self) -> RangeSettings:
        """Reject root operators/users, paired-ref mismatches, and reused storage or secret references."""
        if self.operator_user == "root" or any(network.prefixlen < 8 for network in self.operator_cidrs):
            raise ValueError("range hosts require a non-root operator and bounded management sources")
        if self.runtime_user in _RESERVED_PVE_USERS:
            raise ValueError("runtime Proxmox API user must not be root")
        if (self.api_tls_cert_ref is None) != (self.api_tls_key_ref is None):
            raise ValueError("API TLS certificate and private key references must be supplied together")
        if self.storage_id == self.template_storage_id:
            raise ValueError("guest storage_id and template_storage_id must differ")
        secret_refs = [self.api_ca_bundle_ref, self.zfs_unlock_key_ref]
        if self.api_tls_cert_ref is not None and self.api_tls_key_ref is not None:
            secret_refs.extend((self.api_tls_cert_ref, self.api_tls_key_ref))
        if len(set(secret_refs)) != len(secret_refs):
            raise ValueError("range host CA, TLS, and ZFS unlock key references must be distinct")
        return self


KEYCLOAK_NAMESPACE = "bigrae-identity"
KEYCLOAK_APPLICATION_DUTY = "identity-application"
KEYCLOAK_SERVICE_DUTY_PREFIX = "identity-service-"
KEYCLOAK_BUILT_IN_CLIENTS = frozenset({"browser", "status"})
_KEYCLOAK_SERVICE_NAMES = frozenset(
    {f"keycloak.{KEYCLOAK_NAMESPACE}.svc", f"keycloak.{KEYCLOAK_NAMESPACE}.svc.cluster.local"}
)


class NativeUserSettings(_ContractModel):
    """One native Keycloak user that the installer creates without a stored password."""

    username: str = Field(pattern=r"^[a-z][a-z0-9._-]{1,62}$")
    email: OperatorEmail


class IdentitySettings(_ContractModel):
    """Typed P07 Keycloak realm, first users, service clients, and finite credential limits."""

    realm: str = Field(pattern=_SLUG)
    public_hostname: DnsHostname
    server_pki_role: Annotated[str, Field(pattern=_SLUG)]
    replicas: int = Field(default=2, strict=True, ge=2, le=3)
    access_token_seconds: int = Field(default=300, strict=True, ge=60, le=600)
    rotation_overlap_seconds: int = Field(default=3600, strict=True, ge=600, le=86400)
    realm_administrator: NativeUserSettings
    application_administrator: NativeUserSettings
    service_clients: list[Annotated[str, Field(pattern=r"^[a-z][a-z0-9-]{1,39}$")]] = Field(
        default_factory=list, max_length=16
    )

    @model_validator(mode="after")
    def separate_identities(self) -> IdentitySettings:
        """Refuse the built-in realm, one person in both administrator duties, and repeated clients."""
        if self.realm == "master":
            raise ValueError("identity realm must not be the built-in administration realm")
        first, second = self.realm_administrator, self.application_administrator
        if first.username == second.username or first.email.casefold() == second.email.casefold():
            raise ValueError("realm and application administrators must be separate native users")
        if len(set(self.service_clients)) != len(self.service_clients):
            raise ValueError("identity service clients must be distinct")
        if KEYCLOAK_BUILT_IN_CLIENTS & set(self.service_clients):
            raise ValueError("browser and status are reserved identity client names")
        return self


class OnpremSettings(_ContractModel):
    """Closed operator inputs; no inline credentials or implicit trust bypass."""

    inventory: OnpremInventory
    network: OnpremNetwork
    ca_bundle_ref: Reference
    release_manifest_digest: Digest
    release_trust: GcpReleaseTrustSettings
    foundation: FoundationSettings | None = None
    storage: StorageSettings | None = None
    openbao: OpenbaoSettings | None = None
    database: DatabaseSettings | None = None
    messaging: MessagingSettings | None = None
    range_hosts: RangeSettings | None = None
    identity: IdentitySettings | None = None

    @model_serializer(mode="wrap")
    def omit_unset_identity(self, handler: SerializerFunctionWrapHandler) -> dict[str, object]:
        """Keep the configuration binding of an installation that predates the identity section."""
        value: dict[str, object] = handler(self)
        if self.identity is None:
            value.pop("identity", None)
        return value

    @model_validator(mode="after")
    def management_membership(self) -> OnpremSettings:
        """Require each host endpoint to belong to the management segment."""
        if not all(self.network.admits_management(host.management_address) for host in self.inventory.hosts()):
            raise ValueError("host management addresses must be usable management-segment addresses")
        bindings = [host.platform_address for host in self.inventory.platform_hosts]
        self._validate_platform_addresses(bindings)
        if self.openbao is not None and self.foundation is None:
            raise ValueError("OpenBao settings require explicit foundation bindings")
        if self.foundation is not None:
            self._foundation_bindings(bindings)
        if self.storage is not None:
            self._storage_bindings()
        if self.openbao is not None:
            self._openbao_network_bindings()
        if self.database is not None:
            self._database_bindings()
        self._extension_bindings()
        return self

    def _extension_bindings(self) -> None:
        """Validate the optional stages that extend an installed foundation."""
        if self.messaging is not None:
            self._messaging_bindings()
        if self.range_hosts is not None:
            self._range_bindings()
        if self.identity is not None:
            self._identity_bindings(self.identity)

    def _validate_platform_addresses(self, bindings: list[object]) -> None:
        """Require distinct usable platform segment addresses that exclude the VIP."""
        assigned = [address for address in bindings if address is not None]
        if len(set(assigned)) != len(assigned) or any(
            not _usable(address, self.network.platform_cidr) or address == self.network.platform_vip
            for address in assigned
        ):
            raise ValueError("platform addresses must be distinct usable platform addresses excluding the VIP")

    def _storage_bindings(self) -> None:
        """Require explicit foundation bindings and distinct RGW TLS secret references."""
        if self.storage is None:
            return
        if self.foundation is None:
            raise ValueError("storage installation requires explicit foundation bindings")
        if self.ca_bundle_ref in (self.storage.rgw_tls_cert_ref, self.storage.rgw_tls_key_ref):
            raise ValueError("RGW TLS references must be distinct from ca_bundle_ref")

    def _openbao_network_bindings(self) -> None:
        """Admit PKI IP SANs only on trusted management, platform, or Service segments."""
        openbao = self.openbao
        if openbao is None:
            raise ValueError("OpenBao network bindings require settings.openbao")
        trusted = (self.network.management_cidr, self.network.platform_cidr, self.network.service_cidr)
        for role in openbao.pki.roles:
            if any(not any(_usable(ip, segment) for segment in trusted) for ip in role.allowed_ip_sans):
                raise ValueError("OpenBao PKI IP SANs must belong to trusted management, platform, or service networks")

    def _validate_database_pki_roles(self, database: DatabaseSettings, openbao: OpenbaoSettings) -> None:
        """Require server-only SAN coverage and client-only DNS identity on declared PKI roles."""
        roles_by_name = {role.name: role for role in openbao.pki.roles}
        if database.server_pki_role not in roles_by_name or database.client_pki_role not in roles_by_name:
            raise ValueError("database PKI roles must match declared openbao.pki.roles entries")
        server_role = roles_by_name[database.server_pki_role]
        required_server_sans = {
            "bigrae-postgres-rw.bigrae-database.svc",
            "bigrae-postgres-rw.bigrae-database.svc.cluster.local",
            "bigrae-postgres-ro.bigrae-database.svc",
            "bigrae-postgres-ro.bigrae-database.svc.cluster.local",
        }
        if not server_role.server_flag or server_role.client_flag:
            raise ValueError("database server_pki_role must be server-only")
        if not required_server_sans.issubset(set(server_role.allowed_dns_names)):
            raise ValueError("database server_pki_role allowed_dns_names must cover all four service SANs")
        client_role = roles_by_name[database.client_pki_role]
        if not client_role.client_flag or client_role.server_flag:
            raise ValueError("database client_pki_role must be client-only")
        if not client_role.allowed_dns_names:
            raise ValueError("database client_pki_role must declare at least one allowed DNS identity")

    def _database_bindings(self) -> None:
        """Require P02/P03/P04 prerequisites, declared backup bucket, and compatible PKI roles."""
        database = self.database
        if database is None:
            return
        if self.foundation is None or self.storage is None or self.openbao is None:
            raise ValueError("database installation requires explicit foundation, storage, and openbao bindings")
        backup_buckets = {bucket.name for bucket in self.storage.buckets if bucket.duty == "database-backups"}
        if database.backup_bucket not in backup_buckets:
            raise ValueError("database backup_bucket must match a declared storage bucket with duty database-backups")
        self._validate_database_pki_roles(database, self.openbao)

    def _messaging_bindings(self) -> None:
        """Require completed P02/P03/P04 dependencies and non-colliding service hostnames."""
        messaging = self.messaging
        if messaging is None:
            return
        if self.foundation is None or self.storage is None or self.openbao is None:
            raise ValueError("messaging settings require explicit foundation, storage, and openbao bindings")
        if self.storage.rgw_hostname in (messaging.rabbitmq.hostname, messaging.redis.hostname):
            raise ValueError("messaging hostnames must be distinct from storage.rgw_hostname")

    def _identity_bindings(self, identity: IdentitySettings) -> None:
        """Require the earlier stages, an exact server certificate, and separate SQL and secret readers."""
        if self.foundation is None or self.storage is None or self.openbao is None or self.database is None:
            raise ValueError("identity installation requires foundation, storage, openbao, and database bindings")
        if identity.public_hostname == self.storage.rgw_hostname:
            raise ValueError("identity public_hostname must differ from the RGW hostname")
        self._identity_server_role(identity, self.openbao)
        self._identity_database_duties(self.database)
        self._identity_secret_readers(identity, self.openbao)

    @staticmethod
    def _identity_server_role(identity: IdentitySettings, openbao: OpenbaoSettings) -> None:
        """Require one server-only PKI role for exactly the public and internal Keycloak hosts."""
        role = next((item for item in openbao.pki.roles if item.name == identity.server_pki_role), None)
        if role is None or not role.server_flag or role.client_flag:
            raise ValueError("identity server_pki_role must match a declared server-only PKI role")
        if set(role.allowed_dns_names) != {identity.public_hostname, *_KEYCLOAK_SERVICE_NAMES}:
            raise ValueError("identity server_pki_role must name only the public and internal Keycloak hosts")

    @staticmethod
    def _identity_secret_readers(identity: IdentitySettings, openbao: OpenbaoSettings) -> None:
        """Require one separate OpenBao reader for each identity credential duty."""
        service_duties = [KEYCLOAK_SERVICE_DUTY_PREFIX + name for name in identity.service_clients]
        credential_duties = {KEYCLOAK_APPLICATION_DUTY, *service_duties}
        for duty in credential_duties:
            if sum(duty in item.kv_read_duties for item in openbao.jwt_roles) != 1:
                raise ValueError("each identity credential duty requires exactly one OpenBao JWT role")
        if any(len(credential_duties & set(item.kv_read_duties)) > 1 for item in openbao.jwt_roles):
            raise ValueError("an OpenBao JWT role can read only one identity credential duty")

    @staticmethod
    def _identity_database_duties(database: DatabaseSettings) -> None:
        """Require one runtime and one migration login with separate accounts in the identity namespace."""
        accounts: set[str] = set()
        for duty in ("keycloak_runtime", "keycloak_migrator"):
            found = [item for item in database.workload_bindings if item.duty == duty]
            if len(found) != 1 or found[0].namespace != KEYCLOAK_NAMESPACE:
                raise ValueError("identity requires one runtime and one migration database binding in its namespace")
            accounts.add(found[0].service_account)
        if len(accounts) != 2:
            raise ValueError("identity runtime and migration duties require separate service accounts")

    def _foundation_bindings(self, bindings: list[object]) -> None:
        """Validate complete bindings and exclude participant-controlled destinations."""
        foundation = self.foundation
        if foundation is None:
            raise ValueError("foundation bindings require settings.foundation")
        if self.network.service_cidr.num_addresses < 16 or self.network.pod_cidr.num_addresses < 1024:
            raise ValueError("foundation networks must fit cluster DNS and three default node Pod allocations")
        if any(address is None for address in bindings) or any(
            re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", host.name) is None
            for host in self.inventory.platform_hosts
        ):
            raise ValueError("foundation requires three platform bindings and Kubernetes-compatible node names")
        denied = (
            self.network.participant_cidr,
            self.network.range_transit_cidr,
            self.network.pod_cidr,
            self.network.service_cidr,
        )
        if any(source.overlaps(segment) for source in foundation.operator_cidrs for segment in denied):
            raise ValueError("operator sources cannot overlap workload or participant segments")
        endpoints = [*foundation.dns_servers, *foundation.time_servers]
        trusted = (self.network.management_cidr, self.network.platform_cidr)
        if any(not any(_usable(address, segment) for segment in trusted) for address in endpoints):
            raise ValueError("DNS and time endpoints must be usable trusted infrastructure addresses")

    def _range_slot_capacity(self, range_cfg: RangeSettings, transit_addrs: list[object]) -> None:
        """Verify aggregate network slots fit remaining transit pool and Proxmox 8-char VNet limits."""
        occupied = sum(
            1
            for address in transit_addrs
            if address is not None and self.network.range_pool_start <= address <= self.network.range_pool_end
        )
        pool_size = int(self.network.range_pool_end) - int(self.network.range_pool_start) + 1 - occupied
        hosts = self.inventory.range_hosts
        if sum(host.network_slot_limit for host in hosts) > pool_size:
            raise ValueError("aggregate range network_slot_limit exceeds declared range transit pool")
        if any(len(f"{range_cfg.vnet_prefix}{slot}") > 8 for host in hosts for slot in range(host.network_slot_limit)):
            raise ValueError("generated Proxmox VNet names must be at most 8 characters")

    def _range_bindings(self) -> None:
        """Enforce exact mirror disks, safe aliases, transit bindings, and aggregate slot pool bounds."""
        range_cfg = self.range_hosts
        if range_cfg is None:
            return
        hosts = self.inventory.range_hosts
        if any(len(host.data_disk_serials) != 2 for host in hosts):
            raise ValueError("range hosts require an exact two-disk mirror pair")
        if any(re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", host.name) is None for host in hosts):
            raise ValueError("range host names must be safe SSH and Ansible aliases")
        transit_addrs = [host.range_transit_address for host in hosts]
        if any(address is None for address in transit_addrs) or len(set(transit_addrs)) != len(transit_addrs):
            raise ValueError("range hosts require distinct paired transit addresses and interfaces")
        if any(
            not _usable(address, self.network.range_transit_cidr) for address in transit_addrs if address is not None
        ):
            raise ValueError("range transit addresses must be usable range_transit_cidr addresses")
        denied = (self.network.participant_cidr, self.network.pod_cidr, self.network.service_cidr)
        if any(source.overlaps(segment) for source in range_cfg.operator_cidrs for segment in denied):
            raise ValueError("range operator sources cannot overlap workload or participant segments")
        endpoints = [*range_cfg.dns_servers, *range_cfg.time_servers]
        trusted = (self.network.management_cidr, self.network.platform_cidr)
        if any(not any(_usable(address, segment) for segment in trusted) for address in endpoints):
            raise ValueError("range host DNS and time endpoints must be usable trusted infrastructure addresses")
        self._range_slot_capacity(range_cfg, list(transit_addrs))
