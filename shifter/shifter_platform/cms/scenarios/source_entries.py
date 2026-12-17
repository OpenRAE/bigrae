"""RAES package-source launchability and catalog entry projection."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from django.conf import settings

from cms.models import RaesPackageSource
from shared.schemas.raes_package_source import PackageSourceRecord, RaesPackageSourceError, validate_package_source

if TYPE_CHECKING:
    from shared.schemas.cms_projections import ScenarioProjection


# Data-driven launchability allowlists. Widen these constants (not the call
# sites) when a new supported RAES source / contract / profile lands. Both
# ``repo`` and ``object`` are launchable (object via the #1567 launch resolver,
# ADR-034-R5); object launchability also requires a configured package bucket
# (see :func:`_source_kind_launchable`), so an object-backed row with none set
# stays registrable and visible but non-launchable (fail closed).
LAUNCHABLE_SOURCE_KINDS = frozenset({"repo", "object"})
LAUNCHABLE_CONTRACT_KINDS = frozenset({"raes"})
LAUNCHABLE_CONTRACT_PROFILES = frozenset({"shifter"})


# Resolved at launch by the #1567 object resolver, not under RAES_PACKAGE_ROOT.
_OBJECT_SOURCE_KIND = "object"


# (contract_kind, contract_profile) pairs that have a wired runtime launch
# adapter — i.e. a launchable entry of that kind/profile can actually be turned
# into a Shifter range by the RAES launch path (#1479:
# cms.services.create_raes_native_range -> shared.raes package loader -> engine
# dispatch).
_LAUNCH_ADAPTER_CONTRACT_PROFILES: frozenset[tuple[str, str]] = frozenset({("raes", "shifter")})


def _raes_source_refs_valid(source: RaesPackageSource) -> bool:
    """Re-validate an RAES row's refs/digests/provenance against the shared contract."""

    try:
        validate_package_source(
            PackageSourceRecord(
                source_kind=source.source_kind,
                contract_kind=source.contract_kind,
                contract_profile=source.contract_profile,
                package_ref=source.package_ref,
                package_version=source.package_version,
                package_digest=source.package_digest,
                conformance_status=source.conformance_status,
                lock_ref=source.lock_ref,
                lock_digest=source.lock_digest,
                conformance_report_ref=source.conformance_report_ref,
                provenance=source.provenance,
            )
        )
    except RaesPackageSourceError:
        return False
    return True


def _raes_launchable(source: RaesPackageSource) -> bool:
    """Data-driven launchability decision for an RAES package-source row.

    Launchability is NOT merely ``conformance_status == "passed"``. An RAES
    entry is launchable only when ALL hold (fail-closed):

    - a runtime hydration adapter exists for its contract/profile;
    - its source kind, contract kind, and contract profile are supported;
    - its conformance status is ``passed``;
    - its refs/digests/provenance re-validate against the shared contract.

    Args:
        source: RaesPackageSource instance.
    Returns:
        True only if the entry is launchable.
    """

    return (
        # Never launchable until a runtime adapter exists for this contract/profile.
        (source.contract_kind, source.contract_profile) in _LAUNCH_ADAPTER_CONTRACT_PROFILES
        and source.contract_kind in LAUNCHABLE_CONTRACT_KINDS
        and source.contract_profile in LAUNCHABLE_CONTRACT_PROFILES
        and _source_kind_launchable(source.source_kind)
        and source.conformance_status == RaesPackageSource.ConformanceStatus.PASSED
        and _raes_source_refs_valid(source)
    )


def _source_kind_launchable(source_kind: str) -> bool:
    """Whether a source kind is launchable; ``object`` also requires a configured
    package bucket (config readiness, not a catalog-time network probe)."""
    if source_kind not in LAUNCHABLE_SOURCE_KINDS:
        return False
    if source_kind == _OBJECT_SOURCE_KIND:
        return bool(str(getattr(settings, "RAES_PACKAGE_BUCKET", "") or "").strip())
    return True


def _raes_source_to_dict(
    source: RaesPackageSource,
    *,
    metadata: dict[str, Any] | None,
    launchable: bool,
) -> ScenarioProjection:
    """Build a catalog projection entry for an RAES package-source row.

    RAES rows are provenance-only, so display fields are derived (name from
    scenario_id, empty description). Access comes from the shared
    ``ScenarioMetadata`` overlay; ``launchable`` is the data-driven registry
    decision (see :func:`_raes_launchable`), independent of access.

    Args:
        source: RaesPackageSource instance.
        metadata: Override dict with enabled/staff_only, or None for defaults.
        launchable: The computed launchability decision for this entry.

    Returns:
        Projection dict containing catalog metadata (id/name/enabled/
        staff_only/is_default/launchable/agent_requirements) plus RAES source fields.
    """
    if metadata is not None:
        enabled = metadata["enabled"]
        staff_only = metadata.get("staff_only", False)
    else:
        enabled = True
        staff_only = False

    return {
        "id": source.scenario_id,
        "name": source.package_identity,
        "description": "",
        "scenario_type": "raes",
        "source_kind": source.source_kind,
        "contract_kind": source.contract_kind,
        "contract_profile": source.contract_profile,
        "is_default": False,
        "enabled": enabled,
        "staff_only": staff_only,
        "launchable": launchable,
        "agent_requirements": {
            "requires_windows": False,
            "requires_linux": False,
            "has_from_agent": False,
        },
    }
