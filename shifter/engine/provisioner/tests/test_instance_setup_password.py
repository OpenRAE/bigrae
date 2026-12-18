"""Secret-safe guest-password transport tests (#1790)."""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from cloud.exceptions import CloudProviderNotImplementedError
from instances import password_setup, setup
from orchestrators.setup.orchestrator import SetupError


def _execution(*, stdout: str = "") -> password_setup.GuestExecutionContext:
    executor = MagicMock()
    executor.run_command.return_value = SimpleNamespace(success=True, stdout=stdout)
    return password_setup.GuestExecutionContext(
        executor=executor,
        target="10.20.30.40",
        document_name="AWS-RunPowerShellScript",
        transport_name="range-pod-ssh",
    )


def test_resolves_password_from_active_secret_store(monkeypatch):
    secrets_store = MagicMock()
    secrets_store.get_secret.return_value = "runtime-password"
    monkeypatch.setattr("instances.password_setup.get_secrets_store", lambda: secrets_store)

    assert password_setup._resolve_rdp_password_from_secret_ref(None) is None
    assert password_setup._resolve_rdp_password_from_secret_ref("arn:guest-password") == "runtime-password"
    secrets_store.get_secret.assert_called_once_with("arn:guest-password")


@pytest.mark.parametrize("provider", ["aws", "azure"])
def test_password_push_refuses_non_gcp_provider(monkeypatch, provider):
    """AWS ranges use the native ec2 backend, so the legacy password path refuses AWS."""
    monkeypatch.setattr(password_setup, "_get_cloud_provider", lambda: provider)
    resolve = MagicMock()
    run_plan = MagicMock()
    monkeypatch.setattr(password_setup, "_resolve_rdp_password_from_secret_ref", resolve)
    monkeypatch.setattr(password_setup, "_run_password_plan", run_plan)

    with pytest.raises(CloudProviderNotImplementedError, match=provider):
        password_setup.set_local_password_or_raise(
            MagicMock(),
            _execution(),
            {"rdp_password_secret_arn": "arn:guest-password"},
            ssh_user="Administrator",
            platform="windows",
            failure_prefix="password push failed",
        )

    resolve.assert_not_called()
    run_plan.assert_not_called()


def test_password_push_keeps_secret_value_out_of_the_script(monkeypatch):
    execution = _execution()
    orchestrator = MagicMock()
    captured: dict[str, object] = {}

    monkeypatch.setattr(password_setup, "_get_cloud_provider", lambda: "gcp")
    monkeypatch.setattr(
        password_setup,
        "_resolve_rdp_password_from_secret_ref",
        lambda ref: "Real-Runtime-Password!" if ref == "projects/p/secrets/runtime" else None,
    )

    def capture_run(orchestrator, execution, plan, context, failure_prefix):
        captured.update(
            orchestrator=orchestrator,
            execution=execution,
            plan=plan,
            context=context,
            failure_prefix=failure_prefix,
        )

    monkeypatch.setattr(password_setup, "_run_password_plan", capture_run)

    password_setup.set_local_password_or_raise(
        orchestrator,
        execution,
        {"rdp_password_secret_arn": "projects/p/secrets/runtime"},
        ssh_user="Administrator",
        platform="windows",
        failure_prefix="password push failed",
    )

    assert captured["orchestrator"] is orchestrator
    assert captured["execution"] is execution
    assert captured["context"] == {
        "rdp_username": "Administrator",
        "rdp_password": "Real-Runtime-Password!",
    }
    plan = captured["plan"]
    assert "Real-Runtime-Password!" not in plan.steps[0].script
    assert plan.steps[0].stdin_input == "{{ rdp_password }}\n"


def test_gcp_password_push_reuses_existing_execution_and_bootstrap_secret(monkeypatch):
    execution = _execution()
    orchestrator = MagicMock()
    run_plan = MagicMock()
    monkeypatch.setattr(password_setup, "_get_cloud_provider", lambda: "gcp")
    resolve = MagicMock(return_value="runtime-password")
    monkeypatch.setattr(password_setup, "_resolve_rdp_password_from_secret_ref", resolve)
    monkeypatch.setattr(password_setup, "_run_password_plan", run_plan)

    password_setup.set_local_password_or_raise(
        orchestrator,
        execution,
        {
            "gcp_bootstrap_rdp_password_secret_ref": "projects/p/secrets/bootstrap",
            "rdp_password_secret_arn": "projects/p/secrets/runtime",
        },
        ssh_user="kali",
        platform="linux",
        failure_prefix="password push failed",
        target_container="desktop",
    )

    resolve.assert_called_once_with("projects/p/secrets/bootstrap")
    assert run_plan.call_args.args[0] is orchestrator
    assert run_plan.call_args.args[1] is execution
    execution.executor.close.assert_not_called()


def test_password_push_fails_when_secret_is_empty(monkeypatch):
    monkeypatch.setattr(password_setup, "_get_cloud_provider", lambda: "gcp")
    monkeypatch.setattr(password_setup, "_resolve_rdp_password_from_secret_ref", lambda _ref: "")
    run_plan = MagicMock()
    monkeypatch.setattr(password_setup, "_run_password_plan", run_plan)
    execution = _execution()

    with pytest.raises(SetupError, match="password fetch returned empty"):
        password_setup.set_local_password_or_raise(
            MagicMock(),
            execution,
            {"rdp_password_secret_arn": "projects/p/secrets/runtime"},
            ssh_user="Administrator",
            platform="windows",
            failure_prefix="password push failed",
        )

    run_plan.assert_not_called()
    # The caller owns the execution, so the password step does not close it.
    execution.executor.close.assert_not_called()


def test_password_push_requires_secret_reference(monkeypatch):
    monkeypatch.setattr(password_setup, "_get_cloud_provider", lambda: "gcp")
    execution = _execution()
    orchestrator = MagicMock()
    instance_data = {"rdp_password_ssm_param_name": "/obsolete/placeholder"}

    with pytest.raises(SetupError, match="no RDP secret reference"):
        password_setup.set_local_password_or_raise(
            orchestrator,
            execution,
            instance_data,
            ssh_user="Administrator",
            platform="windows",
            failure_prefix="password push failed",
        )


def test_password_plan_failure_is_a_setup_error():
    orchestrator = MagicMock()
    orchestrator.orchestrate.return_value = SimpleNamespace(success=False, error="denied")
    execution = _execution()
    plan = password_setup.SetLocalPasswordPlan(platform="windows")

    with pytest.raises(SetupError, match="password push failed: denied"):
        password_setup._run_password_plan(
            orchestrator,
            execution,
            plan,
            {"rdp_username": "Administrator", "rdp_password": "runtime-password"},
            "password push failed",
        )


def test_instance_setup_wrapper_passes_only_context_username(monkeypatch):
    push = MagicMock()
    monkeypatch.setattr(setup, "_push_local_password_or_raise", push)
    execution = _execution()
    orchestrator = MagicMock()
    instance_data = {"rdp_password_secret_arn": "arn:guest-password"}
    ctx = setup._InstanceSetupCtx("workstation", "public-key", "", "Administrator")

    setup._set_local_password_or_raise(
        orchestrator,
        execution,
        ctx,
        instance_data,
        platform="windows",
        failure_prefix="password push failed",
    )

    push.assert_called_once_with(
        orchestrator,
        execution,
        instance_data,
        ssh_user="Administrator",
        platform="windows",
        failure_prefix="password push failed",
        target_container=None,
    )
