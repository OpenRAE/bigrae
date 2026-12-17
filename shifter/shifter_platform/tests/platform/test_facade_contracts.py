"""The source-syntax layer contracts reject what a module graph cannot see (ADR-001-R1, ADR-001-R4)."""

from __future__ import annotations

import configparser
import importlib.util
import sys
import textwrap
from pathlib import Path

import grimp
import pytest
from importlinter import configuration
from importlinter.application.use_cases import lint_imports
from importlinter.domain.contract import InvalidContractOptions

_SHIFTER_PLATFORM = Path(__file__).resolve().parents[2]
_POLICY = _SHIFTER_PLATFORM.parents[1] / ".importlinter"


def _load_contracts():
    path = _SHIFTER_PLATFORM / "scripts/facade_contracts.py"
    spec = importlib.util.spec_from_file_location("facade_contracts", path)
    module = importlib.util.module_from_spec(spec)
    # dataclasses resolve their module through sys.modules.
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


contracts = _load_contracts()

# Two layers: `app` may use the `lib.api` facade. `lib.api` is a package with a
# public child, a private child, and a public function.
_LIB = {
    "lib/__init__.py": "",
    "lib/api/__init__.py": "def run():\n    pass\n\n\ndef stop():\n    pass\n\n\ndef _secret():\n    pass\n",
    "lib/api/public.py": "VALUE = 1\n",
    "lib/api/_private.py": "VALUE = 2\n",
    "lib/_internal.py": "VALUE = 3\n",
}


def _graph(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, files: dict[str, str]) -> grimp.ImportGraph:
    for relative, source in {**_LIB, "app/__init__.py": "", **files}.items():
        path = tmp_path / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(textwrap.dedent(source))
    monkeypatch.syspath_prepend(str(tmp_path))
    return grimp.build_graph("app", "lib", include_external_packages=True, cache_dir=None)


def _public(tmp_path, monkeypatch, source: str, filename: str = "app/use.py"):
    contract = contracts.PublicCrossLayerImportsContract(
        name="public imports",
        session_options={"root_packages": ["app", "lib"]},
        contract_options={"source_packages": ["app", "lib"], "target_packages": ["lib"]},
    )
    return contract.check(graph=_graph(tmp_path, monkeypatch, {filename: source}), verbose=False)


def _symbols(tmp_path, monkeypatch, source: str):
    contract = contracts.FacadeSymbolsContract(
        name="facade symbols",
        session_options={"root_packages": ["app", "lib"]},
        contract_options={"importers": ["app"], "facade": "lib.api", "allowed_symbols": ["run"]},
    )
    return contract.check(graph=_graph(tmp_path, monkeypatch, {"app/use.py": source}), verbose=False)


def _messages(check) -> list[str]:
    return [violation.message for violation in check.metadata["violations"]]


@pytest.mark.parametrize(
    "source",
    [
        "from lib.api import run\n",
        "from lib.api import run, stop\n",
        "from lib.api.public import VALUE\n",
        "import lib.api.public\n",
        "from lib.api import (\n    run,\n    stop,\n)\n",
    ],
)
def test_public_contract_keeps_public_cross_layer_imports(tmp_path, monkeypatch, source):
    assert _public(tmp_path, monkeypatch, source).kept


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        ("from lib.api import _secret\n", "app.use:1 imports private name lib.api._secret"),
        ("from lib.api import run as go, _secret as s\n", "app.use:1 imports private name lib.api._secret"),
        ("from lib.api import (\n    run,\n    _secret,\n)\n", "app.use:1 imports private name lib.api._secret"),
        ("from lib.api._private import VALUE\n", "app.use:1 imports private name lib.api._private.VALUE"),
        ("import lib._internal\n", "app.use:1 imports private name lib._internal"),
        ("from lib import _internal\n", "app.use:1 imports private name lib._internal"),
        ("from lib.api import __doc__\n", "app.use:1 imports private name lib.api.__doc__"),
        (
            "from typing import TYPE_CHECKING\nif TYPE_CHECKING:\n    from lib.api import _secret\n",
            "app.use:3 imports private name lib.api._secret",
        ),
        ("def f():\n    from lib.api import _secret\n", "app.use:2 imports private name lib.api._secret"),
    ],
)
def test_public_contract_rejects_private_cross_layer_names(tmp_path, monkeypatch, source, expected):
    check = _public(tmp_path, monkeypatch, source)
    assert not check.kept
    assert expected in _messages(check)


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        ("from lib import api\n", "app.use:1 imports module lib.api by name; import it by its full path"),
        ("from lib.api import public\n", "app.use:1 imports module lib.api.public by name; import it by its full path"),
    ],
)
def test_public_contract_rejects_module_imports_by_name(tmp_path, monkeypatch, source, expected):
    check = _public(tmp_path, monkeypatch, source)
    assert not check.kept
    assert _messages(check) == [expected]


def test_public_contract_resolves_relative_imports(tmp_path, monkeypatch):
    check = _public(tmp_path, monkeypatch, "from .api import _secret\n", filename="lib/tool.py")
    assert check.kept  # Same layer: lib may use its own private names.
    check = _public(tmp_path, monkeypatch, "from ..api import _secret\n", filename="lib/sub/__init__.py")
    assert check.kept


def test_public_contract_allows_private_names_inside_the_layer(tmp_path, monkeypatch):
    check = _public(
        tmp_path, monkeypatch, "from lib.api._private import VALUE\nfrom lib import api\n", filename="lib/tool.py"
    )
    assert check.kept


