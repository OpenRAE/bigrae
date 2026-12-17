"""Scope action helpers for owning service authorization checks."""


def scope_actions(operation: str, *, installation: bool = False) -> tuple[str, ...]:
    """Enumerate concrete registered parents, never an effective wildcard grant."""
    parents = (
        ("installation", "account", "organization", "workspace")
        if installation
        else ("account", "organization", "workspace")
    )
    return tuple(f"{parent}.{operation}" for parent in parents)
