"""Registry of the Shifter Checkov policies.

Checkov drops a second check with an ID that is already registered for the
same resource type, and logs an import error instead of failing. So a
duplicate ID or a module that does not import would silently remove a policy.
"""

from __future__ import annotations

import json
import subprocess
import sys
import unittest

from ._harness import POLICY_DIR

EXPECTED_IDS = frozenset(
    f"CKV_SHIFTER_{number}"
    for number in (
        1,
        2,
        10,
        11,
        12,
        30,
        31,
        32,
        33,
        50,
        60,
        61,
        100,
        102,
        104,
        *range(106, 112),
        200,
        201,
        *range(203, 208),
        *range(300, 313),
        *range(400, 424),
    )
)

# Import every policy module once in a clean interpreter, as the Checkov
# external-check loader does, and list the Shifter checks that each creates.
_LOAD = """
import importlib.util, json, sys
from pathlib import Path
from checkov.common.checks.base_check_registry import BaseCheckRegistry
from checkov.terraform.checks.module.base_module_check import BaseModuleCheck
directory = Path(sys.argv[1])
sys.path.insert(1, str(directory))
before = len(BaseCheckRegistry.get_all_registered_checks())
for path in sorted(directory.glob("*.py")):
    if path.name.startswith("__"):
        continue
    spec = importlib.util.spec_from_file_location(path.stem, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[path.stem] = module
    spec.loader.exec_module(module)
checks = BaseCheckRegistry.get_all_registered_checks()[before:]
print(json.dumps([
    [check.id, "module" if isinstance(check, BaseModuleCheck) else "resource", type(check).__name__]
    for check in checks
]))
"""


class PolicyRegistryTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        result = subprocess.run(  # noqa: S603 - fixed interpreter and argument list
            [sys.executable, "-c", _LOAD, str(POLICY_DIR)],
            check=True,
            capture_output=True,
            text=True,
        )
        cls.checks = [tuple(entry) for entry in json.loads(result.stdout.splitlines()[-1])]

    def test_every_check_has_a_shifter_id(self) -> None:
        self.assertEqual([check for check in self.checks if not check[0].startswith("CKV_SHIFTER_")], [])

    def test_each_expected_id_is_registered(self) -> None:
        self.assertEqual({check_id for check_id, _, _ in self.checks}, EXPECTED_IDS)

    def test_no_id_is_registered_twice_for_one_kind(self) -> None:
        seen: dict[tuple[str, str], str] = {}
        duplicates = []
        for check_id, kind, name in self.checks:
            if (check_id, kind) in seen:
                duplicates.append((check_id, kind, seen[(check_id, kind)], name))
            seen[(check_id, kind)] = name
        self.assertEqual(duplicates, [])


if __name__ == "__main__":
    unittest.main()
