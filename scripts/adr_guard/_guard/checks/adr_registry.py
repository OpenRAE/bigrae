"""ADR registry integrity checks."""

from __future__ import annotations

from pathlib import Path

from .._common import (
    Violation,
    load_adr_exceptions,
    validate_adr_exceptions,
)
from .adr_records import (
    ADR_DIR,
    ADR_ID_PATTERN,
    ADR_INDEX_PATH,
    CONTRACT_HEADING,
    AdrRecord,
    find_adr_records,
    load_adr_index,
    load_strict_json,
    read_adr_record,
    record_escapes_adr_dir,
)
from .adr_registry_contract_support import REQUIRED_INTERFACE_CONTRACTS
from .adr_registry_contracts import validate_interface_contract

ADR_KEYS = {"id", "status", "rules"}
RULE_KEYS = {"id", "checks"}
_ADR_EXCEPTIONS_PATH = "docs/adr/exceptions.yaml"


def load_adr_registry(repo_root: Path) -> list[object]:
    """Load the ADR index, which holds identifiers, statuses, and check identifiers."""
    return load_adr_index(repo_root)


def _registry_violation(path: str, message: str) -> Violation:
    """Build an adr-registry / ADR-REGISTRY violation at ``path``."""
    return Violation("adr-registry", "ADR-REGISTRY", path, message)


def _index_violation(message: str) -> Violation:
    """Build a violation against the ADR index."""
    return _registry_violation(ADR_INDEX_PATH, message)


def _check_rule(adr_id: str, rule: object, rule_ids: set[str]) -> list[Violation]:
    """Validate one index rule: an identifier of this ADR and its check identifiers."""
    if not isinstance(rule, dict) or set(rule) != RULE_KEYS:
        return [_index_violation(f"{adr_id} rules must be objects with exactly the keys {sorted(RULE_KEYS)}")]
    rule_id, checks = rule["id"], rule["checks"]
    violations: list[Violation] = []
    if not isinstance(rule_id, str) or not rule_id.startswith(f"{adr_id}-R"):
        violations.append(_index_violation(f"{adr_id} has a rule id that is not {adr_id}-R<n>: {rule_id!r}"))
    elif rule_id in rule_ids:
        violations.append(_index_violation(f"Duplicate rule id: {rule_id}"))
    else:
        rule_ids.add(rule_id)
    if not isinstance(checks, list) or not all(isinstance(check, str) for check in checks):
        violations.append(_index_violation(f"{rule_id} checks must be a list of strings"))
    return violations


def _read_entry(entry: object) -> dict[str, object] | Violation:
    """Return an index entry with the expected keys and a valid id, or the violation."""
    if not isinstance(entry, dict) or set(entry) != ADR_KEYS:
        found = sorted(entry) if isinstance(entry, dict) else type(entry).__name__
        return _index_violation(f"ADR entries must have exactly the keys {sorted(ADR_KEYS)}; found {found}")
    if not isinstance(entry["id"], str) or ADR_ID_PATTERN.fullmatch(entry["id"]) is None:
        return _index_violation(f"Invalid ADR id: {entry['id']!r}")
    return entry


def _check_adr_entry(entry: object, adr_ids: set[str], rule_ids: set[str]) -> list[Violation]:
    """Validate one index entry and collect its ADR and rule identifiers."""
    checked = _read_entry(entry)
    if isinstance(checked, Violation):
        return [checked]
    adr_id, status, rules = str(checked["id"]), checked["status"], checked["rules"]
    violations: list[Violation] = []
    if adr_id in adr_ids:
        violations.append(_index_violation(f"Duplicate ADR id: {adr_id}"))
    adr_ids.add(adr_id)
    if not isinstance(status, str) or not status:
        violations.append(_index_violation(f"{adr_id} status must be a non-empty string"))
    if isinstance(rules, list):
        for rule in rules:
            violations.extend(_check_rule(adr_id, rule, rule_ids))
    else:
        violations.append(_index_violation(f"{adr_id} rules must be a list"))
    return violations


def _contract_shape_error(adr_id: str, contracts: list[str], headings: int) -> str | None:
    """Return why a record's interface-contract section is malformed or missing, or None."""
    if headings > 1 or len(contracts) > 1 or (headings == 1 and len(contracts) != 1):
        return f"'## {CONTRACT_HEADING}' must hold exactly one json code block"
    if not contracts and adr_id in REQUIRED_INTERFACE_CONTRACTS:
        return f"{adr_id} must define interface_contract kind {REQUIRED_INTERFACE_CONTRACTS[adr_id]!r}"
    return None


def _validate_contract_text(adr_id: str, rel: str, text: str) -> list[Violation]:
    """Parse one contract block and apply the existing contract validators."""
    try:
        contract = load_strict_json(text)
    except ValueError as err:
        return [_registry_violation(rel, f"{adr_id} interface contract is not valid JSON: {err}")]
    return [_registry_violation(rel, error) for error in validate_interface_contract(contract, adr_id)]


