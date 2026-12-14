"""Provisioner-side reader for the serialized RAES ProvisioningPlan (ADR-031, ADR-032).

The RAES-native provisioning path persists the *serialized RAES ProvisioningPlan*
in ``mission_control_range.range_config`` (see
``shifter_platform/shared/raes/runtime_target.py::serialize_provisioning_plan``).
The provisioner is a separate deployable and must not import the RAES producer
module family (ADR-024). It reads the persisted plan as plain data here.

Per ADR-032, Shifter does not re-model the plan into a Shifter-owned spec. The
process-local Pydantic wire models in this package validate the RAES plan
payloads at this trust boundary, and the projections **mirror the reference RAES
backend** ``raes_backend_libvirt``. A platform-side contract test
(``tests/shared/raes/test_plan_provisioner_parity.py``) guards the extraction
against Shifter-owned fixtures. The consumer accepts only the exact pinned
``raes`` producer version (ADR-032-R7); upgrading that version requires
re-validating these fixtures rather than using a live differential against the
reference backend's private accessors.

Sizing/image are exposed as ``None`` when the author omitted them, so the backend
applies its own default (e.g. a GCE profile machine type) rather than a forced
constant. It self-discriminates on the plan ``kind`` so an ``raes-range`` command
run against any foreign ``range_config`` fails loudly. A Pydantic validation
failure becomes a bounded :class:`RaesPlanError` that names schema fields and
error types, never an authored value or a dynamic key. Relationship errors name
the compiled addresses and references they could not resolve.
"""

from __future__ import annotations

from collections.abc import Mapping
from functools import cache
from operator import itemgetter
from typing import Any, NamedTuple

from pydantic import ValidationError
from pydantic_core import ErrorDetails
from shared.contracts.native_cloud_plan import cloud_only_node_addresses

from realization.plan import contract, domain
from realization.plan import resources as plan_resources
from realization.plan import values as plan_values
from realization.plan.acl import build_node_acls
from realization.plan.addressing import network_ip_assignments
from realization.plan.composition import (
    AccountPayload,
    ContentPayload,
    FeaturePayload,
    RaesPlanAccount,
    RaesPlanContent,
    RaesPlanFeature,
    build_account,
    build_content,
    build_feature,
)
from realization.plan.resources import (
    ACCOUNT_RESOURCE_TYPE,
    CONTENT_RESOURCE_TYPE,
    FEATURE_RESOURCE_TYPE,
    NETWORK_RESOURCE_TYPE,
    NODE_RESOURCE_TYPE,
    PAYLOAD_MODELS,
    SUPPORTED_RESOURCE_TYPES,
    Resource,
)
from realization.plan.services import build_node_services
from realization.plan.topology import TopologyCarrier
from realization.plan.types import (
    RaesPlan,
    RaesPlanAcl,
    RaesPlanDomain,
    RaesPlanError,
    RaesPlanImage,
    RaesPlanNetwork,
    RaesPlanNode,
    RaesPlanServicePort,
)
from realization.plan.values import NetworkPayload, NodePayload
from realization.plan.wire import WireModel

SUPPORTED_ACCOUNT_AUTH_METHODS = domain.SUPPORTED_ACCOUNT_AUTH_METHODS

__all__ = [
    "RAES_PROVISIONING_PLAN_CONTRACT_VERSION",
    "SUPPORTED_ACCOUNT_AUTH_METHODS",
    "SUPPORTED_CONTRACT_VERSIONS",
    "SUPPORTED_RAES_VERSION",
    "SUPPORTED_RESOURCE_TYPES",
    "RaesPlan",
    "RaesPlanAccount",
    "RaesPlanAcl",
    "RaesPlanContent",
    "RaesPlanDomain",
    "RaesPlanError",
    "RaesPlanFeature",
    "RaesPlanImage",
    "RaesPlanNetwork",
    "RaesPlanNode",
    "RaesPlanServicePort",
    "parse_plan",
]

#: Must equal ``shared.raes.runtime_target.RAES_PROVISIONING_PLAN_KIND``.
RAES_PROVISIONING_PLAN_KIND = contract.PLAN_KIND

#: Serialized-plan transport contract version this consumer accepts (ADR-032-R7).
#: The provisioner image ships without ``shared.raes`` and must not import RAES
#: (ADR-024), so this is a Shifter-owned literal kept in lockstep with the producer
#: stamp ``shared.raes.contracts.RAES_PROVISIONING_PLAN_CONTRACT_VERSION`` by a
#: platform-side parity test. A new transport envelope shape is a new ``-vN``
#: member of the supported set.
RAES_PROVISIONING_PLAN_CONTRACT_VERSION = contract.CONTRACT_VERSION
SUPPORTED_CONTRACT_VERSIONS: frozenset[str] = frozenset({RAES_PROVISIONING_PLAN_CONTRACT_VERSION})