def test_public_contract_ignores_packages_that_are_not_targets(tmp_path, monkeypatch):
    # `app` is a source but not a target, like the open `shared` package.
    check = _public(tmp_path, monkeypatch, "from app import _thing\n", filename="lib/tool.py")
    assert check.kept


@pytest.mark.parametrize(
    "source", ["from lib.api import run\n", "from lib.api import run as go\n", "from lib.api import _secret\n"]
)
def test_symbol_contract_keeps_sanctioned_symbols(tmp_path, monkeypatch, source):
    # Private names are the public-imports contract's finding, not a second report here.
    assert _symbols(tmp_path, monkeypatch, source).kept


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        ("from lib.api import stop\n", "app.use:1 imports lib.api.stop; app may import only run from lib.api"),
        ("from lib.api import stop as run\n", "app.use:1 imports lib.api.stop; app may import only run from lib.api"),
        ("from lib.api import *\n", "app.use:1 imports lib.api.*; app may import only run from lib.api"),
        (
            "from lib.api import (\n    run,\n    stop,\n)\n",
            "app.use:1 imports lib.api.stop; app may import only run from lib.api",
        ),
        ("import lib.api\n", "app.use:1 imports lib.api; app may use lib.api only as 'from lib.api import <symbol>'"),
        (
            "import lib.api.public\n",
            "app.use:1 imports lib.api.public; app may use lib.api only as 'from lib.api import <symbol>'",
        ),
        (
            "from lib.api.public import VALUE\n",
            "app.use:1 imports lib.api.public; app may use lib.api only as 'from lib.api import <symbol>'",
        ),
    ],
)
def test_symbol_contract_rejects_other_symbols_and_bypasses(tmp_path, monkeypatch, source, expected):
    check = _symbols(tmp_path, monkeypatch, source)
    assert not check.kept
    assert _messages(check) == [expected]


@pytest.mark.parametrize(
    "options",
    [
        {"importers": ["app"], "facade": "lib.api", "allowed_symbols": ["_secret"]},
        {"importers": ["app"], "facade": "lib.api", "allowed_symbols": ["*"]},
        {"importers": ["lib"], "facade": "lib.api", "allowed_symbols": ["run"]},
    ],
)
def test_symbol_contract_rejects_invalid_options(options):
    with pytest.raises(InvalidContractOptions):
        contracts.FacadeSymbolsContract(
            name="bad", session_options={"root_packages": ["app"]}, contract_options=options
        )


def test_public_contract_rejects_a_source_package_inside_a_target():
    with pytest.raises(InvalidContractOptions):
        contracts.PublicCrossLayerImportsContract(
            name="bad",
            session_options={"root_packages": ["lib"]},
            contract_options={"source_packages": ["lib.api"], "target_packages": ["lib"]},
        )


def test_symbol_contract_fails_for_an_unknown_facade(tmp_path, monkeypatch):
    contract = contracts.FacadeSymbolsContract(
        name="facade symbols",
        session_options={"root_packages": ["app", "lib"]},
        contract_options={"importers": ["app"], "facade": "lib.gone", "allowed_symbols": ["run"]},
    )
    with pytest.raises(ValueError, match=r"lib\.gone"):
        contract.check(graph=_graph(tmp_path, monkeypatch, {}), verbose=False)


def test_import_linter_runner_fails_on_each_contract(tmp_path, monkeypatch):
    _graph(tmp_path, monkeypatch, {"app/use.py": "from lib.api import stop, _secret\n"})
    monkeypatch.syspath_prepend(str(_SHIFTER_PLATFORM / "scripts"))
    config = tmp_path / ".importlinter"
    config.write_text(
        textwrap.dedent(
            """\
            [importlinter]
            root_packages =
                app
                lib
            contract_types =
                public_cross_layer_imports: facade_contracts.PublicCrossLayerImportsContract
                facade_symbols: facade_contracts.FacadeSymbolsContract

            [importlinter:contract:public]
            name = public
            type = public_cross_layer_imports
            source_packages = app
            target_packages = lib

            [importlinter:contract:symbols]
            name = symbols
            type = facade_symbols
            importers = app
            facade = lib.api
            allowed_symbols = run
            """
        )
    )
    monkeypatch.chdir(tmp_path)
    configuration.configure()
    assert not lint_imports(config_filename=str(config), limit_to_contracts=("public",), cache_dir=None)
    assert not lint_imports(config_filename=str(config), limit_to_contracts=("symbols",), cache_dir=None)
    (tmp_path / "app/use.py").write_text("from lib.api import run\n")
    assert lint_imports(config_filename=str(config), cache_dir=None)


def _policy() -> configparser.ConfigParser:
    policy = configparser.ConfigParser()
    policy.read(_POLICY, encoding="utf-8")
    return policy


def _lines(value: str) -> set[str]:
    return set(value.split())


def test_every_classified_layer_is_in_the_default_deny_contracts():
    policy = _policy()
    classified = set().union(*(_lines(packages) for packages in policy["shifter_layers"].values()))
    layers = _lines(policy["importlinter:contract:platform-layer-imports"]["modules"])
    shared = policy["importlinter:contract:shared-layer-imports"]
    public = policy["importlinter:contract:public-cross-layer-imports"]
    assert classified == _lines(policy["importlinter"]["root_packages"])
    assert layers | {"shared"} == classified
    assert _lines(shared["forbidden_modules"]) == layers
    assert _lines(public["source_packages"]) == classified
    assert _lines(public["target_packages"]) == layers
    assert _lines(policy["importlinter:contract:cyberscript-retired"]["source_modules"]) == classified
