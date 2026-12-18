"""Run the GCP post-deploy smoke wrapper against a kubectl double (#2877, ADR-003-R6).

The wrapper must apply the rendered smoke Job, report its result, and delete the
Job and its identity Secret on success and on failure.
"""

from __future__ import annotations

import json
import os
import shutil
import stat
import subprocess
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[3]
WRAPPER = REPO_ROOT / "scripts" / "smoke-test-gcp.sh"
JOB = "post-deploy-smoke-run-7"
SECRET = f"{JOB}-identity"
DEPLOYMENT = {
    "metadata": {"name": "portal-web", "namespace": "shifter-platform"},
    "spec": {
        "template": {
            "metadata": {"labels": {"app.kubernetes.io/component": "portal"}},
            "spec": {
                "serviceAccountName": "portal",
                "restartPolicy": "Always",
                "containers": [{"name": "portal", "image": f"registry.example/portal@sha256:{'1' * 64}"}],
            },
        }
    },
}
# A kubectl double: it records each call and answers the reads the wrapper makes.
KUBECTL = """#!/bin/sh
printf '%s\\n' "$*" >> "$KUBECTL_CALLS"
case "$*" in
  *"create secret"*) echo '{"kind": "Secret"}' ;;
  *"apply -f -"*) cat >/dev/null ;;
  *"get deployment/portal-web"*) cat "$KUBECTL_DEPLOYMENT" ;;
  *"get job"*) echo "{\\"status\\": {\\"$KUBECTL_JOB_RESULT\\": 1}}" ;;
  *logs*) echo "smoke log" ;;
esac
exit 0
"""


def _run(tmp_path: Path, job_result: str) -> tuple[subprocess.CompletedProcess[str], list[str]]:
    bash = shutil.which("bash")
    if bash is None or shutil.which("jq") is None:
        pytest.fail("bash and jq are required to run the smoke wrapper")
    bin_directory = tmp_path / "bin"
    bin_directory.mkdir()
    kubectl = bin_directory / "kubectl"
    kubectl.write_text(KUBECTL, encoding="utf-8")
    kubectl.chmod(kubectl.stat().st_mode | stat.S_IXUSR)
    deployment = tmp_path / "deployment.json"
    deployment.write_text(json.dumps(DEPLOYMENT), encoding="utf-8")
    calls = tmp_path / "calls"
    calls.touch()
    temporary = tmp_path / "tmp"
    temporary.mkdir()
    environment = os.environ | {
        "PATH": f"{bin_directory}:{os.environ['PATH']}",
        "KUBECTL_CALLS": str(calls),
        "KUBECTL_DEPLOYMENT": str(deployment),
        "KUBECTL_JOB_RESULT": job_result,
        "SMOKE_TEST_USER_EMAIL": "smoke@example.test",
        "SMOKE_RUN_ID": "run-7",
        "SMOKE_TIMEOUT_SECONDS": "60",
        "TMPDIR": str(temporary),
    }
    process = subprocess.run(
        [bash, str(WRAPPER)], capture_output=True, text=True, env=environment, check=False, timeout=120
    )
    assert list(temporary.iterdir()) == [], "the wrapper must remove its identity and Job files"
    return process, calls.read_text(encoding="utf-8").splitlines()


def _deleted(calls: list[str]) -> bool:
    return any(
        call.startswith("-n shifter-platform delete") and {f"job/{JOB}", f"secret/{SECRET}"} <= set(call.split())
        for call in calls
    )


@pytest.mark.parametrize(("job_result", "returncode"), [("succeeded", 0), ("failed", 1)])
def test_wrapper_applies_the_job_and_always_cleans_up(tmp_path: Path, job_result: str, returncode: int) -> None:
    process, calls = _run(tmp_path, job_result)

    assert process.returncode == returncode, process.stderr
    assert any(call.startswith("apply -f ") and call.split()[2].endswith("smoke-job.json") for call in calls)
    assert any(call.startswith(f"-n shifter-platform logs job/{JOB}") for call in calls)
    assert _deleted(calls), calls
    assert calls[-1].startswith("-n shifter-platform delete")
