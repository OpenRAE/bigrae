"""Read the ADR index and the Markdown record of each ADR.

``docs/adr/index.yaml`` holds identifiers only. Each ADR has one record,
``docs/adr/<NNN>-<slug>.md``, that holds its prose. A record declares each rule
with a ``### <rule-id>`` heading outside code fences. An executable interface
contract is one ``json`` code block under an ``## Interface contract`` heading.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

from .._common import load_strict_json

ADR_DIR = "docs/adr"
ADR_INDEX_PATH = "docs/adr/index.yaml"
ADR_ID_PATTERN = re.compile(r"ADR-(\d{3})")
CONTRACT_HEADING = "Interface contract"
_RECORD_GLOB = "[0-9][0-9][0-9]-*.md"
_HEADING = re.compile(r"^(#{1,6})[ \t](.*)")
_RULE_ID = re.compile(r"ADR-\d{3}-R\d+")
_FENCE = re.compile(r"^ {0,3}(`{3,}|~{3,})[ \t]*(\S*)")


@dataclass
class AdrRecord:
    """The parts of one ADR Markdown record that the guard validates."""

    path: str
    title: str
    rules: dict[str, str] = field(default_factory=dict)
    duplicate_rules: list[str] = field(default_factory=list)
    contracts: list[str] = field(default_factory=list)
    contract_headings: int = 0


def load_adr_index(repo_root: Path) -> list[object]:
    """Load the ADR index as a top-level JSON list."""
    data = load_strict_json((repo_root / ADR_INDEX_PATH).read_text(encoding="utf-8"))
    if not isinstance(data, list):
        raise ValueError(f"{ADR_INDEX_PATH} must contain a top-level list")
    return data


def find_adr_records(repo_root: Path) -> dict[str, list[Path]]:
    """Map each three-digit ADR number to the record files that claim it."""
    records: dict[str, list[Path]] = {}
    for path in sorted((repo_root / ADR_DIR).glob(_RECORD_GLOB)):
        records.setdefault(path.name[:3], []).append(path)
    return records


def adr_record_path(repo_root: Path, adr_id: str) -> str | None:
    """Return the repository-relative record path of one ADR, if it is unique."""
    match = ADR_ID_PATTERN.fullmatch(adr_id)
    paths = find_adr_records(repo_root).get(match.group(1), []) if match else []
    return paths[0].relative_to(repo_root).as_posix() if len(paths) == 1 else None


def record_escapes_adr_dir(repo_root: Path, path: Path) -> bool:
    """True when a record is not a regular file inside ``docs/adr``."""
    adr_dir = (repo_root / ADR_DIR).resolve()
    resolved = path.resolve()
    return not resolved.is_file() or resolved.parent != adr_dir


class _RecordParser:
    """Collect rule text and contract blocks from record lines."""

    def __init__(self, record: AdrRecord) -> None:
        self.record = record
        self.rule: str | None = None
        self.rule_lines: list[str] = []
        self.in_contract_section = False
        self.fence: str | None = None
        self.fence_is_contract = False
        self.block: list[str] = []

    def feed(self, line: str) -> None:
        """Process one line of the record."""
        if self.fence is not None:
            self._feed_fenced(line)
            return
        fence = _FENCE.match(line)
        if fence:
            self.fence = fence.group(1)
            self.fence_is_contract = self.in_contract_section and fence.group(2) == "json"
            self.block = []
            self._append_rule_line(line)
            return
        heading = _HEADING.match(line)
        if heading:
            self._start_heading(len(heading.group(1)), heading.group(2).lstrip(" \t").rstrip(" \t#"))
            return
        self._append_rule_line(line)

    def finish(self) -> None:
        """Close the last open rule."""
        self._close_rule()

    def _feed_fenced(self, line: str) -> None:
        stripped = line.strip()
        if stripped.startswith(self.fence) and set(stripped) == {self.fence[0]}:
            if self.fence_is_contract:
                self.record.contracts.append("\n".join(self.block))
            self.fence = None
        else:
            self.block.append(line)
        self._append_rule_line(line)

    def _start_heading(self, level: int, text: str) -> None:
        self._close_rule()
        if level <= 2:
            self.in_contract_section = level == 2 and text == CONTRACT_HEADING
            self.record.contract_headings += self.in_contract_section
        if level == 3 and _RULE_ID.fullmatch(text):
            self.rule = text

    def _append_rule_line(self, line: str) -> None:
        if self.rule is not None:
            self.rule_lines.append(line)

    def _close_rule(self) -> None:
        if self.rule is None:
            return
        if self.rule in self.record.rules:
            self.record.duplicate_rules.append(self.rule)
        else:
            self.record.rules[self.rule] = " ".join("\n".join(self.rule_lines).split())
        self.rule = None
        self.rule_lines = []


def read_adr_record(repo_root: Path, path: Path) -> AdrRecord:
    """Read one record; raise ``OSError`` or ``UnicodeDecodeError`` on read failure."""
    lines = path.read_text(encoding="utf-8").splitlines()
    record = AdrRecord(path=path.relative_to(repo_root).as_posix(), title=lines[0] if lines else "")
    parser = _RecordParser(record)
    for line in lines[1:]:
        parser.feed(line)
    parser.finish()
    return record
