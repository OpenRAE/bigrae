"""Download rules for the Packer shell scripts (#3063).

The rules read each script as a bash syntax tree (tree-sitter-bash). A comment,
a quoted string, or a package name cannot satisfy or break a rule.

- no-pipe-to-shell: a shell must not run downloaded content.
- download-outside-helper: only a verified downloader runs curl or wget.
- unpinned-verified-download: each helper call names a pinned SHA-256 or key.
- unpinned-git-clone: a clone checks out a pinned commit before its submodules.

Run from shifter/packer: python -m lint.shell_downloads scripts gcp/scripts
"""

from __future__ import annotations

import re
import sys
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path

import tree_sitter_bash
from tree_sitter import Language, Node, Parser

PACKER_DIR = Path(__file__).resolve().parent.parent
PARSER = Parser(Language(tree_sitter_bash.language()))

DOWNLOADERS = frozenset({"curl", "wget"})
SHELLS = frozenset({"sh", "bash", "dash", "zsh"})
# A wrapper runs the command that follows it.
WRAPPERS = frozenset({"sudo", "env", "command", "exec"})
# These files download only after a digest check. Behavior tests cover each one.
VERIFIED_DOWNLOADERS = frozenset({"scripts/common/verified-fetch.sh", "scripts/bake/install-packer-plugins.sh"})
SHA256 = re.compile(r"[0-9a-f]{64}")
FINGERPRINT = re.compile(r"[0-9A-F]{40}")
COMMIT = re.compile(r"[0-9a-f]{40}")
type GitCommand = tuple[Node, list[Node], list[str]]


@dataclass(frozen=True)
class Finding:
    """One script location that violates a download rule."""

    path: str
    line: int
    rule: str
    message: str

    def __str__(self) -> str:
        return f"{self.path}:{self.line}: {self.rule}: {self.message}"


def _walk(node: Node) -> Iterator[Node]:
    """Visit a syntax node and each descendant in source order."""
    yield node
    for child in node.children:
        yield from _walk(child)


def _text(node: Node) -> str:
    """Decode the Bash source represented by one syntax node."""
    return node.text.decode()


def _literal(node: Node) -> str | None:
    """Return the value of a word or a quoted string without expansions; otherwise None."""
    if node.type == "word":
        return _text(node)
    if node.type == "raw_string" or (
        node.type == "string" and all(child.type in {'"', "string_content"} for child in node.children)
    ):
        return _text(node)[1:-1]
    return None


def _expanded_variable(node: Node) -> str | None:
    """Return NAME when the argument is only $NAME or ${NAME}, quoted or not."""
    if node.type == "string":
        parts = [child for child in node.children if child.type != '"']
        return _expanded_variable(parts[0]) if len(parts) == 1 else None
    shapes = {"simple_expansion": ["$", "variable_name"], "expansion": ["${", "variable_name", "}"]}
    if [child.type for child in node.children] == shapes.get(node.type):
        return _text(node.children[1])
    return None


def _arguments(command: Node) -> list[Node]:
    """Return the argument nodes of one Bash command."""
    return command.children_by_field_name("argument")


def _program(command: Node) -> tuple[str, list[Node]]:
    """Return the program that a command runs, after any wrapper, and that program's arguments."""
    name_node = command.child_by_field_name("name")
    name = Path(_text(name_node)).name if name_node else ""
    arguments = _arguments(command)
    while name in WRAPPERS:
        words = [index for index, argument in enumerate(arguments) if not _text(argument).startswith("-")]
        if not words:
            return name, []
        name = Path(_text(arguments[words[0]])).name
        arguments = arguments[words[0] + 1 :]
    return name, arguments


def _assignments(root: Node) -> dict[str, list[str | None]]:
    """Map each assigned variable to the literal value of each assignment (None for a computed value)."""
    values: dict[str, list[str | None]] = {}
    for node in _walk(root):
        if node.type == "variable_assignment":
            name = node.child_by_field_name("name")
            value = node.child_by_field_name("value")
            if name is not None:
                values.setdefault(_text(name), []).append(_literal(value) if value is not None else None)
    return values


def _is_pinned(argument: Node, pattern: re.Pattern[str], assignments: dict[str, list[str | None]]) -> bool:
    """True when the argument is a pinned literal, or a variable assigned once to a pinned literal."""
    value = _literal(argument)
    if value is None:
        variable = _expanded_variable(argument)
        assigned = assignments.get(variable or "", [])
        value = assigned[0] if len(assigned) == 1 else None
    return value is not None and pattern.fullmatch(value) is not None


def _commands(root: Node) -> list[Node]:
    """Return executable commands below a syntax node in source order."""
    return [node for node in _walk(root) if node.type == "command"]


