"""
Behavior tests for the GCP (Compute Engine) image scripts and workflow steps.

The GCE builders live in `shifter/packer/gcp/` (issue #505, PLAT-001.10). Each
test runs a checked-in script, or a checked-in workflow `run:` step, against
controlled command shims, and checks the exit status, the commands issued, and
the outputs. Template validity is `test_packer_validate.py` and template policy
is `test_template_policy.py`. The ADR guard and actionlint own workflow shape and
the publication contract.

Run with: pytest shifter/packer/tests/test_packer_gcp.py -v
"""

import hashlib
import json
import os
import shutil
import socket
import subprocess
from pathlib import Path

import pytest
import yaml

PACKER_DIR = Path(__file__).parent.parent
GCP_DIR = PACKER_DIR / "gcp"
GCP_SCRIPTS_DIR = GCP_DIR / "scripts"
REPO_ROOT = PACKER_DIR.parent.parent
WORKFLOWS_DIR = REPO_ROOT / ".github" / "workflows"
BASH = shutil.which("bash")


class TestGcpBuildEvidenceBinding:
    """Validation accepts only immutable evidence from the candidate's build."""

    def _run_verifier(self, tmp_path, *, evidence_updates=None, env_updates=None):
        evidence = {
            "schema_version": 1,
            "repository": "example-org/example-repo",
            "workflow": ".github/workflows/packer-gcp.yml",
            "source_ref": "refs/heads/dev",
            "source_revision": "a" * 40,
            "image_name": "shifter-example-stack-123",
            "image_id": 987654321,
            "image_family": "shifter-example-stack",
            "image_type": "example-stack",
            "environment": "dev",
            "build_run": 12345,
            "build_run_attempt": 2,
        }
        evidence.update(evidence_updates or {})
        evidence_file = tmp_path / "build-evidence.json"
        evidence_file.write_text(json.dumps(evidence))
        env = dict(os.environ)
        env.update(
            {
                "BUILD_EVIDENCE_FILE": str(evidence_file),
                "EXPECTED_REPOSITORY": "example-org/example-repo",
                "EXPECTED_SOURCE_REF": "refs/heads/dev",
                "EXPECTED_SOURCE_REVISION": "a" * 40,
                "EXPECTED_IMAGE_NAME": "shifter-example-stack-123",
                "EXPECTED_IMAGE_ID": "987654321",
                "EXPECTED_IMAGE_FAMILY": "shifter-example-stack",
                "EXPECTED_IMAGE_TYPE": "example-stack",
                "EXPECTED_ENVIRONMENT": "dev",
            }
        )
        env.update(env_updates or {})
        return subprocess.run(  # noqa: S603
            [BASH, str(GCP_SCRIPTS_DIR / "validate" / "verify-build-evidence.sh")],
            capture_output=True,
            text=True,
            env=env,
        )

    def test_exact_candidate_build_evidence_is_accepted(self, tmp_path):
        result = self._run_verifier(tmp_path)
        assert result.returncode == 0, result.stderr

    @pytest.mark.parametrize(
        "evidence_updates",
        [
            {"source_revision": "b" * 40},
            {"image_id": 123},
            {"image_name": "other-image"},
            {"source_ref": "refs/heads/main"},
            {"workflow": ".github/workflows/other.yml"},
            {"build_run": "not-numeric"},
        ],
    )
    def test_mismatched_candidate_build_evidence_is_rejected(self, tmp_path, evidence_updates):
        result = self._run_verifier(tmp_path, evidence_updates=evidence_updates)
        assert result.returncode != 0


