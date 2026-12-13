"""Generation, canonicalization, and drift checking for the committed
``/api/<major>/`` OpenAPI contracts (#1329, ADR-040).

The runtime DRF routes, serializers, permissions, and drf-spectacular
annotations remain the authoring source. This module renders that source into
the single committed publication artifact and provides the deterministic
regenerate-and-compare used by the CI drift gate. It is the one place that owns
the artifact path and canonical formatting so the committed file, the SPA type
generation, and the drift check never disagree on bytes.
"""

from __future__ import annotations

import difflib
import io
import json
import shutil
import subprocess  # nosec B404 - fixed argv, no shell; read-only git and pinned oasdiff only  # NOSONAR
import tempfile
from pathlib import Path
from typing import Any

from django.core.management import call_command

# The published API major. Version-keyed so ``/api/v2/`` can be published beside
# ``/api/v1/`` by selecting another artifact without copying this module.
API_MAJOR = "v1"

# ``shared/api/contract.py`` -> ``shared/api`` -> ``shared`` -> app root.
_APP_ROOT = Path(__file__).resolve().parents[2]
ARTIFACT_DIR = _APP_ROOT / "openapi"

# Max unified-diff lines surfaced by the drift gate. Keeps CI output bounded and
# never dumps the whole artifact (preflight: bounded diagnostics).
_MAX_DIFF_LINES = 60

# Fixed name of the pinned OpenAPI-aware compatibility checker, resolved from
# PATH. Not caller-configurable: the binary is provisioned by CI (ADR-037 pin +
# checksum) so no external/untrusted value ever reaches the subprocess argv.
_OASDIFF_BIN = "oasdiff"
_RANGE_SCOPE_OWNER_CORRECTION = (
    "GET /api/v1/cms/workspaces/{workspace_uuid}/range-scoping/ "
    "the response property `results/items/owner_id` became nullable for the status `200`\n"
)


# Schema settings for each later major, by import path. The /api/v2/ schema view
# uses the same settings, so the served and committed documents agree.
_MAJOR_SCHEMA_SETTINGS = {"v2": "config._drf_settings.SPECTACULAR_V2_SETTINGS"}


def artifact_path(major: str = API_MAJOR) -> Path:
    """Return the committed artifact path for an API major."""
    return ARTIFACT_DIR / f"{major}.json"


def migration_path(major: str) -> Path:
    """Return the migration note that maps a later major's operations to the previous major."""
    return ARTIFACT_DIR / f"{major}.migration.json"


def _operation_ids(document: dict[str, Any]) -> list[str]:
    """List the operation ids of an OpenAPI document."""
    return [
        operation["operationId"]
        for item in document.get("paths", {}).values()
        for operation in item.values()
        if isinstance(operation, dict) and "operationId" in operation
    ]


def check_migration_note(major: str) -> tuple[bool, str]:
    """Verify that every operation of a later major names the operation it replaces (ADR-040-R2).

    The note must name this major and its predecessor. Each committed operation of
    this major appears exactly once with a non-empty change summary, and each
    replaced operation exists in the committed predecessor artifact.
    """
    previous = f"v{int(major.removeprefix('v')) - 1}"
    path = migration_path(major)
    if not path.exists():
        return False, f"Migration note is missing: {path}."
    try:
        note = json.loads(path.read_text(encoding="utf-8"))
        current = _operation_ids(json.loads(artifact_path(major).read_text(encoding="utf-8")))
        replaced = set(_operation_ids(json.loads(artifact_path(previous).read_text(encoding="utf-8"))))
    except (OSError, ValueError) as exc:
        return False, f"Migration note or artifact is unreadable: {exc}"
    problems = _migration_note_problems(note, path.name, major, previous, current, replaced)
    return not problems, "\n".join(problems)


def _migration_note_problems(
    note: object, name: str, major: str, previous: str, current: list[str], replaced: set[str]
) -> list[str]:
    """List each way the migration note fails to cover this major's operations."""
    if not isinstance(note, dict) or not isinstance(operations := note.get("operations"), list):
        return [f"{name} must be an object with an operations list."]
    if note.get("api_major") != major or note.get("replaces") != previous:
        return [f"{name} must name api_major {major!r} and replaces {previous!r}."]
    problems = [problem for entry in operations if (problem := _entry_problem(entry, previous, replaced))]
    noted = [str(entry.get("operation_id")) for entry in operations if isinstance(entry, dict)]
    if sorted(noted) != sorted(current):
        problems.append(f"Noted operations {sorted(noted)} differ from {major} operations {sorted(current)}")
    return problems