def _pipe_to_shell(path: str, root: Node) -> list[Finding]:
    """Reject downloaded content passed directly to a shell."""
    findings = []
    for node in _walk(root):
        if node.type == "pipeline":
            programs = [_program(child)[0] for child in node.named_children if child.type == "command"]
            first_download = next((i for i, name in enumerate(programs) if name in DOWNLOADERS), None)
            if first_download is not None and any(name in SHELLS for name in programs[first_download + 1 :]):
                findings.append(Finding(path, node.start_point[0] + 1, "no-pipe-to-shell", "a shell runs a download"))
        elif node.type == "command" and _program(node)[0] in SHELLS:
            inner = [_program(command)[0] for argument in _arguments(node) for command in _commands(argument)]
            if any(name in DOWNLOADERS for name in inner):
                findings.append(Finding(path, node.start_point[0] + 1, "no-pipe-to-shell", "a shell runs a download"))
    return findings


def _download_outside_helper(path: str, root: Node) -> list[Finding]:
    """Restrict network download commands to the verified download helpers."""
    if path in VERIFIED_DOWNLOADERS:
        return []
    return [
        Finding(
            path,
            command.start_point[0] + 1,
            "download-outside-helper",
            "download with fetch_verified or install_apt_key from scripts/common/verified-fetch.sh",
        )
        for command in _commands(root)
        if _program(command)[0] in DOWNLOADERS
    ]


def _unpinned_verified_download(path: str, root: Node) -> list[Finding]:
    """Require literal digest or signing-key pins at each download-helper call."""
    assignments = _assignments(root)
    findings = []
    for command in _commands(root):
        name, arguments = _program(command)
        line = command.start_point[0] + 1
        if name == "fetch_verified" and (len(arguments) != 3 or not _is_pinned(arguments[1], SHA256, assignments)):
            findings.append(
                Finding(path, line, "unpinned-verified-download", "fetch_verified needs URL, pinned SHA-256, output")
            )
        if name == "install_apt_key" and (
            len(arguments) < 3 or not all(_is_pinned(arg, FINGERPRINT, assignments) for arg in arguments[2:])
        ):
            findings.append(
                Finding(path, line, "unpinned-verified-download", "install_apt_key needs pinned key fingerprints")
            )
    return findings


def _git_commands(root: Node) -> list[GitCommand]:
    """Collect Git commands with their argument nodes and source words."""
    git = []
    for command in _commands(root):
        name, arguments = _program(command)
        if name == "git":
            git.append((command, arguments, [_text(argument) for argument in arguments]))
    return git


def _pinned_checkout_offset(
    git: list[GitCommand], destination: str | None, assignments: dict[str, list[str | None]]
) -> int | None:
    """Locate a detached checkout of a pinned commit in the clone's directory."""
    return next(
        (
            offset
            for offset, (_, args, parts) in enumerate(git)
            if parts[:4] == ["-C", destination, "checkout", "--detach"]
            and len(args) == 5
            and _is_pinned(args[4], COMMIT, assignments)
        ),
        None,
    )


def _clone_is_pinned(git: list[GitCommand], destination: str | None, assignments: dict[str, list[str | None]]) -> bool:
    """Require the clone's checkout and HEAD check before any submodule operation."""
    checkout = _pinned_checkout_offset(git, destination, assignments)
    head_check = next(
        (offset for offset, (_, _, parts) in enumerate(git) if parts == ["-C", destination, "rev-parse", "HEAD"]),
        None,
    )
    submodules = [offset for offset, (_, _, parts) in enumerate(git) if parts[:3] == ["-C", destination, "submodule"]]
    return (
        checkout is not None
        and head_check is not None
        and checkout < head_check
        and all(offset > head_check for offset in submodules)
    )


def _unpinned_git_clone(path: str, root: Node) -> list[Finding]:
    """Reject clones without an ordered, repository-specific commit check."""
    assignments = _assignments(root)
    git = _git_commands(root)
    findings = []
    for index, (command, _, words) in enumerate(git):
        if "clone" not in words:
            continue
        line = command.start_point[0] + 1
        if any(word == "--recursive" or word.startswith("--recurse-submodules") for word in words):
            findings.append(Finding(path, line, "unpinned-git-clone", "check the commit before the submodules"))
        # Only the explicit destination form is supported. A checkout or HEAD
        # check for another repository cannot establish this clone's identity.
        destination = words[-1] if len(words) == 3 and words[0] == "clone" else None
        if not _clone_is_pinned(git[index + 1 :], destination, assignments):
            findings.append(
                Finding(path, line, "unpinned-git-clone", "check out a pinned commit and check HEAD after the clone")
            )
    return findings


RULES = (_pipe_to_shell, _download_outside_helper, _unpinned_verified_download, _unpinned_git_clone)


def check_script(text: str, path: str) -> list[Finding]:
    """Return the rule findings for one script; `path` is relative to shifter/packer."""
    root = PARSER.parse(text.encode()).root_node
    if root.has_error:
        return [Finding(path, 1, "parse-error", "the script is not valid bash")]
    return [finding for rule in RULES for finding in rule(path, root)]


def main(roots: list[str]) -> int:
    """Check every shell script in the supplied directories and report violations."""
    findings = []
    for root in roots:
        for script in sorted(Path(root).rglob("*.sh")):
            relative = script.resolve().relative_to(PACKER_DIR).as_posix()
            findings += check_script(script.read_text(), relative)
    for finding in findings:
        sys.stderr.write(f"{finding}\n")
    return 1 if findings else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:] or ["scripts", "gcp/scripts"]))
