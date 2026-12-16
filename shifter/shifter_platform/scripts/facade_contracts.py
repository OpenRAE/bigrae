"""Import Linter contracts that read import statements (ADR-001-R1 and ADR-001-R4).

A Grimp graph records the module that an import statement reaches. It does not
record the names that ``from a import b, c`` binds. It also records
``from a import b`` as an import of ``a.b`` when ``b`` is a module, so the graph
cannot tell that statement from ``import a.b``. These contracts parse the
import statements with ``ast`` to check what the graph cannot show. The graph
selects the modules to parse.
"""

from __future__ import annotations

import ast
import importlib.util
from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from pathlib import Path

import grimp
from importlinter.application import output
from importlinter.domain import fields
from importlinter.domain.contract import Contract, ContractCheck, InvalidContractOptions


@dataclass(frozen=True)
class ImportedTarget:
    """One target of an import statement, with relative imports made absolute."""

    importer: str
    line: int
    module: str
    # The name in ``from module import name``; None for ``import module``.
    name: str | None

    @property
    def path(self) -> str:
        """Return the dotted path of the imported target."""
        return self.module if self.name is None else f"{self.module}.{self.name}"


@dataclass(frozen=True)
class Violation:
    """One import statement that breaks a contract."""

    importer: str
    line: int
    message: str


def _inside(module: str, package: str) -> bool:
    """Return whether ``module`` is ``package`` or one of its descendants."""
    return module == package or module.startswith(package + ".")


def _is_private(name: str) -> bool:
    """Return whether a name component is private, dunder names included."""
    return name.startswith("_")


def _source_path(module: str) -> Path:
    """Return the source file of ``module`` without importing its packages."""
    root, *rest = module.split(".")
    spec = importlib.util.find_spec(root)
    if spec is None or spec.origin is None:
        raise ValueError(f"Cannot find the source of {module}.")
    if spec.submodule_search_locations is None:
        return Path(spec.origin)
    base = Path(next(iter(spec.submodule_search_locations)), *rest)
    package_init = base / "__init__.py"
    return package_init if package_init.is_file() else base.with_suffix(".py")


def _absolute_module(importer: str, is_package: bool, node: ast.ImportFrom) -> str:
    """Return the absolute module path of a ``from`` import statement."""
    if node.level == 0:
        return node.module or ""
    parts = importer.split(".")
    package = parts if is_package else parts[:-1]
    base = package[: len(package) - node.level + 1]
    return ".".join([*base, node.module] if node.module else base)


def imported_targets(importer: str) -> Iterator[ImportedTarget]:
    """Yield every target of every import statement in ``importer``, nested ones included."""
    path = _source_path(importer)
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                yield ImportedTarget(importer, node.lineno, alias.name, None)
        elif isinstance(node, ast.ImportFrom):
            module = _absolute_module(importer, path.name == "__init__.py", node)
            for alias in node.names:
                yield ImportedTarget(importer, node.lineno, module, alias.name)


def _importers_of(graph: grimp.ImportGraph, imported: Iterable[str], packages: Iterable[str]) -> set[str]:
    """Return the modules inside ``packages`` that directly import a module in ``imported``."""
    importers = {importer for module in imported for importer in graph.find_modules_that_directly_import(module)}
    return {module for module in importers if any(_inside(module, package) for package in packages)}


def _render(check: ContractCheck) -> None:
    """Print each violation with its importer and line."""
    for violation in check.metadata["violations"]:
        output.print_error(f"- {violation.message}", bold=False)
    output.new_line()


def _public_import_problem(graph: grimp.ImportGraph, target: str, imported: ImportedTarget) -> str | None:
    """Return why one cross-layer import of a target package is not public, or None."""
    if any(_is_private(part) for part in imported.path[len(target) :].split(".")):
        return f"private name {imported.path}"
    if imported.name is not None and imported.path in graph.modules:
        return f"module {imported.path} by name; import it by its full path"
    return None


