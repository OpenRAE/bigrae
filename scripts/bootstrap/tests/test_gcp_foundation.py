"""Fresh foundation ordering and fail-closed target binding."""

import json
import os
import re
import subprocess
import tempfile
from pathlib import Path

import pytest

from bootstrap_core import get_repo_root, set_assume_yes
from gcp_foundation import IMAGE_PROTECTED_REFS, bootstrap_gcp_foundation, expected_trust


def _validate(ref, workflow_ref=None):
    return {
        "validate": [
            {
                "environment": "gcp-image-validate",
                "ref": ref,
                "workflow_ref": workflow_ref or f"example/bigrae/.github/workflows/packer-gcp.yml@{ref}",
                "reusable_workflow_ref": "",
            }
        ]
    }


def _write_inputs(path, purpose_contexts):
    path.write_text(
        json.dumps(
            {
                "project_id": "example-project",
                "project_number": "123",
                "environment": "example",
                "name_prefix": "shifter-example",
                "github_org": "example",
                "github_repo": "bigrae",
                "github_repository_id": "456",
                "github_owner_id": "789",
                "purpose_contexts": purpose_contexts,
                "terraform_state_bucket_name": "example-project-state",
                "release_evidence_bucket_name": "example-project-release-evidence",
                "image_export_qualification_build_id": "00000000-0000-4000-8000-000000000001",
            }
        )
    )
    return path


@pytest.fixture
def inputs(tmp_path):
    return _write_inputs(tmp_path / "foundation.json", _validate("refs/heads/dev"))


def _plan_document(inputs_path, *, extra_binding=False):
    """Return a saved-plan document that grants exactly the trust that the inputs authorize."""
    expected = expected_trust(json.loads(Path(inputs_path).read_text()))
    principal = (
        f"principal://iam.googleapis.com/projects/{expected['project_number']}/locations/global/"
        f"workloadIdentityPools/{expected['name_prefix']}-github/subject/"
    )
    accounts = expected["service_accounts"]
    build = accounts.get("build")
    resources = [
        (
            "google_service_account_iam_member",
            {"service_account_id": build, "role": role, "member": "serviceAccount:" + build.rsplit("/", 1)[-1]},
        )
        for role in ("roles/iam.serviceAccountUser", "roles/iam.serviceAccountTokenCreator")
        if build
    ]
    if build:
        resources.append(
            (
                "google_service_account_iam_member",
                {
                    "service_account_id": accounts["builder_vm"],
                    "role": "roles/iam.serviceAccountUser",
                    "member": "serviceAccount:" + build.rsplit("/", 1)[-1],
                },
            )
        )
    if any(expected["purpose_subjects"].values()):
        resources.append(
            (
                "google_iam_workload_identity_pool_provider",
                {
                    "project": expected["project_id"],
                    "workload_identity_pool_id": expected["name_prefix"] + "-github",
                    "workload_identity_pool_provider_id": "github",
                    "attribute_condition": expected["attribute_condition"],
                    "attribute_mapping": {"google.subject": "assertion.sub"},
                    "oidc": [{"issuer_uri": "https://token.actions.githubusercontent.com", "allowed_audiences": []}],
                },
            )
        )
    for purpose, subjects in expected["purpose_subjects"].items():
        resources += [
            (
                "google_service_account_iam_member",
                {
                    "service_account_id": accounts[purpose],
                    "role": "roles/iam.workloadIdentityUser",
                    "member": principal + subject,
                },
            )
            for subject in subjects
        ]
    for purpose, members in expected["impersonation"].items():
        resources += [
            (
                "google_service_account_iam_member",
                {
                    "service_account_id": accounts[purpose],
                    "role": "roles/iam.serviceAccountTokenCreator",
                    "member": member,
                },
            )
            for member in members
        ]
    if extra_binding:
        target_account = build or next(iter(accounts.values()))
        resources.append(
            (
                "google_service_account_iam_member",
                {
                    "service_account_id": target_account,
                    "role": "roles/iam.workloadIdentityUser",
                    "member": principal + "repo:another/repo:environment:x",
                },
            )
        )
    return json.dumps(
        {
            "resource_changes": [
                {
                    "address": f"module.cicd_oidc_identity.{kind}.r{index}",
                    "type": kind,
                    "change": {"actions": ["create"], "after": after, "after_unknown": {}},
                }
                for index, (kind, after) in enumerate(resources)
            ]
        }
    )


_EVIDENCE_KEY = (
    "projects/example-project/locations/us-central1/keyRings/shifter-example-foundation-gcs/cryptoKeys/release-evidence"
)
_CMEK_BUCKETS = {"example-project-release-evidence": _EVIDENCE_KEY}