def _entry_problem(entry: object, previous: str, replaced: set[str]) -> str | None:
    """Return why one migration entry is invalid, or None."""
    if not isinstance(entry, dict) or not isinstance(entry.get("change"), str) or not entry["change"].strip():
        return f"Entry without a change summary: {entry!r}"
    if entry.get("replaces") not in replaced:
        return f"{entry.get('operation_id')!r} replaces an unknown {previous} operation"
    return None


def retirement_path(major: str = API_MAJOR) -> Path:
    """Return the accepted whole-feature retirement metadata for an API major."""
    return ARTIFACT_DIR / f"{major}.retirements.json"


def _read_retirements(path: Path, major: str) -> list[dict[str, Any]]:
    """Load and validate the retirement list for the requested API major."""
    metadata = json.loads(path.read_text(encoding="utf-8"))
    retirements = metadata.get("retirements")
    if metadata.get("api_major") != major or not isinstance(retirements, list) or not retirements:
        raise RuntimeError(f"Invalid API retirement metadata: {path}")
    if any(not _has_valid_retirement_header(retirement) for retirement in retirements):
        raise RuntimeError(f"Invalid API retirement metadata: {path}")
    return retirements


def _has_valid_retirement_header(retirement: object) -> bool:
    """Return whether a retirement entry has its required audit identity."""
    if not isinstance(retirement, dict) or not retirement.get("adr"):
        return False
    issue = retirement.get("issue")
    return isinstance(issue, int) and issue > 0


def _remove_retired_path(base: dict[str, Any], current: dict[str, Any], retired_path: str) -> None:
    """Remove one retired path unless the current contract reintroduced it."""
    if retired_path in current.get("paths", {}):
        raise RuntimeError(f"Retired API path was reintroduced: {retired_path}")
    base.get("paths", {}).pop(retired_path, None)


def _remove_retired_property(
    base: dict[str, Any],
    current: dict[str, Any],
    retired_property: dict[str, str],
) -> None:
    """Remove one retired response field unless the current contract restored it."""
    schema_name = retired_property["schema"]
    property_name = retired_property["property"]
    current_schema = current.get("components", {}).get("schemas", {}).get(schema_name, {})
    if property_name in current_schema.get("properties", {}):
        raise RuntimeError(f"Retired API response property was reintroduced: {schema_name}.{property_name}")

    base_schema = base.get("components", {}).get("schemas", {}).get(schema_name, {})
    base_schema.get("properties", {}).pop(property_name, None)
    if property_name in base_schema.get("required", []):
        base_schema["required"].remove(property_name)


def _remove_retired_operation(base: dict[str, Any], current: dict[str, Any], operation: dict[str, Any]) -> None:
    """Project one exact retired write operation; refuse it if the current schema still has it."""
    path, method = operation["path"], operation["method"]
    if method not in {"post", "put", "patch", "delete"} or not isinstance(path, str) or not path.startswith("/"):
        raise RuntimeError("Invalid retired write operation")
    if method in current.get("paths", {}).get(path, {}):
        raise RuntimeError(f"Retired API operation was reintroduced: {method} {path}")
    base.get("paths", {}).get(path, {}).pop(method, None)


def _apply_retirement(base: dict[str, Any], current: dict[str, Any], retirement: dict[str, Any]) -> None:
    """Project every exact path and response field in one retirement record."""
    projections = (
        ("paths", _remove_retired_path),
        ("operations", _remove_retired_operation),
        ("response_schema_properties", _remove_retired_property),
        ("parameters", _remove_retired_parameter),
        ("schema_enum_values", _remove_retired_schema_enum_values),
        ("parameter_enum_values", _remove_retired_parameter_enum_values),
    )
    for key, project in projections:
        for entry in retirement.get(key, []):
            project(base, current, entry)


