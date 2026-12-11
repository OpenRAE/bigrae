"""Workflow invariants for post-deploy range smoke (#218)."""

from __future__ import annotations

from pathlib import Path

import yaml

REPO_ROOT = Path(__file__).resolve().parents[4]
GCP_DEV_WORKFLOW = REPO_ROOT / ".github" / "workflows" / "_gcp-dev.yml"
DEPLOY_WORKFLOW = REPO_ROOT / ".github" / "workflows" / "deploy.yml"
SMOKE_SCRIPT = REPO_ROOT / "scripts" / "smoke-test.sh"
GCP_SMOKE_SCRIPT = REPO_ROOT / "scripts" / "smoke-test-gcp.sh"
WINDOWS_SCRIPT = REPO_ROOT / "scripts" / "smoke-test-windows.sh"
GCP_SMOKE_COMMAND = REPO_ROOT / "scripts" / "bootstrap" / "gcp_smoke.py"
GCP_CONTROL_PLANE = REPO_ROOT / "scripts" / "bootstrap" / "gcp_control_plane.py"


def test_smoke_entrypoints_exist() -> None:
    assert SMOKE_SCRIPT.is_file()
    assert GCP_SMOKE_SCRIPT.is_file()
    assert WINDOWS_SCRIPT.is_file()
    assert "run_post_deploy_smoke" in SMOKE_SCRIPT.read_text(encoding="utf-8")
    assert "run_post_deploy_smoke" in GCP_SMOKE_SCRIPT.read_text(encoding="utf-8")


def test_gcp_smoke_uses_an_ephemeral_job_instead_of_remote_exec() -> None:
    text = GCP_SMOKE_SCRIPT.read_text(encoding="utf-8")
    assert "render_smoke_job.py" in text
    assert 'apply -f "${job_file}"' in text
    assert 'logs "job/${job_name}"' in text
    assert 'delete "job/${job_name}" "secret/${secret_name}"' in text
    assert "kubectl -n shifter-platform exec" not in text


def test_gcp_smoke_command_invokes_canonical_script() -> None:
    assert '"scripts" / "smoke-test-gcp.sh"' in GCP_SMOKE_COMMAND.read_text(encoding="utf-8")


def test_gcp_migration_job_applies_and_waits_for_the_canonical_bootstrap_manifest() -> None:
    """The deploy command applies the canonical migration Job and waits for it (#2571)."""
    text = GCP_CONTROL_PLANE.read_text(encoding="utf-8")
    start = text.index("def run_gcp_database_migrations")
    migration = text[start : text.index("\ndef ", start + 1)]
    assert "render_gcp_migration_manifests" in migration
    assert '["kubectl", "apply", "-f", "-"]' in migration
    assert '"--for=condition=complete"' in migration
    assert "from installation.gcp_migrations import render_migration_job" in text


def test_deploy_workflow_has_no_github_tenant_deploy_jobs() -> None:
    assert not GCP_DEV_WORKFLOW.exists()
    workflow = yaml.safe_load(DEPLOY_WORKFLOW.read_text(encoding="utf-8"))
    assert "gcp-dev" not in workflow["jobs"]
    text = DEPLOY_WORKFLOW.read_text(encoding="utf-8")
    assert "SMOKE_TEST_USER_EMAIL" not in text
    assert "issues: write" not in text
