"""Tests for the GCP deploy Terraform, project prerequisite, and kube steps (#2571)."""

from __future__ import annotations

import io
import json
from pathlib import Path
from urllib import error as urllib_error

import pytest
from installation.capacity_profiles_gcp import resolve_capacity_profile

import gcp_terraform
from gcp_inputs import load_deployment_inputs
from gcp_kube import cluster_name, kube_env, read_job_log
from gcp_prereqs import (
    STATE_RETENTION_SECONDS,
    PrerequisiteError,
    ensure_identity_platform,
    ensure_state_bucket,
    remove_deleted_role_bindings,
)
from gcp_process import GcpCommandError, ProcessResult
from gcp_terraform import (
    TerraformStepError,
    apply_destroy_settings,
    backend_prefix,
    cloud_sql_disk_variables,
    deployment_values,
    drop_unremovable_kms_resources,
    kms_adoption_variables,
    owned_keys_in_values,
    state_bucket_name,
    terraform_apply,
    terraform_context,
    terraform_destroy,
    terraform_init,
    terraform_outputs,
)
from tests.gcp_test_support import PROJECT, FakeRunner, root_config, write_bundle


@pytest.fixture
def inputs(tmp_path: Path):
    config = root_config(
        range_cells={"zone": "us-central1-a", "zones": ["us-central1-a"], "host_identity_pool_size": 3},
        participant_openvpn={"enabled": True},
        ctf_content_bucket="acme-ctf",
    )
    values = {
        "identity_allowed_email_domain": "example.com",
        "project_id": "REPLACE",
        "gke_master_authorized_cidrs": [],
    }
    return load_deployment_inputs(
        str(write_bundle(tmp_path / "bundle", config=config, terraform_values=values)),
        tmp_path / "work",
        FakeRunner(),
        {},
    )


class TestTerraformInputs:
    def test_root_config_owns_its_values_and_wins_last(self, inputs):
        values = deployment_values(inputs)
        assert values["project_id"] == PROJECT
        assert values["environment"] == "acme"
        assert values["public_hostname"] == "portal.acme.example"
        assert values["artifact_registry_location"] == "us-central1"
        assert values["enable_managed_tls"] is True
        assert values["openvpn_pool_enabled"] is True
        assert values["range_network_zones"] == ["us-central1-a"]
        assert values["range_host_identity_pool_size"] == 3
        assert values["ctf_content_bucket_name"] == "acme-ctf"
        assert "gcp_bootstrap_admin_password" not in values
        destroy = deployment_values(inputs, destroy=True)
        assert destroy["cloud_sql_deletion_protection"] is False and destroy["gcs_force_destroy"] is True

    def test_context_renders_private_var_files_in_precedence_order(self, inputs):
        ctx = terraform_context(inputs, inputs.workdir, {"GOOGLE_IMPERSONATE_SERVICE_ACCOUNT": "d@x"})
        names = [path.name for path in ctx.var_files]
        assert names == ["terraform.tfvars.json", "settings.auto.tfvars", "zz-deployment.auto.tfvars.json"]
        assert all(path.stat().st_mode & 0o777 == 0o600 for path in ctx.var_files)
        assert "dynamic_secret_project_id" in ctx.var_files[1].read_text()
        assert ctx.env["TF_DATA_DIR"] == str(inputs.workdir / "terraform-data")
        assert ctx.env["GOOGLE_IMPERSONATE_SERVICE_ACCOUNT"] == "d@x"
        assert ctx.argv("plan")[:2] == ["terraform", f"-chdir={ctx.root}"]
        assert owned_keys_in_values(ctx.var_files[0]) == ["project_id"]

    def test_hcl_and_json_values_keep_terraform_order(self, tmp_path: Path):
        bundle = write_bundle(tmp_path / "b")
        (bundle / "terraform.tfvars").write_text('gke_master_authorized_cidrs = ["0.0.0.0/0"]\n')
        inputs = load_deployment_inputs(str(bundle), tmp_path / "w", FakeRunner(), {})
        with pytest.raises(ValueError, match="world-open"):
            terraform_context(inputs, inputs.workdir, {})
        (bundle / "terraform.tfvars.json").write_text(
            '{"identity_allowed_email_domain": "example.com", "gke_master_authorized_cidrs": []}'
        )
        inputs = load_deployment_inputs(str(bundle), tmp_path / "w2", FakeRunner(), {})
        names = [path.name for path in terraform_context(inputs, inputs.workdir, {}).var_files]
        assert names[:2] == ["terraform.tfvars", "terraform.tfvars.json"]

    def test_owned_keys_are_detected_in_hcl(self, tmp_path: Path):
        hcl = tmp_path / "terraform.tfvars"
        hcl.write_text('environment = "orthanc"\nweb_node_count = 2\n# public_hostname = "x"\n')
        assert owned_keys_in_values(hcl) == ["environment"]

    def test_insecure_authorized_networks_fail_before_terraform(self, tmp_path: Path):
        values = {"identity_allowed_email_domain": "example.com", "gke_master_authorized_cidrs": ["0.0.0.0/0"]}
        inputs = load_deployment_inputs(
            str(write_bundle(tmp_path / "b", terraform_values=values)), tmp_path / "w", FakeRunner(), {}
        )
        with pytest.raises(ValueError, match="world-open"):
            terraform_context(inputs, inputs.workdir, {})

    def test_names(self):
        assert state_bucket_name(PROJECT) == f"{PROJECT}-terraform-state"
        assert backend_prefix("acme") == "shifter/acme/platform-core"


