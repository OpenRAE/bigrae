"""Import Linter contract: no runtime import cycle through the listed packages.

Python runs ``a/__init__.py`` and ``a/b/__init__.py`` before it runs
``a.b.c`` (Python reference, "The import system", 5.2.1). An import of
``a.b.c`` therefore also imports every ancestor package that the importer is
not already inside. Grimp, pylint, and the Import Linter sibling contract do
not count these implicit imports. This contract adds them to the explicit
import graph and fails when a cycle includes a module of a listed package.

Type-only imports under ``if TYPE_CHECKING:`` do not run, so they are excluded.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Set

import grimp
from importlinter.application import output
from importlinter.domain import fields
from importlinter.domain.contract import Contract, ContractCheck

_MAX_RENDERED_MODULES = 40


def _ancestors(module: str) -> Iterable[str]:
    """Yield every ancestor package of ``module``, outermost first."""
    parts = module.split(".")
    for end in range(1, len(parts)):
        yield ".".join(parts[:end])


def _inside(module: str, package: str) -> bool:
    """Return whether ``module`` is ``package`` or one of its descendants."""
    return module == package or module.startswith(package + ".")


def runtime_import_edges(graph: grimp.ImportGraph) -> dict[str, set[str]]:
    """Return explicit import edges plus the implicit parent-package imports."""
    modules = graph.modules
    edges: dict[str, set[str]] = {module: set() for module in modules}
    for importer in modules:
        for imported in graph.find_modules_directly_imported_by(importer):
            targets = edges[importer]
            targets.add(imported)
            for package in _ancestors(imported):
                if package in modules and not _inside(importer, package):
                    targets.add(package)
    return edges


def _finish_order(edges: Mapping[str, Set[str]]) -> list[str]:
    """Return modules in depth-first finish order (iterative, so deep graphs cannot overflow)."""
    seen: set[str] = set()
    order: list[str] = []
    for root in sorted(edges):
        if root in seen:
            continue
        seen.add(root)
        stack = [(root, iter(sorted(edges[root])))]
        while stack:
            node, children = stack[-1]
            child = next((c for c in children if c not in seen), None)
            if child is None:
                stack.pop()
                order.append(node)
                continue
            seen.add(child)
            stack.append((child, iter(sorted(edges.get(child, ())))))
    return order


def _reachable(start: str, edges: Mapping[str, Set[str]], assigned: set[str]) -> set[str]:
    """Return the unassigned modules reachable from ``start``."""
    found = {start}
    stack = [start]
    while stack:
        for nxt in edges.get(stack.pop(), ()):
            if nxt not in found and nxt not in assigned:
                found.add(nxt)
                stack.append(nxt)
    return found


def strongly_connected_components(edges: Mapping[str, Set[str]]) -> list[set[str]]:
    """Return every strongly connected component that contains a cycle (Kosaraju)."""
    reverse: dict[str, set[str]] = {module: set() for module in edges}
    for importer, imported in edges.items():
        for module in imported:
            reverse.setdefault(module, set()).add(importer)
    assigned: set[str] = set()
    components: list[set[str]] = []
    for module in reversed(_finish_order(edges)):
        if module in assigned:
            continue
        component = _reachable(module, reverse, assigned)
        assigned |= component
        if len(component) > 1 or module in edges[module]:
            components.append(component)
    return components


class AcyclicRuntimeImportsContract(Contract):
    """Fail when a module of a listed package can import itself again at runtime."""

    type_name = "acyclic_runtime_imports"

    containers = fields.ListField(subfield=fields.StringField())

    def check(self, graph: grimp.ImportGraph, verbose: bool) -> ContractCheck:
        """Return a broken check that lists each runtime cycle with a container module."""
        # The graph is rebuilt without type-only imports.
        del graph, verbose
        roots = self.session_options["root_packages"]
        runtime_graph = grimp.build_graph(*roots, exclude_type_checking_imports=True, cache_dir=None)
        containers = list(self.containers)  # type: ignore[call-overload]
        cycles = [
            sorted(component)
            for component in strongly_connected_components(runtime_import_edges(runtime_graph))
            if any(_inside(module, container) for module in component for container in containers)
        ]
        return ContractCheck(kept=not cycles, metadata={"cycles": cycles})

    def render_broken_contract(self, check: ContractCheck) -> None:
        """Print the modules of each cycle, up to a bounded count per cycle."""
        for cycle in check.metadata["cycles"]:
            output.print_error(f"Import cycle of {len(cycle)} modules:", bold=True)
            for module in cycle[:_MAX_RENDERED_MODULES]:
                output.print(f"- {module}")
            if len(cycle) > _MAX_RENDERED_MODULES:
                output.print(f"- ... {len(cycle) - _MAX_RENDERED_MODULES} more")
            output.new_line()
