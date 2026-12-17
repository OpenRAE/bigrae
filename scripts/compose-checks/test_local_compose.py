"""Contract of the local Docker Compose stack (#2877, CTF-1006).

Docker Compose normalizes the file (`docker compose config`). The test reads
that model, not the file text. The local stack runs the CTF scheduler as a
restarting service that waits for a healthy database and reports a heartbeat.
"""

import json
import shutil
import subprocess
import unittest
from pathlib import Path

COMPOSE_FILE = Path(__file__).resolve().parents[2] / "shifter" / "shifter_platform" / "docker-compose.yml"


def compose_services() -> dict:
    """Return the services of the normalized Compose model."""
    docker = shutil.which("docker")
    if docker is None:
        raise AssertionError("docker with the compose plugin is required to read the Compose model")
    result = subprocess.run(  # noqa: S603 - resolved docker path and fixed arguments
        [
            docker,
            "compose",
            "-f",
            str(COMPOSE_FILE),
            "config",
            "--no-interpolate",
            "--no-env-resolution",
            "--format",
            "json",
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    if result.returncode != 0:
        raise AssertionError(f"docker compose config failed: {result.stderr}")
    return json.loads(result.stdout)["services"]


class CtfSchedulerServiceTests(unittest.TestCase):
    def test_scheduler_service_runs_and_restarts(self):
        service = compose_services()["ctf-scheduler"]
        self.assertEqual(service["command"], "python manage.py run_ctf_scheduler")
        self.assertEqual(service["restart"], "always")
        self.assertEqual(service["depends_on"]["db"]["condition"], "service_healthy")
        self.assertIn("/ctf-scheduler-heartbeat", " ".join(service["healthcheck"]["test"]))


if __name__ == "__main__":
    unittest.main()