class TestTerraformSteps:
    def test_init_apply_and_outputs(self, inputs):
        ctx = terraform_context(inputs, inputs.workdir, {})
        runner = FakeRunner().on(["terraform", f"-chdir={ctx.root}", "output"], ProcessResult(0, '{"a": {"value": 1}}'))
        terraform_init(runner, ctx, state_bucket="b", prefix="p")
        assert runner.argvs()[0][-2:] == ["-backend-config=bucket=b", "-backend-config=prefix=p"]
        terraform_apply(runner, ctx)
        # The platform root adopts the Identity Platform config with an import block (#2598).
        assert not runner.find("terraform", f"-chdir={ctx.root}", "import")
        assert terraform_outputs(runner, ctx) == {"a": {"value": 1}}

    def test_apply_retries_only_iam_propagation_and_capacity(self, inputs, capsys):
        ctx = terraform_context(inputs, inputs.workdir, {})
        stockout = (
            "Error waiting for creating GKE cluster: Try a different location, or try again later: "
            "Google Compute Engine does not have enough resources available to fulfill request: us-central1."
        )
        attempts = iter(
            [
                ProcessResult(1, "", "Error 403: permission denied"),
                ProcessResult(1, "", stockout),
                ProcessResult(0, "done"),
            ]
        )
        runner = FakeRunner().on(["terraform", f"-chdir={ctx.root}", "apply"], lambda a, e, s: next(attempts))
        sleeps = []
        terraform_apply(runner, ctx, sleep=sleeps.append)
        assert sleeps == [10, 10]
        out = capsys.readouterr().out
        # The retried error stays visible to the operator (#2601), with its real cause (#2685).
        assert "Error 403: permission denied" in out and stockout in out
        assert "hit an IAM propagation error; retrying in 10s (1/12)" in out
        assert "hit a Compute Engine capacity shortage; retrying in 10s (2/12)" in out
        hard = FakeRunner().on(["terraform", f"-chdir={ctx.root}", "apply"], ProcessResult(1, "", "invalid config"))
        with pytest.raises(TerraformStepError):
            terraform_apply(hard, ctx, sleep=sleeps.append)

    def test_outputs_must_be_a_json_object(self, inputs):
        ctx = terraform_context(inputs, inputs.workdir, {})
        for body in ("not json", "[]"):
            with pytest.raises(TerraformStepError):
                terraform_outputs(FakeRunner().on(["terraform"], ProcessResult(0, body)), ctx)

    def test_destroy_steps(self, inputs):
        ctx = terraform_context(inputs, inputs.workdir, {}, destroy=True)
        state = "\n".join(
            [
                "module.platform_core.module.portal_cloud_sql.google_sql_database_instance.platform",
                "module.platform_core.module.portal_cloud_sql.google_sql_database.guacamole",
                "module.platform_core.module.portal_cloud_sql.google_sql_database.openfga[0]",
                "module.platform_core.module.portal_cloud_sql.google_sql_user.guacamole",
                "module.platform_core.module.portal_gcs.google_storage_bucket.assets",
                "module.platform_core.module.portal_gcs.google_storage_bucket_iam_member.assets",
                "module.platform_core.module.portal_artifact_registry.google_kms_key_ring.artifact_registry",
                "module.platform_core.module.portal_artifact_registry.google_kms_crypto_key.artifact_registry",
                "module.platform_core.module.portal_artifact_registry.google_kms_crypto_key_iam_member.artifact_registry",
                "module.platform_core.module.portal_gcs.module.cmek.google_kms_key_ring.this",
                'module.platform_core.module.portal_gcs.module.cmek.google_kms_crypto_key.keys["assets"]',
                'module.platform_core.module.portal_gcs.module.cmek.google_kms_crypto_key.keys["audit-logs"]',
                'module.platform_core.module.portal_gcs.module.cmek.google_kms_crypto_key_iam_member.storage_agent["assets"]',
                "module.platform_core.module.portal_messaging.google_kms_key_ring.messaging",
                "module.platform_core.module.portal_messaging.google_kms_crypto_key.messaging",
                "module.platform_core.module.portal_messaging.google_kms_crypto_key_iam_member.pubsub_agent",
                "module.other.google_kms_crypto_key.keys",
            ]
        )
        runner = FakeRunner().on(["terraform", f"-chdir={ctx.root}", "state", "list"], ProcessResult(0, state))
        apply_destroy_settings(runner, ctx)
        drop_unremovable_kms_resources(runner, ctx)
        targeted = runner.find("terraform", f"-chdir={ctx.root}", "apply")[0].argv
        # The instance, the databases, and the bucket carry stored deletion settings (#2640).
        assert [arg.rsplit(".", 2)[-2] for arg in targeted if arg.startswith("-target=")] == [
            "google_sql_database_instance",
            "google_sql_database",
            "google_sql_database",
            "google_storage_bucket",
        ]
        removed = [call.argv[-1] for call in runner.find("terraform", f"-chdir={ctx.root}", "state", "rm")]
        # Only the exact owned key rings and keys leave state; their grants and any other KMS address stay (#2564).
        assert removed == [
            "module.platform_core.module.portal_artifact_registry.google_kms_crypto_key.artifact_registry",
            "module.platform_core.module.portal_artifact_registry.google_kms_key_ring.artifact_registry",
            'module.platform_core.module.portal_gcs.module.cmek.google_kms_crypto_key.keys["assets"]',
            'module.platform_core.module.portal_gcs.module.cmek.google_kms_crypto_key.keys["audit-logs"]',
            "module.platform_core.module.portal_gcs.module.cmek.google_kms_key_ring.this",
            "module.platform_core.module.portal_messaging.google_kms_crypto_key.messaging",
            "module.platform_core.module.portal_messaging.google_kms_key_ring.messaging",
        ]
        attempts = iter([ProcessResult(1), ProcessResult(0)])
        retrying = FakeRunner().on(["terraform", f"-chdir={ctx.root}", "destroy"], lambda a, e, s: next(attempts))
        sleeps = []
        terraform_destroy(retrying, ctx, sleep=sleeps.append)
        assert sleeps == [60]
        always = FakeRunner().on(["terraform", f"-chdir={ctx.root}", "destroy"], ProcessResult(1))
        with pytest.raises(TerraformStepError):
            terraform_destroy(always, ctx, sleep=lambda _: None)
        empty = FakeRunner()
        apply_destroy_settings(empty, ctx)
        assert not empty.find("terraform", f"-chdir={ctx.root}", "apply")

    def test_an_interrupted_destroy_adopts_detached_keys_before_the_settings_apply(self, inputs):
        # The keys left state but the buckets survived; the targeted apply must import
        # the existing keys, not create them (#2564).
        ctx = terraform_context(inputs, inputs.workdir, {}, destroy=True)
        state = "module.platform_core.module.portal_gcs.google_storage_bucket.assets\n"
        runner = FakeRunner().on(["terraform", f"-chdir={ctx.root}", "state", "list"], ProcessResult(0, state))
        apply_destroy_settings(runner, ctx, variables=kms_adoption_variables(runner, ctx, inputs))
        (targeted,) = runner.find("terraform", f"-chdir={ctx.root}", "apply")
        assert "-var=adopt_storage_kms=true" in targeted.argv
        assert "-var=adopt_messaging_kms=true" in targeted.argv
        assert "-target=module.platform_core.module.portal_gcs.google_storage_bucket.assets" in targeted.argv

    def test_cloud_sql_disk_keeps_the_floor_and_never_shrinks(self, inputs):
        """Terraform grows the disk to the profile floor and keeps a larger live disk (#2965)."""
        ctx = terraform_context(inputs, inputs.workdir, {})
        describe = ["gcloud", "sql", "instances", "describe", "shifter-acme-pg"]
        floor = str(resolve_capacity_profile(inputs.settings.shared_service_capacity_profile).cloud_sql.disk_size_gb)
        small = FakeRunner().on(describe, ProcessResult(0, "10\n"))
        assert cloud_sql_disk_variables(small, ctx, inputs) == {"cloud_sql_disk_size_gb": floor}
        (call,) = small.find(*describe)
        assert call.argv[-3:] == ["--project", PROJECT, "--format=value(settings.dataDiskSizeGb)"]
        grown = FakeRunner().on(describe, ProcessResult(0, "5000\n"))
        assert cloud_sql_disk_variables(grown, ctx, inputs) == {"cloud_sql_disk_size_gb": "5000"}
        absent = FakeRunner().on(describe, ProcessResult(1, "", "ERROR: The Cloud SQL instance does not exist."))
        assert cloud_sql_disk_variables(absent, ctx, inputs) == {}
        denied = FakeRunner().on(describe, ProcessResult(1, "", "ERROR: (gcloud.sql.instances.describe) HTTP 403"))
        with pytest.raises(GcpCommandError, match="cannot read the disk size"):
            cloud_sql_disk_variables(denied, ctx, inputs)
        blank = FakeRunner().on(describe, ProcessResult(0, "\n"))
        with pytest.raises(GcpCommandError, match="no disk size"):
            cloud_sql_disk_variables(blank, ctx, inputs)

    def test_reinstall_adopts_the_key_rings_that_a_destroy_left(self, inputs):
        # gcp-destroy drops the key rings from state; a reinstall adopts them (#2643, #2564).
        ctx = terraform_context(inputs, inputs.workdir, {})
        both = FakeRunner()
        assert kms_adoption_variables(both, ctx, inputs) == {
            "adopt_artifact_registry_kms": "true",
            "adopt_storage_kms": "true",
            "adopt_messaging_kms": "true",
        }
        described = [call.argv for call in both.find("gcloud", "kms", "keyrings", "describe")]
        assert described == [
            [
                "gcloud",
                "kms",
                "keyrings",
                "describe",
                "shifter-acme-ar",
                "--location",
                "us-central1",
                "--project",
                PROJECT,
            ],
            [
                "gcloud",
                "kms",
                "keyrings",
                "describe",
                "shifter-acme-gcs",
                "--location",
                "us-central1",
                "--project",
                PROJECT,
            ],
            # The Pub/Sub key ring is in the global KMS location, not the region (#3047).
            [
                "gcloud",
                "kms",
                "keyrings",
                "describe",
                "shifter-acme-messaging",
                "--location",
                "global",
                "--project",
                PROJECT,
            ],
        ]
        # A deployment from before #2564 has only the Artifact Registry key ring.
        only_ar = (
            FakeRunner()
            .on(["gcloud", "kms", "keyrings", "describe", "shifter-acme-gcs"], ProcessResult(1))
            .on(["gcloud", "kms", "keyrings", "describe", "shifter-acme-messaging"], ProcessResult(1))
        )
        assert kms_adoption_variables(only_ar, ctx, inputs) == {"adopt_artifact_registry_kms": "true"}
        absent = FakeRunner().on(["gcloud", "kms", "keyrings", "describe"], ProcessResult(1))
        assert kms_adoption_variables(absent, ctx, inputs) == {}
        managed = FakeRunner().on(
            ["terraform", f"-chdir={ctx.root}", "state", "list"],
            ProcessResult(
                0,
                "module.platform_core.module.portal_artifact_registry.google_kms_key_ring.artifact_registry\n"
                "module.platform_core.module.portal_gcs.module.cmek.google_kms_key_ring.this\n"
                "module.platform_core.module.portal_messaging.google_kms_key_ring.messaging\n",
            ),
        )
        assert kms_adoption_variables(managed, ctx, inputs) == {}
        assert not managed.find("gcloud", "kms")
        applying = FakeRunner()
        terraform_apply(applying, ctx, variables={"adopt_storage_kms": "true"})
        assert "-var=adopt_storage_kms=true" in applying.find("terraform", f"-chdir={ctx.root}", "apply")[0].argv

    def test_state_list_failure_is_an_empty_state(self, inputs):
        ctx = terraform_context(inputs, inputs.workdir, {})
        assert gcp_terraform.state_addresses(FakeRunner().on(["terraform"], ProcessResult(1)), ctx) == []