class TestAttachedDiskScanner:
    """The SBOM scanner reads the candidate disk only through a read-only, noexec mount."""

    @staticmethod
    def _run_attached_disk_scanner(
        tmp_path,
        *,
        device_read_only="1",
        filesystem_read_only="1",
        mount_options="rw,nosuid,nodev,noexec",
    ):
        stub_dir = tmp_path / "scanner-bin"
        stub_dir.mkdir()
        device = tmp_path / "candidate-device"
        filesystem = tmp_path / "candidate-filesystem"
        device.touch()
        filesystem.touch()

        (stub_dir / "blockdev").write_text(
            "#!/bin/bash\n"
            'if [ "$2" = "$SCANNER_DEVICE" ]; then printf "%s\\n" "$SCANNER_DEVICE_RO"; exit 0; fi\n'
            'if [ "$2" = "$SCANNER_FILESYSTEM" ]; then printf "%s\\n" "$SCANNER_FILESYSTEM_RO"; exit 0; fi\n'
            "exit 2\n"
        )
        (stub_dir / "lsblk").write_text(
            "#!/bin/bash\n"
            'printf \'{"blockdevices":[{"path":"%s","type":"part","size":1048576,'
            '"fstype":"ext4","ro":true}]}\\n\' "$SCANNER_FILESYSTEM"\n'
        )
        (stub_dir / "mount").write_text("#!/bin/bash\nexit 0\n")
        (stub_dir / "findmnt").write_text('#!/bin/bash\nprintf "%s\\n" "$SCANNER_MOUNT_OPTIONS"\n')
        (stub_dir / "mountpoint").write_text("#!/bin/bash\nexit 1\n")
        for command in ("blockdev", "lsblk", "mount", "findmnt", "mountpoint"):
            (stub_dir / command).chmod(0o755)

        syft = tmp_path / "syft"
        syft.write_text(
            "#!/bin/bash\n"
            'for arg in "$@"; do\n'
            '  case "$arg" in spdx-json=*) output="${arg#spdx-json=}" ;; esac\n'
            "done\n"
            'printf "{\\"spdxVersion\\":\\"SPDX-2.3\\"}\\n" > "$output"\n'
        )
        syft.chmod(0o755)
        output = tmp_path / "guest-sbom.spdx.json"
        mount_root = tmp_path / "candidate-mount"
        run_env = dict(os.environ)
        run_env.update(
            {
                "PATH": f"{stub_dir}:{run_env['PATH']}",
                "DEVICE_LINK": str(device),
                "SCANNER_DEVICE": str(device),
                "SCANNER_DEVICE_RO": device_read_only,
                "SCANNER_FILESYSTEM": str(filesystem),
                "SCANNER_FILESYSTEM_RO": filesystem_read_only,
                "SCANNER_MOUNT_OPTIONS": mount_options,
                "SYFT_PATH": str(syft),
                "OUTPUT_PATH": str(output),
                "MOUNT_ROOT": str(mount_root),
            }
        )
        result = subprocess.run(  # noqa: S603
            [BASH, str(GCP_SCRIPTS_DIR / "validate" / "scan-attached-disk.sh")],
            capture_output=True,
            text=True,
            env=run_env,
        )
        return result, output

    def test_attached_disk_scanner_accepts_only_read_only_noexec_mount(self, tmp_path):
        result, output = self._run_attached_disk_scanner(
            tmp_path,
            mount_options="ro,nosuid,nodev,noexec,relatime",
        )

        assert result.returncode == 0, result.stderr
        assert output.is_file()
        assert output.stat().st_mode & 0o777 == 0o600

    @pytest.mark.parametrize(
        ("kwargs", "error"),
        [
            ({"device_read_only": "0"}, "candidate disk is not attached read-only"),
            ({"mount_options": "ro,nosuid,nodev,exec"}, "candidate mount is missing noexec"),
        ],
    )
    def test_attached_disk_scanner_rejects_unsafe_disk_or_mount(self, tmp_path, kwargs, error):
        result, output = self._run_attached_disk_scanner(tmp_path, **kwargs)

        assert result.returncode != 0
        assert error in result.stderr
        assert not output.exists()


class TestLinuxCandidateValidation:
    @pytest.mark.parametrize(
        ("image_type", "agent_active", "accepted"),
        [
            ("ubuntu", True, True),
            ("kali", True, True),
            ("retired-image", False, False),
            ("ubuntu", False, False),
            ("", True, False),
            ("unknown", True, False),
        ],
    )
    def test_candidate_health(self, tmp_path, image_type, agent_active, accepted):
        systemctl = tmp_path / "systemctl"
        systemctl.write_text("#!/bin/sh\nexit " + ("0" if agent_active else "1") + "\n")
        systemctl.chmod(0o755)
        result = subprocess.run(  # noqa: S603
            ["/bin/bash", str(GCP_SCRIPTS_DIR / "validate" / "linux.sh")],
            env={**os.environ, "PATH": str(tmp_path), "VALIDATE_IMAGE_TYPE": image_type},
            capture_output=True,
            text=True,
            check=False,
        )
        assert (result.returncode == 0) is accepted
        assert ("PASS" in result.stdout) is accepted


