"""Terraform source access for the Shifter Checkov policies.

Checkov renders attribute values before a resource check runs. Rendering
replaces source references with resolved values. It also keeps a whole
``jsonencode`` policy as one string when one argument does not resolve. The
Shifter policies examine source expressions, so this module parses the scanned
file again with the HCL grammar that Checkov bundles. A ``jsonencode`` argument
stays structured. Every other expression keeps its source text as ``${...}``.
"""

from __future__ import annotations

import functools
import json
import re
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from checkov.common.graph.graph_builder import CustomAttributes
from checkov.common.models.enums import CheckCategories, CheckResult
from checkov.terraform.checks.resource.base_resource_check import BaseResourceCheck
from hcl2.parser import Hcl2
from hcl2.transformer import DictTransformer
from lark import Tree
from lark.exceptions import LarkError

# ``<scanned file>:<resource type>:<name>[<count index or for_each key>]``. A
# for_each key can hold ``:`` and ``]``, so the type and name anchor the match.
_ENTITY_PATH = re.compile(r"^(?P<file>.+?):(?P<type>[A-Za-z0-9_-]+):(?P<name>[A-Za-z0-9_-]+)(?:\[.*\])?$", re.DOTALL)


class _SourceTransformer(DictTransformer):
    """Keep ``jsonencode`` arguments as structures and keep grouping parentheses.

    The upstream transformer drops grouping parentheses, so ``!(a && b)`` and
    ``!a && b`` give the same text. A policy that compares expressions must see
    the difference.
    """

    def paren_expr(self, args: list) -> Any:
        (inner,) = self.strip_new_line_tokens(args)
        return f"({inner})" if isinstance(inner, str) else inner

    def function_call(self, args: list) -> Any:
        parts = self.strip_new_line_tokens(args)
        if (
            str(parts[0]) == "jsonencode"
            and len(parts) == 2
            and len(parts[1]) == 1
            and isinstance(parts[1][0], dict | list)
        ):
            return parts[1][0]
        return super().function_call(args)


# Errors that mean a Terraform source file could not be read or parsed.
PARSE_ERRORS = (LarkError, OSError, UnicodeDecodeError)

# Children of an ``expr_term`` that only a parenthesized expression produces.
_GROUPED_EXPRESSIONS = frozenset({"expr_term", "unary_op", "binary_op", "conditional"})


def _mark_grouping(tree: Tree) -> Tree:
    """Replace each parenthesized ``expr_term`` with a ``paren_expr`` node.

    Lark drops the anonymous ``(`` and ``)`` tokens, so the tree shape is the
    only sign of grouping: the term holds one expression and no other subtree.
    """
    for node in tree.iter_subtrees():
        for index, child in enumerate(node.children):
            if not isinstance(child, Tree) or child.data != "expr_term":
                continue
            subtrees = [item for item in child.children if isinstance(item, Tree)]
            if len(subtrees) == 1 and subtrees[0].data in _GROUPED_EXPRESSIONS:
                node.children[index] = Tree("paren_expr", child.children, child.meta)
    return tree


@functools.lru_cache(maxsize=256)
def _parse(path: str, _mtime_ns: int, _size: int) -> dict[str, Any]:
    text = Path(path).read_text(encoding="utf-8")
    return _SourceTransformer().transform(_mark_grouping(Hcl2.lark_parser.parse(text + "\n")))


def parse_expression(expression: str) -> Any:
    """Return the parsed value of one HCL expression, as ``parse_file`` gives it."""
    return _parse_expression(expression)


@functools.lru_cache(maxsize=256)
def _parse_expression(expression: str) -> Any:
    tree = _mark_grouping(Hcl2.lark_parser.parse(f"value = {expression}\n"))
    return _SourceTransformer().transform(tree)["value"][0]


def parse_file(path: Path) -> dict[str, Any]:
    """Return the parsed definitions of one Terraform file."""
    stat = path.stat()
    return _parse(str(path), stat.st_mtime_ns, stat.st_size)


def blocks(definitions: dict[str, Any], kind: str) -> Iterator[tuple[str, str, dict[str, Any]]]:
    """Yield ``(type, name, body)`` for labelled blocks, such as resources."""
    for entry in definitions.get(kind, []):
        for block_type, named in entry.items():
            for name, body in named.items():
                yield block_type, name, body


