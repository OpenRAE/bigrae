"""The provisioner import contracts cover every importable module (ADR-001-R6, #2868).

Grimp builds its graph only from packages. A flat module beside ``main.py`` would
be outside the runtime-cycle contract, so every module except the entry point must
be in a package that the contract lists.
"""

from __future__ import annotations

import configparser
from pathlib import Path

PROVISIONER_DIR = Path(__file__).resolve().parents[1]
CONFIG = PROVISIONER_DIR / ".importlinter"


def _listed(section: str, key: str) -> set[str]:
    parser = configparser.ConfigParser()
    parser.read(CONFIG, encoding="utf-8")
    return set(parser[section][key].split())


def _packages() -> set[str]:
    return {path.parent.name for path in PROVISIONER_DIR.glob("*/__init__.py") if path.parent.name != "tests"}


def test_main_is_the_only_flat_module() -> None:
    assert {path.stem for path in PROVISIONER_DIR.glob("*.py")} == {"main"}


def test_contracts_list_every_package() -> None:
    packages = _packages()
    assert _listed("importlinter", "root_packages") == packages
    assert _listed("importlinter:contract:provisioner-acyclic-runtime-imports", "containers") == packages
    assert _listed("importlinter:contract:provisioner-entry-point-not-imported", "source_modules") == packages