def _default_outputs(project_id: str) -> dict:
    return {
        "storage_cmek_buckets": _CMEK_BUCKETS,
        "workload_identity_provider": (
            "projects/123/locations/global/workloadIdentityPools/shifter-example-github/providers/github"
        ),
        "packer_build_service_account_email": f"shifterexample-packer@{project_id}.iam.gserviceaccount.com",
        "packer_builder_vm_service_account_email": f"shifterexample-builder@{project_id}.iam.gserviceaccount.com",
        "packer_validate_service_account_email": f"shifterexample-validate@{project_id}.iam.gserviceaccount.com",
        "image_build_network_name": "shifter-example-image-build",
        "image_build_subnetwork_name": "shifter-example-image-build",
        "image_build_network_id": "1234567890123456789",
        "image_export_bucket_name": f"{project_id}-shifter-example-image-export",
    }


class FoundationProcess:
    """Simulate gcloud, terraform, and gh for one foundation bootstrap."""

    def __init__(
        self, inputs_path, *, outputs=None, extra_binding=False, bucket_exists=False, federation=None, applies=None
    ):
        self.inputs_path = inputs_path
        parsed = json.loads(Path(inputs_path).read_text()) if Path(inputs_path).exists() else {}
        self.project_id = str(parsed.get("project_id") or "example-builds")
        self.outputs = {**_default_outputs(self.project_id), **(outputs or {})}
        self.extra_binding = extra_binding
        self.bucket_exists = bucket_exists
        # The state of each federation resource ("pools", "providers"); a missing key means absent.
        self.federation = federation or {}
        # The results of the apply calls in order; every later apply succeeds.
        self.applies = list(applies or [])
        self.calls = []
        self.stdin = {}
        self.envs = []
        self.image_subnet_overrides = {}
        self.worker_external_ip_policy = "DENY"
        self.worker_export_log = (
            "[CreateInstances] Falling back to no-external-ip mode for creating instance "
            "because external IP is denied by organization policy."
        )

    def _export_qualification(self, argv):
        if argv[:3] == ["gcloud", "builds", "describe"]:
            service_account = self.outputs["packer_build_service_account_email"]
            build = {
                "id": argv[3],
                "status": "SUCCESS",
                "startTime": "2026-01-02T10:00:00Z",
                "serviceAccount": f"projects/{self.project_id}/serviceAccounts/{service_account}",
                "steps": [
                    {
                        "name": "gcr.io/compute-image-import/gce_vm_image_export:release",
                        "args": [
                            f"-compute_service_account={service_account}",
                            f"-network={self.outputs['image_build_network_name']}",
                            f"-subnet={self.outputs['image_build_subnetwork_name']}",
                            f"-destination_uri=gs://{self.outputs['image_export_bucket_name']}/qualification/probe.tar.gz",
                        ],
                    }
                ],
            }
            return subprocess.CompletedProcess(argv, 0, json.dumps(build))
        if argv[:3] == ["gcloud", "builds", "log"]:
            return subprocess.CompletedProcess(argv, 0, self.worker_export_log)
        if argv[:4] == ["gcloud", "storage", "objects", "describe"]:
            obj = {"bucket": self.outputs["image_export_bucket_name"], "size": "1234"}
            return subprocess.CompletedProcess(argv, 0, json.dumps(obj))

    def __call__(self, argv, **kwargs):
        self.calls.append(argv)
        self.envs.append(dict(kwargs.get("env") or os.environ))
        if kwargs.get("input") is not None:
            self.stdin[tuple(argv)] = kwargs["input"]
        if argv[:3] == ["gcloud", "projects", "describe"]:
            return subprocess.CompletedProcess(argv, 0, "123\n")
        if argv[:4] == ["gcloud", "compute", "networks", "describe"]:
            network = {
                "id": self.outputs["image_build_network_id"],
                "name": self.outputs["image_build_network_name"],
                "selfLink": f"projects/{self.project_id}/global/networks/{self.outputs['image_build_network_name']}",
                "autoCreateSubnetworks": False,
                "creationTimestamp": "2026-01-01T10:00:00Z",
            }
            return subprocess.CompletedProcess(argv, 0, json.dumps(network))
        if argv[:5] == ["gcloud", "compute", "networks", "subnets", "describe"]:
            subnet_name = self.outputs["image_build_subnetwork_name"]
            subnet = {
                "name": subnet_name,
                "selfLink": f"projects/{self.project_id}/regions/us-central1/subnetworks/{subnet_name}",
                "network": f"projects/{self.project_id}/global/networks/{self.outputs['image_build_network_name']}",
                "region": f"projects/{self.project_id}/regions/us-central1",
                "ipCidrRange": "10.201.0.0/24",
                "privateIpGoogleAccess": True,
                "creationTimestamp": "2026-01-01T10:00:00Z",
                "stackType": "IPV4_ONLY",
                **self.image_subnet_overrides,
            }
            return subprocess.CompletedProcess(argv, 0, json.dumps(subnet))
        if argv[:4] == ["gcloud", "resource-manager", "org-policies", "describe"]:
            policy = {"constraint": argv[4], "listPolicy": {"allValues": self.worker_external_ip_policy}}
            return subprocess.CompletedProcess(argv, 0, json.dumps(policy))
        if argv[:2] == ["gcloud", "builds"] or argv[:4] == ["gcloud", "storage", "objects", "describe"]:
            return self._export_qualification(argv)
        if argv[:2] == ["gh", "api"] and argv[2].startswith("repos/") and "/environments/" not in argv[2]:
            return subprocess.CompletedProcess(argv, 0, '{"id":456,"owner":{"id":789}}')
        if argv[:4] == ["gcloud", "storage", "buckets", "describe"] and "--raw" in argv:
            # The object migration reads the bucket default key that the apply set (#2564).
            bucket = argv[4].removeprefix("gs://")
            metadata = {"encryption": {"defaultKmsKeyName": self.outputs["storage_cmek_buckets"][bucket]}}
            return subprocess.CompletedProcess(argv, 0, json.dumps(metadata))
        if argv[:4] == ["gcloud", "storage", "objects", "list"]:
            return subprocess.CompletedProcess(argv, 0, "[]")
        if argv[:4] == ["gcloud", "storage", "buckets", "describe"]:
            return subprocess.CompletedProcess(argv, 0 if self.bucket_exists else 1, "")
        if argv[0] == "terraform" and argv[2:4] == ["show", "-json"]:
            return subprocess.CompletedProcess(
                argv, 0, _plan_document(self.inputs_path, extra_binding=self.extra_binding)
            )
        if argv[:3] == ["gcloud", "iam", "workload-identity-pools"] and "describe" in argv:
            kind = "providers" if argv[3] == "providers" else "pools"
            return subprocess.CompletedProcess(argv, 0 if kind in self.federation else 1, self.federation.get(kind, ""))
        if argv[0] == "terraform" and argv[2] == "apply" and self.applies:
            return self.applies.pop(0)
        if argv[0] == "terraform" and argv[2:4] == ["output", "-json"]:
            return subprocess.CompletedProcess(argv, 0, json.dumps({k: {"value": v} for k, v in self.outputs.items()}))
        return subprocess.CompletedProcess(argv, 0, "")

    def terraform(self, verb):
        return [i for i, call in enumerate(self.calls) if call[0] == "terraform" and call[2] == verb]


