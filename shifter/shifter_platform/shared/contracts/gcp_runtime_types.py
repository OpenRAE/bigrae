"""Ephemeral GCP project provider arguments, without RAES imports."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from shared.contracts.gcp_range_projects import GcpProjectLease


@dataclass
class GcpProjectWork:
    """Provider arguments for one exclusively held project."""

    lease: GcpProjectLease
    accounts: dict[str, dict[str, Any]] = field(default_factory=dict)
    secrets: dict[str, dict[str, Any]] = field(default_factory=dict)
    grants: list[dict[str, Any]] = field(default_factory=list)
    audits: list[dict[str, Any]] = field(default_factory=list)
    attachments: dict[str, str] = field(default_factory=dict)


SubjectMap = dict[str, tuple[dict[str, Any], GcpProjectWork | None, str]]
TargetMap = dict[str, tuple[GcpProjectWork, str, str]]