def named_blocks(definitions: dict[str, Any], kind: str) -> Iterator[tuple[str, dict[str, Any]]]:
    """Yield ``(name, body)`` for blocks with one label, such as variables."""
    for entry in definitions.get(kind, []):
        yield from entry.items()


def local_values(definitions: dict[str, Any]) -> dict[str, Any]:
    """Return the ``locals`` assignments of the definitions."""
    values: dict[str, Any] = {}
    for entry in definitions.get("locals", []):
        values.update({key: value for key, value in entry.items() if not key.startswith("__")})
    return values


def directory_locals(directory: Path) -> dict[str, Any]:
    """Return the ``locals`` assignments of every Terraform file in a directory."""
    found: dict[str, Any] = {}
    for path in sorted(directory.glob("*.tf")):
        found.update(local_values(parse_file(path)))
    return found


# The statement keys that hold actions, in jsonencode and policy-document form.
ACTION_KEYS = ("Action", "NotAction", "actions", "not_actions")
_WHOLE_LOCAL = re.compile(r"\$\{local\.(\w+)\}")


def _resolved_actions(value: Any, local: dict[str, Any], seen: frozenset[str]) -> list[Any]:
    """Return action items with each whole ``${local.name}`` item replaced by its value."""
    found: list[Any] = []
    for item in value if isinstance(value, list) else [value]:
        if isinstance(item, list):
            found += _resolved_actions(item, local, seen)
            continue
        match = _WHOLE_LOCAL.fullmatch(item) if isinstance(item, str) else None
        if match and match.group(1) in local and match.group(1) not in seen:
            found += _resolved_actions(local[match.group(1)], local, seen | {match.group(1)})
        else:
            found.append(item)
    return found


def resolve_action_locals(node: Any, local: dict[str, Any]) -> Any:
    """Return a copy of a policy value with local references in its actions resolved.

    Terraform gives ``Action = local.x`` the value of the local, so a policy
    must compare that value. An action that stays an expression is not
    resolved here; the action helpers treat it as the wildcard action.
    """
    if isinstance(node, dict):
        return {
            key: _resolved_actions(value, local, frozenset())
            if key in ACTION_KEYS
            else resolve_action_locals(value, local)
            for key, value in node.items()
        }
    if isinstance(node, list):
        return [resolve_action_locals(item, local) for item in node]
    return node


def is_expression(value: Any) -> bool:
    """Return whether a parsed value is a Terraform expression, not a literal string."""
    return not isinstance(value, str) or "${" in value


def attribute(body: dict[str, Any], key: str, default: Any = None) -> Any:
    """Return one attribute value. The parser wraps each value in a list."""
    values = body.get(key)
    if not isinstance(values, list) or not values:
        return default
    return values[0]


def as_list(value: Any) -> list[Any]:
    """Return a scalar as a one-item list and a list unchanged."""
    if value is None:
        return []
    return value if isinstance(value, list) else [value]


def strings(value: Any) -> list[str]:
    """Return every string in a parsed value, at any depth."""
    if isinstance(value, str):
        return [value]
    if isinstance(value, dict):
        return [text for item in value.values() for text in strings(item)]
    if isinstance(value, list):
        return [text for item in value for text in strings(item)]
    return []


def policy_document(value: Any) -> dict[str, Any] | None:
    """Return an IAM policy document from a parsed or JSON string value."""
    if isinstance(value, dict):
        return value
    if isinstance(value, str) and not value.startswith("${"):
        try:
            document = json.loads(value)
        except json.JSONDecodeError:
            return None
        return document if isinstance(document, dict) else None
    return None


def statements(document: dict[str, Any]) -> list[dict[str, Any]]:
    """Return the statements of an IAM policy document."""
    return [item for item in as_list(document.get("Statement")) if isinstance(item, dict)]


def values(statement: dict[str, Any], key: str) -> list[str]:
    """Return the string values of a statement key, such as Action or Resource."""
    return [str(item) for item in as_list(statement.get(key))]


def action_matches(pattern: str, action: str) -> bool:
    """Return whether an IAM action pattern matches an action.

    IAM action names are case-insensitive, so the match ignores case. Only ``*``
    and ``?`` are wildcards; every other character matches itself.
    """
    regex = "".join(".*" if char == "*" else "." if char == "?" else re.escape(char) for char in pattern.lower())
    return re.fullmatch(regex, action.lower(), re.DOTALL) is not None