RETENTION_FORMAT = "--format=value(retentionPolicy.retentionPeriod)"


class _Resp(io.BytesIO):
    def __init__(self, status=200):
        super().__init__(b"{}")
        self.status = status

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


class TestPrerequisites:
    def _runner(self) -> FakeRunner:
        return FakeRunner().on(["gcloud", "auth", "print-access-token"], ProcessResult(0, "tok\n"))

    def test_identity_platform_initializes_once(self):
        calls = []

        def opener(request, timeout):
            calls.append((request.get_method(), request.full_url))
            if request.get_method() == "GET":
                raise urllib_error.HTTPError(request.full_url, 404, "nf", None, None)
            return _Resp()

        ensure_identity_platform(self._runner(), {}, project_id=PROJECT, opener=opener)
        assert calls[-1][1].endswith(f"/v2/projects/{PROJECT}/identityPlatform:initializeAuth")
        ensure_identity_platform(self._runner(), {}, project_id=PROJECT, opener=lambda r, timeout: _Resp())

        def failing(request, timeout):
            raise urllib_error.HTTPError(
                request.full_url, 404 if request.get_method() == "GET" else 403, "x", None, None
            )

        times = iter([0.0, 300.0, 601.0])
        waits = []
        with pytest.raises(PrerequisiteError, match="init HTTP 403"):
            ensure_identity_platform(
                self._runner(), {}, project_id=PROJECT, opener=failing, sleep=waits.append, clock=lambda: next(times)
            )
        assert waits == [15]

        def down(request, timeout):
            raise urllib_error.URLError("down")

        with pytest.raises(PrerequisiteError, match="unreachable"):
            ensure_identity_platform(self._runner(), {}, project_id=PROJECT, opener=down)
        with pytest.raises(PrerequisiteError, match="no access token"):
            ensure_identity_platform(
                FakeRunner().on(["gcloud", "auth"], ProcessResult(0, "")), {}, project_id=PROJECT, opener=down
            )

    def test_identity_platform_waits_for_a_pending_grant(self):
        """A 403 from initializeAuth is retried until the new grant takes effect (#2958)."""
        posts = iter([403, 403, 200])
        waits = []

        def opener(request, timeout):
            if request.get_method() == "GET":
                raise urllib_error.HTTPError(request.full_url, 404, "nf", None, None)
            status = next(posts)
            if status != 200:
                raise urllib_error.HTTPError(request.full_url, status, "x", None, None)
            return _Resp()

        ensure_identity_platform(
            self._runner(), {}, project_id=PROJECT, opener=opener, sleep=waits.append, clock=lambda: 0.0
        )
        assert waits == [15, 15]

    def test_identity_platform_does_not_retry_other_errors(self):
        posts = []

        def opener(request, timeout):
            if request.get_method() == "GET":
                raise urllib_error.HTTPError(request.full_url, 404, "nf", None, None)
            posts.append(request.full_url)
            raise urllib_error.HTTPError(request.full_url, 400, "x", None, None)

        with pytest.raises(PrerequisiteError, match="init HTTP 400"):
            ensure_identity_platform(
                self._runner(), {}, project_id=PROJECT, opener=opener, sleep=pytest.fail, clock=lambda: 0.0
            )
        assert len(posts) == 1

    def test_state_bucket_is_created_hardened_and_cleaned(self):
        policy = {"bindings": [{"role": "roles/storage.objectViewer", "members": ["allUsers"]}]}
        runner = (
            FakeRunner()
            .on(
                ["gcloud", "storage", "buckets", "describe", "gs://b", "--project", PROJECT, RETENTION_FORMAT],
                ProcessResult(0, ""),
            )
            .on(["gcloud", "storage", "buckets", "describe"], ProcessResult(1))
            .on(["gcloud", "storage", "buckets", "get-iam-policy"], ProcessResult(0, json.dumps(policy)))
        )
        ensure_state_bucket(runner, {}, bucket="b", project_id=PROJECT, region="us-central1")
        argvs = runner.argvs()
        assert any(argv[:4] == ["gcloud", "storage", "buckets", "create"] for argv in argvs)
        assert any(f"--retention-period={STATE_RETENTION_SECONDS}s" in argv for argv in argvs)
        removal = runner.find("gcloud", "storage", "buckets", "remove-iam-policy-binding")[0].argv
        assert "--member=allUsers" in removal

    def test_existing_strict_bucket_keeps_its_retention(self):
        runner = (
            FakeRunner()
            .on(
                ["gcloud", "storage", "buckets", "describe", "gs://b", "--project", PROJECT, RETENTION_FORMAT],
                ProcessResult(0, str(STATE_RETENTION_SECONDS * 2)),
            )
            .on(["gcloud", "storage", "buckets", "get-iam-policy"], ProcessResult(0, "{}"))
        )
        ensure_state_bucket(runner, {}, bucket="b", project_id=PROJECT, region="us-central1")
        assert not any("--retention-period" in " ".join(argv) for argv in runner.argvs())
        assert not runner.find("gcloud", "storage", "buckets", "create")
        broken = FakeRunner().on(["gcloud", "storage", "buckets", "get-iam-policy"], ProcessResult(0, "not json"))
        with pytest.raises(PrerequisiteError):
            ensure_state_bucket(broken, {}, bucket="b", project_id=PROJECT, region="us-central1")