class TestDcProbe:
    """The runner accepts a DC candidate only when it serves the expected forest (#1343)."""

    @pytest.fixture
    def run_probe(self, tmp_path):
        bin_dir = tmp_path / "bin"
        bin_dir.mkdir()
        ldapsearch = bin_dir / "ldapsearch"
        ldapsearch.write_text(
            "#!/bin/bash\n"
            'printf "%s\\n" "$*" >> "$PROBE_LOG"\n'
            '[[ -n "$ROOTDSE" ]] && printf "%s\\n" "$ROOTDSE"\n'
            "exit 0\n"
        )
        ldapsearch.chmod(0o755)
        log = tmp_path / "ldapsearch.log"

        def run(expected_domain, rootdse):
            env = {
                "PATH": f"{bin_dir}{os.pathsep}{os.defpath}",
                "PROBE_LOG": str(log),
                "ROOTDSE": rootdse,
                "EXPECTED_DOMAIN": expected_domain,
                "LDAP_HOST": "localhost:13389",
            }
            result = subprocess.run(  # noqa: S603
                [BASH, str(GCP_SCRIPTS_DIR / "validate" / "dc-probe.sh")],
                env=env,
                capture_output=True,
                text=True,
                check=False,
            )
            return result, log.read_text().splitlines() if log.exists() else []

        return run

    def test_expected_forest_passes_without_credentials(self, run_probe):
        result, calls = run_probe("example.test", "dn:\ndefaultNamingContext: DC=Example,DC=Test")
        assert result.returncode == 0, result.stderr
        assert calls and "-x" in calls[0].split()
        assert "-D" not in calls[0].split()

    def test_missing_expected_domain_fails_before_any_query(self, run_probe):
        result, calls = run_probe("", "dn:\ndefaultNamingContext: DC=example,DC=test")
        assert result.returncode != 0
        assert calls == []

    @pytest.mark.parametrize(
        "rootdse",
        ["dn:\ndefaultNamingContext: DC=other,DC=test", "dn:\nrootDomainNamingContext: DC=example,DC=test", ""],
        ids=["wrong-forest", "no-default-context", "no-response"],
    )
    def test_other_forest_or_no_serving_dc_fails(self, run_probe, rootdse):
        result, _ = run_probe("example.test", rootdse)
        assert result.returncode != 0


FAKE_GCLOUD = r"""#!/usr/bin/env bash
# Test double: log each call, answer lookups, and fail on request.
echo "$*" >> "${FAKE_LOG}"
if [[ -n "${FAKE_FAIL_ON:-}" && "$*" == *"${FAKE_FAIL_ON}"* ]]; then
  echo "permission denied" >&2
  exit 1
fi
case "$*" in
  *"images list"*"status=PENDING"*)
    count=$(($(cat "${FAKE_STATE}" 2>/dev/null || echo 0) + 1))
    echo "${count}" > "${FAKE_STATE}"
    if ((count <= ${FAKE_PENDING_POLLS:-0})); then echo "shifter-kali-1"; fi ;;
  *"images list"*) printf 'shifter-kali-1\nshifter-kali-2\n' ;;
  *"instances list"*|*"disks list"*) echo "packer-123-1" ;;
esac
"""


class TestGcpUnpublishedBuildCleanup:
    """A run that does not publish deletes the image, VM, and disk that it created (#2747)."""

    @pytest.fixture
    def run_cleanup(self, tmp_path):
        bin_dir = tmp_path / "bin"
        bin_dir.mkdir()
        gcloud = bin_dir / "gcloud"
        gcloud.write_text(FAKE_GCLOUD)
        gcloud.chmod(0o755)
        log = tmp_path / "gcloud.log"

        def run(**env_updates):
            env = dict(os.environ)
            env.update(
                {
                    "PATH": f"{bin_dir}{os.pathsep}{env['PATH']}",
                    "FAKE_LOG": str(log),
                    "FAKE_STATE": str(tmp_path / "pending-polls"),
                    "GCP_PROJECT_ID": "example-build-project",
                    "ZONE": "us-central1-a",
                    "BUILD_ID": "123-1",
                    "POLL_SECONDS": "0",
                }
            )
            env.update(env_updates)
            result = subprocess.run(  # noqa: S603
                [BASH, str(GCP_SCRIPTS_DIR / "cleanup-unpublished-build.sh")],
                capture_output=True,
                text=True,
                env=env,
            )
            calls = log.read_text().splitlines() if log.exists() else []
            return result, calls

        return run

    def test_waits_for_pending_image_then_deletes_image_vm_and_disk(self, run_cleanup):
        result, calls = run_cleanup(FAKE_PENDING_POLLS="2")
        assert result.returncode == 0, result.stderr
        assert sum("status=PENDING" in call for call in calls) == 3
        deletes = [call for call in calls if " delete " in call]
        assert deletes == [
            "compute images delete shifter-kali-1 shifter-kali-2 --project=example-build-project --quiet",
            "compute instances delete packer-123-1 --project=example-build-project --zone=us-central1-a "
            "--delete-disks=all --quiet",
            "compute disks delete packer-123-1 --project=example-build-project --zone=us-central1-a --quiet",
        ]
        assert all("labels.build-run=123-1" in call for call in calls if "images list" in call)

    def test_never_deletes_on_bad_input_lookup_error_or_pending_timeout(self, run_cleanup):
        cases = [
            ({"BUILD_ID": "123"}, "BUILD_ID must be"),
            ({"BUILD_ID": "123-1 OR labels.x=y"}, "BUILD_ID must be"),
            ({"FAKE_FAIL_ON": "instances list"}, "permission denied"),
            ({"FAKE_PENDING_POLLS": "99", "IMAGE_WAIT_SECONDS": "0"}, "still PENDING"),
        ]
        for env_updates, message in cases:
            result, calls = run_cleanup(**env_updates)
            assert result.returncode != 0, env_updates
            assert message in result.stderr, env_updates
            assert not any(" instances delete " in call or " disks delete " in call for call in calls), env_updates