def _validate_retired_parameter(parameter: dict[str, str]) -> None:
    """Require an exact parameter location before projecting a retirement."""
    if (
        not isinstance(parameter, dict)
        or set(parameter) != {"path", "method", "name", "in"}
        or not all(isinstance(value, str) for value in parameter.values())
        or (
            parameter["method"] not in {"get", "post", "put", "patch", "delete", "head", "options"}
            or parameter["in"] not in {"query", "header", "cookie"}
            or not parameter["path"].startswith("/")
            or not parameter["name"]
        )
    ):
        raise RuntimeError("Invalid retired API parameter")


def _remove_retired_parameter(base: dict[str, Any], current: dict[str, Any], parameter: dict[str, str]) -> None:
    """Project one exact ADR-backed parameter; preserve every other operation and field."""
    _validate_retired_parameter(parameter)
    path, method = parameter["path"], parameter["method"]

    def matches(item: dict[str, object]) -> bool:
        """Match both parameter name and location in the published operation."""
        return item.get("name") == parameter["name"] and item.get("in") == parameter["in"]

    if any(matches(item) for item in current.get("paths", {}).get(path, {}).get(method, {}).get("parameters", [])):
        raise RuntimeError(f"Retired API parameter was reintroduced: {method} {path} {parameter['name']}")
    operation = base.get("paths", {}).get(path, {}).get(method)
    if operation is not None and "parameters" in operation:
        operation["parameters"] = [item for item in operation["parameters"] if not matches(item)]


def _retired_enum_values(entry: dict[str, Any], keys: set[str]) -> frozenset[str]:
    """Require exact keys and a non-empty list of named string values."""
    values = entry.get("values") if isinstance(entry, dict) else None
    if (
        not isinstance(entry, dict)
        or set(entry) != keys | {"values"}
        or not isinstance(values, list)
        or not values
        or not all(isinstance(value, str) and value for value in values)
    ):
        raise RuntimeError("Invalid retired API enum values")
    return frozenset(values)


def _project_enum(
    base_schema: dict[str, Any], current_schema: dict[str, Any], values: frozenset[str], label: str
) -> None:
    """Drop only the named values from the baseline enum; a current value is a reintroduction."""
    if values & set(current_schema.get("enum", [])):
        raise RuntimeError(f"Retired API enum value was reintroduced: {label}")
    if "enum" in base_schema:
        base_schema["enum"] = [value for value in base_schema["enum"] if value not in values]


def _remove_retired_schema_enum_values(base: dict[str, Any], current: dict[str, Any], entry: dict[str, Any]) -> None:
    """Project named values out of one component enum schema."""
    values = _retired_enum_values(entry, {"schema"})
    name = entry["schema"]
    if not isinstance(name, str) or not name:
        raise RuntimeError("Invalid retired API enum values")
    base_schema = base.get("components", {}).get("schemas", {}).get(name, {})
    current_schema = current.get("components", {}).get("schemas", {}).get(name, {})
    _project_enum(base_schema, current_schema, values, name)


def _remove_retired_parameter_enum_values(base: dict[str, Any], current: dict[str, Any], entry: dict[str, Any]) -> None:
    """Project named values out of one exact operation parameter's enum."""
    values = _retired_enum_values(entry, {"path", "method", "name", "in"})
    _validate_retired_parameter({key: entry[key] for key in ("path", "method", "name", "in")})
    path, method = entry["path"], entry["method"]

    def schema(document: dict[str, Any]) -> dict[str, Any]:
        """Return the matching parameter schema, or an empty schema when absent."""
        operation = document.get("paths", {}).get(path, {}).get(method, {})
        for item in operation.get("parameters", []):
            if item.get("name") == entry["name"] and item.get("in") == entry["in"]:
                return item.get("schema", {})
        return {}

    _project_enum(schema(base), schema(current), values, f"{method} {path} {entry['name']}")


def apply_accepted_retirements(base_text: str, current_text: str, major: str = API_MAJOR) -> str:
    """Project accepted whole-feature retirements out of the trusted baseline.

    Ordinary breaking changes still go through oasdiff unchanged. This narrow
    projection exists for the ADR-040 carve-out where a separately accepted ADR
    removes a complete product instead of preserving it under another API
    major. Every path, response property, parameter, and enum value is exact and
    must be absent from the current runtime contract; metadata cannot waive
    unrelated changes or hide a reintroduced surface.
    """
    path = retirement_path(major)
    if not path.exists():
        return base_text

    retirements = _read_retirements(path, major)
    base: dict[str, Any] = json.loads(base_text)
    current: dict[str, Any] = json.loads(current_text)
    for retirement in retirements:
        _apply_retirement(base, current, retirement)

    return _canonicalize(base)


