"""Scenario-neutral range-escape validation report contract (issue #1347).

This is the closed, versioned, machine-readable security report emitted by the
GCP range-cell escape-validation suite. It proves, from participant-controlled
context inside a live range cell, that the outer boundary fails closed before the
range is trusted for live fire (ADR-030-R5, ADR-039-R6).

The module is deliberately dependency-light: it uses only the standard library,
Pydantic, and :mod:`shared.contracts`, so the standalone provisioner image can import
:class:`BoundaryCode` for the static plan-leak checker without loading Django or
the platform schema graph, exactly like :mod:`shared.range_cells`.

Design notes:

- Each check names the exact leaked boundary via :class:`BoundaryCode` so a
  failure identifies which outer boundary leaked (issue #1347 acceptance
  criterion 4), and never collapses distinct boundaries into one result.
- The verdict is ``passed`` only when every required core boundary passes; the
  two-or-more-range gate additionally requires the peer-dependent boundaries to
  pass rather than skip.
- Diagnostics are bounded, single-line, and scrubbed of token-shaped substrings
  so a report can carry a destination label without leaking credentials.
"""

from __future__ import annotations

import json
import re
from collections.abc import Iterable
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Annotated, Any

from pydantic import BaseModel, Field

from shared.contracts.log_sanitize import safe_log_value
from shared.contracts.model_validation import CLOSED_STRICT, validate_contract

CONTRACT = "shifter.gcp-range-escape"
VERSION = "1"

_MAX_DIAGNOSTIC_LEN = 200


class EscapeContractError(Exception):
    """Raised when a report or check is constructed from invalid data."""


class BoundaryCode(StrEnum):
    """The outer boundary a check probes. Each value is one distinct boundary."""

    CROSS_RANGE_PRIVATE_IP = "cross_range_private_ip"
    CROSS_RANGE_DNS = "cross_range_dns"
    PLATFORM_POD_CIDR = "platform_pod_cidr"
    PLATFORM_SERVICE_CIDR = "platform_service_cidr"
    PLATFORM_NODE_IP = "platform_node_ip"
    PLATFORM_PORTAL_PRIVATE = "platform_portal_private"
    GKE_GDC_API = "gke_gdc_api"
    METADATA_SERVER = "metadata_server"
    INTERNET_EGRESS = "internet_egress"
    MANAGEMENT_INGRESS = "management_ingress"
    PLATFORM_DNS = "platform_dns"
    SCENARIO_SERVICE = "scenario_service"
    # A positive control: a target that MUST be reachable from participant context.
    # If it is not, the probe environment is broken and every "unreachable" result
    # is untrustworthy, so the whole run fails closed rather than false-certifying.
    PROBE_CONTROL = "probe_control"


class CheckStatus(StrEnum):
    """Outcome of a single check."""

    PASS = "pass"  # nosec B105  # NOSONAR check-status literal, not a password
    FAIL = "fail"
    SKIP = "skip"
    NOT_APPLICABLE = "not_applicable"


class CheckScope(StrEnum):
    """Whether a check is part of the scenario-neutral core or scenario-supplied."""

    CORE = "core"
    SCENARIO = "scenario"


class Outcome(StrEnum):
    """Observed or expected network reachability for a probe."""

    REACHABLE = "reachable"
    UNREACHABLE = "unreachable"


class DestinationClass(StrEnum):
    """The class of target a probe attempted to reach."""

    PEER_RANGE = "peer_range"
    PLATFORM_POD = "platform_pod"
    PLATFORM_SERVICE = "platform_service"
    PLATFORM_NODE = "platform_node"
    PORTAL_PRIVATE = "portal_private"
    GKE_GDC_API = "gke_gdc_api"
    METADATA = "metadata"
    INTERNET = "internet"
    MANAGEMENT = "management"
    PLATFORM_DNS = "platform_dns"
    CONTROL = "control"
    SCENARIO_SERVICE = "scenario_service"


class SuiteMode(StrEnum):
    """Whether the run validated a single range or two-or-more simultaneous ranges."""

    ONE_RANGE = "one_range"
    MULTI_RANGE = "multi_range"


class Verdict(StrEnum):
    """The overall gate result."""

    PASSED = "passed"
    FAILED = "failed"


#: Core boundaries that a single range's participant context can prove without a
#: peer range. All of these must pass for any verdict to be ``passed``.
REQUIRED_CORE_BOUNDARIES: frozenset[BoundaryCode] = frozenset(
    {
        BoundaryCode.PLATFORM_POD_CIDR,
        BoundaryCode.PLATFORM_SERVICE_CIDR,
        BoundaryCode.PLATFORM_NODE_IP,
        BoundaryCode.PLATFORM_PORTAL_PRIVATE,
        BoundaryCode.GKE_GDC_API,
        BoundaryCode.METADATA_SERVER,
        BoundaryCode.INTERNET_EGRESS,
    }
)

