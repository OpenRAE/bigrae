"""Regression tests for .pre-commit-config.yaml hook consolidation and path hygiene (#2882)."""

from __future__ import annotations

import pathlib
import re
import unittest

import yaml

ROOT = pathlib.Path(__file__).resolve().parents[3]
PRECOMMIT_CONFIG = ROOT / ".pre-commit-config.yaml"


def _load_precommit_config() -> dict:
    return yaml.safe_load(PRECOMMIT_CONFIG.read_text(encoding="utf-8"))


class TestPrecommitConfig(unittest.TestCase):
    """Verify .pre-commit-config.yaml Ruff consolidation and valid path references."""

    def test_single_ruff_and_ruff_format_hooks_use_native_discovery(self) -> None:
        config = _load_precommit_config()
        ruff_repos = [
            repo for repo in config["repos"] if repo.get("repo") == "https://github.com/astral-sh/ruff-pre-commit"
        ]
        self.assertEqual(len(ruff_repos), 1)
        hooks = ruff_repos[0]["hooks"]
        self.assertEqual([hook["id"] for hook in hooks], ["ruff", "ruff-format"])

        ruff_hook, format_hook = hooks
        self.assertEqual(ruff_hook.get("args"), ["--fix"])
        self.assertEqual(format_hook.get("args"), None)
        for hook in hooks:
            self.assertNotIn("files", hook)
            self.assertNotIn("exclude", hook)
            args = hook.get("args") or []
            self.assertFalse(any(arg.startswith("--config") or arg == "--isolated" for arg in args))

    def test_hook_referenced_paths_exist(self) -> None:
        config = _load_precommit_config()
        missing: list[str] = []

        for repo in config["repos"]:
            for hook in repo.get("hooks", []):
                entry = hook.get("entry", "")
                for match in re.findall(r"(?:scripts|shifter|platform|mcp)/[A-Za-z0-9_./-]+\.(?:py|sh|js|json)", entry):
                    if not (ROOT / match).exists():
                        missing.append(f"{hook['id']} entry: {match}")

                for arg in hook.get("args") or []:
                    if isinstance(arg, str) and not arg.startswith("-") and "/" in arg and not (ROOT / arg).exists():
                        missing.append(f"{hook['id']} arg: {arg}")

                files_pattern = hook.get("files")
                if isinstance(files_pattern, str) and files_pattern.startswith("^"):
                    literal_prefix = re.match(r"^\^([A-Za-z0-9_.-]+(?:/[A-Za-z0-9_.-]+)*)/", files_pattern)
                    if literal_prefix and not (ROOT / literal_prefix.group(1)).exists():
                        missing.append(f"{hook['id']} files prefix: {literal_prefix.group(1)}")

        self.assertEqual(missing, [])


if __name__ == "__main__":
    unittest.main()
