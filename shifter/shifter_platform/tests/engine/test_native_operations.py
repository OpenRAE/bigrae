"""Every native resource hook names a function that exists."""

from __future__ import annotations

import pytest
from django.utils.module_loading import import_string

from engine.native_operations import (
    AUTHORIZERS,
    DISPATCH_FAILURES,
    INPUT_FENCES,
    INTERRUPT_CLEANUPS,
    native_hook,
)

_TABLES = (INPUT_FENCES, AUTHORIZERS, DISPATCH_FAILURES, INTERRUPT_CLEANUPS)


@pytest.mark.parametrize("path", sorted({path for table in _TABLES for path in table.values()}))
def test_every_hook_path_resolves_to_a_callable(path: str) -> None:
    assert callable(import_string(path))


def test_every_native_resource_fences_and_authorizes_its_input() -> None:
    assert set(INPUT_FENCES) == set(AUTHORIZERS)
    assert set(DISPATCH_FAILURES) <= set(INPUT_FENCES)
    assert set(INTERRUPT_CLEANUPS) <= set(INPUT_FENCES)


def test_provider_resources_have_no_native_hook() -> None:
    for resource in ("range", "raes-range", "ngfw", None):
        assert native_hook(INPUT_FENCES, {"resource": resource}) is None