def generate_openapi_document(major: str = API_MAJOR) -> str:
    """Return the canonical committed-artifact text for the ``/api/<major>/`` surface.

    Generation runs drf-spectacular with validation and fail-on-warn, so an
    unresolved serializer, operation-id collision, schema warning, or invalid
    document raises rather than producing a graceful-fallback artifact.
    """
    buffer = io.StringIO()
    call_command(
        "spectacular",
        format="openapi-json",
        validate=True,
        fail_on_warn=True,
        api_version=major,
        custom_settings=_MAJOR_SCHEMA_SETTINGS.get(major),
        stdout=buffer,
    )
    document: dict[str, Any] = json.loads(buffer.getvalue())
    return _canonicalize(document)


def _canonicalize(document: dict[str, Any]) -> str:
    """Render an OpenAPI document to stable, review-friendly JSON.

    drf-spectacular emits keys in a deterministic order already; re-dumping with
    a fixed indent, non-escaped unicode, and a trailing newline pins the exact
    bytes the drift gate compares and keeps the end-of-file-fixer hook a no-op.
    """
    return json.dumps(document, indent=2, ensure_ascii=False) + "\n"


def write_artifact(major: str = API_MAJOR) -> Path:
    """Regenerate and write the committed OpenAPI artifact. Returns its path."""
    path = artifact_path(major)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(generate_openapi_document(major), encoding="utf-8")
    return path


def check_drift(major: str = API_MAJOR) -> tuple[bool, str]:
    """Compare a fresh generation against the committed artifact.

    Returns ``(is_current, detail)``. ``detail`` is empty on success and a
    bounded unified diff (or a missing-file message) on drift.
    """
    path = artifact_path(major)
    if not path.exists():
        return False, f"Committed artifact is missing: {path}. Run `manage.py api_contract`."
    current = generate_openapi_document(major)
    committed = path.read_text(encoding="utf-8")
    if current == committed:
        return True, ""
    diff = difflib.unified_diff(
        committed.splitlines(),
        current.splitlines(),
        fromfile=f"committed:{path.name}",
        tofile="regenerated",
        lineterm="",
    )
    lines = list(diff)
    detail = "\n".join(lines[:_MAX_DIFF_LINES])
    if len(lines) > _MAX_DIFF_LINES:
        detail += f"\n... ({len(lines) - _MAX_DIFF_LINES} more diff lines truncated)"
    return False, detail


def _git(*args: str, cwd: Path | None = None) -> subprocess.CompletedProcess[str]:
    """Run a read-only git command (defaults to the artifact directory)."""
    git = shutil.which("git") or "git"
    return subprocess.run(  # noqa: S603  # nosec B603 - fixed argv, no shell; read-only git
        [git, *args],
        cwd=cwd or ARTIFACT_DIR,
        capture_output=True,
        text=True,
        check=False,
    )


def resolve_base_document(base_ref: str, major: str = API_MAJOR) -> str | None:
    """Return the committed artifact text from ``base_ref`` (trusted history).

    Reads the artifact from the base branch via ``git show`` so the
    breaking-change comparison uses the already-published contract, never a
    baseline the current PR can rewrite.

    Fails closed: an unresolvable base ref or an unreadable artifact object
    raises, so a broken baseline lookup can never silently let a breaking change
    through. Returns ``None`` ONLY when the base ref resolves but genuinely has no
    committed artifact (the legitimate first-publication case).
    """
    toplevel_result = _git("rev-parse", "--show-toplevel")
    if toplevel_result.returncode != 0:
        raise RuntimeError(f"git rev-parse failed: {toplevel_result.stderr.strip()}")
    toplevel = Path(toplevel_result.stdout.strip())
    # Path-scoped git commands run from the repo root so the repo-relative
    # pathspec (ls-tree) and the ``<ref>:<path>`` lookup (git show) resolve
    # consistently regardless of where the process was launched.
    repo_relative = artifact_path(major).relative_to(toplevel).as_posix()
    # The base ref itself must resolve; if it does not, fail rather than skip.
    resolved = _git("rev-parse", "--verify", "--quiet", f"{base_ref}^{{commit}}")
    if resolved.returncode != 0:
        raise RuntimeError(f"base ref {base_ref!r} could not be resolved for the breaking-change gate")
    # Discriminate "path genuinely absent" from "lookup failed": ls-tree exits 0
    # for a resolvable ref and prints a tree entry only when the path exists. A
    # nonzero status is an error and must fail closed, never skip the gate.
    listed = _git("ls-tree", base_ref, "--", repo_relative, cwd=toplevel)
    if listed.returncode != 0:
        raise RuntimeError(f"failed to query {repo_relative} at {base_ref}: {listed.stderr.strip()}")
    if not listed.stdout.strip():
        # Ref resolves but has no committed artifact — the legitimate first-publication skip.
        return None
    shown = _git("show", f"{base_ref}:{repo_relative}", cwd=toplevel)
    if shown.returncode != 0:
        raise RuntimeError(f"failed to read {repo_relative} at {base_ref}: {shown.stderr.strip()}")
    return shown.stdout