#: Exact ``raes`` producer release this consumer accepts. A different producer
#: release is a different reviewed contract and is rejected before realization.
SUPPORTED_RAES_VERSION = contract.PRODUCER_VERSION

#: Upper bound on the validation errors one rejection reports.
_MAX_REPORTED_ERRORS = 3
#: Placeholder for a location part that is not a schema field name.
_MASKED = "*"


def parse_plan(
    range_config: Mapping[str, Any] | None, *, cleanup_only: bool = False, cloud_admitted: bool = False
) -> RaesPlan:
    """Parse a serialized RAES plan from a range_config mapping, failing closed.

    Self-discriminates on ``kind`` so an ``raes-range`` command run against a
    cyberscript (or otherwise foreign) ``range_config`` raises rather than
    realizing an unintended topology. It then selects a reviewed version pair and
    validates every topology term (ADR-032-R7): unknown resource types or
    domains, malformed payloads, duplicate identities/aliases, and dangling
    network references all raise before any ``RaesPlan`` is returned -- i.e.
    before the caller reaches any cloud mutation.
    """
    try:
        header = contract.PlanHeader.model_validate(range_config)
        legacy = contract.select_version(header, cleanup_only=cleanup_only)
        envelope_model = contract.LegacyEnvelope if legacy else contract.PlanEnvelope
        envelope = envelope_model.model_validate(range_config)
    except ValidationError as exc:
        raise _plan_error(exc, "plan") from None
    payloads = _validated_payloads(envelope.resources)
    if legacy:
        payloads = contract.legacy_cleanup_view(payloads)
    return _build_plan(
        envelope.raes_version,
        plan_resources.collect_resources(envelope.resources, payloads),
        cloud_only_node_addresses(range_config) if cloud_admitted else frozenset(),
        cloud_admitted=cloud_admitted,
    )


def _validated_payloads(resources: Mapping[str, Resource]) -> dict[str, TopologyCarrier]:
    """Validate each raw resource payload against the model for its type."""
    payloads: dict[str, TopologyCarrier] = {}
    for address, resource in resources.items():
        try:
            payloads[address] = PAYLOAD_MODELS[resource.resource_type].model_validate(resource.payload)
        except ValidationError as exc:
            raise _plan_error(exc, f"{resource.resource_type} payload") from None
    return payloads


def _build_plan(
    raes_version: str,
    collected: plan_resources.ResourceCollection,
    logical: frozenset[str],
    *,
    cloud_admitted: bool,
) -> RaesPlan:
    """Project the validated resources into the frozen realization plan."""
    network_pairs = sorted(collected.of(NetworkPayload), key=itemgetter(0))
    node_pairs = sorted(collected.of(NodePayload), key=itemgetter(0))
    network_lookup = plan_values.identity_lookup(list(network_pairs), NETWORK_RESOURCE_TYPE)
    node_lookup = plan_values.identity_lookup(list(node_pairs), NODE_RESOURCE_TYPE)
    networks = tuple(plan_values.network(address, payload) for address, payload in network_pairs)
    network_by_address = {network.address: network for network in networks}
    dependencies = collected.ordering_dependencies
    all_nodes = tuple(
        _node(address, payload, network_lookup, network_by_address, dependencies[address], cloud_admitted)
        for address, payload in node_pairs
    )
    content = tuple(
        _targeted(build_content(address, payload), CONTENT_RESOURCE_TYPE, node_lookup)
        for address, payload in collected.of(ContentPayload)
    )
    accounts = tuple(
        _targeted(build_account(address, payload, dependencies[address]), ACCOUNT_RESOURCE_TYPE, node_lookup)
        for address, payload in collected.of(AccountPayload)
    )
    for account in accounts:
        domain.validate_account_credentials(account)
    features = tuple(
        _targeted(build_feature(address, payload, dependencies[address]), FEATURE_RESOURCE_TYPE, node_lookup)
        for address, payload in collected.of(FeaturePayload)
    )
    nodes = tuple(node for node in all_nodes if node.address not in logical)
    return RaesPlan(
        raes_version=raes_version,
        nodes=nodes,
        networks=networks,
        content=content,
        accounts=accounts,
        features=features,
        domains=domain.build_domains(nodes, accounts),
        cloud_nodes=tuple(node for node in all_nodes if node.address in logical),
    )


def _targeted[Composition: (RaesPlanContent, RaesPlanAccount, RaesPlanFeature)](
    value: Composition, resource_type: str, node_lookup: Mapping[str, str]
) -> Composition:
    """Reject a composition placement whose target is not a declared node (ADR-032-R7)."""
    if value.target_address not in node_lookup:
        raise RaesPlanError(
            f"{resource_type} resource at {value.address} targets unknown node {value.target_address!r}"
        )
    return value