# A local stand-in for the cloud CLI. It logs each call as tab-separated
# arguments and answers from the environment that each test controls.
WORKFLOW_GCLOUD = r"""#!/usr/bin/env python3
import json
import os
import sys
from pathlib import Path

args = sys.argv[1:]
with open(os.environ["CLOUD_LOG"], "a") as log:
    log.write("\t".join(args) + "\n")
words = [arg for arg in args if not arg.startswith("-")]
command = " ".join(words[:3])
fmt = next((arg.split("=", 1)[1] for arg in args if arg.startswith("--format=")), "")
field = fmt[len("value("):-1] if fmt.startswith("value(") else ""


def answer(name):
    value = os.environ.get(name, "")
    if not value:
        sys.exit(1)
    print(value)


if command == "compute networks describe":
    answer("NETWORK_READBACK")
elif command == "compute networks subnets":
    answer("SUBNET_READBACK")
elif command == "compute zones describe":
    answer("ZONE_READBACK")
elif command == "resource-manager org-policies describe":
    answer("EXPORT_POLICY_READBACK")
elif command == "compute images describe-from-family":
    print("scanner-base")
elif command == "compute images describe":
    print(json.loads(os.environ.get("IMAGE_FIELDS", "{}")).get(field, "123"))
elif command == "compute disks describe":
    print(os.environ.get("DISK_SOURCE_IMAGE_ID", "123"))
elif command == "compute instances describe":
    instance = json.loads(os.environ.get("INSTANCE_FIELDS", "{}"))
    print(json.dumps(instance) if fmt == "json" else instance.get(field, ""))
elif command.startswith("storage cp"):
    Path(words[-1]).write_text(os.environ["BUILD_EVIDENCE"])
elif command.startswith("compute scp") and words[2].startswith("validator@"):
    Path(words[3]).write_text(json.dumps({"spdxVersion": "SPDX-2.3", "packages": [{"name": "synthetic"}]}))
elif command == "compute instances reset":
    sys.exit(1 if os.environ.get("RESET_FAILS") else 0)
elif command.startswith("compute start-iap-tunnel"):
    # Stand in for the tunnel: accept connections on the local end until killed.
    import socket
    import threading

    port = int(next(arg for arg in args if arg.startswith("--local-host-port=")).rsplit(":", 1)[1])

    def serve(family, host):
        server = socket.socket(family, socket.SOCK_STREAM)
        server.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            server.bind((host, port))
        except OSError:
            return
        server.listen()
        while True:
            server.accept()[0].close()

    for family, host in ((socket.AF_INET, "127.0.0.1"), (socket.AF_INET6, "::1")):
        threading.Thread(target=serve, args=(family, host), daemon=True).start()
    threading.Event().wait()
"""

_PLACEMENT = {
    "project": "example-builds",
    "network": "projects/example-builds/global/networks/image-build",
    "region": "projects/example-builds/regions/us-central1",
}
_SUBNET = {
    "name": "image-subnet",
    "selfLink": f"{_PLACEMENT['region']}/subnetworks/image-subnet",
    "network": _PLACEMENT["network"],
    "region": _PLACEMENT["region"],
    "ipCidrRange": "10.201.0.0/24",
    "privateIpGoogleAccess": True,
    "stackType": "IPV4_ONLY",
}
_EXPORT_POLICY = {"constraint": "constraints/compute.vmExternalIpAccess", "listPolicy": {"allValues": "DENY"}}
_EXPORT_QUALIFICATION = {
    "exporter": "gcloud compute images export",
    "placement": {
        "project": "example-builds",
        "region": "us-central1",
        "network": "image-build",
        "network_id": "1234567890123456789",
        "subnet": "image-subnet",
    },
    "service_account": "packer@example-builds.iam.gserviceaccount.com",
    "bucket": "example-image-export",
    "policy": _EXPORT_POLICY,
}
_BUILD_EVIDENCE = {
    "schema_version": 1,
    "repository": "example-org/example-repo",
    "workflow": ".github/workflows/packer-gcp.yml",
    "source_ref": "refs/heads/dev",
    "source_revision": "a" * 40,
    "image_name": "example-candidate",
    "image_id": 123,
    "image_family": "shifter-ubuntu",
    "image_type": "ubuntu",
    "environment": "gcp-image-build",
    "build_run": 77,
    "build_run_attempt": 1,
}


def _job_steps(workflow_name: str, job_name: str) -> tuple[dict, dict[str, dict]]:
    """Return a workflow job and its steps by name."""
    workflow = yaml.safe_load((WORKFLOWS_DIR / workflow_name).read_text(encoding="utf-8"))
    job = workflow["jobs"][job_name]
    return job, {step["name"]: step for step in job["steps"] if "name" in step}


