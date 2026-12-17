"""Run the OpenFGA integration harness against command doubles (#2877).

The harness must run the released-server conformance suite against PostgreSQL
with missing configuration as a failure, not a skip. Browser mode must run the
frontend command with the same released policy server.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

PLATFORM = Path(__file__).resolve().parents[1]
HARNESS = PLATFORM / "scripts" / "run_openfga_integration.sh"
RECORDED_ENV = ("TEST_DB_BACKEND", "OPENFGA_INTEGRATION_REQUIRED", "OPENFGA_API_URL", "OPENFGA_INTEGRATION_URL")
CONFORMANCE = "tests/integration/authorization/test_openfga_released_server.py"

_RECORD = f"""#!{sys.executable}
import json, os, sys
from pathlib import Path
with open(os.environ["HARNESS_CALLS"], "a") as calls:
    calls.write(json.dumps({{
        "argv": [Path(sys.argv[0]).name, *sys.argv[1:]],
        "cwd": os.getcwd(),
        "env": {{name: os.environ.get(name) for name in {RECORDED_ENV!r}}},
    }}) + "\\n")
"""

_DOUBLES = {
    # Write the requested key and certificate files.
    "openssl": (
        "args = sys.argv[1:]\nfor flag in ('-keyout', '-out'):\n    Path(args[args.index(flag) + 1]).write_text('x')\n"
    ),
    "docker": (
        "args = sys.argv[1:]\n"
        "if args[:1] == ['port']:\n    print('127.0.0.1:15432')\n"
        "elif '-i' in args:\n    sys.stdin.read()\n"
        "elif 'transform' in args:\n    print('{}')\n"
    ),
    "curl": (
        "url = sys.argv[-1]\n"
        "if url.endswith('/stores'):\n    print(json.dumps({'id': 'store'}))\n"
        "elif url.endswith('/authorization-models'):\n    sys.stdin.read()\n"
        "    print(json.dumps({'authorization_model_id': 'model'}))\n"
    ),
    "uv": "if 'render_openfga_model' in sys.argv:\n    print('model')\n",
    "frontend-test": "",
}


@pytest.fixture
def harness(tmp_path):
    binary = tmp_path / "bin"
    binary.mkdir()
    for name, body in _DOUBLES.items():
        (binary / name).write_text(_RECORD + body)
        (binary / name).chmod(0o700)
    calls = tmp_path / "calls.jsonl"

    def run(*args: str) -> list[dict]:
        result = subprocess.run(  # noqa: S603 -- fixed repository harness with local synthetic doubles
            ["/bin/bash", str(HARNESS), *args],
            cwd=PLATFORM,
            env={
                "PATH": str(binary) + os.pathsep + os.defpath,
                "HOME": str(tmp_path),
                "TMPDIR": str(tmp_path),
                "HARNESS_CALLS": str(calls),
            },
            check=False,
            capture_output=True,
            text=True,
            timeout=60,
        )
        assert result.returncode == 0, result.stderr
        return [json.loads(line) for line in calls.read_text().splitlines()]

    return run


def test_conformance_runs_against_postgres_and_fails_on_missing_configuration(harness):
    (final,) = [call for call in harness() if call["argv"][0] == "uv" and "pytest" in call["argv"]]
    assert CONFORMANCE in final["argv"]
    assert final["env"]["TEST_DB_BACKEND"] == "postgres"
    assert final["env"]["OPENFGA_INTEGRATION_REQUIRED"] == "1"
    assert final["env"]["OPENFGA_INTEGRATION_URL"].startswith("https://localhost:")


def test_browser_mode_runs_the_frontend_command_with_the_released_policy_server(harness):
    (final,) = [call for call in harness("--browser", "frontend-test", "e2e") if call["argv"][0] == "frontend-test"]
    assert final["argv"] == ["frontend-test", "e2e"]
    assert Path(final["cwd"]) == PLATFORM / "frontend"
    assert final["env"]["OPENFGA_API_URL"].startswith("https://localhost:")
    assert final["env"]["OPENFGA_INTEGRATION_REQUIRED"] == "1"