class TestDeletedRoleBindings:
    def test_only_bindings_to_deleted_custom_roles_are_removed(self):
        """#2702: a binding to a deleted role blocks every project policy write."""
        deleted_role = f"projects/{PROJECT}/roles/packerImageExportBucketDiscovery"
        live_role = f"projects/{PROJECT}/roles/shifterDirectoryReader"
        roles = json.dumps([{"name": deleted_role, "deleted": True}, {"name": live_role}])
        stale = f"deleted:serviceAccount:old@{PROJECT}.iam.gserviceaccount.com?uid=1"
        policy = json.dumps(
            {
                "bindings": [
                    {"role": deleted_role, "members": [stale]},
                    {"role": live_role, "members": [f"serviceAccount:portal@{PROJECT}.iam.gserviceaccount.com"]},
                ]
            }
        )
        runner = (
            FakeRunner()
            .on(["gcloud", "iam", "roles", "list"], ProcessResult(0, roles))
            .on(["gcloud", "projects", "get-iam-policy"], ProcessResult(0, policy))
        )
        remove_deleted_role_bindings(runner, {}, project_id=PROJECT)
        removals = [call.argv for call in runner.find("gcloud", "projects", "remove-iam-policy-binding")]
        assert removals == [
            [
                "gcloud",
                "projects",
                "remove-iam-policy-binding",
                PROJECT,
                f"--member={stale}",
                f"--role={deleted_role}",
                "--all",
            ]
        ]
        # No deleted role: the policy is not read or changed.
        quiet = FakeRunner().on(["gcloud", "iam", "roles", "list"], ProcessResult(0, json.dumps([{"name": live_role}])))
        remove_deleted_role_bindings(quiet, {}, project_id=PROJECT)
        assert not quiet.find("gcloud", "projects")
        with pytest.raises(PrerequisiteError):
            remove_deleted_role_bindings(
                FakeRunner().on(["gcloud", "iam", "roles", "list"], ProcessResult(0, "not json")),
                {},
                project_id=PROJECT,
            )