def _working_directory(job: dict, step: dict) -> Path:
    """Resolve a step's working directory as the runner does: the step, then the job default, then the workspace."""
    directory = step.get("working-directory") or job.get("defaults", {}).get("run", {}).get("working-directory")
    if not directory or directory == "${{ github.workspace }}":
        return REPO_ROOT
    return REPO_ROOT / directory


@pytest.fixture
def run_workflow_steps(tmp_path):
    """Run checked-in workflow `run:` steps in order against a local stand-in for the cloud CLI.

    Each step runs in the runner's default shell and working directory. Values that
    a step writes to $GITHUB_ENV reach the steps after it.
    """
    assert BASH, "The image workflow steps require Bash."
    log = tmp_path / "gcloud.log"
    gcloud = tmp_path / "gcloud"
    gcloud.write_text(WORKFLOW_GCLOUD, encoding="utf-8")
    gcloud.chmod(0o700)
    github_env = tmp_path / "github-env"
    github_env.touch()
    env = {
        "PATH": f"{tmp_path}:{os.defpath}",
        "CLOUD_LOG": str(log),
        "GITHUB_ENV": str(github_env),
        "GITHUB_REPOSITORY": "example-org/example-repo",
        "GITHUB_REF": "refs/heads/dev",
        "GITHUB_SHA": "a" * 40,
        "GITHUB_RUN_ID": "77",
        "RUNNER_TEMP": str(tmp_path),
        "GCP_PROJECT_ID": "example-builds",
        "GCP_REGION": "us-central1",
        "GCP_PACKER_ZONE": "us-central1-a",
        "GCP_PACKER_NETWORK": "image-build",
        "GCP_PACKER_NETWORK_ID": "1234567890123456789",
        "GCP_PACKER_SUBNETWORK": "image-subnet",
        "GCP_PACKER_USE_INTERNAL_IP": "true",
        "GCP_PACKER_MACHINE_TYPE": "e2-standard-2",
        "GCP_VALIDATE_MACHINE_TYPE": "e2-standard-4",
        "GCP_PACKER_BUILD_SERVICE_ACCOUNT": "packer@example-builds.iam.gserviceaccount.com",
        "GCP_GCE_BASE_IMAGE_BUCKET": "example-image-export",
        "EXPORT_POLICY_READBACK": json.dumps(_EXPORT_POLICY),
        "GCP_PACKER_EXPORT_QUALIFICATION": hashlib.sha256(
            json.dumps(_EXPORT_QUALIFICATION, sort_keys=True).encode()
        ).hexdigest(),
        "NETWORK_READBACK": json.dumps(
            {
                "id": "1234567890123456789",
                "name": "image-build",
                "selfLink": _PLACEMENT["network"],
                "autoCreateSubnetworks": False,
            }
        ),
        "SUBNET_READBACK": json.dumps(_SUBNET),
        "ZONE_READBACK": json.dumps({"name": "us-central1-a", "region": _PLACEMENT["region"]}),
        "IMAGE_TYPE": "ubuntu",
        "DC_PROFILE": "",
        "SOURCE_IMAGE_INPUT": "example-candidate",
        "IMAGE_FIELDS": json.dumps(
            {
                "id": "123",
                "family": "shifter-ubuntu",
                "labels.source-revision": "a" * 40,
                "labels.validated": "passed",
                "labels.validated-image-id": "123",
                "labels.validated-run": "77",
            }
        ),
        "BUILD_EVIDENCE": json.dumps(_BUILD_EVIDENCE),
        "INSTANCE_FIELDS": json.dumps(
            {
                "shieldedInstanceConfig.enableSecureBoot": "True",
                "disks": [{"deviceName": "shifter-candidate", "mode": "READ_ONLY"}],
            }
        ),
        "CANDIDATE": "example-candidate",
        "CANDIDATE_IMAGE_ID": "123",
        "VALIDATION_VM": "example-validator",
        "SBOM_DISK": "example-disk",
        "SBOM_SCANNER_VM": "example-scanner",
        "SYFT_BINARY": str(tmp_path / "syft"),
        "VALIDATOR_SSH_KEY": str(tmp_path / "key"),
        "VALIDATOR_SSH_KEYS_FILE": str(tmp_path / "keys"),
        "VALIDATION_EVIDENCE_DIR": str(tmp_path / "evidence"),
        "ZONE": "us-central1-a",
        "ROLE": "ubuntu",
        "BUILT_IMAGE_ID": "123",
        "BUILT_IMAGE_NAME": "example-candidate",
        "VALIDATED_IMAGE_ID": "123",
    }

    def run(workflow_name, job_name, *step_names, **bindings):
        job, steps = _job_steps(workflow_name, job_name)
        child_env = {**env, **bindings}
        result = None
        for name in step_names:
            step = steps[name]
            result = subprocess.run(  # noqa: S603  # checked-in workflow step; the cloud CLI is a local stand-in
                [BASH, "--noprofile", "--norc", "-eo", "pipefail", "-c", step["run"]],
                cwd=_working_directory(job, step),
                env=child_env,
                capture_output=True,
                text=True,
                check=False,
                timeout=60,
            )
            if result.returncode:
                break
            child_env.update(line.split("=", 1) for line in github_env.read_text().splitlines() if "=" in line)
        commands = [line.split("\t") for line in log.read_text().splitlines()] if log.exists() else []
        return result, commands, github_env.read_text()

    return run


