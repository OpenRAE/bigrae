"""Structural gates for shared contract validation and canonical digests (#2873).

Pydantic models validate the contracts in ``shared``, so no private
``_require_*``, ``_bounded_*`` or ``_coerce_*`` function may return there.
``shared.contracts.operation_envelope.canonical_payload_digest`` is the one
canonical JSON digest function, so no other function may hash sorted JSON,
and no other module may call the SDK digest directly.
"""

from __future__ import annotations

import ast
import re
from pathlib import Path

_SHARED = Path(__file__).resolve().parents[2] / "shared"
_VALIDATOR_NAME = re.compile(r"^_(require|bounded|coerce)_")
_DIGEST_OWNER = _SHARED / "contracts" / "operation_envelope.py"
# Frozen for reproducible upgrades: it implements the historical v1 profile itself.
_FROZEN = {_SHARED / "migrations" / "0020_audit_integrity_chain.py"}


def _modules() -> list[tuple[Path, ast.Module]]:
    return [(path, ast.parse(path.read_text(encoding="utf-8"))) for path in sorted(_SHARED.rglob("*.py"))]


def _functions(tree: ast.Module) -> list[ast.FunctionDef | ast.AsyncFunctionDef]:
    return [node for node in ast.walk(tree) if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef)]


def _is_sorted_json_dump(node: ast.AST) -> bool:
    return (
        isinstance(node, ast.Call)
        and isinstance(node.func, ast.Attribute)
        and node.func.attr == "dumps"
        and any(
            keyword.arg == "sort_keys" and isinstance(keyword.value, ast.Constant) and keyword.value.value is True
            for keyword in node.keywords
        )
    )


def _is_sha256_call(node: ast.AST) -> bool:
    if not isinstance(node, ast.Call):
        return False
    func = node.func
    return (isinstance(func, ast.Attribute) and func.attr == "sha256") or (
        isinstance(func, ast.Name) and func.id == "sha256"
    )


def test_shared_has_no_private_validator_functions() -> None:
    found = [
        f"{path.relative_to(_SHARED)}:{function.lineno} {function.name}"
        for path, tree in _modules()
        for function in _functions(tree)
        if _VALIDATOR_NAME.match(function.name)
    ]

    assert found == []


def test_no_shared_function_hashes_sorted_json_itself() -> None:
    found = [
        f"{path.relative_to(_SHARED)}:{function.lineno} {function.name}"
        for path, tree in _modules()
        if path not in _FROZEN
        for function in _functions(tree)
        if any(_is_sorted_json_dump(node) for node in ast.walk(function))
        and any(_is_sha256_call(node) for node in ast.walk(function))
    ]

    assert found == []


def test_only_the_digest_entry_point_imports_the_sdk_digest() -> None:
    found = [
        f"{path.relative_to(_SHARED)}:{node.lineno}"
        for path, tree in _modules()
        if path != _DIGEST_OWNER
        for node in ast.walk(tree)
        if isinstance(node, ast.ImportFrom)
        and node.module in {"shifter_adapter_sdk.runtime", "bigrae_adapter_sdk.runtime"}
        and any(alias.name == "canonical_digest" for alias in node.names)
    ]

    assert found == []