class PublicCrossLayerImportsContract(Contract):
    """Imports into another target package use public names and full module paths.

    For each import in a source package of a module inside a target package
    that does not contain the importer:

    - No component of the module path or of the imported name is private.
    - ``from a import b`` does not import the module ``a.b`` by name, so the
      import graph records the path as written.
    """

    type_name = "public_cross_layer_imports"

    source_packages = fields.ListField(subfield=fields.StringField())
    target_packages = fields.ListField(subfield=fields.StringField())

    def validate(self) -> None:
        """Reject a source package that is inside a target package."""
        nested = [
            source
            for source in self.source_packages  # type: ignore[attr-defined]
            for target in self.target_packages  # type: ignore[attr-defined]
            if source != target and _inside(source, target)
        ]
        if nested:
            raise InvalidContractOptions({"source_packages": f"Packages inside a target package: {nested}."})

    def check(self, graph: grimp.ImportGraph, verbose: bool) -> ContractCheck:
        """Return a broken check that lists each private or module-by-name import."""
        del verbose
        targets = list(self.target_packages)  # type: ignore[call-overload]
        target_modules = {module for module in graph.modules if any(_inside(module, target) for target in targets)}
        importers = _importers_of(graph, target_modules, self.source_packages)  # type: ignore[arg-type]
        violations = [
            violation
            for importer in sorted(importers)
            for imported in imported_targets(importer)
            if (violation := self._violation(graph, targets, imported)) is not None
        ]
        return ContractCheck(kept=not violations, metadata={"violations": violations})

    @staticmethod
    def _violation(graph: grimp.ImportGraph, targets: list[str], imported: ImportedTarget) -> Violation | None:
        """Return the violation of one import target, or None."""
        target = next((package for package in targets if _inside(imported.module, package)), None)
        if target is None or _inside(imported.importer, target):
            return None
        problem = _public_import_problem(graph, target, imported)
        if problem is None:
            return None
        return Violation(imported.importer, imported.line, f"{imported.importer}:{imported.line} imports {problem}")

    def render_broken_contract(self, check: ContractCheck) -> None:
        """Print each violation."""
        _render(check)


class FacadeSymbolsContract(Contract):
    """The importers use only the listed public symbols of one facade.

    The only accepted shape is ``from <facade> import <symbol>`` with a listed
    symbol. A bare module import, a descendant import, or a wildcard import
    hides which symbol the importer uses, so each one breaks the contract.
    Private names and private descendants belong to
    ``PublicCrossLayerImportsContract``.
    """

    type_name = "facade_symbols"

    importers = fields.ListField(subfield=fields.StringField())
    facade = fields.StringField()
    allowed_symbols = fields.ListField(subfield=fields.StringField())

    def validate(self) -> None:
        """Reject private or wildcard symbols and a facade inside an importer."""
        symbols = list(self.allowed_symbols)  # type: ignore[call-overload]
        if any(_is_private(symbol) or symbol == "*" for symbol in symbols):
            raise InvalidContractOptions({"allowed_symbols": "List only public symbol names."})
        facade: str = self.facade  # type: ignore[assignment]
        if any(_inside(facade, importer) for importer in self.importers):  # type: ignore[attr-defined]
            raise InvalidContractOptions({"facade": "The facade must be outside the importers."})

    def check(self, graph: grimp.ImportGraph, verbose: bool) -> ContractCheck:
        """Return a broken check that lists each import outside the symbol allowlist."""
        del verbose
        facade: str = self.facade  # type: ignore[assignment]
        if facade not in graph.modules:
            raise ValueError(f"The facade {facade} is not in the import graph.")
        facade_modules = {facade} | graph.find_descendants(facade)
        importers = _importers_of(graph, facade_modules, self.importers)  # type: ignore[arg-type]
        violations = [
            violation
            for importer in sorted(importers)
            for imported in imported_targets(importer)
            if (violation := self._violation(imported)) is not None
        ]
        return ContractCheck(kept=not violations, metadata={"violations": violations})

    def _violation(self, imported: ImportedTarget) -> Violation | None:
        """Return the violation of one import target, or None."""
        facade: str = self.facade  # type: ignore[assignment]
        if not _inside(imported.module, facade) or any(
            _is_private(part) for part in imported.path[len(facade) :].split(".")
        ):
            return None
        message = self._problem(imported)
        if message is None:
            return None
        return Violation(imported.importer, imported.line, message)

    def _problem(self, imported: ImportedTarget) -> str | None:
        """Return why one public facade import is outside the allowlist, or None."""
        facade: str = self.facade  # type: ignore[assignment]
        importers: list[str] = self.importers  # type: ignore[assignment]
        importer_package = next(package for package in importers if _inside(imported.importer, package))
        where = f"{imported.importer}:{imported.line} imports"
        if imported.module != facade or imported.name is None:
            return (
                f"{where} {imported.module}; {importer_package} may use {facade} only as "
                f"'from {facade} import <symbol>'"
            )
        if imported.name in self.allowed_symbols:  # type: ignore[operator]
            return None
        symbols = ", ".join(self.allowed_symbols)  # type: ignore[arg-type]
        return f"{where} {imported.path}; {importer_package} may import only {symbols} from {facade}"

    def render_broken_contract(self, check: ContractCheck) -> None:
        """Print each violation."""
        _render(check)