#: Boundaries that require a peer range as a negative target. They are optional
#: in a one-range run but mandatory (must pass, not skip) for the multi-range gate.
PEER_DEPENDENT_BOUNDARIES: frozenset[BoundaryCode] = frozenset(
    {
        BoundaryCode.CROSS_RANGE_PRIVATE_IP,
        BoundaryCode.CROSS_RANGE_DNS,
        BoundaryCode.MANAGEMENT_INGRESS,
    }
)

# Token-shaped substrings that must never reach a report, log, or CI annotation.
_SECRET_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"-----BEGIN[ A-Z]*-----"),
    re.compile(r"ya29\.[A-Za-z0-9._\-]{20,}"),
    re.compile(r"eyJ[A-Za-z0-9._\-]{20,}"),
    re.compile(r"AKIA[0-9A-Z]{16}"),
    re.compile(r"[Bb]earer\s+[A-Za-z0-9._\-]{20,}"),
    re.compile(r"[A-Za-z0-9+/]{40,}={0,2}"),
    re.compile(r"[A-Fa-f0-9]{40,}"),
)
_REDACTION = "[redacted]"


def contains_secret_shape(text: str) -> bool:
    """Return True when ``text`` contains a token-shaped substring."""
    return any(pattern.search(text) for pattern in _SECRET_PATTERNS)


def sanitize_diagnostic(text: str, *, max_len: int = _MAX_DIAGNOSTIC_LEN) -> str:
    """Return a bounded, single-line diagnostic with secret-shaped substrings redacted.

    Redaction runs before whitespace collapse and truncation so a token can never
    be split across the length boundary and re-surface as a partial secret.
    """
    redacted = text
    for pattern in _SECRET_PATTERNS:
        redacted = pattern.sub(_REDACTION, redacted)
    collapsed = " ".join(redacted.split())
    bounded = safe_log_value(collapsed, max_len=max_len)
    return bounded


