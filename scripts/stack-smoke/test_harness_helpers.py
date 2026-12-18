"""Run the required stack-smoke helpers against docker doubles (#2877).

The test takes the real function definitions and the worker defaults from
stack_smoke.sh. Each helper must pass when its check passes and must fail the
run when its check fails. The worker loop must check the default workers and
must fail when it checks no worker.
"""

import importlib.util
import os
import shutil
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

DIRECTORY = Path(__file__).parent
spec = importlib.util.spec_from_file_location("lint_harness", DIRECTORY / "lint_harness.py")
lint = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = lint  # dataclasses resolve their module by name
spec.loader.exec_module(lint)

HARNESS = (DIRECTORY / "stack_smoke.sh").read_text(encoding="utf-8")
BASH = shutil.which("bash")
# Each required helper with the arguments the harness gives it.
HELPERS = {
    "assert_skipped_migrations": ["web"],
    "assert_home_writable": ["web"],
    "assert_compiled_catalogs": ["web"],
    "assert_shipped_packs_match_manifest": ["web"],
    "assert_oidc_user_absent": [],
    "assert_oidc_user_provisioned": [],
}
# The functions that the worker loop calls.
WORKER_FUNCTIONS = ("note", "smoke_run", "wait_for", "assert_skipped_migrations", "check_worker_heartbeats")
# A docker double: it records each call and starts each container. `logs`
# prints the migration line only when the check passes. `exec -i` reads its
# input, as docker does. Each check exits with the configured status.
DOCKER = """#!/bin/sh
printf '%s\\n' "$*" >> "$DOCKER_CALLS"
[ "$1" = run ] && exit 0
if [ "$1" = logs ] && [ "$DOCKER_RESULT" = pass ]; then
  echo "Skipping migrations"
fi
if [ "$1" = exec ] && [ "$2" = -i ]; then
  cat >/dev/null
fi
[ "$DOCKER_RESULT" = pass ]
"""
PRELUDE = (
    "set -euo pipefail",
    "SMOKE_LOG_ASSERT_TIMEOUT=1 SMOKE_HEARTBEAT_TIMEOUT=1 WEB=web SMOKE_IMAGE=image SMOKE_NETWORK=network",
    "STUB_EMAIL=a@example.test STUB_SUBJECT=s STUB_ISSUER_URL=i RUN_LABEL=label session_file=/dev/null",
    "declare -a WORKER_CONTAINERS=() common_env=(-e ENVIRONMENT=production)",
)


def definitions(script: str) -> dict[str, list[str]]:
    """Return the source of each function definition in a bash script, by name."""
    found: dict[str, list[str]] = {}
    for node in lint._walk(lint.PARSER.parse(script.encode()).root_node):
        if node.type == "function_definition":
            found.setdefault(lint._text(node.child_by_field_name("name")), []).append(lint._text(node))
    return found


def worker_defaults(script: str) -> list[str]:
    """Return the top-level statements that set SMOKE_WORKER_SPECS."""
    root = lint.PARSER.parse(script.encode()).root_node
    return [
        lint._text(node)
        for node in root.named_children
        if node.type in {"redirected_statement", "variable_assignment"}
        and lint._text(node).startswith(("read -r -d '' SMOKE_WORKER_SPECS_DEFAULT", "SMOKE_WORKER_SPECS="))
    ]


def run(script: str, lines: list[str], result: str) -> tuple[subprocess.CompletedProcess[str], list[str]]:
    """Run bash lines after the harness functions with the docker double; return the process and docker calls."""
    if BASH is None:
        raise AssertionError("bash is required to run the harness helpers")
    functions = definitions(script)
    with tempfile.TemporaryDirectory() as directory:
        docker = Path(directory) / "docker"
        docker.write_text(DOCKER, encoding="utf-8")
        docker.chmod(docker.stat().st_mode | stat.S_IXUSR)
        calls = Path(directory) / "calls"
        calls.touch()
        program = "\n".join([*PRELUDE, *functions["fail"], *lines])
        environment = os.environ | {
            "PATH": f"{directory}:{os.environ['PATH']}",
            "DOCKER_RESULT": result,
            "DOCKER_CALLS": str(calls),
        }
        process = subprocess.run(  # noqa: S603 - bash runs the helper source from this repository
            [BASH, "-c", program], capture_output=True, text=True, env=environment, check=False, timeout=60
        )
        return process, calls.read_text(encoding="utf-8").splitlines()