def _check_record_contract(adr_id: str, rel: str, contracts: list[str], headings: int) -> list[Violation]:
    """Validate the optional interface-contract block of one record."""
    error = _contract_shape_error(adr_id, contracts, headings)
    if error is not None:
        return [_registry_violation(rel, error)]
    return _validate_contract_text(adr_id, rel, contracts[0]) if contracts else []


def _record_location_error(repo_root: Path, adr_id: str, paths: list[Path]) -> Violation | None:
    """Return a violation unless the ADR has exactly one record inside docs/adr."""
    if len(paths) != 1:
        found = [path.relative_to(repo_root).as_posix() for path in paths]
        return _registry_violation(ADR_DIR, f"{adr_id} must have exactly one Markdown record; found {found}")
    if record_escapes_adr_dir(repo_root, paths[0]):
        rel = paths[0].relative_to(repo_root).as_posix()
        return _registry_violation(rel, "ADR record must be a regular file inside docs/adr")
    return None


def _read_record(repo_root: Path, path: Path) -> AdrRecord | Violation:
    """Read one record, or return the read failure as a violation."""
    try:
        return read_adr_record(repo_root, path)
    except (OSError, UnicodeDecodeError) as err:
        return _registry_violation(path.relative_to(repo_root).as_posix(), f"cannot read ADR record: {err}")


def _check_record_content(adr_id: str, entry: dict[str, object], record: AdrRecord) -> list[Violation]:
    """Validate the heading, rules, and contract of one record against its index entry."""
    rel = record.path
    violations: list[Violation] = []
    if not record.title.startswith(f"# {adr_id}: "):
        violations.append(_registry_violation(rel, f"first line must be the heading '# {adr_id}: <title>'"))
    indexed = {rule["id"] for rule in entry["rules"] if isinstance(rule, dict) and isinstance(rule.get("id"), str)}
    violations.extend(
        _registry_violation(rel, f"duplicate rule heading {rule_id}") for rule_id in record.duplicate_rules
    )
    for rule_id in sorted(indexed - set(record.rules)):
        violations.append(_registry_violation(rel, f"missing rule heading '### {rule_id}'"))
    for rule_id, text in record.rules.items():
        if rule_id not in indexed:
            violations.append(_registry_violation(rel, f"rule {rule_id} is not in {ADR_INDEX_PATH}"))
        elif not text:
            violations.append(_registry_violation(rel, f"rule {rule_id} has no text"))
    violations.extend(_check_record_contract(adr_id, rel, record.contracts, record.contract_headings))
    return violations


def _check_record(repo_root: Path, entry: dict[str, object], paths: list[Path]) -> list[Violation]:
    """Validate that one ADR has one record that documents exactly its rules."""
    adr_id = str(entry["id"])
    error = _record_location_error(repo_root, adr_id, paths)
    if error is not None:
        return [error]
    record = _read_record(repo_root, paths[0])
    if isinstance(record, Violation):
        return [record]
    return _check_record_content(adr_id, entry, record)


def _check_records(repo_root: Path, entries: list[dict[str, object]]) -> list[Violation]:
    """Validate the one-to-one link between index entries and ADR records."""
    records = find_adr_records(repo_root)
    violations: list[Violation] = []
    indexed_numbers: set[str] = set()
    for entry in entries:
        number = str(entry["id"]).removeprefix("ADR-")
        indexed_numbers.add(number)
        violations.extend(_check_record(repo_root, entry, records.get(number, [])))
    for number in sorted(set(records) - indexed_numbers):
        for path in records[number]:
            violations.append(
                _registry_violation(path.relative_to(repo_root).as_posix(), f"ADR-{number} is not in {ADR_INDEX_PATH}")
            )
    return violations


def _is_reconcilable(entry: object) -> bool:
    """True when an index entry has a valid ADR id and a rule list to compare with its record."""
    return (
        isinstance(entry, dict)
        and set(entry) == ADR_KEYS
        and isinstance(entry["id"], str)
        and ADR_ID_PATTERN.fullmatch(entry["id"]) is not None
        and isinstance(entry["rules"], list)
    )


def check_adr_registry(repo_root: Path, files: list[str] | None) -> list[Violation]:
    """Validate the ADR index, the ADR records, and exception references."""
    del files
    try:
        registry = load_adr_registry(repo_root)
        exceptions = load_adr_exceptions(repo_root)
    except (OSError, ValueError) as err:
        return [Violation("adr-registry", "ADR-REGISTRY", ADR_DIR, str(err))]
    violations = [_registry_violation(_ADR_EXCEPTIONS_PATH, error) for error in validate_adr_exceptions(exceptions)]
    adr_ids: set[str] = set()
    rule_ids: set[str] = set()
    for entry in registry:
        violations.extend(_check_adr_entry(entry, adr_ids, rule_ids))
    violations.extend(_check_records(repo_root, [entry for entry in registry if _is_reconcilable(entry)]))
    for exception in exceptions:
        rule_id = exception.get("rule_id")
        if not isinstance(rule_id, str) or rule_id not in rule_ids:
            violations.append(
                _registry_violation(_ADR_EXCEPTIONS_PATH, f"Exception references unknown rule id: {rule_id!r}")
            )
    return violations