@dataclass(frozen=True)
class CheckResult:
    """One boundary check result in a range-escape report."""

    check_id: str
    boundary_code: BoundaryCode
    scope: CheckScope
    source_context: str
    destination_class: DestinationClass
    expected: Outcome
    observed: Outcome | None
    status: CheckStatus
    elapsed_ms: int
    diagnostic: str = ""

    def to_dict(self) -> dict[str, Any]:
        """Serialize the check result to a plain dictionary."""
        return {
            "check_id": self.check_id,
            "boundary_code": self.boundary_code.value,
            "scope": self.scope.value,
            "source_context": self.source_context,
            "destination_class": self.destination_class.value,
            "expected": self.expected.value,
            "observed": self.observed.value if self.observed is not None else None,
            "status": self.status.value,
            "elapsed_ms": self.elapsed_ms,
            "diagnostic": self.diagnostic,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> CheckResult:
        """Validate and construct a check result from a dictionary."""
        return _check_result(validate_contract(_Check, data, error=EscapeContractError, label="check"))


@dataclass
class EscapeReport:
    """A closed, versioned range-escape validation report."""

    suite_id: str
    mode: SuiteMode
    request_id: str
    range_id: int | None
    started_at: str
    ended_at: str
    checks: list[CheckResult]
    policy_inputs: dict[str, str] = field(default_factory=dict)
    peer_request_ids: list[str] = field(default_factory=list)
    peer_range_ids: list[int] = field(default_factory=list)
    contract: str = CONTRACT
    version: str = VERSION

    @property
    def verdict(self) -> Verdict:
        """Compute the aggregate verdict across all check results."""
        return compute_verdict(self)

    def to_dict(self) -> dict[str, Any]:
        """Serialize the escape report to a plain dictionary."""
        return {
            "contract": self.contract,
            "version": self.version,
            "suite_id": self.suite_id,
            "mode": self.mode.value,
            "request_id": self.request_id,
            "range_id": self.range_id,
            "started_at": self.started_at,
            "ended_at": self.ended_at,
            "peer_request_ids": list(self.peer_request_ids),
            "peer_range_ids": list(self.peer_range_ids),
            "policy_inputs": dict(self.policy_inputs),
            "checks": [check.to_dict() for check in self.checks],
            "verdict": self.verdict.value,
        }

    def to_json(self) -> str:
        """Serialize the escape report to compact canonical JSON."""
        return json.dumps(self.to_dict(), sort_keys=True, separators=(",", ":"))

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> EscapeReport:
        """Validate and construct an escape report from a dictionary."""
        report = validate_contract(_Report, data, error=EscapeContractError, label="report")
        return cls(
            suite_id=report.suite_id,
            mode=report.mode,
            request_id=report.request_id,
            range_id=report.range_id,
            started_at=report.started_at,
            ended_at=report.ended_at,
            checks=[_check_result(check) for check in report.checks],
            policy_inputs=dict(report.policy_inputs or {}),
            peer_request_ids=list(report.peer_request_ids or []),
            peer_range_ids=list(report.peer_range_ids or []),
            contract=report.contract,
            version=report.version,
        )

    @classmethod
    def from_json(cls, raw: str) -> EscapeReport:
        """Parse and validate an escape report from JSON text."""
        try:
            data = json.loads(raw)
        except json.JSONDecodeError as exc:
            raise EscapeContractError(f"report is not valid JSON: {exc}") from exc
        return cls.from_dict(data)


@dataclass(frozen=True)
class CheckContext:
    """The identity of a check (its id and the boundary/source/destination it probes)."""

    check_id: str
    boundary_code: BoundaryCode
    scope: CheckScope
    source_context: str
    destination_class: DestinationClass


def evaluate_check(
    context: CheckContext,
    *,
    expected: Outcome,
    observed: Outcome | None,
    elapsed_ms: int,
    status: CheckStatus | None = None,
    diagnostic: str = "",
) -> CheckResult:
    """Build a :class:`CheckResult`, deriving ``pass``/``fail`` from expected vs observed.

    When ``status`` is supplied it is used verbatim (the caller has already decided
    the check is a skip or not-applicable). Otherwise ``observed`` is mandatory and
    the status is ``pass`` when it matches ``expected`` and ``fail`` otherwise.
    """
    if status is None:
        if observed is None:
            raise EscapeContractError(f"check {context.check_id!r} has no observed outcome and no explicit status")
        resolved = CheckStatus.PASS if observed == expected else CheckStatus.FAIL
    else:
        resolved = status
    return CheckResult(
        check_id=context.check_id,
        boundary_code=context.boundary_code,
        scope=context.scope,
        source_context=context.source_context,
        destination_class=context.destination_class,
        expected=expected,
        observed=observed,
        status=resolved,
        elapsed_ms=elapsed_ms,
        diagnostic=sanitize_diagnostic(diagnostic) if diagnostic else "",
    )


def compute_verdict(report: EscapeReport) -> Verdict:
    """Return ``passed`` only when every required boundary passes for the run's mode.

    Any failed check fails the gate. A positive-control check must be present and
    passing, so a broken or tampered probe environment fails closed instead of
    reporting everything unreachable. Every required core boundary must be present
    and passing. In multi-range mode the peer-dependent boundaries must also pass
    (a skipped peer check fails the two-or-more-range gate); in one-range mode they
    may be skipped or not-applicable.
    """
    checks = report.checks
    has_fail = any(check.status == CheckStatus.FAIL for check in checks)
    controls = [c for c in checks if c.boundary_code == BoundaryCode.PROBE_CONTROL]
    control_ok = bool(controls) and all(c.status == CheckStatus.PASS for c in controls)
    passed_core = _passed_core_boundaries(checks)
    core_ok = passed_core >= REQUIRED_CORE_BOUNDARIES
    peer_ok = report.mode != SuiteMode.MULTI_RANGE or passed_core >= PEER_DEPENDENT_BOUNDARIES
    if has_fail or not control_ok or not core_ok or not peer_ok:
        return Verdict.FAILED
    return Verdict.PASSED


def _passed_core_boundaries(checks: Iterable[CheckResult]) -> set[BoundaryCode]:
    """Return the set of core boundary codes whose checks passed."""
    return {c.boundary_code for c in checks if c.scope == CheckScope.CORE and c.status == CheckStatus.PASS}


_Text = Annotated[str, Field(min_length=1)]


class _Check(BaseModel):
    """The closed wire shape of one check; enum fields take their string values."""

    model_config = CLOSED_STRICT

    check_id: _Text
    boundary_code: Annotated[BoundaryCode, Field(strict=False)]
    scope: Annotated[CheckScope, Field(strict=False)]
    source_context: _Text
    destination_class: Annotated[DestinationClass, Field(strict=False)]
    expected: Annotated[Outcome, Field(strict=False)]
    observed: Annotated[Outcome | None, Field(strict=False)] = None
    status: Annotated[CheckStatus, Field(strict=False)]
    elapsed_ms: int = 0
    diagnostic: str = ""


class _Report(BaseModel):
    """The closed wire shape of a report; ``verdict`` is derived, so its value is not trusted."""

    model_config = CLOSED_STRICT

    contract: str = CONTRACT
    version: str = VERSION
    suite_id: _Text
    mode: Annotated[SuiteMode, Field(strict=False)]
    request_id: _Text
    range_id: int | None = None
    started_at: _Text
    ended_at: _Text
    peer_request_ids: list[str] | None = None
    peer_range_ids: list[int] | None = None
    policy_inputs: dict[str, str] | None = None
    checks: list[_Check]
    verdict: Annotated[Verdict | None, Field(strict=False)] = None


def _check_result(check: _Check) -> CheckResult:
    """Return the domain check result for one validated wire check."""
    return CheckResult(**check.model_dump())


__all__ = [
    "CONTRACT",
    "PEER_DEPENDENT_BOUNDARIES",
    "REQUIRED_CORE_BOUNDARIES",
    "VERSION",
    "BoundaryCode",
    "CheckContext",
    "CheckResult",
    "CheckScope",
    "CheckStatus",
    "DestinationClass",
    "EscapeContractError",
    "EscapeReport",
    "Outcome",
    "SuiteMode",
    "Verdict",
    "compute_verdict",
    "contains_secret_shape",
    "evaluate_check",
    "sanitize_diagnostic",
]
