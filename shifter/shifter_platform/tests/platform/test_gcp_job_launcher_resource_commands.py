"""Per-resource provisioner Job commands pass admission only in their dispatched form.

Split from ``test_gcp_job_launcher_manifests`` (admission policy) along the
behavior boundary; both evaluate the same rendered admission policy.
"""

from __future__ import annotations

import copy

import pytest

from tests.platform.test_gcp_job_launcher_manifests import (
    PROVISIONER_LAUNCHER_USERNAME,
    _canonical_admission_job,
    _canonical_admission_parameters,
    _load_helm_documents,
    _policy,
    _semantic_policy_allows,
)


@pytest.mark.parametrize("inline_params", [True, False])
def test_registered_project_job_requires_exact_read_only_operation_and_generation(inline_params):
    parameters = _canonical_admission_parameters()
    policy = _policy(_load_helm_documents(runtime_env=parameters, inline_params=inline_params))
    canonical = _canonical_admission_job()
    correlation = "11111111-1111-1111-1111-111111111111"
    generation = "22222222-2222-2222-2222-222222222222"
    for operation, trailing, admitted in (
        ("register", ["--operation-id", generation], True),
        ("verify", ["--operation-id", generation], True),
        ("register", [], False),
        ("verify", [], False),
        ("destroy", ["--operation-id", generation], False),
        ("register", ["--operation-id", "invalid"], False),
    ):
        job = copy.deepcopy(canonical)
        job["spec"]["template"]["spec"]["containers"][0]["args"] = [
            "range-project",
            operation,
            "--request-id",
            correlation,
            *trailing,
        ]
        assert (
            _semantic_policy_allows(policy, PROVISIONER_LAUNCHER_USERNAME, job, parameter_data=parameters) is admitted
        )


@pytest.mark.parametrize("inline_params", [True, False])
def test_worker_trial_job_admits_exactly_the_launcher_command(inline_params):
    """Each ``worker-trial`` operation is admitted only in its dispatched form."""
    from engine.launch_commands import WORKER_TRIAL_OPERATIONS, validate_worker_trial_command

    parameters = _canonical_admission_parameters()
    policy = _policy(_load_helm_documents(runtime_env=parameters, inline_params=inline_params))
    canonical = _canonical_admission_job()
    request, trial, generation = (
        "11111111-1111-1111-1111-111111111111",
        "33333333-3333-3333-3333-333333333333",
        "22222222-2222-2222-2222-222222222222",
    )

    def allows(args: list[str]) -> bool:
        job = copy.deepcopy(canonical)
        job["spec"]["template"]["spec"]["containers"][0]["args"] = args
        return _semantic_policy_allows(policy, PROVISIONER_LAUNCHER_USERNAME, job, parameter_data=parameters)

    for operation in WORKER_TRIAL_OPERATIONS:
        command = ["worker-trial", operation, "--request-id", request, "--trial-id", trial]
        validate_worker_trial_command(command)
        assert allows([*command, "--operation-id", generation]), operation
        assert not allows(command), operation
    for args in (
        ["worker-trial", "destroy", "--request-id", request, "--trial-id", trial, "--operation-id", generation],
        ["worker-trial", "run", "--request-id", request, "--range-id", trial, "--operation-id", generation],
        ["worker-trial", "run", "--request-id", request, "--trial-id", "invalid", "--operation-id", generation],
        ["worker-trial", "run", "--request-id", request, "--operation-id", generation],
    ):
        assert not allows(args), args


@pytest.mark.parametrize("inline_params", [True, False])
def test_range_credentials_job_admits_exactly_the_launcher_command(inline_params):
    """The ``range-credentials rotate`` operation is admitted only in its dispatched form."""
    from engine.launch_commands import validate_rotation_command

    parameters = _canonical_admission_parameters()
    policy = _policy(_load_helm_documents(runtime_env=parameters, inline_params=inline_params))
    canonical = _canonical_admission_job()
    request, rotation, generation = (
        "11111111-1111-1111-1111-111111111111",
        "33333333-3333-3333-3333-333333333333",
        "22222222-2222-2222-2222-222222222222",
    )

    def allows(args: list[str]) -> bool:
        job = copy.deepcopy(canonical)
        job["spec"]["template"]["spec"]["containers"][0]["args"] = args
        return _semantic_policy_allows(policy, PROVISIONER_LAUNCHER_USERNAME, job, parameter_data=parameters)

    command = ["range-credentials", "rotate", "--request-id", request, "--rotation-id", rotation]
    validate_rotation_command(command)
    assert allows([*command, "--operation-id", generation])
    assert not allows(command)
    for args in (
        [
            "range-credentials",
            "destroy",
            "--request-id",
            request,
            "--rotation-id",
            rotation,
            "--operation-id",
            generation,
        ],
        ["range-credentials", "rotate", "--request-id", request, "--trial-id", rotation, "--operation-id", generation],
        [
            "range-credentials",
            "rotate",
            "--request-id",
            request,
            "--rotation-id",
            "invalid",
            "--operation-id",
            generation,
        ],
    ):
        assert not allows(args), args


@pytest.mark.parametrize("inline_params", [True, False])
def test_vpn_profile_job_admits_exactly_the_launcher_command(inline_params):
    parameters = _canonical_admission_parameters()
    policy = _policy(_load_helm_documents(runtime_env=parameters, inline_params=inline_params))
    canonical = _canonical_admission_job()
    request, profile, generation = (
        "11111111-1111-1111-1111-111111111111",
        "33333333-3333-3333-3333-333333333333",
        "22222222-2222-2222-2222-222222222222",
    )

    def allows(args: list[str]) -> bool:
        job = copy.deepcopy(canonical)
        job["spec"]["template"]["spec"]["containers"][0]["args"] = args
        return _semantic_policy_allows(policy, PROVISIONER_LAUNCHER_USERNAME, job, parameter_data=parameters)

    for operation in ("issue", "revoke", "refresh-crl", "purge"):
        command = ["vpn-profile", operation, "--request-id", request, "--profile-id", profile]
        assert allows([*command, "--operation-id", generation]), operation
        assert not allows(command), operation
    for args in (
        ["vpn-profile", "destroy", "--request-id", request, "--profile-id", profile, "--operation-id", generation],
        ["vpn-profile", "issue", "--request-id", request, "--range-id", profile, "--operation-id", generation],
        ["vpn-profile", "issue", "--request-id", request, "--profile-id", "invalid", "--operation-id", generation],
        ["vpn-profile", "issue", "--request-id", request, "--profile-id", profile],
    ):
        assert not allows(args), args