BUILD_PLACEMENT = ("packer-gcp.yml", "build", "Resolve Packer variables from secrets/variables")
EXPORT = ("packer-gcp.yml", "publish", "Export the validated image as a GCE disk tarball")
VALIDATOR_VM = ("packer-gcp-validate.yml", "validate", "Create disposable validation VM")
SCANNER_VM = ("packer-gcp-validate.yml", "validate", "Create isolated credentialless SBOM scanner")
VM_POSTURE = ("packer-gcp-validate.yml", "validate", "Assert runtime Shielded-VM posture and no external IP")
RESOLVE_CANDIDATE = ("packer-gcp-validate.yml", "validate", "Resolve the exact candidate image")
COLLECT_SBOM = ("packer-gcp-validate.yml", "validate", "Collect SBOM outside the candidate trust domain")
CHECK_VALIDATED = ("packer-gcp.yml", "publish", "Check the validated candidate")
RECHECK_LABELS = ("packer-gcp.yml", "publish", "Recheck the validated candidate in the build project")
REBOOT_RECHECK = ("packer-gcp-validate.yml", "validate", "Reboot and re-gather evidence (clean boot, no manual input)")


def _calls(commands, *prefix):
    return [command for command in commands if command[: len(prefix)] == list(prefix)]


def test_build_placement_exports_the_qualified_network_to_packer(run_workflow_steps):
    result, _, exported = run_workflow_steps(*BUILD_PLACEMENT)
    assert result.returncode == 0, result.stderr
    assert "PKR_VAR_network=image-build" in exported.splitlines()
    assert "PKR_VAR_use_internal_ip=true" in exported.splitlines()


@pytest.mark.parametrize(
    ("step", "bindings"),
    [
        pytest.param(BUILD_PLACEMENT, {"GCP_PACKER_NETWORK_ID": ""}, id="missing-network-id"),
        pytest.param(BUILD_PLACEMENT, {"GCP_PACKER_NETWORK": "default"}, id="default-network"),
        pytest.param(BUILD_PLACEMENT, {"GCP_PACKER_USE_INTERNAL_IP": "false"}, id="public-builder"),
        pytest.param(VALIDATOR_VM, {"GCP_PACKER_NETWORK_ID": "7"}, id="stale-network-id"),
        pytest.param(
            VALIDATOR_VM,
            {"SUBNET_READBACK": json.dumps({**_SUBNET, "network": "projects/example-builds/global/networks/other"})},
            id="wrong-parent",
        ),
        pytest.param(
            SCANNER_VM,
            {"SUBNET_READBACK": json.dumps({**_SUBNET, "region": "projects/example-builds/regions/us-east1"})},
            id="wrong-region",
        ),
        pytest.param(
            SCANNER_VM,
            {"SUBNET_READBACK": json.dumps({**_SUBNET, "privateIpGoogleAccess": False})},
            id="no-private-google-access",
        ),
        pytest.param(EXPORT, {"GCP_PACKER_SUBNETWORK": ""}, id="missing-export-subnet"),
        pytest.param(EXPORT, {"NETWORK_READBACK": ""}, id="failed-network-readback"),
    ],
)
def test_protected_image_placement_rejects_unsafe_inputs(run_workflow_steps, step, bindings):
    result, commands, exported = run_workflow_steps(*step, **bindings)
    writes = [command for command in commands if command[2:3] in (["create"], ["export"])]
    assert not writes and "PKR_VAR_network=" not in exported, "Unsafe placement reached resource creation or Packer."
    assert result.returncode != 0
    assert "::error::" in result.stdout + result.stderr


def test_protected_image_export_rejects_public_worker_policy(run_workflow_steps):
    policy = {"constraint": "constraints/compute.vmExternalIpAccess", "listPolicy": {"allValues": "ALLOW"}}
    result, commands, _ = run_workflow_steps(*EXPORT, EXPORT_POLICY_READBACK=json.dumps(policy))

    assert result.returncode != 0
    assert not _calls(commands, "compute", "images", "export")