def run_helper(script: str, helper: str, result: str) -> subprocess.CompletedProcess[str]:
    """Run one helper from a harness script with the docker double."""
    call = " ".join([helper, *HELPERS[helper]]) + " </dev/null"
    return run(script, [*definitions(script)[helper], call], result)[0]


def run_workers(specs: str | None, result: str) -> tuple[subprocess.CompletedProcess[str], list[str]]:
    """Run the worker loop with the harness defaults, or with an override list."""
    functions = definitions(HARNESS)
    override = [] if specs is None else [f"SMOKE_WORKER_SPECS=$'{specs}'"]
    lines = [*override, *worker_defaults(HARNESS)]
    lines += [source for name in WORKER_FUNCTIONS for source in functions[name]]
    return run(HARNESS, [*lines, "check_worker_heartbeats"], result)


class HelperTests(unittest.TestCase):
    def test_each_helper_has_one_definition(self):
        functions = definitions(HARNESS)
        for name in ["fail", *HELPERS, *WORKER_FUNCTIONS]:
            with self.subTest(name):
                self.assertEqual(len(functions.get(name, [])), 1)

    def test_helpers_pass_when_the_check_passes(self):
        for helper in HELPERS:
            with self.subTest(helper):
                self.assertEqual(run_helper(HARNESS, helper, "pass").returncode, 0)

    def test_helpers_fail_the_run_when_the_check_fails(self):
        for helper in HELPERS:
            with self.subTest(helper):
                process = run_helper(HARNESS, helper, "fail")
                self.assertEqual(process.returncode, 1)
                self.assertIn("::error::stack-smoke:", process.stderr)

    def test_an_unreachable_failure_is_detected(self):
        """The no-op mutation from review cycle 3 makes the failing run pass, so the test above fails."""
        old = 'fail "${container}: HOME is not writable'
        if old not in HARNESS:
            raise AssertionError(f"the harness no longer contains {old!r}")
        mutated = HARNESS.replace(old, f"if false; then {old}")
        mutated = mutated.replace('regression)"\n  fi', 'regression)"; fi\n  fi', 1)
        self.assertEqual(run_helper(mutated, "assert_home_writable", "fail").returncode, 0)


class WorkerHeartbeatTests(unittest.TestCase):
    """The worker loop checks the monitored workers (#2877 review cycle 4)."""

    def test_default_workers_include_the_cms_worker_and_the_ctf_scheduler(self):
        process, calls = run_workers(None, "pass")
        self.assertEqual(process.returncode, 0, process.stderr)
        for worker in ("worker-cms", "ctf-scheduler"):
            with self.subTest(worker):
                self.assertTrue(any(f"--name shifter-smoke-{worker} " in call for call in calls))
                waits = [call for call in calls if call.startswith(f"exec shifter-smoke-{worker} test -f ")]
                self.assertEqual(len(waits), 1)
                self.assertTrue(waits[0].endswith(f"/{worker}-heartbeat"))

    def test_a_missing_heartbeat_fails_the_run(self):
        process, _ = run_workers(None, "fail")
        self.assertEqual(process.returncode, 1)
        self.assertIn("timed out after 1s waiting for", process.stderr)

    def test_an_override_with_no_worker_fails_the_run(self):
        process, calls = run_workers("\\n\\n", "pass")
        self.assertEqual(process.returncode, 1)
        self.assertIn("lists no worker to check", process.stderr)
        self.assertEqual(calls, [])

    def test_an_override_list_is_checked(self):
        process, calls = run_workers("one|/tmp/one-heartbeat|python manage.py run_worker", "pass")
        self.assertEqual(process.returncode, 0, process.stderr)
        self.assertIn("exec shifter-smoke-one test -f /tmp/one-heartbeat", calls)


if __name__ == "__main__":
    unittest.main()