def _node(
    address: str,
    payload: NodePayload,
    network_lookup: Mapping[str, str],
    network_by_address: Mapping[str, RaesPlanNetwork],
    ordering_dependencies: tuple[str, ...],
    cloud_admitted: bool,
) -> RaesPlanNode:
    """Project a node, resolving network membership and ACL endpoints.

    Fails closed (ADR-032-R7) on a network-membership ref or an ACL ``from_net`` /
    ``to_net`` endpoint that no declared network resolves, rather than silently
    dropping it (which would provision a wrong topology or an unintended ACL).
    """
    node_spec, infrastructure = payload.spec.node, payload.spec.infrastructure
    if not cloud_admitted:
        plan_values.validate_cloud_runtime(node_spec.runtime)
    resolved = _resolved_networks(address, infrastructure.network_refs, network_lookup)
    count = payload.count or 1
    topology = payload.domain_topology or _NO_DOMAIN
    return RaesPlanNode(
        address=address,
        name=payload.resolved_name(address),
        os_family=plan_values.os_family(payload),
        os_distribution=plan_values.os_identity_term(payload, "os_distribution"),
        os_version=plan_values.os_identity_term(payload, "os_version"),
        count=count,
        network_addresses=resolved,
        network_ip_assignments=network_ip_assignments(
            address, infrastructure.properties, network_lookup, network_by_address, resolved, count
        ),
        network_selection_open=infrastructure.selection_open,
        ram_mib=plan_values.memory_mib(node_spec.resources),
        vcpus=plan_values.vcpus(node_spec.resources),
        image=plan_values.image(node_spec),
        acls=_validated_node_acls(address, build_node_acls(infrastructure.acls or ()), network_lookup),
        services=build_node_services(node_spec.services or ()),
        ordering_dependencies=ordering_dependencies,
        domain_id=topology.domain_id,
        domain_role=topology.role,
        controller_addresses=topology.controller_addresses,
        domain_profile=topology.profile,
        domain_dns_name=topology.dns_name,
        domain_netbios_name=topology.netbios_name,
        authority_account_address=topology.authority_account_address,
    )


class _NoDomain(NamedTuple):
    """The domain binding of a node outside every identity domain."""

    domain_id: None = None
    role: None = None
    controller_addresses: tuple[str, ...] = ()
    profile: None = None
    dns_name: None = None
    netbios_name: None = None
    authority_account_address: None = None


_NO_DOMAIN = _NoDomain()


def _resolved_networks(address: str, refs: tuple[str, ...], network_lookup: Mapping[str, str]) -> tuple[str, ...]:
    """Resolve a node's network aliases, failing closed on dangling refs."""
    resolved: list[str] = []
    for ref in refs:
        target = network_lookup.get(ref)
        if target is None:
            raise RaesPlanError(f"node {address} references unknown network {ref!r}")
        resolved.append(target)
    return tuple(dict.fromkeys(resolved))


def _validated_node_acls(
    address: str, acls: tuple[RaesPlanAcl, ...], network_lookup: Mapping[str, str]
) -> tuple[RaesPlanAcl, ...]:
    """Reject an ACL endpoint that no declared network resolves."""
    for acl in acls:
        for endpoint in (acl.from_net, acl.to_net):
            if endpoint is not None and endpoint not in network_lookup:
                raise RaesPlanError(f"node {address} ACL {acl.name!r} references unknown network {endpoint!r}")
    return acls


@cache
def _schema_field_names() -> frozenset[str]:
    """Return every field name the plan wire models declare."""
    names: set[str] = set()
    pending: list[type[WireModel]] = [WireModel]
    while pending:
        model = pending.pop()
        names.update(model.model_fields)
        pending.extend(model.__subclasses__())
    return frozenset(names)


def _location(error: ErrorDetails) -> str:
    """Render an error location; a dynamic key or union tag becomes ``*``."""
    known = _schema_field_names()
    return ".".join(str(part) if isinstance(part, int) or part in known else _MASKED for part in error["loc"])


def _reason(error: ErrorDetails) -> str:
    """Return the fixed error type, or the fixed text of a model rule."""
    if error["type"] == "value_error":
        return str(error.get("ctx", {}).get("error", error["type"]))
    return error["type"]


def _plan_error(exc: ValidationError, where: str) -> RaesPlanError:
    """Translate a validation failure into a bounded error without authored values."""
    details = [
        ": ".join(part for part in (_location(error), _reason(error)) if part)
        for error in exc.errors(include_url=False, include_input=False)[:_MAX_REPORTED_ERRORS]
    ]
    return RaesPlanError(f"invalid {where}: {'; '.join(details)}")
