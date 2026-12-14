"""Closed contracts for participant-held remote-access credentials.

Only non-secret binding metadata crosses the range-substrate boundary. Profile
content is resolved from the provider secret store and validated in memory at
the Engine access boundary before delivery.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Annotated, Protocol, cast
from uuid import UUID

from pydantic import AfterValidator, BaseModel, BeforeValidator, Field, TypeAdapter

from shared.contracts.model_validation import CLOSED_STRICT, STRICT, Port, PositiveInt, UuidValue, validate_contract

OPENVPN_CAPABILITY_VERSION = "openvpn-capability-v1"
OPENVPN_MULTI_CAPABILITY_VERSION = "openvpn-capability-v2"
OPENVPN_BINDING_VERSION = "openvpn-binding-v1"
OPENVPN_PRINCIPAL_BINDING_VERSION = "openvpn-binding-v2"
OPENVPN_MULTI_BINDING_VERSION = "openvpn-binding-v3"
OPENVPN_MULTI_PRINCIPAL_BINDING_VERSION = "openvpn-binding-v4"
OPENVPN_PROFILE_VERSION = "openvpn-profile-v1"
OPENVPN_PROFILE_MEDIA_TYPE = "application/x-openvpn-profile"
OPENVPN_PROFILE_MAX_BYTES = 64 * 1024

# The exact single-instance member key emitted for a declared RAES node.
RAES_MEMBER_TARGET_PATTERN = r"provision\.node\.[a-z0-9](?:[a-z0-9_-]{0,62})(?:\.[a-z0-9](?:[a-z0-9_-]{0,62})){0,7}#0"
_RAES_MEMBER_TARGET_RE = re.compile(rf"^{RAES_MEMBER_TARGET_PATTERN}$")
# A terminal target is either a legacy UUID-shaped instance id or an RAES member
# key.  Keep this closed segment grammar shared by routing and the temporary-CTF
# account boundary so neither surface admits a broader path than the other.
TERMINAL_TARGET_SEGMENT_PATTERN = rf"(?:[a-f0-9-]+|{RAES_MEMBER_TARGET_PATTERN})"
TERMINAL_TARGET_PATH_RE = re.compile(rf"^/ws/terminal/{TERMINAL_TARGET_SEGMENT_PATTERN}/$")


class PrincipalCredentialRequired(PermissionError):
    """Historical human attribution cannot authorize a principal-owned guest."""


_BINDING_VERSIONS = frozenset(
    {
        OPENVPN_BINDING_VERSION,
        OPENVPN_PRINCIPAL_BINDING_VERSION,
        OPENVPN_MULTI_BINDING_VERSION,
        OPENVPN_MULTI_PRINCIPAL_BINDING_VERSION,
    }
)
OPENVPN_CAPABILITY_MAX_WINDOW = timedelta(days=397)
_HOST_RE = re.compile(
    r"(?=.{1,253}\Z)"
    r"(?:[a-zA-Z0-9](?:[a-zA-Z0-9-]{0,61}[a-zA-Z0-9])?)"
    r"(?:\.(?:[a-zA-Z0-9](?:[a-zA-Z0-9-]{0,61}[a-zA-Z0-9])?))*\Z"
)
#: Subject common name of the shared pool server certificate; clients pin it (#2480).
OPENVPN_SERVER_NAME = "shifter-openvpn-server"
_INLINE_BLOCKS = frozenset({"ca", "cert", "key", "tls-crypt"})
_NO_ARGUMENT_DIRECTIVES = frozenset({"client", "nobind", "persist-key", "persist-tun", "auth-nocache"})
_ONE_ARGUMENT_DIRECTIVES = {
    "dev": frozenset({"tun"}),
    "proto": frozenset({"udp", "udp4"}),
    "mssfix": frozenset({"1300"}),
    "resolv-retry": frozenset({"infinite"}),
    "remote-cert-tls": frozenset({"server"}),
    "verb": frozenset({"3"}),
    "auth": frozenset({"SHA256"}),
    "cipher": frozenset({"AES-256-GCM"}),
    "tls-version-min": frozenset({"1.2"}),
}


class TerminalConnection(Protocol):
    """Behavioral contract for an interactive terminal connection."""

    @property
    def is_connected(self) -> bool:
        """Return whether the terminal transport remains connected."""
        ...

    async def connect(self) -> None:
        """Establish the terminal connection."""
        ...

    async def disconnect(self) -> None:
        """Close the terminal connection."""
        ...

    async def send(self, data: bytes) -> None:
        """Send terminal input bytes."""
        ...

    async def receive(self, timeout: float = 0.1) -> bytes:
        """Receive terminal output bytes."""
        ...

    def at_eof(self) -> bool:
        """Return whether the remote terminal output stream reached EOF."""
        ...

    async def resize(self, cols: int, rows: int) -> None:
        """Resize the remote pseudo-terminal."""
        ...


class TerminalConnectionFactory(Protocol):
    """Constructs a fresh :class:`TerminalConnection` from authorized facts.

    The injection seam for interactive terminal access (issue #993). It is
    handed the already-authorized, already-resolved connection facts and returns
    a not-yet-connected :class:`TerminalConnection`. Production supplies a real
    SSH transport; a consumer test supplies a fake without patching the SSH
    library or bypassing the workspace/runtime authorization that runs before
    the factory is invoked. This types the constructor callable beside the one
    behavioral protocol; it does not duplicate that contract.
    """

    def __call__(
        self,
        *,
        host: str,
        port: int,
        username: str,
        private_key: str,
        host_public_key: str,
        session_id: str | None,
    ) -> TerminalConnection:
        """Return a fresh terminal connection for the authorized target."""
        ...


class OpenVpnBindingError(ValueError):
    """A remote-access binding or resolved profile violated its closed shape."""


@dataclass(frozen=True)
class OpenVpnBinding:
    """Validated non-secret OpenVPN access metadata for one range generation."""

    generation: UUID
    owner_user_id: int | None
    target_refs: tuple[str, ...]
    endpoint: str
    port: int
    secret_ref: str
    ready: bool
    channel: str = "openvpn"
    version: str = OPENVPN_BINDING_VERSION
    profile_version: str = OPENVPN_PROFILE_VERSION
    owner_principal_uuid: UUID | None = None

    @property
    def target_ref(self) -> str:
        """Return the sole authorized target for a legacy single-target binding."""
        if len(self.target_refs) != 1:
            raise OpenVpnBindingError("binding does not authorize exactly one target")
        return self.target_refs[0]


@dataclass(frozen=True)
class OpenVpnCapability:
    """Server-issued authorization to provision one generation-bound VPN edge."""

    target_refs: tuple[str, ...]
    teardown_at: datetime
    channel: str = "openvpn"
    version: str = OPENVPN_CAPABILITY_VERSION

    @property
    def target_ref(self) -> str:
        """Return the sole authorized target for a legacy single-target capability."""
        if len(self.target_refs) != 1:
            raise OpenVpnBindingError("capability does not authorize exactly one target")
        return self.target_refs[0]

    def as_dict(self) -> dict[str, object]:
        """Return the canonical JSON representation persisted by Engine."""
        target_field = (
            {"target_ref": self.target_ref}
            if self.version == OPENVPN_CAPABILITY_VERSION
            else {"target_refs": list(self.target_refs)}
        )
        return {
            "version": self.version,
            "channel": self.channel,
            **target_field,
            "teardown_at": self.teardown_at.isoformat().replace("+00:00", "Z"),
        }


@dataclass(frozen=True)
class OpenVpnProfile:
    """In-memory profile returned only after current access checks pass."""

    content: bytes
    generation: UUID
    profile_version: str


def _target_ref(value: object) -> str:
    """Return a canonical legacy instance UUID or an exact RAES member key."""
    if isinstance(value, str) and _RAES_MEMBER_TARGET_RE.fullmatch(value):
        return value
    try:
        return str(UUID(str(value)))
    except ValueError:
        raise ValueError("must be an instance UUID or an RAES member key") from None


def _canonical_targets(value: list[str]) -> list[str]:
    """Require a sorted, duplicate-free target collection."""
    if value != sorted(set(value)):
        raise ValueError("must be sorted and unique")
    return value


def _utc_timestamp(value: object) -> datetime:
    """Parse one canonical timezone-aware RFC 3339 timestamp at UTC."""
    message = "must be a UTC RFC 3339 timestamp"
    if not isinstance(value, str) or not value or value != value.strip():
        raise ValueError(message)
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        raise ValueError(message) from None
    if parsed.tzinfo is None or parsed.utcoffset() != timedelta(0):
        raise ValueError(message)
    return parsed.astimezone(UTC)


def _openvpn_channel(value: str) -> str:
    """Require the OpenVPN channel."""
    if value != "openvpn":
        raise ValueError("must be openvpn")
    return value


def _endpoint(value: str) -> str:
    """Require a bounded hostname or address endpoint."""
    if not _HOST_RE.fullmatch(value):
        raise ValueError("must be a bounded hostname or address")
    return value


def _supported(versions: frozenset[str]) -> AfterValidator:
    """Return a validator that admits only a supported contract version."""

    def _version(value: str) -> str:
        """Admit ``value`` only if it is a supported version."""
        if value not in versions:
            raise ValueError("is unsupported")
        return value

    return AfterValidator(_version)


_TargetRef = Annotated[str, BeforeValidator(_target_ref)]
_TargetRefs = Annotated[list[_TargetRef], Field(min_length=2, max_length=64), AfterValidator(_canonical_targets)]
_UtcTimestamp = Annotated[datetime, BeforeValidator(_utc_timestamp)]
_Channel = Annotated[str, AfterValidator(_openvpn_channel)]
_Endpoint = Annotated[str, AfterValidator(_endpoint)]
_SecretRef = Annotated[str, Field(min_length=1, max_length=500, pattern=r"^\S(?:[^\r\n]*\S)?$")]
_TARGET_REF: TypeAdapter[str] = TypeAdapter(_TargetRef, config=STRICT)
_TARGET_SET: TypeAdapter[list[str]] = TypeAdapter(
    Annotated[list[_TargetRef], Field(min_length=1, max_length=64)], config=STRICT
)


class _Capability(BaseModel):
    """A single-target OpenVPN capability."""

    model_config = CLOSED_STRICT

    version: Annotated[str, _supported(frozenset({OPENVPN_CAPABILITY_VERSION}))]
    channel: _Channel
    target_ref: _TargetRef
    teardown_at: _UtcTimestamp


class _MultiCapability(BaseModel):
    """A multi-target OpenVPN capability."""

    model_config = CLOSED_STRICT

    version: Annotated[str, _supported(frozenset({OPENVPN_MULTI_CAPABILITY_VERSION}))]
    channel: _Channel
    target_refs: _TargetRefs
    teardown_at: _UtcTimestamp


class _Realization(BaseModel):
    """What the provisioner realized for one generation; ownership is deliberately absent."""

    model_config = CLOSED_STRICT

    generation: UuidValue
    target_ref: _TargetRef
    endpoint: _Endpoint
    port: Port
    secret_ref: _SecretRef


class _MultiRealization(BaseModel):
    """What the provisioner realized for a multi-target generation; ownership is deliberately absent."""

    model_config = CLOSED_STRICT

    generation: UuidValue
    target_refs: _TargetRefs
    endpoint: _Endpoint
    port: Port
    secret_ref: _SecretRef


class _BindingFields(BaseModel):
    """The fields that every OpenVPN binding version carries."""

    model_config = CLOSED_STRICT

    version: Annotated[str, _supported(_BINDING_VERSIONS)]
    channel: _Channel
    generation: UuidValue
    endpoint: _Endpoint
    port: Port
    profile_version: Annotated[str, _supported(frozenset({OPENVPN_PROFILE_VERSION}))]
    secret_ref: _SecretRef
    ready: bool


class _Binding(_BindingFields):
    """A single-target binding owned by a user ID."""

    owner_user_id: PositiveInt
    target_ref: _TargetRef


class _PrincipalBinding(_BindingFields):
    """A single-target binding owned by a principal UUID."""

    owner_principal_uuid: UuidValue
    target_ref: _TargetRef


class _MultiBinding(_BindingFields):
    """A multi-target binding owned by a user ID."""

    owner_user_id: PositiveInt
    target_refs: _TargetRefs


class _MultiPrincipalBinding(_BindingFields):
    """A multi-target binding owned by a principal UUID."""

    owner_principal_uuid: UuidValue
    target_refs: _TargetRefs


_AnyBinding = _Binding | _PrincipalBinding | _MultiBinding | _MultiPrincipalBinding
_BINDING_MODELS: dict[object, type[_AnyBinding]] = {
    OPENVPN_PRINCIPAL_BINDING_VERSION: _PrincipalBinding,
    OPENVPN_MULTI_BINDING_VERSION: _MultiBinding,
    OPENVPN_MULTI_PRINCIPAL_BINDING_VERSION: _MultiPrincipalBinding,
}


def parse_openvpn_capability(value: object) -> OpenVpnCapability:
    """Parse the exact server-issued provisioning authorization shape."""
    model: type[_Capability | _MultiCapability] = (
        _MultiCapability
        if isinstance(value, dict) and value.get("version") == OPENVPN_MULTI_CAPABILITY_VERSION
        else _Capability
    )
    parsed = validate_contract(model, value, error=OpenVpnBindingError, label="capability")
    targets = tuple(parsed.target_refs) if isinstance(parsed, _MultiCapability) else (parsed.target_ref,)
    return OpenVpnCapability(target_refs=targets, teardown_at=parsed.teardown_at, version=parsed.version)


def build_openvpn_capability(target_ref: object, teardown_at: datetime) -> dict[str, object]:
    """Build a canonical capability from trusted server-owned lifecycle facts."""
    if not isinstance(teardown_at, datetime):
        raise OpenVpnBindingError("teardown_at must be a timezone-aware datetime")
    try:
        normalized_teardown = _utc_timestamp(teardown_at.isoformat())
    except ValueError:
        raise OpenVpnBindingError("teardown_at must be a UTC RFC 3339 timestamp") from None
    if normalized_teardown.microsecond:
        normalized_teardown = normalized_teardown.replace(microsecond=0) + timedelta(seconds=1)
    if isinstance(target_ref, (list, tuple, set, frozenset)):
        raw_targets = cast("list[object] | tuple[object, ...] | set[object] | frozenset[object]", target_ref)
        canonical = validate_contract(_TARGET_SET, list(raw_targets), error=OpenVpnBindingError, label="target_ref")
        targets = tuple(sorted(set(canonical)))
    else:
        targets = (validate_contract(_TARGET_REF, target_ref, error=OpenVpnBindingError, label="target_ref"),)
    if not targets or len(targets) > 64:
        raise OpenVpnBindingError("capability must authorize 1 to 64 targets")
    capability = OpenVpnCapability(
        target_refs=targets,
        teardown_at=normalized_teardown,
        version=OPENVPN_CAPABILITY_VERSION if len(targets) == 1 else OPENVPN_MULTI_CAPABILITY_VERSION,
    )
    validate_openvpn_capability_window(capability)
    return capability.as_dict()


def raes_member_target_ref(target_address: str) -> str:
    """Return the member key of the single instance a participant-access node realizes."""
    return validate_contract(_TARGET_REF, f"{target_address}#0", error=OpenVpnBindingError, label="target_ref")


def is_raes_member_target(target_ref: str) -> bool:
    """Return whether ``target_ref`` is an RAES member key rather than a legacy UUID."""
    return bool(_RAES_MEMBER_TARGET_RE.fullmatch(target_ref))


def validate_openvpn_capability_window(
    capability: OpenVpnCapability,
    *,
    now: datetime | None = None,
) -> None:
    """Reject stale or unbounded credential windows before provider mutation."""
    current = (now or datetime.now(UTC)).astimezone(UTC)
    if capability.teardown_at <= current:
        raise OpenVpnBindingError("OpenVPN teardown deadline must be in the future")
    if capability.teardown_at - current > OPENVPN_CAPABILITY_MAX_WINDOW:
        raise OpenVpnBindingError(
            f"OpenVPN teardown deadline exceeds the {OPENVPN_CAPABILITY_MAX_WINDOW.days}-day maximum"
        )


def parse_openvpn_binding(value: object) -> OpenVpnBinding:
    """Parse the exact non-secret OpenVPN binding shape; reject extensions."""
    version = value.get("version") if isinstance(value, dict) else None
    model = _BINDING_MODELS.get(version, _Binding)
    parsed = validate_contract(model, value, error=OpenVpnBindingError, label="binding")
    owner_user_id = parsed.owner_user_id if isinstance(parsed, _Binding | _MultiBinding) else None
    owner_principal = (
        parsed.owner_principal_uuid if isinstance(parsed, _PrincipalBinding | _MultiPrincipalBinding) else None
    )
    targets = (
        tuple(parsed.target_refs)
        if isinstance(parsed, _MultiBinding | _MultiPrincipalBinding)
        else (parsed.target_ref,)
    )
    return OpenVpnBinding(
        generation=parsed.generation,
        owner_user_id=owner_user_id,
        owner_principal_uuid=owner_principal,
        version=parsed.version,
        target_refs=targets,
        endpoint=parsed.endpoint,
        port=parsed.port,
        secret_ref=parsed.secret_ref,
        ready=parsed.ready,
    )


def parse_openvpn_realization(value: object) -> dict[str, object]:
    """Parse the exact owner-free gateway realization a provisioner reports."""
    model: type[_Realization | _MultiRealization] = (
        _MultiRealization if isinstance(value, dict) and "target_refs" in value else _Realization
    )
    parsed = validate_contract(model, value, error=OpenVpnBindingError, label="realization")
    return {"generation": str(parsed.generation), **parsed.model_dump(exclude={"generation"})}


def bind_openvpn_realization(
    realization: object, owner_user_id: int | None = None, *, owner_principal_uuid: UUID | None = None
) -> dict[str, object]:
    """Bind a realized gateway to the range owner and return the canonical binding."""
    realized = parse_openvpn_realization(realization)
    multi = "target_refs" in realized
    binding: dict[str, object] = {
        "version": OPENVPN_MULTI_BINDING_VERSION if multi else OPENVPN_BINDING_VERSION,
        "channel": "openvpn",
        "owner_user_id": owner_user_id,
        "profile_version": OPENVPN_PROFILE_VERSION,
        "ready": True,
        **realized,
    }
    if owner_principal_uuid is not None:
        if owner_user_id is not None or not owner_principal_uuid.int:
            raise OpenVpnBindingError("invalid principal binding")
        binding.pop("owner_user_id")
        binding.update(
            version=OPENVPN_MULTI_PRINCIPAL_BINDING_VERSION if multi else OPENVPN_PRINCIPAL_BINDING_VERSION,
            owner_principal_uuid=str(owner_principal_uuid),
        )
    parse_openvpn_binding(binding)
    return binding


def _allowed_directive_forms(endpoint: str, port: int) -> dict[str, set[tuple[str, ...]]]:
    """Closed map of directive name to the argument tuples allowed for it."""
    forms: dict[str, set[tuple[str, ...]]] = {name: {()} for name in _NO_ARGUMENT_DIRECTIVES}
    forms.update(
        {name: {(argument,) for argument in arguments} for name, arguments in _ONE_ARGUMENT_DIRECTIVES.items()}
    )
    forms["remote"] = {(endpoint, str(port))}
    forms["data-ciphers"] = {("AES-256-GCM:AES-128-GCM",)}
    forms["verify-x509-name"] = {(OPENVPN_SERVER_NAME, "name")}
    return forms


def _validate_directive(parts: list[str], allowed_forms: dict[str, set[tuple[str, ...]]]) -> None:
    """Reject any directive outside the closed allow-list for this binding."""
    allowed = allowed_forms.get(parts[0])
    if allowed is None or tuple(parts[1:]) not in allowed:
        raise OpenVpnBindingError(f"profile contains forbidden or malformed directive {parts[0]!r}")


def _consume_block_line(line: str, open_block: str, seen_blocks: set[str]) -> str | None:
    """Advance the inline-block state machine while inside an open block."""
    if line == f"</{open_block}>":
        seen_blocks.add(open_block)
        return None
    if line.startswith("<"):
        raise OpenVpnBindingError("profile contains a malformed inline credential block")
    return open_block


def _opened_block(line: str, seen_blocks: set[str]) -> str | None:
    """Return the block name when the line opens a new inline credential block."""
    if not (line.startswith("<") and line.endswith(">") and not line.startswith("</")):
        return None
    block = line[1:-1]
    if block not in _INLINE_BLOCKS or block in seen_blocks:
        raise OpenVpnBindingError("profile contains an unsupported inline credential block")
    return block


def _scan_profile(profile: str, endpoint: str, port: int) -> tuple[set[str], set[str]]:
    """Walk profile lines; return the inline blocks and directive names seen."""
    allowed_forms = _allowed_directive_forms(endpoint, port)
    open_block: str | None = None
    seen_blocks: set[str] = set()
    seen_directives: set[str] = set()
    for raw_line in profile.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        if open_block is not None:
            open_block = _consume_block_line(line, open_block, seen_blocks)
            continue
        opened = _opened_block(line, seen_blocks)
        if opened is not None:
            open_block = opened
            continue
        parts = line.split()
        _validate_directive(parts, allowed_forms)
        seen_directives.add(parts[0])
    if open_block is not None:
        raise OpenVpnBindingError("profile has an unterminated inline credential block")
    return seen_blocks, seen_directives


def validate_openvpn_profile_for_endpoint(profile: str, endpoint: str, port: int) -> bytes:
    """Return validated UTF-8 profile bytes whose only remote is ``endpoint:port``."""
    if not isinstance(profile, str) or not profile or "\x00" in profile or "\r" in profile:
        raise OpenVpnBindingError("profile must be non-empty normalized UTF-8 text")
    encoded = profile.encode("utf-8")
    if len(encoded) > OPENVPN_PROFILE_MAX_BYTES:
        raise OpenVpnBindingError("profile exceeds the maximum size")
    seen_blocks, seen_directives = _scan_profile(profile, endpoint, port)
    required_directives = {
        "client",
        "dev",
        "proto",
        "remote",
        "nobind",
        "remote-cert-tls",
        "verify-x509-name",
        "auth-nocache",
    }
    if not required_directives.issubset(seen_directives) or seen_blocks != _INLINE_BLOCKS:
        raise OpenVpnBindingError("profile is missing required directives or inline credentials")
    if "mssfix" not in seen_directives:
        encoded = f"mssfix 1300\n{profile}".encode()
        if len(encoded) > OPENVPN_PROFILE_MAX_BYTES:
            raise OpenVpnBindingError("profile exceeds the maximum size")
    return encoded


def validate_openvpn_profile(profile: str, binding: OpenVpnBinding) -> bytes:
    """Return validated UTF-8 profile bytes for the exact current binding."""
    return validate_openvpn_profile_for_endpoint(profile, binding.endpoint, binding.port)
