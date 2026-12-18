"""Ground Control SonarCloud scope declaration (ADR-004-R27, #3143).

Ground Control accepts a skipped SonarCloud check only from the committed
``sonarcloud.scope`` in ``.ground-control.yaml``. The CI ``paths`` job decides
whether SonarCloud runs from ``.github/quality-path-filters.yaml``. This check
keeps the two in step: the declared ``include`` list must equal the scope that
``scripts/quality_ownership/contract.py`` derives, with no ``exclude`` list,
and every glob in it must be a form that both matchers read the same way.
"""

from __future__ import annotations

from pathlib import Path

import yaml

from .._common import Violation
from .._workflow_model import _DwShapeError
from ._quality_ownership_model import _QUALITY_CONTRACT_REL, _quality_load_contract

_SONAR_SCOPE_RULE = "ADR-004-R27"
_SONAR_SCOPE_CHECK = "sonar-scope-declaration"
_GROUND_CONTROL_REL = ".ground-control.yaml"


def _declared_scope(repo_root: Path) -> dict[str, object]:
    """Read ``sonarcloud.scope`` from ``.ground-control.yaml``, or raise ``ValueError``."""
    try:
        config = yaml.safe_load((repo_root / _GROUND_CONTROL_REL).read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError) as exc:
        raise ValueError(f"cannot read {_GROUND_CONTROL_REL}: {exc}") from exc
    sonarcloud = config.get("sonarcloud") if isinstance(config, dict) else None
    scope = sonarcloud.get("scope") if isinstance(sonarcloud, dict) else None
    if not isinstance(scope, dict):
        raise ValueError(f"{_GROUND_CONTROL_REL} declares no sonarcloud.scope mapping")
    return scope


def _scope_differences(declared: dict[str, object], expected: tuple[str, ...]) -> list[str]:
    """Describe each difference between the declared scope and the routed scope."""
    include = declared.get("include")
    if not isinstance(include, list) or not all(isinstance(item, str) for item in include):
        return ["sonarcloud.scope.include must be a list of path globs"]
    errors: list[str] = []
    if list(expected) != include:
        missing = sorted(set(expected) - set(include))
        extra = sorted(set(include) - set(expected))
        errors.append(
            f"sonarcloud.scope.include must be exactly {list(expected)} (sorted); "
            f"missing {missing}, not routed to SonarCloud {extra}"
        )
    if declared.get("exclude"):
        errors.append("sonarcloud.scope.exclude must be empty: Sonar routing has no exclusions")
    return errors


def check_sonar_scope_declaration(repo_root: Path, files: list[str] | None) -> list[Violation]:
    """Compare the Ground Control Sonar scope with the CI Sonar routing (whole-tree invariant)."""
    del files

    def viol(path: str, message: str) -> Violation:
        """Build a violation of this check for `path`."""
        return Violation(_SONAR_SCOPE_CHECK, _SONAR_SCOPE_RULE, path, message)

    try:
        module, contract = _quality_load_contract(repo_root)
    except _DwShapeError as exc:
        return [viol(_QUALITY_CONTRACT_REL, str(exc))]
    expected, non_portable = module.sonar_scope_patterns(contract)
    violations = [
        viol(
            _QUALITY_CONTRACT_REL,
            f"Sonar-routed glob {pattern!r} is not a literal path or a literal 'dir/**'; "
            "Ground Control cannot match it the same way",
        )
        for pattern in non_portable
    ]
    try:
        declared = _declared_scope(repo_root)
    except ValueError as exc:
        return [*violations, viol(_GROUND_CONTROL_REL, str(exc))]
    violations += [viol(_GROUND_CONTROL_REL, message) for message in _scope_differences(declared, expected)]
    return violations
