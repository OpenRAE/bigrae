"""Provisioner-side extraction of RAES composition placements (ADR-031, ADR-032).

The wire models and frozen value objects for ``content-placement`` /
``feature-binding`` / ``account-placement`` resources in the serialized RAES
plan. The models mirror the compiler payload shapes; the realizer
(``realization.plan.bootstrap``) turns the value objects into GCE guest bootstrap.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Self

from pydantic import JsonValue, StrictBool, StrictStr, model_validator

from realization.plan.topology import TopologyCarrier
from realization.plan.wire import CanonicalOrEmpty, NonBlank, NullableObject, WireModel, blank_as_none

__all__ = [
    "AccountPayload",
    "ContentPayload",
    "FeaturePayload",
    "RaesPlanAccount",
    "RaesPlanContent",
    "RaesPlanFeature",
    "build_account",
    "build_content",
    "build_feature",
]

_PORTABLE_ACCOUNT_USERNAME = re.compile(r"^[A-Za-z_][A-Za-z0-9._-]{0,31}$")
_RESERVED_ACCOUNT_USERNAMES = frozenset({"raes"})


@dataclass(frozen=True)
class RaesPlanContent:
    """A content placement (file/dataset/directory) targeting one node.

    ``text`` is inline file content (realized as a real file by the bootstrap
    composition script). A ``source``-backed ``file``/``directory`` is delivered
    post-boot over an authenticated guest channel with a digest-verified byte-free
    delivery binding (#1564, ``realization.guest.content_delivery``) -- the bootstrap script
    never fetches its bytes. A source-less directory (or any other non-inline,
    non-source-backed shape) still only gets its structural target created by the
    bootstrap composition script.
    """

    name: str
    content_type: str
    target_address: str
    # The compiled plan's own resource address (the key it is stored under in the
    # serialized plan's ``resources`` mapping). Source-backed delivery (#1564) joins
    # a content item to its byte-free delivery binding by this stable address, never
    # by ``target_address``/``path`` (a node can carry more than one content item,
    # and paths are author-controlled).
    address: str = ""
    path: str | None = None
    destination: str | None = None
    text: str | None = None
    source_name: str | None = None
    file_format: str | None = None
    items: tuple[str, ...] = ()
    sensitive: bool = False


@dataclass(frozen=True)
class RaesPlanAccount:
    """A user account placement targeting one node."""

    username: str
    target_address: str
    address: str = ""
    groups: tuple[str, ...] = ()
    login_shell: str | None = None
    home: str | None = None
    mail: str | None = None
    spn: str | None = None
    auth_method: str = "password"
    # Policy label, not a credential.
    password_strength: str = "medium"  # noqa: S105
    disabled: bool = False
    domain_ref: str | None = None
    domain_id: str | None = None
    ordering_dependencies: tuple[str, ...] = ()


@dataclass(frozen=True)
class RaesPlanFeature:
    """A feature binding (service/artifact/configuration) targeting one node.

    A ``service`` feature realizes as an install+enable step whose package/artifact
    is provided by the baked image or the guest package repo (ADR-032); the backend
    does not fetch it.
    """

    name: str
    feature_type: str
    target_address: str
    address: str = ""
    source_name: str | None = None
    source_version: str | None = None
    destination: str | None = None
    has_environment: bool = False
    ordering_dependencies: tuple[str, ...] = ()


class SourceRef(WireModel):
    """A named package source."""

    name: NonBlank
    version: StrictStr | None = None


def _first_present(*values: str | None) -> str | None:
    """Return the first stripped non-blank value."""
    return next((value for value in map(blank_as_none, values) if value), None)


def _source_name(source: str | SourceRef | None) -> str | None:
    """Return a source package name from the string shorthand or the named form."""
    return blank_as_none(source.name if isinstance(source, SourceRef) else source)


def _source_version(source: str | SourceRef | None) -> str | None:
    """Return the exact authored version of a named source."""
    return blank_as_none(source.version) if isinstance(source, SourceRef) else None


class ContentItem(WireModel):
    """One dataset item."""

    name: NonBlank


class ContentSpec(NullableObject):
    """The ``spec`` object of a content placement."""

    type: NonBlank
    path: StrictStr | None = None
    destination: StrictStr | None = None
    text: StrictStr | None = None
    source: NonBlank | SourceRef | None = None
    format: StrictStr | None = None
    items: tuple[ContentItem, ...] = ()
    sensitive: StrictBool = False


class ContentPayload(TopologyCarrier):
    """A serialized ``content-placement`` payload."""

    content_name: StrictStr | None = None
    name: StrictStr | None = None
    target_address: StrictStr | None = None
    target_node: StrictStr | None = None
    spec: ContentSpec

    @model_validator(mode="after")
    def _has_target(self) -> Self:
        """Require a target node."""
        if self.target is None:
            raise ValueError("content placement requires target_address")
        return self

    @property
    def target(self) -> str | None:
        """Return the target node: ``target_address``, else ``target_node``."""
        return _first_present(self.target_address, self.target_node)


class AccountSpec(NullableObject):
    """The ``spec`` object of an account placement."""

    username: StrictStr | None = None
    groups: tuple[NonBlank, ...] = ()
    shell: StrictStr | None = None
    home: StrictStr | None = None
    mail: StrictStr | None = None
    spn: StrictStr | None = None
    auth_method: CanonicalOrEmpty = ""
    password_strength: CanonicalOrEmpty = ""
    disabled: StrictBool = False
    domain_ref: StrictStr | None = None


class AccountPayload(TopologyCarrier):
    """A serialized ``account-placement`` payload."""

    account_name: StrictStr | None = None
    target_address: StrictStr | None = None
    node_name: StrictStr | None = None
    spec: AccountSpec = AccountSpec()

    @model_validator(mode="after")
    def _portable_identity(self) -> Self:
        """Require a target and a portable, unreserved username."""
        if self.target is None:
            raise ValueError("account placement requires target_address")
        username = self.username
        if username is None:
            raise ValueError("account placement requires username")
        if not _PORTABLE_ACCOUNT_USERNAME.fullmatch(username):
            raise ValueError("account username is not portable across supported guest operating systems")
        if username.casefold() in _RESERVED_ACCOUNT_USERNAMES:
            raise ValueError("account username is reserved for provisioner management")
        return self

    @property
    def username(self) -> str | None:
        """Return the username: ``spec.username``, else ``account_name``."""
        return _first_present(self.spec.username, self.account_name)

    @property
    def target(self) -> str | None:
        """Return the target node: ``target_address``, else ``node_name``."""
        return _first_present(self.target_address, self.node_name)


class FeatureTemplate(NullableObject):
    """The ``spec.template`` object of a feature binding."""

    type: NonBlank
    name: StrictStr | None = None
    source: NonBlank | SourceRef | None = None
    destination: StrictStr | None = None
    environment: JsonValue = None


class FeatureSpec(NullableObject):
    """The ``spec`` object of a feature binding."""

    template: FeatureTemplate


class FeaturePayload(TopologyCarrier):
    """A serialized ``feature-binding`` payload."""

    feature_name: StrictStr | None = None
    node_address: StrictStr | None = None
    node_name: StrictStr | None = None
    spec: FeatureSpec

    @model_validator(mode="after")
    def _has_identity(self) -> Self:
        """Require a target node and a feature name."""
        if self.target is None or self.name is None:
            raise ValueError("feature binding requires a name and node_address")
        return self

    @property
    def name(self) -> str | None:
        """Return the feature name: ``feature_name``, else the template name."""
        return _first_present(self.feature_name, self.spec.template.name)

    @property
    def target(self) -> str | None:
        """Return the target node: ``node_address``, else ``node_name``."""
        return _first_present(self.node_address, self.node_name)


def build_content(address: str, payload: ContentPayload) -> RaesPlanContent:
    """Project a validated content placement."""
    spec = payload.spec
    content_type = spec.type.strip().lower()
    return RaesPlanContent(
        name=_first_present(payload.content_name, payload.name) or content_type,
        content_type=content_type,
        target_address=payload.target or "",
        address=address,
        path=blank_as_none(spec.path),
        destination=blank_as_none(spec.destination),
        text=spec.text,
        source_name=_source_name(spec.source),
        file_format=blank_as_none(spec.format),
        items=tuple(item.name.strip() for item in spec.items),
        sensitive=spec.sensitive,
    )


def build_account(address: str, payload: AccountPayload, ordering: tuple[str, ...]) -> RaesPlanAccount:
    """Project a validated account placement; omitted credential policy takes its default."""
    spec = payload.spec
    topology = payload.domain_topology
    return RaesPlanAccount(
        username=payload.username or "",
        target_address=payload.target or "",
        address=address,
        groups=tuple(group.strip() for group in spec.groups),
        login_shell=blank_as_none(spec.shell),
        home=blank_as_none(spec.home),
        mail=blank_as_none(spec.mail),
        spn=blank_as_none(spec.spn),
        auth_method=spec.auth_method or "password",
        password_strength=spec.password_strength or "medium",
        disabled=spec.disabled,
        domain_ref=blank_as_none(spec.domain_ref),
        domain_id=topology.domain_id if topology else None,
        ordering_dependencies=ordering,
    )


def build_feature(address: str, payload: FeaturePayload, ordering: tuple[str, ...]) -> RaesPlanFeature:
    """Project a validated feature binding."""
    template = payload.spec.template
    return RaesPlanFeature(
        name=payload.name or "",
        feature_type=template.type.strip().lower(),
        target_address=payload.target or "",
        address=address,
        source_name=_source_name(template.source),
        source_version=_source_version(template.source),
        destination=blank_as_none(template.destination),
        has_environment=template.environment not in (None, {}, []),
        ordering_dependencies=ordering,
    )