class TestKube:
    def test_isolated_kubeconfig_and_helpers(self, tmp_path: Path):
        runner = FakeRunner()
        env = kube_env(runner, {"X": "1"}, workdir=tmp_path, project_id=PROJECT, location="us-central1", cluster="c")
        assert env["KUBECONFIG"] == str(tmp_path / "kube" / "config")
        assert env["USE_GKE_GCLOUD_AUTH_PLUGIN"] == "True" and env["X"] == "1"
        assert runner.calls[0].argv[:6] == ["gcloud", "container", "fleet", "memberships", "get-credentials", "c"]
        assert runner.calls[0].env["KUBECONFIG"] == env["KUBECONFIG"]
        assert cluster_name("acme") == "shifter-acme-gke"

    def test_job_log_read_retries_and_reports_only_kubectl_errors(self, capsys):
        """#2687: the read is idempotent; container output stays out of the failure."""
        tunnel = 'Error from server: Get "https://10.0.0.5:10250/containerLogs/x": No agent available'
        attempts = iter([ProcessResult(1, "", tunnel), ProcessResult(0, "BIGRAE_RESULT=ok\n")])
        runner = FakeRunner().on(["kubectl", "logs"], lambda a, e, s: next(attempts))
        sleeps = []
        assert read_job_log(runner, "probe", namespace="ns", container="portal", sleep=sleeps.append) == (
            "BIGRAE_RESULT=ok\n"
        )
        assert runner.calls[0].argv == ["kubectl", "logs", "job/probe", "-n", "ns", "-c", "portal"]
        assert sleeps == [15] and "No agent available; retrying in 15s (1/5)" in capsys.readouterr().out
        failing = FakeRunner().on(["kubectl", "logs"], ProcessResult(1, "private container output", "pod not found"))
        with pytest.raises(GcpCommandError) as caught:
            read_job_log(failing, "probe", namespace="ns", sleep=sleeps.append)
        assert "pod not found" in str(caught.value) and "private" not in str(caught.value)
        assert len(failing.calls) == 5 and "-c" not in failing.calls[0].argv