def test_new_foundation_creates_backend_and_checks_the_saved_plan_before_apply(inputs, monkeypatch):
    process = FoundationProcess(inputs)
    monkeypatch.setenv("GOOGLE_CLOUD_QUOTA_PROJECT", "stale-project")
    monkeypatch.setattr(subprocess, "run", process)
    set_assume_yes(True)
    try:
        bootstrap_gcp_foundation(str(inputs))
    finally:
        set_assume_yes(False)
    calls = process.calls
    create = next(i for i, c in enumerate(calls) if c[:4] == ["gcloud", "storage", "buckets", "create"])
    (init,), (plan_index,), (show,), (apply,) = (process.terraform(verb) for verb in ("init", "plan", "show", "apply"))
    assert create < init < plan_index < show < apply
    assert calls[plan_index][2:4] == ["plan", "-input=false"]
    assert calls[plan_index][4].startswith("-var-file=") and calls[plan_index][4].endswith("/foundation.tfvars.json")
    plan = calls[plan_index][-1].removeprefix("-out=")
    assert plan.startswith(tempfile.gettempdir())
    assert calls[show][2:] == ["show", "-json", plan]
    assert calls[apply][2:] == ["apply", "-input=false", plan]
    # Cloud KMS is on before the first key operation (#2564).
    services = next(c for c in calls if c[:3] == ["gcloud", "services", "enable"])
    assert services.count("cloudkms.googleapis.com") == 1 and calls.index(services) < init
    # After the apply, each foundation bucket moves its live objects to its key (#2564).
    migrated = [
        i for i, c in enumerate(calls) if c[:4] == ["gcloud", "storage", "buckets", "describe"] and "--raw" in c
    ]
    assert [calls[i][4] for i in migrated] == ["gs://example-project-release-evidence"] and min(migrated) > apply
    assert any(
        c[:5] == ["gcloud", "storage", "objects", "list", "gs://example-project-release-evidence/**"] for c in calls
    )
    # Federated image foundations write their image GitHub Environment secrets on stdin.
    assert any(call[:2] == ["gh", "secret"] for call in calls)
    # Every child uses the foundation project as its quota project (#2584).
    assert {env.get("GOOGLE_CLOUD_QUOTA_PROJECT") for env in process.envs if "GOOGLE_CLOUD_QUOTA_PROJECT" in env} == {
        "example-project"
    }
    assert os.environ["GOOGLE_CLOUD_QUOTA_PROJECT"] == "stale-project"
    # Terraform keeps its backend configuration in a private data directory (#2586).
    data_dirs = {
        env.get("TF_DATA_DIR") for env, call in zip(process.envs, calls, strict=True) if call[0] == "terraform"
    }
    (data_dir,) = data_dirs
    assert data_dir.startswith(tempfile.gettempdir()) and data_dir == str(Path(plan).parent / "terraform-data")