def action_patterns(statement: dict[str, Any]) -> list[str]:
    """Return the action patterns of a statement under IAM grant semantics.

    An ``Allow`` statement with ``NotAction`` grants every action that the
    exclusion does not name, so it also gives the pattern ``*``. A statement
    without ``Effect`` counts as ``Allow``.
    """
    # An action that stays an expression can be any action, so it counts as ``*``.
    patterns = ["*" if is_expression(item) else item for item in as_list(statement.get("Action"))]
    if "NotAction" in statement and statement.get("Effect", "Allow") == "Allow":
        patterns.append("*")
    return patterns


def grants_action(statement: dict[str, Any], action: str) -> bool:
    """Return whether a statement names an action under IAM semantics.

    An ``Action`` pattern matches without case. An ``Allow`` statement with
    ``NotAction`` names the action unless a ``NotAction`` pattern excludes it.
    """
    if any(is_expression(item) or action_matches(item, action) for item in as_list(statement.get("Action"))):
        return True
    if "NotAction" not in statement or statement.get("Effect", "Allow") != "Allow":
        return False
    return not any(action_matches(pattern, action) for pattern in values(statement, "NotAction"))


def condition_keys(statement: dict[str, Any], operators: tuple[str, ...]) -> set[str]:
    """Return the condition keys under the given condition operators."""
    condition = statement.get("Condition")
    if not isinstance(condition, dict):
        return set()
    keys: set[str] = set()
    for operator in operators:
        block = condition.get(operator)
        if isinstance(block, dict):
            keys.update(block)
    return keys


def condition_values(statement: dict[str, Any], operators: tuple[str, ...], key: str) -> list[str]:
    """Return the values of one condition key under the given operators."""
    condition = statement.get("Condition")
    if not isinstance(condition, dict):
        return []
    found: list[str] = []
    for operator in operators:
        block = condition.get(operator)
        if isinstance(block, dict) and key in block:
            found += [str(item) for item in as_list(block[key])]
    return found


POSITIVE_STRING_OPERATORS = ("StringEquals", "StringLike")


# The Shifter ownership tags and the only values that bound them.
OWNERSHIP_TAG_VALUES: dict[str, frozenset[str]] = {
    "shifter:system": frozenset({"shifter"}),
    "shifter:environment": frozenset({"${var.environment}"}),
    "ManagedBy": frozenset({"terraform", "shifter"}),
}


def has_wildcard(value: str) -> bool:
    """Return whether an IAM condition value has a ``*`` or ``?`` wildcard."""
    return "*" in value or "?" in value


def bounded_values(statement: dict[str, Any], key: str) -> list[str]:
    """Return the values that bound a condition key, or an empty list.

    A key bounds a grant only under a positive string operator, with at least
    one value and no wildcard value. ``Null`` with ``false`` proves only that
    the key is present, and a negative operator does not bound the key.
    """
    found = condition_values(statement, POSITIVE_STRING_OPERATORS, key)
    if not found or any(has_wildcard(value) for value in found):
        return []
    return found


def requires_key(statement: dict[str, Any], key: str) -> bool:
    """Return whether a statement bounds a condition key with exact values.

    A Shifter ownership tag key (``<service>:ResourceTag/<tag>`` or
    ``aws:RequestTag/<tag>``) must also use only the approved tag values.
    """
    found = bounded_values(statement, key)
    if not found:
        return False
    allowed = OWNERSHIP_TAG_VALUES.get(key.split("Tag/", 1)[1]) if "Tag/" in key else None
    return allowed is None or set(found) <= allowed