def _range_scope_owner_schema(document: str) -> object:
    """Return the sole response property covered by the #3038 exception."""
    schemas = json.loads(document).get("components", {}).get("schemas", {})
    return schemas.get("RangeScopeBinding", {}).get("properties", {}).get("owner_id")


def check_breaking_changes(
    base_text: str, current_text: str, *, allow_range_scope_owner_correction: bool = False
) -> tuple[bool, str]:
    """Compare two OpenAPI documents for consumer-breaking changes via oasdiff.

    Returns ``(is_compatible, detail)``. ``oasdiff breaking --fail-on ERR`` exits
    non-zero when it finds a breaking change; the OpenAPI-aware semantics live in
    oasdiff, not in this wrapper. An ordinary breaking change to ``/api/v1/``
    must ship as a parallel ``/api/v2/`` with a migration note; a complete
    product retirement requires accepted retirement metadata (ADR-040).
    """
    binary = shutil.which(_OASDIFF_BIN) or _OASDIFF_BIN
    with tempfile.TemporaryDirectory() as tmp:
        # Fixed, literal file names under a private temp dir — the paths never
        # derive from the document contents; only trusted OpenAPI JSON is written
        # through the open file handle.
        base_file = Path(tmp) / "base.json"
        revision_file = Path(tmp) / "revision.json"
        with base_file.open("w", encoding="utf-8") as handle:
            handle.write(base_text)
        with revision_file.open("w", encoding="utf-8") as handle:
            handle.write(current_text)
        command = [binary, "breaking", str(base_file), str(revision_file), "--fail-on", "ERR"]
        if (
            allow_range_scope_owner_correction
            and _range_scope_owner_schema(base_text) == {"type": "integer"}
            and _range_scope_owner_schema(current_text) == {"type": "integer", "nullable": True}
        ):
            approved = Path(tmp) / "range-scope-owner-correction.txt"
            approved.write_text(_RANGE_SCOPE_OWNER_CORRECTION, encoding="utf-8")
            command.extend(("--err-ignore", str(approved)))
        result = subprocess.run(  # noqa: S603  # nosec B603 - fixed argv, no shell; pinned oasdiff binary
            command,
            capture_output=True,
            text=True,
            check=False,
        )
    detail = (result.stdout + result.stderr).strip()
    return result.returncode == 0, detail


def check_breaking_against(base_ref: str, major: str = API_MAJOR) -> tuple[bool, str]:
    """Run the breaking-change gate for the committed artifact against ``base_ref``.

    Returns ``(ok, detail)``. When the base ref has no committed artifact the gate
    passes (a newly published major has no prior consumer to break).
    """
    base_text = resolve_base_document(base_ref, major)
    if base_text is None:
        return True, f"No committed artifact on {base_ref}; new API major, breaking-change gate skipped."
    path = artifact_path(major)
    if not path.exists():
        return False, f"Committed artifact is missing: {path}. Run `manage.py api_contract`."
    current_text = path.read_text(encoding="utf-8")
    projected_base = apply_accepted_retirements(base_text, current_text, major)
    return check_breaking_changes(projected_base, current_text, allow_range_scope_owner_correction=major == "v1")