def _bootstrap(inputs, process, monkeypatch):
    monkeypatch.setattr(subprocess, "run", process)
    monkeypatch.setattr("gcp_foundation.time.sleep", lambda seconds: None)
    set_assume_yes(True)
    try:
        bootstrap_gcp_foundation(str(inputs))
    finally:
        set_assume_yes(False)


def test_a_soft_deleted_pool_is_restored_and_imported_before_the_plan(inputs, monkeypatch):
    process = FoundationProcess(inputs, federation={"pools": "DELETED\n", "providers": "DELETED\n"})
    _bootstrap(inputs, process, monkeypatch)
    calls = process.calls
    pool = "projects/example-project/locations/global/workloadIdentityPools/shifter-example-github"
    undeletes = [
        i
        for i, call in enumerate(calls)
        if call[:3] == ["gcloud", "iam", "workload-identity-pools"] and "undelete" in call
    ]
    imports = process.terraform("import")
    (plan_index,) = process.terraform("plan")
    assert len(undeletes) == 2 and len(imports) == 2
    # Each resource is restored before its import, and both before the plan.
    assert undeletes[0] < imports[0] < undeletes[1] < imports[1] < plan_index
    assert [calls[i][-2:] for i in imports] == [
        ["module.cicd_oidc_identity.google_iam_workload_identity_pool.github[0]", pool],
        ["module.cicd_oidc_identity.google_iam_workload_identity_pool_provider.github[0]", f"{pool}/providers/github"],
    ]
    assert any(arg.startswith("-var-file=") and arg.endswith("/foundation.tfvars.json") for arg in calls[imports[0]])
    # An absent pool needs no restore: a new foundation goes straight to the plan.
    fresh = FoundationProcess(inputs)
    _bootstrap(inputs, fresh, monkeypatch)
    assert not fresh.terraform("import")
    assert not any("undelete" in call for call in fresh.calls)


def test_an_iam_propagation_error_plans_and_applies_again(inputs, monkeypatch):
    unknown = subprocess.CompletedProcess(
        [], 1, "", "Error 400: Service account x@example-project.iam.gserviceaccount.com does not exist., invalid"
    )
    process = FoundationProcess(inputs, applies=[unknown])
    _bootstrap(inputs, process, monkeypatch)
    # Each attempt applies a new saved plan that passed the trust check.
    assert len(process.terraform("plan")) == len(process.terraform("show")) == len(process.terraform("apply")) == 2
    failed = FoundationProcess(inputs, applies=[subprocess.CompletedProcess([], 1, "", "Error 409: already exists")])
    with pytest.raises(SystemExit):
        _bootstrap(inputs, failed, monkeypatch)
    assert len(failed.terraform("apply")) == 1


def test_a_saved_plan_with_unauthorized_trust_stops_before_apply(inputs, monkeypatch):
    process = FoundationProcess(inputs, extra_binding=True)
    monkeypatch.setattr(subprocess, "run", process)
    set_assume_yes(True)
    try:
        with pytest.raises(ValueError, match="differs from the authorized trust"):
            bootstrap_gcp_foundation(str(inputs))
    finally:
        set_assume_yes(False)
    assert process.terraform("show") and not process.terraform("apply")


def test_an_iam_propagation_error_replans_and_applies_again(inputs, monkeypatch):
    # A new Storage service agent grant can take time to reach the bucket update (#2564).
    denied = subprocess.CompletedProcess(
        [],
        1,
        "",
        "Error 403: Permission denied on Cloud KMS key. Please ensure that your Cloud Storage "
        "service account has been authorized to use this key.",
    )
    process = FoundationProcess(inputs, applies=[denied])
    monkeypatch.setattr(subprocess, "run", process)
    monkeypatch.setattr("gcp_foundation.time.sleep", lambda seconds: None)
    set_assume_yes(True)
    try:
        bootstrap_gcp_foundation(str(inputs))
    finally:
        set_assume_yes(False)
    plans, shows, applies = (process.terraform(verb) for verb in ("plan", "show", "apply"))
    # Every apply uses a fresh saved plan that passed the trust check.
    assert len(applies) == 2 and plans[1] < shows[1] < applies[1] and applies[0] < plans[1]


def test_a_real_apply_failure_stops_without_a_retry_or_migration(inputs, monkeypatch):
    process = FoundationProcess(
        inputs, applies=[subprocess.CompletedProcess([], 1, "", "Error: Invalid value for variable")]
    )
    monkeypatch.setattr(subprocess, "run", process)
    monkeypatch.setattr("gcp_foundation.time.sleep", lambda seconds: pytest.fail("retried a real failure"))
    set_assume_yes(True)
    try:
        with pytest.raises(SystemExit):
            bootstrap_gcp_foundation(str(inputs))
    finally:
        set_assume_yes(False)
    assert len(process.terraform("apply")) == 1
    assert not any(c[:4] == ["gcloud", "storage", "objects", "list"] for c in process.calls)