@dataclass(frozen=True)
class ResourceSource:
    """The source definition of the resource that Checkov scans."""

    path: Path
    resource_type: str
    name: str
    body: dict[str, Any]

    def is_file(self, suffix: str) -> bool:
        """Return whether the source file path ends with a repository path."""
        return self.path.as_posix().endswith("/" + suffix.lstrip("/"))

    def is_in(self, directory: str) -> bool:
        """Return whether the source file is in a repository directory."""
        return self.path.parent.as_posix().endswith("/" + directory.strip("/"))

    def policy_statements(self) -> list[dict[str, Any]] | None:
        """Return the statements of the ``policy`` attribute, or None if unreadable."""
        document = policy_document(attribute(self.body, "policy"))
        return None if document is None else statements(resolve_action_locals(document, self.module_locals()))

    def module_locals(self) -> dict[str, Any]:
        """Return the ``locals`` assignments of every file in the module directory."""
        return directory_locals(self.path.parent)

    def is_under(self, directory: str) -> bool:
        """Return whether the source file is in a repository directory tree."""
        marker = "/" + directory.strip("/") + "/"
        return marker in self.path.as_posix()

    def file_definitions(self) -> dict[str, Any]:
        return parse_file(self.path)

    def is_first_in_file(self) -> bool:
        """Return whether no resource starts before this one in its file."""
        starts = [body.get("__start_line__", 0) for _, _, body in blocks(self.file_definitions(), "resource")]
        return self.body.get("__start_line__") == min(starts)

    def module_files(self) -> list[tuple[Path, dict[str, Any]]]:
        """Return the parsed definitions of every file in the module directory."""
        return [(path, parse_file(path)) for path in sorted(self.path.parent.glob("*.tf"))]


class SourcePolicy(BaseResourceCheck):
    """A resource check that evaluates the source definition of the resource.

    A subclass returns violation reasons from ``violations``. The check fails
    with those reasons as details. It also fails when the source cannot be read,
    so a parser gap cannot make a guarded resource pass.

    ``applies`` limits a policy to its target files. A file contract sets
    ``file_contract``: only the first resource of the target file evaluates the
    contract, so one defect gives one failure. Other resources give no result.
    """

    file_contract = False

    def __init__(
        self,
        *,
        check_id: str,
        name: str,
        resources: tuple[str, ...],
        category: CheckCategories = CheckCategories.IAM,
    ) -> None:
        super().__init__(name=name, id=check_id, categories=(category,), supported_resources=resources)

    def applies(self, source: ResourceSource) -> bool:
        return True

    def violations(self, source: ResourceSource) -> list[str]:
        raise NotImplementedError

    def scan_entity_conf(self, conf: dict[str, list[Any]], entity_type: str) -> CheckResult:
        """Scan every resource block, also one whose ``count`` resolves to 0.

        The base class skips a resource with ``count = 0``. A source rule must
        also hold for a resource that a variable turns off, because a later
        input can turn it on. The policy reads the source, not ``conf``.
        """
        self.entity_type = entity_type
        return self.scan_resource_conf(conf)

    def scan_resource_conf(self, conf: dict[str, Any]) -> CheckResult:
        try:
            source = self._source(conf)
        except (LarkError, OSError, UnicodeDecodeError) as error:
            self.details = [f"Terraform source could not be parsed: {type(error).__name__}"]
            return CheckResult.FAILED
        if source is None:
            self.details = ["Terraform source of the resource could not be found"]
            return CheckResult.FAILED
        if not self.applies(source) or (self.file_contract and not source.is_first_in_file()):
            return CheckResult.UNKNOWN
        reasons = self.violations(source)
        if reasons:
            self.details = list(dict.fromkeys(reasons))
            return CheckResult.FAILED
        return CheckResult.PASSED

    def _source(self, conf: dict[str, Any]) -> ResourceSource | None:
        match = _ENTITY_PATH.match(self.entity_path)
        if match is None:
            return None
        scanned_file, resource_type, name = match.group("file", "type", "name")
        start = conf.get("__start_line__")
        for path in self._file_paths(conf.get(CustomAttributes.TF_RESOURCE_ADDRESS), start, scanned_file):
            for block_type, block_name, body in blocks(parse_file(path), "resource"):
                if (block_type, block_name) == (resource_type, name) and body.get("__start_line__") == start:
                    return ResourceSource(path, resource_type, name, body)
        return None

    def _file_paths(self, address: Any, start: Any, scanned_file: str) -> list[Path]:
        """Return the source files of graph nodes with this address and position.

        Module addresses repeat when two roots call modules with the same name,
        so the start line and the scanned file path select the node.
        """
        if self.graph is None or not address:
            return []
        suffix = "/" + scanned_file.lstrip("/")
        return [
            Path(node[CustomAttributes.FILE_PATH])
            for _, node in self.graph.nodes()
            if node.get(CustomAttributes.BLOCK_TYPE) == "resource"
            and node.get(CustomAttributes.TF_RESOURCE_ADDRESS) == address
            and node.get("__start_line__") == start
            and str(node.get(CustomAttributes.FILE_PATH, "")).endswith(suffix)
        ]