@pytest.mark.parametrize(
    "bindings",
    [
        {"GCP_PACKER_EXPORT_QUALIFICATION": ""},
        {"GCP_PACKER_BUILD_SERVICE_ACCOUNT": "different@example-builds.iam.gserviceaccount.com"},
        {"GCP_GCE_BASE_IMAGE_BUCKET": "changed-image-bucket"},
        {"EXPORT_POLICY_READBACK": json.dumps({**_EXPORT_POLICY, "updateTime": "2026-01-03T10:00:00Z"})},
    ],
)
def test_protected_image_export_requires_current_qualification(run_workflow_steps, bindings):
    result, commands, _ = run_workflow_steps(*EXPORT, **bindings)

    assert result.returncode != 0
    assert not _calls(commands, "compute", "images", "export")


def test_protected_image_export_uses_both_placement_bindings(run_workflow_steps):
    result, commands, _ = run_workflow_steps(*EXPORT)
    assert result.returncode == 0, result.stderr
    export = _calls(commands, "compute", "images", "export")[0]
    assert {"--network=image-build", "--subnet=image-subnet"} <= set(export)
    assert {
        "--cloudbuild-service-account=packer@example-builds.iam.gserviceaccount.com",
        "--compute-service-account=packer@example-builds.iam.gserviceaccount.com",
    } <= set(export)


@pytest.mark.parametrize("step", [VALIDATOR_VM, SCANNER_VM], ids=["validator", "scanner"])
def test_protected_image_validator_keeps_private_credentialless_shielded_vm(run_workflow_steps, step):
    result, commands, _ = run_workflow_steps(*step)
    assert result.returncode == 0, result.stderr
    create = _calls(commands, "compute", "instances", "create")[0]
    assert {
        "--subnet=image-subnet",
        "--no-address",
        "--no-service-account",
        "--no-scopes",
        "--shielded-secure-boot",
        "--shielded-vtpm",
        "--shielded-integrity-monitoring",
    } <= set(create)
    assert any(arg.startswith("--metadata=") and "block-project-ssh-keys=TRUE" in arg for arg in create)


@pytest.mark.parametrize(
    "instance",
    [
        {
            "networkInterfaces[0].accessConfigs[0].natIP": "203.0.113.10",
            "shieldedInstanceConfig.enableSecureBoot": "True",
        },
        {"shieldedInstanceConfig.enableSecureBoot": "False"},
    ],
    ids=["external-ip", "no-secure-boot"],
)
def test_validation_refuses_a_public_or_unshielded_vm(run_workflow_steps, instance):
    result, _, _ = run_workflow_steps(*VM_POSTURE, INSTANCE_FIELDS=json.dumps(instance))
    assert result.returncode != 0
    assert "::error::" in result.stdout + result.stderr


def test_validation_accepts_a_private_shielded_vm(run_workflow_steps):
    result, _, _ = run_workflow_steps(*VM_POSTURE)
    assert result.returncode == 0, result.stderr


def test_validation_binds_the_named_candidate_to_its_build_evidence(run_workflow_steps):
    result, commands, exported = run_workflow_steps(*RESOLVE_CANDIDATE)
    assert result.returncode == 0, result.stderr
    assert "CANDIDATE_IMAGE_ID=123" in exported.splitlines()
    assert not _calls(commands, "compute", "images", "describe-from-family")


@pytest.mark.parametrize(
    ("bindings", "first_forbidden"),
    [
        ({"SOURCE_IMAGE_INPUT": "Not_A_GCE_Name"}, ["compute"]),
        ({"SOURCE_IMAGE_INPUT": ""}, ["compute"]),
        ({"IMAGE_TYPE": "dc-prebaked", "DC_PROFILE": "../example"}, ["compute"]),
        ({"IMAGE_FIELDS": json.dumps({"id": "123", "family": "shifter-kali"})}, ["storage"]),
        ({"IMAGE_FIELDS": json.dumps({"id": "latest", "family": "shifter-ubuntu"})}, ["storage"]),
        (
            {"IMAGE_FIELDS": json.dumps({"id": "123", "family": "shifter-ubuntu", "labels.source-revision": "b" * 40})},
            None,
        ),
        ({"BUILD_EVIDENCE": json.dumps({**_BUILD_EVIDENCE, "image_id": 124})}, None),
    ],
    ids=[
        "invalid-name",
        "no-name",
        "profile-traversal",
        "other-family",
        "no-numeric-id",
        "label-mismatch",
        "other-build",
    ],
)
def test_validation_rejects_an_unbound_candidate(run_workflow_steps, bindings, first_forbidden):
    result, commands, exported = run_workflow_steps(*RESOLVE_CANDIDATE, **bindings)
    assert result.returncode != 0
    assert "CANDIDATE=" not in exported
    if first_forbidden:
        assert not _calls(commands, *first_forbidden)