def test_a_foundation_without_the_bucket_key_output_fails_closed(inputs, monkeypatch):
    process = FoundationProcess(inputs, outputs={"storage_cmek_buckets": None})
    monkeypatch.setattr(subprocess, "run", process)
    set_assume_yes(True)
    try:
        with pytest.raises(RuntimeError, match="storage_cmek_buckets"):
            bootstrap_gcp_foundation(str(inputs))
    finally:
        set_assume_yes(False)


def _builder_inputs(path):
    example = json.loads((get_repo_root() / "scripts/bootstrap/gcp-image-builder.example.tfvars.json").read_text())
    path.write_text(
        json.dumps(
            {
                **example,
                "project_number": "123",
                "github_repository_id": "456",
                "github_owner_id": "789",
                "image_export_qualification_build_id": "00000000-0000-4000-8000-000000000001",
            }
        )
    )
    return path


_BUILDER_OUTPUTS = {
    "workload_identity_provider": (
        "projects/123/locations/global/workloadIdentityPools/shifter-images-github/providers/github"
    ),
    "packer_build_service_account_email": "shifterimages-packer@example-builds.iam.gserviceaccount.com",
    "packer_builder_vm_service_account_email": "shifterimages-builder@example-builds.iam.gserviceaccount.com",
    "packer_validate_service_account_email": "shifterimages-validate@example-builds.iam.gserviceaccount.com",
    "image_build_network_name": "shifter-images-image-build",
    "image_build_subnetwork_name": "shifter-images-image-build",
    "image_build_network_id": "1234567890123456789",
    "image_export_bucket_name": "example-builds-shifter-images-image-export",
}


def test_builder_foundation_writes_the_image_environments_with_secrets_on_stdin(tmp_path, monkeypatch):
    inputs = _builder_inputs(tmp_path / "builder.json")
    process = FoundationProcess(inputs, outputs=_BUILDER_OUTPUTS)
    monkeypatch.setattr(subprocess, "run", process)
    set_assume_yes(True)
    try:
        bootstrap_gcp_foundation(str(inputs))
    finally:
        set_assume_yes(False)
    calls = process.calls
    apply = process.terraform("apply")[0]
    environment_calls = [i for i, call in enumerate(calls) if call[0] == "gh" and "/environments/" in " ".join(call)]
    assert environment_calls and min(environment_calls) > apply
    for environment in ("gcp-image-build", "gcp-image-validate"):
        api = f"repos/{{owner}}/{{repo}}/environments/{environment}"
        assert [
            "gh",
            "api",
            "--method",
            "PUT",
            api,
            "-F",
            "deployment_branch_policy[protected_branches]=false",
            "-F",
            "deployment_branch_policy[custom_branch_policies]=true",
        ] in calls
        branches = [
            call[-3].removeprefix("name=")
            for call in calls
            if call[:5] == ["gh", "api", "--method", "POST", f"{api}/deployment-branch-policies"]
        ]
        assert branches == ["dev", "main"]
    secrets = {
        (call[3], call[5]): value for call, value in ((list(argv), value) for argv, value in process.stdin.items())
    }
    assert (
        secrets[("GCP_PACKER_BUILD_SERVICE_ACCOUNT", "gcp-image-build")]
        == _BUILDER_OUTPUTS["packer_build_service_account_email"]
    )
    assert (
        secrets[("GCP_PACKER_BUILDER_VM_SERVICE_ACCOUNT", "gcp-image-build")]
        == _BUILDER_OUTPUTS["packer_builder_vm_service_account_email"]
    )
    assert ("GCP_PACKER_BUILDER_VM_SERVICE_ACCOUNT", "gcp-image-validate") not in secrets
    assert (
        secrets[("GCP_PACKER_VALIDATE_SERVICE_ACCOUNT", "gcp-image-validate")]
        == _BUILDER_OUTPUTS["packer_validate_service_account_email"]
    )
    assert secrets[("GCP_PROJECT_ID", "gcp-image-build")] == "example-builds"
    gh_environments = [env for call, env in zip(calls, process.envs, strict=True) if call[0] == "gh"]
    assert gh_environments and all(env["GH_REPO"] == "example-org/example-repo" for env in gh_environments)
    # No identity secret reaches the argv of a gh command.
    gh_tokens = [token for call in calls if call[0] == "gh" for token in call]
    assert not any("example-org/example-repo" in token for token in gh_tokens)
    for name in (
        "workload_identity_provider",
        "packer_build_service_account_email",
        "packer_validate_service_account_email",
    ):
        assert not any(_BUILDER_OUTPUTS[name] in token for token in gh_tokens)
    variables = {(call[3], call[5]): call[-1] for call in calls if call[:3] == ["gh", "variable", "set"]}
    assert variables[("GCP_GCE_BASE_IMAGE_BUCKET", "gcp-image-build")] == _BUILDER_OUTPUTS["image_export_bucket_name"]
    assert variables[("GCP_PACKER_SUBNETWORK", "gcp-image-validate")] == _BUILDER_OUTPUTS["image_build_subnetwork_name"]
    assert ("GCP_GCE_BASE_IMAGE_BUCKET", "gcp-image-validate") not in variables


def test_builder_foundation_without_image_outputs_fails_before_writing_secrets(tmp_path, monkeypatch):
    inputs = _builder_inputs(tmp_path / "builder.json")
    outputs = {**_BUILDER_OUTPUTS, "image_export_bucket_name": ""}
    process = FoundationProcess(inputs, outputs=outputs)
    monkeypatch.setattr(subprocess, "run", process)
    set_assume_yes(True)
    try:
        with pytest.raises(ValueError, match="enable_image_export_storage"):
            bootstrap_gcp_foundation(str(inputs))
    finally:
        set_assume_yes(False)
    assert not any(call[:2] == ["gh", "secret"] for call in process.calls)


@pytest.mark.parametrize("network_id", ["", "not-an-id", "0"])
def test_image_environment_rejects_an_invalid_network_id_before_writing(network_id, tmp_path, monkeypatch):
    from gcp_foundation import publish_image_environments

    inputs = _builder_inputs(tmp_path / "builder.json")
    outputs = {**_BUILDER_OUTPUTS, "image_build_network_id": network_id}
    process = FoundationProcess(inputs, outputs=outputs)
    monkeypatch.setattr(subprocess, "run", process)

    with pytest.raises(ValueError, match=r"(?i)network"):
        publish_image_environments(json.loads(inputs.read_text()), outputs, dry_run=False)
    assert not any(call[0] == "gh" for call in process.calls)


def test_builder_foundation_publishes_the_verified_network_id_for_both_purposes(tmp_path, monkeypatch):
    inputs = _builder_inputs(tmp_path / "builder.json")
    process = FoundationProcess(inputs, outputs=_BUILDER_OUTPUTS)
    monkeypatch.setattr(subprocess, "run", process)
    set_assume_yes(True)
    try:
        bootstrap_gcp_foundation(str(inputs))
    finally:
        set_assume_yes(False)

    writes = {
        call[5]: (index, call[-1])
        for index, call in enumerate(process.calls)
        if call[:4] == ["gh", "variable", "set", "GCP_PACKER_NETWORK_ID"]
    }
    assert {environment: value for environment, (_, value) in writes.items()} == {
        "gcp-image-build": _BUILDER_OUTPUTS["image_build_network_id"],
        "gcp-image-validate": _BUILDER_OUTPUTS["image_build_network_id"],
    }
    subnet_reads = [
        index
        for index, call in enumerate(process.calls)
        if call[:5] == ["gcloud", "compute", "networks", "subnets", "describe"]
    ]
    assert any(
        process.terraform("apply")[-1] < read < min(index for index, _ in writes.values()) for read in subnet_reads
    )


@pytest.mark.parametrize("reason", ["missing-build", "public-worker-log", "replaced-subnet"])
def test_foundation_requires_live_export_qualification_before_environment_writes(reason, tmp_path, monkeypatch):
    from gcp_foundation import publish_image_environments

    path = _builder_inputs(tmp_path / "builder.json")
    inputs = json.loads(path.read_text())
    process = FoundationProcess(path, outputs=_BUILDER_OUTPUTS)
    if reason == "missing-build":
        inputs.pop("image_export_qualification_build_id")
    if reason == "public-worker-log":
        process.worker_export_log = "Finished export."
    if reason == "replaced-subnet":
        process.image_subnet_overrides["creationTimestamp"] = "2026-01-03T10:00:00Z"
    monkeypatch.setattr(subprocess, "run", process)

    with pytest.raises(ValueError, match=r"qualification|private export build"):
        publish_image_environments(inputs, _BUILDER_OUTPUTS, dry_run=False)
    assert not any(call[0] == "gh" for call in process.calls)


def test_foundation_uses_recorded_qualification_build_location(tmp_path, monkeypatch):
    from gcp_foundation import publish_image_environments

    path = _builder_inputs(tmp_path / "builder.json")
    inputs = {**json.loads(path.read_text()), "image_export_qualification_location": "global"}
    process = FoundationProcess(path, outputs=_BUILDER_OUTPUTS)
    monkeypatch.setattr(subprocess, "run", process)

    publish_image_environments(inputs, _BUILDER_OUTPUTS, dry_run=False)

    reads = [argv for argv in process.calls if argv[:2] == ["gcloud", "builds"]]
    assert [argv[2] for argv in reads] == ["describe", "log"]
    assert all("--region=global" in argv for argv in reads)
    binding = next(
        argv for argv in process.calls if argv[:4] == ["gh", "variable", "set", "GCP_PACKER_EXPORT_QUALIFICATION"]
    )
    assert binding[5] == "gcp-image-build"
    assert re.fullmatch(r"[a-f0-9]{64}", binding[-1])