@pytest.mark.parametrize(
    ("instance", "accepted"),
    [("READ_ONLY", True), ("READ_WRITE", False)],
)
def test_sbom_scan_runs_only_on_a_read_only_attached_candidate(run_workflow_steps, instance, accepted):
    fields = {"disks": [{"deviceName": "shifter-candidate", "mode": instance}]}
    result, commands, exported = run_workflow_steps(*COLLECT_SBOM, INSTANCE_FIELDS=json.dumps(fields))
    attach = _calls(commands, "compute", "instances", "attach-disk")
    assert attach and "--mode=ro" in attach[0]
    assert commands.index(_calls(commands, "compute", "ssh")[0]) < commands.index(attach[0])
    assert (result.returncode == 0) is accepted, result.stderr
    assert bool(_calls(commands, "compute", "scp")) is accepted
    assert ("GUEST_SBOM_SHA256=" in exported) is accepted


@pytest.mark.parametrize(
    ("bindings", "role"),
    [
        ({}, "ubuntu"),
        ({"IMAGE_TYPE": "dc-prebaked"}, "dc"),
        ({"VALIDATED_IMAGE_ID": "124"}, None),
        ({"VALIDATED_IMAGE_ID": ""}, None),
        ({"BUILT_IMAGE_NAME": "Not_A_GCE_Name"}, None),
        ({"IMAGE_TYPE": "windows"}, None),
    ],
    ids=["ubuntu", "dc", "other-image", "no-validation", "invalid-name", "unpublished-type"],
)
def test_publication_requires_the_validated_build(run_workflow_steps, bindings, role):
    result, _, exported = run_workflow_steps(*CHECK_VALIDATED, **bindings)
    assert (result.returncode == 0) is (role is not None)
    assert (f"ROLE={role}" in exported.splitlines()) is (role is not None)


@pytest.mark.parametrize(
    "label",
    [None, "labels.validated", "labels.validated-image-id", "labels.validated-run", "labels.source-revision"],
)
def test_publication_rechecks_every_validation_label(run_workflow_steps, label):
    fields = {
        "id": "123",
        "labels.validated": "passed",
        "labels.validated-image-id": "123",
        "labels.validated-run": "77",
        "labels.source-revision": "a" * 40,
    }
    if label:
        fields[label] = "other"
    result, _, _ = run_workflow_steps(*RECHECK_LABELS, IMAGE_FIELDS=json.dumps(fields))
    assert (result.returncode == 0) is (label is None), result.stderr


def _free_ldap_port() -> int:
    """Return an LDAP port whose local tunnel end (port + 20000) is free on this host."""
    for _ in range(50):
        with socket.socket() as probe:
            probe.bind(("127.0.0.1", 0))
            local = probe.getsockname()[1]
        if 20001 <= local <= 45535:
            return local - 20000
    pytest.skip("no free local port in the tunnel range")


@pytest.fixture
def reboot_recheck(run_workflow_steps, tmp_path):
    """Run the reboot step for a DC candidate; the AD probe reads the runner's fake LDAP answer."""
    ldapsearch = tmp_path / "ldapsearch"
    ldapsearch.write_text('#!/bin/bash\nprintf "ldapsearch\\t%s\\n" "$*" >> "$CLOUD_LOG"\nprintf "%s\\n" "$ROOTDSE"\n')
    sleep = tmp_path / "sleep"
    sleep.write_text("#!/bin/bash\nexec /bin/sleep 0.1\n")
    for tool in (ldapsearch, sleep):
        tool.chmod(0o700)

    def run(**bindings):
        values = {
            "IMAGE_TYPE": "dc-prebaked",
            "EXPECTED_DOMAIN": "example.test",
            "SSH_PORT": "22",
            "LDAP_PORT": str(_free_ldap_port()),
            "ROOTDSE": "dn:\ndefaultNamingContext: DC=example,DC=test",
            **bindings,
        }
        return run_workflow_steps(*REBOOT_RECHECK, **values)

    return run


def test_validation_resets_the_candidate_then_probes_it_again(reboot_recheck):
    result, commands, _ = reboot_recheck()
    assert result.returncode == 0, result.stdout + result.stderr
    names = [" ".join(command[:2]) if command[0] == "compute" else command[0] for command in commands]
    reset = names.index("compute instances")
    assert commands[reset][:3] == ["compute", "instances", "reset"]
    assert commands[reset][3] == "example-validator"
    tunnel = names.index("compute start-iap-tunnel")
    assert commands[tunnel][2] == "example-validator"
    assert reset < tunnel < names.index("ldapsearch")


def test_validation_fails_when_the_candidate_fails_after_reset(reboot_recheck):
    result, commands, _ = reboot_recheck(ROOTDSE="dn:\ndefaultNamingContext: DC=other,DC=test")
    assert result.returncode != 0
    assert _calls(commands, "compute", "instances", "reset")
    assert [command for command in commands if command[0] == "ldapsearch"]


def test_validation_fails_when_the_reset_fails(reboot_recheck):
    result, commands, _ = reboot_recheck(RESET_FAILS="1")
    assert result.returncode != 0
    assert not _calls(commands, "compute", "start-iap-tunnel")