def test_foundation_rejects_external_export_worker_before_environment_writes(tmp_path, monkeypatch):
    from gcp_foundation import publish_image_environments

    inputs = _builder_inputs(tmp_path / "builder.json")
    process = FoundationProcess(inputs, outputs=_BUILDER_OUTPUTS)
    process.worker_external_ip_policy = "ALLOW"
    monkeypatch.setattr(subprocess, "run", process)

    with pytest.raises(ValueError, match="external IPv4"):
        publish_image_environments(json.loads(inputs.read_text()), _BUILDER_OUTPUTS, dry_run=False)
    assert not any(call[0] == "gh" for call in process.calls)


def test_builder_foundation_requires_private_google_access_before_environment_writes(tmp_path, monkeypatch):
    inputs = _builder_inputs(tmp_path / "builder.json")
    process = FoundationProcess(inputs, outputs=_BUILDER_OUTPUTS)
    process.image_subnet_overrides["privateIpGoogleAccess"] = False
    monkeypatch.setattr(subprocess, "run", process)
    set_assume_yes(True)
    try:
        with pytest.raises(ValueError, match=r"(?i)subnet|private google access|placement"):
            bootstrap_gcp_foundation(str(inputs))
    finally:
        set_assume_yes(False)
    assert not any(
        call[0] == "gh" and (call[1] in {"secret", "variable"} or "/environments/" in " ".join(call))
        for call in process.calls
    )


@pytest.mark.parametrize(
    ("change", "message"),
    [
        (
            lambda data: data.update({"release_evidence_bucket_name": "example-builds-evidence"}),
            "release_evidence_bucket_name must be",
        ),
        (lambda data: data["purpose_contexts"]["build"][0].update({"ref": "refs/heads/feature"}), "must bind"),
        (
            lambda data: data["purpose_contexts"]["validate"][0].update({"environment": "gcp-validate-dev"}),
            "'gcp-image-validate' GitHub Environment",
        ),
        (
            lambda data: data["purpose_contexts"]["validate"][0].update(
                {"workflow_ref": "example-org/example-repo/.github/workflows/packer-gcp-validate.yml@refs/heads/dev"}
            ),
            "must name the workflow",
        ),
    ],
)
def test_builder_inputs_fail_before_commands(change, message, tmp_path, monkeypatch):
    inputs = _builder_inputs(tmp_path / "builder.json")
    data = json.loads(inputs.read_text())
    change(data)
    inputs.write_text(json.dumps(data))
    monkeypatch.setattr(subprocess, "run", lambda *args, **kwargs: pytest.fail("ran a command"))
    with pytest.raises(ValueError, match=message):
        bootstrap_gcp_foundation(str(inputs))


def test_duplicate_input_keys_fail_before_commands(tmp_path, monkeypatch):
    path = tmp_path / "foundation.json"
    path.write_text('{"project_id": "a", "project_id": "b"}')
    monkeypatch.setattr(subprocess, "run", lambda *args, **kwargs: pytest.fail("ran a command"))
    with pytest.raises(ValueError, match="repeat the key"):
        bootstrap_gcp_foundation(str(path))


def test_wrong_project_number_stops_before_mutation(inputs, monkeypatch):
    calls = []

    def run(argv, **kwargs):
        calls.append(argv)
        return subprocess.CompletedProcess(argv, 0, "999\n")

    monkeypatch.setattr(subprocess, "run", run)
    with pytest.raises(ValueError, match="project number"):
        bootstrap_gcp_foundation(str(inputs))
    assert len(calls) == 1


def test_incomplete_inputs_fail_before_commands(tmp_path, monkeypatch):
    path = tmp_path / "incomplete.json"
    path.write_text("{}")
    calls = []
    monkeypatch.setattr(subprocess, "run", lambda *args, **kwargs: calls.append(args))
    with pytest.raises(ValueError, match="Missing foundation inputs"):
        bootstrap_gcp_foundation(str(path))
    assert calls == []


@pytest.mark.parametrize("ref", IMAGE_PROTECTED_REFS)
def test_dry_run_executes_no_commands(ref, tmp_path, monkeypatch):
    calls = []
    monkeypatch.setattr(subprocess, "run", lambda *args, **kwargs: calls.append(args))
    bootstrap_gcp_foundation(str(_write_inputs(tmp_path / "foundation.json", _validate(ref))), dry_run=True)
    assert calls == []


@pytest.mark.parametrize("purpose", ["deploy", "release_scan", "destroy", "promote", "release"])
def test_retired_federated_purposes_fail_before_commands(purpose, tmp_path, monkeypatch):
    calls = []
    monkeypatch.setattr(subprocess, "run", lambda *args, **kwargs: calls.append(args))
    purpose_contexts = {
        purpose: [
            {
                "environment": f"example-{purpose}",
                "ref": "refs/heads/main",
                "workflow_ref": "example/bigrae/.github/workflows/deploy.yml@refs/heads/main",
                "reusable_workflow_ref": "",
            }
        ]
    }
    with pytest.raises(ValueError, match="supports only image purposes"):
        bootstrap_gcp_foundation(str(_write_inputs(tmp_path / "foundation.json", purpose_contexts)))
    assert calls == []


def test_image_protected_refs_match_the_terraform_contract():
    root = get_repo_root()
    allowed = "contains([" + ", ".join(f'"{ref}"' for ref in IMAGE_PROTECTED_REFS) + "], context.ref)"
    for inventory in (
        "platform/terraform/gcp/global/cicd-oidc/inventory.tf",
        "platform/terraform/gcp/modules/cicd-oidc-identity/inventory.tf",
    ):
        assert allowed in (root / inventory).read_text()


def _github_less_inputs(path, **overrides):
    example_path = get_repo_root() / "scripts/bootstrap/gcp-foundation.github-less.example.tfvars.json"
    example = json.loads(example_path.read_text())
    path.write_text(json.dumps({**example, "project_number": "123", **overrides}))
    return path


def test_github_less_foundation_uses_no_github_and_disables_federation(tmp_path, monkeypatch):
    """ADR-070: no gh call, no repository IDs, and explicit empty federation inputs."""
    inputs = _github_less_inputs(tmp_path / "foundation.json")
    federation = {}
    process = FoundationProcess(inputs, bucket_exists=True)

    def run(argv, **kwargs):
        if argv[0] == "terraform" and argv[2] == "plan":
            override = next(a for a in argv if a.startswith("-var-file=") and a.endswith("github-less.tfvars.json"))
            with open(override.removeprefix("-var-file="), encoding="utf-8") as handle:
                federation.update(json.load(handle))
        return process(argv, **kwargs)

    calls = process.calls
    monkeypatch.setattr(subprocess, "run", run)
    set_assume_yes(True)
    try:
        bootstrap_gcp_foundation(str(inputs))
    finally:
        set_assume_yes(False)
    assert not any(call[0] == "gh" for call in calls)
    assert federation == {"purpose_contexts": {}, "github_repository_id": "", "github_owner_id": ""}
    plan = next(call for call in calls if call[0] == "terraform" and call[2] == "plan")
    assert plan[4] == f"-var-file={inputs}"
    assert not any(call[:4] == ["gcloud", "storage", "buckets", "create"] for call in calls)


@pytest.mark.parametrize(
    ("overrides", "message"),
    [
        ({"github_repository_id": "456"}, "takes no GitHub inputs; remove github_repository_id"),
        ({"github_org": "example"}, "takes no GitHub inputs; remove github_org"),
        ({"impersonation_principals": {"deploy": ["user:a@example.com"]}}, "release_scan"),
        (
            {"impersonation_principals": {"deploy": [], "release_scan": ["user:a@x.com"], "destroy": ["user:a@x.com"]}},
            "deploy",
        ),
        (
            {"deployment_config_bucket_name": "--billing-project=other"},
            "deployment_config_bucket_name is not a valid GCP name",
        ),
        (
            {"terraform_state_bucket_name": "example-project-other-state"},
            "terraform_state_bucket_name must be 'example-project-terraform-state'",
        ),
        (
            {"release_evidence_bucket_name": "example-project-evidence"},
            "release_evidence_bucket_name must be 'example-project-release-evidence'",
        ),
    ],
)
def test_github_less_inputs_fail_before_commands(overrides, message, tmp_path, monkeypatch):
    inputs = _github_less_inputs(tmp_path / "foundation.json", **overrides)
    calls = []
    monkeypatch.setattr(subprocess, "run", lambda *args, **kwargs: calls.append(args))
    with pytest.raises(ValueError, match=message):
        bootstrap_gcp_foundation(str(inputs))
    assert calls == []


def test_github_less_requires_the_config_bucket(tmp_path, monkeypatch):
    inputs = _github_less_inputs(tmp_path / "foundation.json")
    data = json.loads(inputs.read_text())
    data.pop("deployment_config_bucket_name")
    inputs.write_text(json.dumps(data))
    monkeypatch.setattr(subprocess, "run", lambda *args, **kwargs: pytest.fail("ran a command"))
    with pytest.raises(ValueError, match="Missing foundation inputs: deployment_config_bucket_name"):
        bootstrap_gcp_foundation(str(inputs))


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("project_id", "--impersonate-service-account=attacker@example.iam.gserviceaccount.com"),
        ("project_id", "Example-Project"),
        ("terraform_state_bucket_name", "--billing-project=other"),
        ("terraform_state_bucket_name", "example/state"),
        ("region", "--flags-file=/tmp/flags.yaml"),
        ("region", 7),
    ],
)
def test_invalid_gcp_name_fails_before_commands(field, value, tmp_path, monkeypatch):
    path = _write_inputs(tmp_path / "foundation.json", _validate("refs/heads/dev"))
    path.write_text(json.dumps({**json.loads(path.read_text()), field: value}))
    calls = []
    monkeypatch.setattr(subprocess, "run", lambda *args, **kwargs: calls.append(args))
    with pytest.raises(ValueError, match=f"Foundation input {field} is not a valid GCP name"):
        bootstrap_gcp_foundation(str(path))
    assert calls == []
