"""Behavioral tests for the explicit AWS EKS/Helm bundle lifecycle."""

from __future__ import annotations

import base64
import json
import os
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

import aws_rollout


def _config() -> SimpleNamespace:
    return SimpleNamespace(
        backend="aws",
        deployment=SimpleNamespace(name="shifter", domain="shifter.example.com", profile="dev"),
        settings={"region": "us-east-2"},
        secrets={
            "django_secret_key": "shifter/dev/app",
            "db_password": "shifter/dev/db",
        },
    )


def test_release_verification_rejects_failed_health_response(monkeypatch):
    from gcp_process import GcpCommandError

    runner = Mock()
    runner.run.side_effect = GcpCommandError("curl failed with exit status 22")
    monkeypatch.setattr(aws_rollout, "_verify_kubernetes_security_enforcement", Mock())
    monkeypatch.setattr(aws_rollout, "_verify_effective_irsa", Mock())
    outputs = {"workload_role_arns": {"value": {}}}
    values = {"images": {"platform": "synthetic-image"}}

    with pytest.raises(GcpCommandError, match="curl failed with exit status 22"):
        aws_rollout._verify_release(runner, outputs, values, "https://shifter.example.com/health/")
    assert runner.run.call_args.kwargs["capture"] is False


_SECRET_ARN_PREFIX = "arn:aws:secretsmanager:us-east-2:123456789012:secret:shifter/dev/eks"
_RDS_CA = b"-----BEGIN CERTIFICATE-----\nU3ludGhldGljIFJEUyBDQQ==\n-----END CERTIFICATE-----\n"


def _terraform_outputs() -> dict[str, object]:
    return {
        "cluster_name": {"value": "shifter-dev-eks"},
        "cluster_access_role_arn": {"value": "arn:aws:iam::123456789012:role/shifter-dev-eks-deployer"},
        "cluster_ca_certificate": {"value": "TFMwdExTMHRMUzFDUlVkSlRpQkRSVkpVU1VaSlEwRlVSUzB0TFMwdENn"},
        "bundle_outputs": {
            "value": {
                "vpc_id": "vpc-" + "0" * 17,
                "secret_arns": {
                    "database": f"{_SECRET_ARN_PREFIX}/database-ab",
                    "django": f"{_SECRET_ARN_PREFIX}/django-cd",
                    "redis": f"{_SECRET_ARN_PREFIX}/redis-ef",
                    "cognito": f"{_SECRET_ARN_PREFIX}/cognito-gh",
                    "guacamole-db": f"{_SECRET_ARN_PREFIX}/guacamole-db-ij",
                    "guacamole-json-auth": f"{_SECRET_ARN_PREFIX}/guacamole-json-auth-kl",
                },
                "portal_db_address": "dev-portal-db.abcdef.us-east-2.rds.amazonaws.com",
                "portal_db_port": 5432,
                "portal_vpc_cidr": "10.0.0.0/16",
            }
        },
        "aws_account_id": {"value": "123456789012"},
        "service_token_issuer": {"value": "https://11111111-2222-3333-4444-555555555555.tokens.sts.global.api.aws"},
        "gateway_control_audience": {"value": "https://shifter.example.com/guacamole-control"},
        "database_iam_users": {
            "value": {
                "portal": "portal_web",
                "workers": "portal_workers",
                "ctfScheduler": "ctf_scheduler",
                "provisionerLauncher": "provisioner_launcher",
            }
        },
        "openfga_datastore_secret_arns": {
            "value": {
                "runtime": f"{_SECRET_ARN_PREFIX}/openfga-runtime-datastore-mn",
                "admin": f"{_SECRET_ARN_PREFIX}/openfga-admin-datastore-op",
                "migrator": f"{_SECRET_ARN_PREFIX}/openfga-migrator-datastore-qr",
            }
        },
        "certificate_arn": {"value": "arn:aws:acm:us-east-2:123456789012:certificate/example"},
        "waf_acl_arn": {"value": "arn:aws:wafv2:us-east-2:123456789012:regional/webacl/example/id"},
        "portal_db_instance_id": {"value": "dev-portal-db"},
        "platform_secret_rotation_lambda_arn": {
            "value": "arn:aws:lambda:us-east-2:123456789012:function:shifter-dev-platform-rotation"
        },
        "cognito_rotation_lambda_arn": {
            "value": "arn:aws:lambda:us-east-2:123456789012:function:shifter-dev-cognito-rotation"
        },
        "dc_domain_password_secret_arn": {"value": f"{_SECRET_ARN_PREFIX}/dc-domain-password-st"},
        "dc_domain_password_rotation_lambda_arn": {
            "value": "arn:aws:lambda:us-east-2:123456789012:function:shifter-dev-dc-domain-password-rotation"
        },
        "workload_role_arns": {
            "value": {
                "portal": "arn:aws:iam::123456789012:role/shifter-dev-portal",
                "workers": "arn:aws:iam::123456789012:role/shifter-dev-workers",
                "ctfScheduler": "arn:aws:iam::123456789012:role/shifter-dev-ctf-scheduler",
                "migrator": "arn:aws:iam::123456789012:role/shifter-dev-migrator",
                "ingress": "arn:aws:iam::123456789012:role/shifter-dev-ingress",
                "cni": "arn:aws:iam::123456789012:role/shifter-dev-cni",
                "ebs-csi": "arn:aws:iam::123456789012:role/shifter-dev-ebs-csi",
                "efs-csi": "arn:aws:iam::123456789012:role/shifter-dev-efs-csi",
                "provisionerLauncher": "arn:aws:iam::123456789012:role/shifter-dev-provisioner-launcher",
                "provisioner": "arn:aws:iam::123456789012:role/shifter-dev-provisioner",
                "guacamoleProvisioner": "arn:aws:iam::123456789012:role/shifter-dev-guacamole-db-provisioner",
                "guacamoleClient": "arn:aws:iam::123456789012:role/shifter-dev-guacamole-client",
                "policyCredentialRefresh": "arn:aws:iam::123456789012:role/shifter-dev-policy-credential-refresh",
                "cluster-autoscaler": "arn:aws:iam::123456789012:role/shifter-dev-cluster-autoscaler",
            }
        },
        "runtime_env": {
            "value": {
                "AWS_REGION": "us-east-2",
                # The EKS provisioner env (range/portal coordinates) is assembled by
                # the eks-provisioner-env Terraform module and arrives merged into
                # this output; the mgmt-plane keys below are the deploy-tooling input.
                "RANGE_VPC_ID": "vpc-xxxxxxxxxxxxxxxxx",
                "RANGE_VPC_CIDR": "10.1.0.0/16",
                "OIDC_AUTH_DOMAIN": "https://shifter-dev.auth.us-east-2.amazoncognito.com",
                "OIDC_ISSUER_URL": "https://cognito-idp.us-east-2.amazonaws.com/us-east-2_example",
                "OIDC_RP_CLIENT_ID": "example-client-id",
                "OIDC_SECRET_ID": "shifter/dev/cognito",
                "QUEUE_CMS_CONSUMER_ID": "https://sqs.us-east-2.amazonaws.com/123456789012/cms",
                "QUEUE_CMS_PUBLISHER_ID": "https://sqs.us-east-2.amazonaws.com/123456789012/cms",
                "QUEUE_ENGINE_CONSUMER_ID": "https://sqs.us-east-2.amazonaws.com/123456789012/engine",
                "QUEUE_ENGINE_PUBLISHER_ID": "https://sqs.us-east-2.amazonaws.com/123456789012/engine",
                "QUEUE_MC_CONSUMER_ID": "https://sqs.us-east-2.amazonaws.com/123456789012/mc",
                "QUEUE_MC_PUBLISHER_ID": "https://sqs.us-east-2.amazonaws.com/123456789012/mc",
                "RANGE_EVENTS_TOPIC_ID": "arn:aws:sns:us-east-2:123456789012:range-events",
                "STORAGE_BUCKET_NAME": "shifter-dev-storage",
            }
        },
        "edge_client_cidrs": {"value": ["203.0.113.0/24"]},
        "ingress_source_cidrs": {"value": ["10.42.128.0/24", "10.42.129.0/24"]},
        "primary_group_egress": {
            "value": {"group_id": PrimaryGroupFixture.group_id, "rule_ids": ["sgr-0123456789abcdef4"]},
        },
        "provider_api_cidrs": {"value": ["10.42.0.0/16"]},
        "provider_api_egress_except": {"value": ["172.20.0.0/16"]},
        "private_service_cidrs": {"value": ["10.42.0.0/16"]},
        "kubernetes_api_cidrs": {"value": ["172.20.0.0/16"]},
    }


def _images() -> dict[str, str]:
    digest = "a" * 64
    return {
        "platform": f"123456789012.dkr.ecr.us-east-2.amazonaws.com/shifter/platform@sha256:{digest}",
        "guacd": f"123456789012.dkr.ecr.us-east-2.amazonaws.com/shifter/guacd@sha256:{digest}",
        "guacamoleClient": (f"123456789012.dkr.ecr.us-east-2.amazonaws.com/shifter/guacamole-client@sha256:{digest}"),
        "provisioner": (f"123456789012.dkr.ecr.us-east-2.amazonaws.com/shifter/engine-provisioner@sha256:{digest}"),
    }


def _terraform_inputs() -> dict[str, object]:
    return {
        "environment": "dev",
        "aws_region": "us-east-2",
        "deployment_role_arn": "arn:aws:iam::123456789012:role/shifter-dev-deployer",
        "domain_name": "shifter.example.com",
        "edge_client_cidrs": ["203.0.113.0/24"],
        "addon_versions": {
            "vpc_cni": "v1.22.4-eksbuild.3",
            "ebs_csi": "v1.63.1-eksbuild.1",
            "efs_csi": "v3.4.1-eksbuild.1",
            "coredns": "v1.11.4-eksbuild.40",
            "kube_proxy": "v1.31.14-eksbuild.25",
            "secrets_store_csi": "v3.1.2-eksbuild.1",
        },
        "provider_api_cidrs": ["10.42.0.0/16"],
        "public_https_egress_cidrs": ["192.0.2.0/24"],
        "runtime_env": _terraform_outputs()["runtime_env"]["value"],
    }


def test_acquisition_egress_keeps_the_provider_api_posture():
    """The acquisition Job gets the provider-API HTTPS egress with the service CIDR carved out."""
    outputs = _terraform_outputs()
    values = aws_rollout.render_aws_values(_config(), outputs, _images(), rds_ca_bundle=_RDS_CA)

    assert values["featureArtifactAcquisition"] == {
        "serviceAccountAnnotations": {},
        "egressCidrs": outputs["provider_api_cidrs"]["value"],
        "egressExcept": [],
    }


def test_provider_https_excludes_the_kubernetes_service_network():
    outputs = _terraform_outputs()
    outputs["provider_api_cidrs"] = {"value": ["10.40.0.0/15", "192.0.2.0/24"]}
    outputs["provider_api_egress_except"] = {"value": ["10.41.0.0/16"]}

    values = aws_rollout.render_aws_values(_config(), outputs, _images(), rds_ca_bundle=_RDS_CA)

    assert values["network"]["providerApiCidrs"] == ["10.40.0.0/16", "192.0.2.0/24"]
    assert values["featureArtifactAcquisition"]["egressCidrs"] == values["network"]["providerApiCidrs"]


def test_alb_health_checks_use_each_services_readiness_probe_path(tmp_path):
    """ALB target health must probe the same endpoint Kubernetes readiness does."""
    import yaml

    values = aws_rollout.render_aws_values(_config(), _terraform_outputs(), _images(), rds_ca_bundle=_RDS_CA)
    chart = Path(__file__).resolve().parents[3] / "platform/charts/shifter"
    values_file = tmp_path / "aws-values.yaml"
    values_file.write_text(yaml.safe_dump(values), encoding="utf-8")
    rendered = subprocess.run(
        ["helm", "template", "readiness-contract", str(chart), "-f", str(values_file)],
        check=True,
        capture_output=True,
        text=True,
        timeout=30,
    ).stdout
    deployments = {
        doc["metadata"]["labels"]["app.kubernetes.io/component"]: doc
        for doc in yaml.safe_load_all(rendered)
        if isinstance(doc, dict) and doc.get("kind") == "Deployment"
    }

    def readiness_path(component: str) -> str:
        deployment = deployments[component]
        return deployment["spec"]["template"]["spec"]["containers"][0]["readinessProbe"]["httpGet"]["path"]

    annotations = {name: service["annotations"] for name, service in values["services"].items()}
    assert annotations == {
        "portal": {"alb.ingress.kubernetes.io/healthcheck-path": readiness_path("portal")},
        "guacamoleClient": {"alb.ingress.kubernetes.io/healthcheck-path": readiness_path("guacamole-client")},
    }


def test_render_values_is_non_secret_backend_neutral_and_digest_pinned():
    values = aws_rollout.render_aws_values(_config(), _terraform_outputs(), _images(), rds_ca_bundle=_RDS_CA)

    assert values["provider"]["name"] == "aws"
    assert values["capabilities"]["kubernetesJobLauncher"] is True
    assert values["provisioner"]["taskRunner"] == "aws"
    sa_roles = values["identity"]["serviceAccountRoleArns"]
    assert sa_roles["provisionerLauncher"].endswith("shifter-dev-provisioner-launcher")
    assert sa_roles["provisioner"].endswith("shifter-dev-provisioner")
    assert values["edge"]["hostname"] == "shifter.example.com"
    assert values["edge"]["ingress"]["className"] == "alb"
    assert values["edge"]["ingress"]["annotations"]["alb.ingress.kubernetes.io/certificate-arn"].endswith(
        "certificate/example"
    )
    assert (
        values["edge"]["ingress"]["annotations"]["alb.ingress.kubernetes.io/load-balancer-name"]
        == "shifter-dev-eks-platform"
    )
    assert values["network"]["ingressSourceCidrs"] == ["10.42.128.0/24", "10.42.129.0/24"]
    assert values["edge"]["ingress"]["annotations"]["alb.ingress.kubernetes.io/inbound-cidrs"] == "203.0.113.0/24"
    assert values["network"]["kubernetesApiCidrs"] == ["172.20.0.0/16"]
    # The renderer subtracts the service CIDR before passing ranges to Helm.
    # This fixture's provider range is already disjoint from the service CIDR.
    assert values["network"]["providerApiCidrs"] == ["10.42.0.0/16"]
    assert values["network"]["providerApiEgressExcept"] == []
    # The provisioner Job must reach range guests over SSH to bootstrap them; the
    # range-access egress policy renders only when the range CIDR is populated,
    # sourced from the same RANGE_VPC_CIDR the provisioner targets (#1826).
    assert values["network"]["rangeAccessCidrs"] == ["10.1.0.0/16"]
    assert values["network"]["rangeAccessPorts"] == [22, 3389]
    assert values["identity"]["serviceAccountRoleArns"]["portal"].endswith("shifter-dev-portal")
    assert values["identity"]["serviceAccountRoleArns"]["workers"].endswith("shifter-dev-workers")
    assert values["identity"]["serviceAccountRoleArns"]["ctfScheduler"].endswith("shifter-dev-ctf-scheduler")
    assert values["runtimeEnv"]["CLOUD_PROVIDER"] == "aws"
    assert values["runtimeEnv"]["AUDIT_DEPLOYMENT_SCOPE"] == "aws:123456789012:us-east-2:dev"
    assert values["runtimeEnv"]["ENVIRONMENT"] == "development"
    assert values["runtimeEnv"]["AUTH_PROVIDER"] == "oidc"
    # ENGINE_TASK_IMAGE is renderer-generated from the attested provisioner digest.
    assert values["runtimeEnv"]["ENGINE_TASK_IMAGE"].endswith("engine-provisioner@sha256:" + ("a" * 64))
    # Provisioner env assembled by Terraform flows through the merged output.
    assert values["runtimeEnv"]["RANGE_VPC_ID"] == "vpc-xxxxxxxxxxxxxxxxx"
    assert values["runtimeEnv"]["QUEUE_ENGINE_CONSUMER_ID"].endswith("/engine")
    # OIDC_SECRET_ID is repointed from the portal-owned cognito secret to the
    # eks-owned copy the portal role can read (populated before Helm).
    assert (
        values["runtimeEnv"]["OIDC_SECRET_ID"]
        == "arn:aws:secretsmanager:us-east-2:123456789012:secret:shifter/dev/eks/cognito-gh"
    )
    # secretReferences come from the eks module's secret_arns (which the portal
    # IRSA role can read), not the deploy config, so the empty eks-owned secrets
    # are what the portal hydrates once _populate_eks_workload_secrets fills them.
    # Runtime workloads use their own RDS IAM logins; the master database reference
    # reaches only the migration and provisioning Jobs (#2313).
    assert values["runtime"]["secretReferences"] == {
        "app": "arn:aws:secretsmanager:us-east-2:123456789012:secret:shifter/dev/eks/django-cd",
    }
    assert values["rdsIam"] == {
        "enabled": True,
        "databaseUsers": {
            "portal": "portal_web",
            "workers": "portal_workers",
            "ctf-scheduler": "ctf_scheduler",
            "provisioner-launcher": "provisioner_launcher",
        },
    }
    runtime = values["runtimeEnv"]
    assert runtime["AWS_SERVICE_TOKEN_ISSUER"].endswith(".tokens.sts.global.api.aws")
    assert runtime["AWS_SERVICE_TOKEN_AUDIENCE"] == "https://shifter.example.com"
    assert runtime["AWS_ACCOUNT_ID"] == "123456789012"
    assert runtime["DB_SSLMODE"] == "verify-full"
    assert base64.b64decode(runtime["DB_SSL_ROOT_CERT_PEM_B64"]) == _RDS_CA
    assert runtime["GUACAMOLE_CONTROL_IDENTITY"] == "aws"
    assert runtime["GUACAMOLE_CONTROLLER_ROLE_ARN"].endswith("shifter-dev-guacamole-client")
    assert runtime["GUACAMOLE_CONTROL_URL"] == (
        "https://shifter.example.com/api/v1/mission-control/guacamole/control/authority/"
    )
    assert values["openfga"]["passwordDatastore"]["host"] == "dev-portal-db.abcdef.us-east-2.rds.amazonaws.com"
    assert values["openfga"]["databaseCidrs"] == ["10.0.0.0/16"]
    assert sa_roles["guacamoleClient"].endswith("shifter-dev-guacamole-client")
    assert sa_roles["policyCredentialRefresh"].endswith("shifter-dev-policy-credential-refresh")
    rendered = json.dumps(values)
    assert "@sha256:" in rendered
    assert "SECRET_KEY=" not in rendered
    assert "PASSWORD=" not in rendered


def test_render_values_rejects_incomplete_runtime_contract():
    outputs = _terraform_outputs()
    outputs["runtime_env"]["value"].pop("OIDC_ISSUER_URL")
    config = _config()
    images = _images()

    with pytest.raises(ValueError, match="OIDC_ISSUER_URL"):
        aws_rollout.render_aws_values(config, outputs, images, rds_ca_bundle=_RDS_CA)


def test_render_values_requires_provisioner_image_for_job_launcher():
    outputs = _terraform_outputs()
    config = _config()
    images = _images()
    images.pop("provisioner")

    with pytest.raises(ValueError, match="provisioner"):
        aws_rollout.render_aws_values(config, outputs, images, rds_ca_bundle=_RDS_CA)


def test_effective_irsa_probe_uses_exact_service_accounts_and_cleans_up(monkeypatch):
    roles = _terraform_outputs()["workload_role_arns"]["value"]
    manifests: list[dict[str, object]] = []
    calls: list[list[str]] = []
    pod_identities: dict[str, str] = {}

    def runner(cmd, **_kwargs):
        calls.append(cmd)
        if cmd[:3] == ["kubectl", "apply", "-f"]:
            manifest = json.loads(Path(cmd[3]).read_text())
            manifests.append(manifest)
            pod_identities[manifest["metadata"]["name"]] = manifest["metadata"]["labels"]["shifter.dev/irsa-check"]
        if cmd[:2] == ["kubectl", "logs"]:
            identity = pod_identities[cmd[2]]
            return SimpleNamespace(stdout=f"IRSA_OK:{identity}\n")
        return SimpleNamespace(stdout="")

    monkeypatch.setattr(aws_rollout, "run_cmd", runner)
    aws_rollout._verify_effective_irsa(roles, _images()["platform"])

    assert len(manifests) == len(aws_rollout._IRSA_PROBE_IDENTITIES)
    for manifest in manifests:
        spec = manifest["spec"]
        identity = manifest["metadata"]["labels"]["shifter.dev/irsa-check"]
        namespace, service_account = aws_rollout._IRSA_PROBE_IDENTITIES[identity]
        assert manifest["metadata"]["namespace"] == namespace
        assert spec["serviceAccountName"] == service_account
        environment = {entry["name"]: entry["value"] for entry in spec["containers"][0]["env"]}
        assert environment["SHIFTER_EXPECTED_ROLE_ARN"] == roles[identity]
        assert json.loads(environment["SHIFTER_SIBLING_ROLE_ARNS"]) == [
            roles[name] for name in sorted(aws_rollout._IRSA_PROBE_IDENTITIES) if name != identity
        ]
        rendered = json.dumps(manifest)
        assert "with open(token_path" in rendered
        assert "WebIdentityToken=token" in rendered
        assert "AWS_WEB_IDENTITY_TOKEN_FILE" in rendered
        assert "secretAccessKey" not in rendered
    assert sum(cmd[:3] == ["kubectl", "delete", "pod"] for cmd in calls) == len(manifests)


def test_effective_irsa_probe_fails_closed_on_missing_success_evidence(monkeypatch):
    calls: list[list[str]] = []

    def runner(cmd, **_kwargs):
        calls.append(cmd)
        if cmd[:2] == ["kubectl", "logs"]:
            return SimpleNamespace(stdout="")
        return SimpleNamespace(stdout="")

    monkeypatch.setattr(aws_rollout, "run_cmd", runner)
    roles = _terraform_outputs()["workload_role_arns"]["value"]
    platform_image = _images()["platform"]

    with pytest.raises(RuntimeError, match="effective IRSA readiness failed"):
        aws_rollout._verify_effective_irsa(roles, platform_image)

    assert any(cmd[:3] == ["kubectl", "delete", "pod"] for cmd in calls)


def test_kubernetes_security_probe_requires_admission_denial_and_live_networkpolicy(monkeypatch):
    manifests: list[dict[str, object]] = []
    calls: list[list[str]] = []
    rejected_manifests: list[dict[str, object]] = []

    def runner(cmd, **kwargs):
        calls.append(cmd)
        if "-f" in cmd:
            manifests.append(json.loads(Path(cmd[cmd.index("-f") + 1]).read_text()))
        if cmd[:3] == ["kubectl", "get", "validatingadmissionpolicy"]:
            return SimpleNamespace(stdout="Fail")
        if cmd[:3] == ["kubectl", "get", "validatingadmissionpolicybinding"]:
            return SimpleNamespace(stdout="Deny")
        if cmd[:2] == ["kubectl", "logs"]:
            workload = "deployment" if "deployment/" in cmd[2] else "job"
            return SimpleNamespace(stdout=f"NETWORK_POLICY_OK:{workload}\n")
        return SimpleNamespace(stdout="")

    monkeypatch.setattr(aws_rollout, "run_cmd", runner)
    monkeypatch.setattr(
        aws_rollout,
        "run_cmd_secret_stdin",
        lambda cmd, *, secret_stdin: calls.append(cmd) or rejected_manifests.append(json.loads(secret_stdin)) or 1,
    )
    aws_rollout._verify_kubernetes_security_enforcement(_images()["platform"])

    assert {manifest["kind"] for manifest in manifests} == {"Deployment", "Job"}
    assert rejected_manifests[0]["spec"]["template"]["spec"]["serviceAccountName"] == "provisioner"
    assert any(cmd[:2] == ["kubectl", "create"] and "--dry-run=server" in cmd for cmd in calls)
    assert any(cmd[:3] == ["kubectl", "delete", "deployment"] for cmd in calls)
    assert any(cmd[:3] == ["kubectl", "delete", "job"] for cmd in calls)
    rendered = json.dumps(manifests)
    assert "kubernetes.default.svc" in rendered
    assert "secret" not in rendered.lower()
    deployment = next(manifest for manifest in manifests if manifest["kind"] == "Deployment")
    pod_spec = deployment["spec"]["template"]["spec"]
    container = pod_spec["containers"][0]
    assert container["readinessProbe"]["exec"]["command"] == [
        "test",
        "-f",
        "/var/run/shifter-readiness/networkpolicy-ok",
    ]
    assert container["volumeMounts"] == [{"name": "readiness", "mountPath": "/var/run/shifter-readiness"}]
    assert pod_spec["volumes"] == [{"name": "readiness", "emptyDir": {}}]
    assert "/var/run/shifter-readiness/networkpolicy-ok" in container["command"][2]


@pytest.mark.parametrize(
    ("policy_mode", "dry_run_code", "bad_log", "error"),
    [
        ("Ignore", 1, None, "not active in fail-closed deny mode"),
        ("Fail", 0, None, "admitted a non-launcher Job"),
        ("Fail", 1, "deployment", "NetworkPolicy readiness failed for deployment"),
        ("Fail", 1, "job", "NetworkPolicy readiness failed for job"),
    ],
)
def test_kubernetes_security_probe_fails_closed_on_missing_enforcement_evidence(
    monkeypatch, policy_mode, dry_run_code, bad_log, error
):
    calls: list[list[str]] = []

    def runner(cmd, **_kwargs):
        calls.append(cmd)
        if cmd[:3] == ["kubectl", "get", "validatingadmissionpolicy"]:
            return SimpleNamespace(stdout=policy_mode)
        if cmd[:3] == ["kubectl", "get", "validatingadmissionpolicybinding"]:
            return SimpleNamespace(stdout="Deny")
        if cmd[:2] == ["kubectl", "logs"]:
            workload = "deployment" if "deployment/" in cmd[2] else "job"
            evidence = "" if workload == bad_log else f"NETWORK_POLICY_OK:{workload}\n"
            return SimpleNamespace(stdout=evidence)
        return SimpleNamespace(stdout="")

    monkeypatch.setattr(aws_rollout, "run_cmd", runner)
    monkeypatch.setattr(
        aws_rollout,
        "run_cmd_secret_stdin",
        lambda _cmd, *, secret_stdin: dry_run_code,
    )
    platform_image = _images()["platform"]

    with pytest.raises(RuntimeError, match=error):
        aws_rollout._verify_kubernetes_security_enforcement(platform_image)

    applied = [cmd for cmd in calls if cmd[:3] == ["kubectl", "apply", "-f"]]
    if policy_mode != "Fail" or dry_run_code == 0:
        assert applied == []
    else:
        assert len(applied) == 2
        assert any(cmd[:3] == ["kubectl", "delete", "deployment"] for cmd in calls)
        assert any(cmd[:3] == ["kubectl", "delete", "job"] for cmd in calls)


@pytest.mark.parametrize(
    "image",
    [
        "repo/platform:latest",
        "repo/platform@sha256:short",
        "repo/platform@sha256:" + ("g" * 64),
        "repo/platform@sha256:" + ("a" * 64) + ":tag",
    ],
)
def test_render_values_rejects_non_attested_image_identities(image):
    images = _images()
    images["platform"] = image
    config = _config()
    outputs = _terraform_outputs()

    with pytest.raises(ValueError, match="repository@sha256"):
        aws_rollout.render_aws_values(config, outputs, images, rds_ca_bundle=_RDS_CA)


def test_generated_outputs_cover_the_terraform_provisioner_env():
    # Independent Terraform-derived oracle (#1828 codex cycle 2): parse the range/portal
    # topology keys the eks-provisioner-env module actually re-supplies into the merged
    # runtime env, and assert every one is classified in the generated-output inventory. This
    # reads the real Terraform, so a new provisioner_env key that the Python inventory forgot
    # to classify fails here even though a fixture-derived oracle would stay green.
    import re

    from installation import runtime_inventory_aws as inv

    tf_path = Path(__file__).resolve().parents[3] / "platform/terraform/modules/portal/eks-provisioner-env/main.tf"
    block = re.search(r"provisioner_env\s*=\s*\{(.*?)\n\s*\}", tf_path.read_text(encoding="utf-8"), re.DOTALL)
    assert block is not None, "could not locate the provisioner_env block in the eks-provisioner-env module"
    terraform_keys = set(re.findall(r"^\s*([A-Z][A-Z0-9_]*)\s*=", block.group(1), re.MULTILINE))
    assert terraform_keys, "parsed no keys from the Terraform provisioner_env block"

    missing = terraform_keys - set(inv.AWS_GENERATED_RUNTIME_ENV_KEYS)
    assert not missing, f"Terraform provisioner_env keys missing from AWS_GENERATED_RUNTIME_ENV_KEYS: {sorted(missing)}"
    # The hydrated-secret key is excluded from the Terraform ConfigMap surface by design.
    assert "DC_DOMAIN_PASSWORD" not in terraform_keys


def test_generated_outputs_cover_the_terraform_channel_posture():
    """Every Channels key the EKS module emits is classified in the inventory (ADR-072)."""
    import re

    from installation import runtime_inventory_aws as inv

    tf_path = Path(__file__).resolve().parents[3] / "platform/terraform/modules/portal/eks/portal_channels.tf"
    block = re.search(r"channel_runtime_env\s*=\s*merge\((.*?)\n\s*\)", tf_path.read_text(encoding="utf-8"), re.DOTALL)
    assert block is not None, "could not locate channel_runtime_env in the eks module"
    terraform_keys = set(re.findall(r"\b([A-Z][A-Z0-9_]*)\s*=", block.group(1)))

    assert terraform_keys == set(inv.AWS_CHANNEL_RUNTIME_ENV_KEYS)


def test_generated_outputs_match_a_representative_render():
    # Renderer-transformation oracle (#1828): assert render_aws_values emits into the
    # ConfigMap-bound runtimeEnv exactly the classified bundle projection, and that the keys
    # it adds on top of its Terraform input are exactly the declared renderer-owned set. The
    # complementary Terraform-derived coverage (a new pass-through key) is asserted by
    # test_generated_outputs_cover_the_terraform_provisioner_env above.
    from installation import runtime_inventory_aws as inv
    from installation.contract import OutputKind
    from installation.registry import get_backend_bundle

    # What Terraform supplies into runtime_env: the complete emitted set minus the
    # renderer-owned keys (render_aws_values adds those itself and rejects them as input).
    terraform_supplied = sorted(inv.AWS_GENERATED_RUNTIME_ENV_KEYS - inv.AWS_RENDERER_OWNED_RUNTIME_ENV_KEYS)
    outputs = _terraform_outputs()
    outputs["runtime_env"] = {"value": {key: f"value-for-{key}" for key in terraform_supplied}}

    values = aws_rollout.render_aws_values(_config(), outputs, _images(), rds_ca_bundle=_RDS_CA)
    emitted = set(values["runtimeEnv"])

    bundle = get_backend_bundle("aws")
    projected = {o.name for o in bundle.generated_outputs if o.kind is OutputKind.RUNTIME_ENV}
    assert emitted == projected, f"bundle projection drifted from renderer output: {emitted ^ projected}"

    # The keys render_aws_values adds on top of the Terraform input must be exactly the
    # declared renderer-owned set — a new renderer-owned key that is not inventoried would
    # otherwise land in the ConfigMap unclassified.
    added_by_renderer = emitted - set(outputs["runtime_env"]["value"])
    assert added_by_renderer == set(inv.AWS_RENDERER_OWNED_RUNTIME_ENV_KEYS)

    # The hydrated-secret key never enters the ConfigMap-bound runtimeEnv.
    assert "DC_DOMAIN_PASSWORD" not in emitted


class PrimaryGroupFixture:
    """Model the EKS-owned group's lifecycle at the Terraform and AWS CLI boundaries."""

    group_id = "sg-0123456789abcdef0"

    def __init__(self, scenario):
        self.scenario = scenario
        self.defaults = {
            "sgr-0123456789abcdef0": {"CidrIpv4": "0.0.0.0/0"},
            "sgr-0123456789abcdef1": {"CidrIpv6": "::/0"},
        }
        self.rules = [
            {
                "GroupId": self.group_id,
                "SecurityGroupRuleId": "sgr-0123456789abcdef2",
                "IsEgress": False,
                "IpProtocol": "-1",
                "ReferencedGroupInfo": {"GroupId": self.group_id},
            },
            {
                "GroupId": "sg-0123456789abcdef1",
                "SecurityGroupRuleId": "sgr-0123456789abcdef3",
                "IsEgress": True,
                "IpProtocol": "-1",
                "CidrIpv4": "0.0.0.0/0",
            },
        ]
        self.scoped_rule = {
            "GroupId": self.group_id,
            "SecurityGroupRuleId": "sgr-0123456789abcdef4",
            "IsEgress": True,
            "IpProtocol": "tcp",
            "FromPort": 443,
            "ToPort": 443,
            "ReferencedGroupInfo": {"GroupId": self.group_id},
        }
        self.rules.append(
            {
                "GroupId": self.group_id,
                "SecurityGroupRuleId": "sgr-0123456789abcdef5",
                "IsEgress": True,
                "IpProtocol": "-1",
                "ReferencedGroupInfo": {"GroupId": self.group_id},
            }
        )
        self.expected_rules = [*self.rules, self.scoped_rule]
        if scenario == "first-install":
            self.rules.extend(
                {
                    "GroupId": self.group_id,
                    "SecurityGroupRuleId": rule_id,
                    "IsEgress": True,
                    "IpProtocol": "-1",
                    **destination,
                }
                for rule_id, destination in self.defaults.items()
            )
        else:
            self.rules.append(self.scoped_rule)

    def respond(self, cmd):
        if cmd[0] == "terraform" and cmd[2] == "output" and self.scoped_rule not in self.rules:
            return SimpleNamespace(stdout="{}", returncode=0)
        if cmd[0] == "terraform" and cmd[2] == "apply" and self.scoped_rule not in self.rules:
            self.rules.append(self.scoped_rule)
        if cmd[:3] == ["aws", "eks", "describe-cluster"]:
            cluster = {
                "endpoint": "https://private.example.test",
                "resourcesVpcConfig": {
                    "clusterSecurityGroupId": self.group_id,
                    "vpcId": _terraform_outputs()["bundle_outputs"]["value"]["vpc_id"],
                },
            }
            query = cmd[cmd.index("--query") + 1] if "--query" in cmd else None
            if query == "cluster.endpoint":
                return SimpleNamespace(stdout=cluster["endpoint"], returncode=0)
            if query == "cluster.resourcesVpcConfig.clusterSecurityGroupId":
                return SimpleNamespace(stdout=self.group_id, returncode=0)
            return SimpleNamespace(stdout=json.dumps({"cluster": cluster}), returncode=0)
        if cmd[:3] == ["aws", "ec2", "describe-security-group-rules"]:
            return SimpleNamespace(stdout=json.dumps({"SecurityGroupRules": self.rules}), returncode=0)
        if cmd[:3] == ["aws", "ec2", "revoke-security-group-egress"]:
            assert self.scoped_rule in self.rules, "Scoped rules must be installed before removing default egress."
            assert cmd[cmd.index("--group-id") + 1] == self.group_id
            revoked = set(cmd[cmd.index("--security-group-rule-ids") + 1 :])
            assert revoked and revoked <= self.defaults.keys()
            present = {rule["SecurityGroupRuleId"] for rule in self.rules}
            assert revoked <= present, "Default egress was already removed."
            self.rules[:] = [rule for rule in self.rules if rule["SecurityGroupRuleId"] not in revoked]
            return SimpleNamespace(stdout='{"Return": true}', returncode=0)
        return None

    def assert_reconciled(self, calls):
        if self.scenario is None:
            return
        assert self.rules == self.expected_rules, (
            "Deployment left unrestricted egress on the EKS primary group or removed a rule it did not own."
        )
        readbacks = [
            index for index, cmd in enumerate(calls) if cmd[:3] == ["aws", "ec2", "describe-security-group-rules"]
        ]
        applies = [index for index, cmd in enumerate(calls) if cmd[0] == "terraform" and cmd[2] == "apply"]
        assert any(applies[-2] < read < applies[-1] for read in readbacks)
        assert any(read > applies[-1] for read in readbacks)
        if self.scenario == "first-install":
            revoked = next(
                index for index, cmd in enumerate(calls) if cmd[:3] == ["aws", "ec2", "revoke-security-group-egress"]
            )
            assert len(applies) == 3 and applies[0] < revoked < applies[1]


@pytest.mark.parametrize(
    ("policy_enabled", "primary_egress"),
    [(False, None), (True, None), (False, "first-install"), (False, "already-scoped")],
)
def test_deploy_sequence_uses_saved_plan_bounded_access_and_atomic_helm(
    tmp_path, monkeypatch, policy_enabled, primary_egress
):
    config_path = tmp_path / "shifter.yaml"
    config_path.write_text("placeholder")
    image_path = tmp_path / "images.json"
    image_path.write_text(json.dumps(_images()))
    backend_config_path = tmp_path / "dev.s3.tfbackend"
    backend_config_path.write_text('bucket = "state"\n')
    terraform_inputs_path = tmp_path / "eks.tfvars.json"
    terraform_inputs_path.write_text(json.dumps(_terraform_inputs()))
    calls: list[list[str]] = []
    manifests: list[dict[str, object]] = []
    secret_stdin_calls: list[tuple[list[str], str]] = []
    health_calls: list[tuple[list[str], str]] = []
    outputs_json = json.dumps(_terraform_outputs())

    ceremony: list[str] = []
    egress = PrimaryGroupFixture(primary_egress)

    def _runner(cmd, **kwargs):
        calls.append(cmd)
        response = egress.respond(cmd)
        if response is not None:
            return response
        if cmd[:3] == ["kubectl", "apply", "-f"]:
            manifests.append(json.loads(Path(cmd[cmd.index("-f") + 1]).read_text()))
        if cmd[:3] == ["aws", "secretsmanager", "get-secret-value"]:
            secret_id = cmd[cmd.index("--secret-id") + 1]
            if "guacamole-json-auth" in secret_id:
                return SimpleNamespace(stdout="deadbeef" * 8 + "\n", returncode=0)
            if "guacamole-db" in secret_id:
                payload = {"username": "guacamole_admin", "password": "guac-pw", "dbname": "guacamole"}
                return SimpleNamespace(stdout=json.dumps(payload) + "\n", returncode=0)
            return SimpleNamespace(stdout="{}\n", returncode=0)
        return SimpleNamespace(stdout=outputs_json, returncode=0)

    runner = Mock(side_effect=_runner)
    monkeypatch.setattr(aws_rollout, "load_root_config", lambda _path: _config())
    monkeypatch.setattr(aws_rollout, "run_cmd", runner)

    def _secret_stdin(cmd, *, secret_stdin):
        secret_stdin_calls.append((cmd, secret_stdin))
        if cmd[:4] == ["helm", "upgrade", "--install", "shifter"]:
            ceremony.append("helm upgrade")
        return 0

    monkeypatch.setattr(aws_rollout, "run_cmd_secret_stdin", _secret_stdin)
    irsa_verify = Mock()
    monkeypatch.setattr(aws_rollout, "_verify_effective_irsa", irsa_verify)
    security_verify = Mock()
    monkeypatch.setattr(aws_rollout, "_verify_kubernetes_security_enforcement", security_verify)
    import contextlib

    import gcp_catalog
    import gcp_identity_cutover
    import gcp_process

    package = tmp_path / "openfga-rotation.zip"
    package.write_bytes(b"synthetic package")
    monkeypatch.setattr(aws_rollout.openfga_rotation_package, "fetch_rds_ca_bundle", lambda region: _RDS_CA)
    monkeypatch.setattr(aws_rollout.openfga_rotation_package, "build_rotation_package", lambda workdir, bundle: package)
    # A credential-only update republishes the policy credentials on an activated installation.
    monkeypatch.setattr(
        aws_rollout.aws_native_identity, "publish_policy_credentials", lambda *args, **kwargs: policy_enabled
    )
    # The cutover applies the rendered portal ServiceAccount before Helm runs.
    portal_account = {
        "apiVersion": "v1",
        "kind": "ServiceAccount",
        "metadata": {"name": "portal", "namespace": "shifter-system"},
    }

    class _Process:
        def run(self, argv, **kwargs):
            ceremony.append(" ".join(argv[:2]))
            if argv[0] == "curl":
                health_calls.append((argv, kwargs["input_text"]))
            if argv[:2] == ["helm", "template"]:
                return SimpleNamespace(stdout=json.dumps(portal_account), returncode=0)
            if argv[:2] == ["kubectl", "get"]:
                live = {"items": [{"metadata": portal_account["metadata"]}]}
                return SimpleNamespace(stdout=json.dumps(live), returncode=0)
            return SimpleNamespace(stdout="", returncode=0)

    @contextlib.contextmanager
    def _boundary(process, documents, workdir, *, cutover_facts=None, bootstrap_facts=None):
        ceremony.append("boundary")
        yield SimpleNamespace(required=False, manifest="")
        ceremony.append("boundary-exit")

    monkeypatch.setattr(gcp_process, "ProcessRunner", _Process)
    monkeypatch.setattr(gcp_identity_cutover, "identity_cutover_boundary", _boundary)
    monkeypatch.setattr(
        gcp_identity_cutover, "activate_identity_cutover", lambda process, run: ceremony.append("activate")
    )
    monkeypatch.setattr(gcp_catalog, "initialize_catalog", lambda *args, **kwargs: ceremony.append("catalog"))

    evidence = aws_rollout.deploy_eks(
        config_path,
        image_path,
        backend_config_path=backend_config_path,
        terraform_inputs_path=terraform_inputs_path,
        aws_profile="operator",
        dry_run=False,
    )

    egress.assert_reconciled(calls)

    terraform_root = str(aws_rollout.eks_root())
    assert [
        "terraform",
        f"-chdir={terraform_root}",
        "init",
        "-input=false",
        "-reconfigure",
        f"-backend-config={backend_config_path}",
    ] in calls
    plans = [
        index
        for index, cmd in enumerate(calls)
        if cmd[:3] == ["terraform", f"-chdir={terraform_root}", "plan"]
        and not any(arg.startswith("-target=") for arg in cmd)
    ]
    # First install: the schedules wait until the provisioning Job has created the logins.
    assert [calls[index] for index in plans] == [
        [
            "terraform",
            f"-chdir={terraform_root}",
            "plan",
            "-input=false",
            f"-var-file={terraform_inputs_path}",
            f"-var=openfga_rotation_package={package.resolve()}",
            f"-var=openfga_rotation_schedule={value}",
            "-out=shifter-eks.tfplan",
        ]
        for value in ("false", "true")
    ]
    provision = next(
        index for index, cmd in enumerate(calls) if "job/guacamole-db-provision" in cmd and cmd[1] == "wait"
    )
    assert plans[0] < provision < plans[1]
    # The cutover ceremony brackets migration and the release; catalog setup follows.
    # Helm adopts the objects the cutover created, then installs the release.
    assert ceremony == [
        "helm template",
        "boundary",
        "activate",
        "kubectl get",
        "kubectl label",
        "kubectl annotate",
        "helm upgrade",
        # Without a cutover, the policy servers restart to load republished credentials.
        *(["kubectl rollout"] * 4 if policy_enabled else []),
        "boundary-exit",
        "curl --fail",
        "catalog",
    ]
    assert ["terraform", f"-chdir={terraform_root}", "apply", "shifter-eks.tfplan"] in calls
    # The private API endpoint is unresolvable from the runner VPC (service-owned
    # hosted zone), so the deploy reaches it by control-plane ENI IP over the
    # runner<->EKS peering, with tls-server-name preserving cert validation and the
    # bounded cluster-access role for auth (no public ingress).
    assert any(cmd[:3] == ["aws", "ec2", "describe-network-interfaces"] for cmd in calls)
    kubeconfig_path = os.environ.get("KUBECONFIG")
    assert kubeconfig_path is not None
    built = json.loads(Path(kubeconfig_path).read_text())
    built_cluster = built["clusters"][0]["cluster"]
    assert built_cluster["server"].startswith("https://") and built_cluster["server"].endswith(":443")
    assert built_cluster["tls-server-name"]
    assert built_cluster["certificate-authority-data"]
    # Auth is the deploy role directly (it holds the cluster's ClusterAdmin access
    # entry). No --role-arn: passing the deploy role there self-assumes and fails
    # with AssumeRole AccessDenied.
    exec_config = built["users"][0]["user"]["exec"]
    exec_args = exec_config["args"]
    assert "get-token" in exec_args and "--cluster-name" in exec_args
    assert "--role-arn" not in exec_args
    assert exec_config["env"] == [
        {"name": "AWS_REGION", "value": "us-east-2"},
        {"name": "AWS_DEFAULT_REGION", "value": "us-east-2"},
    ]
    regional_calls = [call for call in runner.call_args_list if call.args[0][0] == "aws"]
    assert {call.args[0][2] for call in regional_calls} == {
        "describe-cluster",
        "describe-network-interfaces",
        "describe-security-group-rules",
        *(["revoke-security-group-egress"] if primary_egress == "first-install" else []),
        "get-secret-value",
        "wait",
    }
    assert all(call.kwargs["aws_region"] == "us-east-2" for call in regional_calls)
    assert all("--region" not in call.args[0] for call in regional_calls)
    assert health_calls == [
        (
            ["curl", "--fail", "--silent", "--show-error", "--max-time", "30", "--config", "-"],
            'url = "https://shifter.example.com/health/"\n',
        )
    ]
    expected_addons = {
        "vpc-cni",
        "aws-ebs-csi-driver",
        "aws-efs-csi-driver",
        "coredns",
        "kube-proxy",
        "aws-secrets-store-csi-driver-provider",
    }
    waited_addons = {
        cmd[cmd.index("--addon-name") + 1]
        for cmd in calls
        if cmd[:3] == ["aws", "eks", "wait"] and "--addon-name" in cmd
    }
    assert waited_addons == expected_addons
    # On-disk `kubectl apply -f <file>` carries only non-secret manifests (two
    # platform-namespace manifests + the guacamole provisioner ServiceAccount and Job).
    assert sum(cmd[:3] == ["kubectl", "apply", "-f"] for cmd in calls) == 4
    # Secret- and reference-bearing manifests are streamed to kubectl over stdin, never
    # written to disk (#1826 CodeQL clear-text-storage fix): the guacamole-runtime Secret
    # and the migration prerequisites + Job all go through `kubectl apply -f -`.
    stdin_applied = [
        json.loads(secret_stdin)
        for cmd, secret_stdin in secret_stdin_calls
        if cmd[:4] == ["kubectl", "apply", "-f", "-"]
    ]
    assert any(m.get("kind") == "Secret" for m in stdin_applied)  # guacamole-runtime Secret, via stdin
    assert not any(m.get("kind") == "Secret" for m in manifests)  # never written to a temp file
    # The dedicated pre-helm migration Job (#1826) runs the single schema migration +
    # content bootstrap, is awaited to completion, and is deleted afterward.
    assert any(cmd[:2] == ["kubectl", "wait"] and f"job/{aws_rollout._MIGRATION_JOB}" in cmd for cmd in calls)
    assert any(cmd[:4] == ["kubectl", "delete", "job", aws_rollout._MIGRATION_JOB] for cmd in calls)
    migration_manifests = [
        m
        for m in stdin_applied
        if m.get("kind") == "List"
        and any(item.get("metadata", {}).get("name") == "platform-runtime" for item in m.get("items", []))
    ]
    assert len(migration_manifests) == 1
    migration_items = {item["kind"]: item for item in migration_manifests[0]["items"]}
    # The SA + ConfigMap carry Helm-ownership metadata so the chart adopts them.
    for item in migration_items.values():
        assert item["metadata"]["annotations"]["meta.helm.sh/release-name"] == "shifter"
        assert item["metadata"]["labels"]["app.kubernetes.io/managed-by"] == "Helm"
    assert migration_items["ServiceAccount"]["metadata"]["annotations"]["eks.amazonaws.com/role-arn"].endswith(
        "shifter-dev-migrator"
    )
    # The shared ConfigMap carries the app reference only; the master database
    # reference reaches only the owner Jobs (#2313).
    migration_cfg = migration_items["ConfigMap"]["data"]
    assert migration_cfg["SKIP_MIGRATIONS"] == "1"
    assert migration_cfg["APP_SECRET_ID"] and "DB_SECRET_ID" not in migration_cfg
    # The Job overrides SKIP_MIGRATIONS to "" so the entrypoint migrates once.
    migrate_job = next(
        m for m in stdin_applied if m.get("kind") == "Job" and m["metadata"]["name"] == aws_rollout._MIGRATION_JOB
    )
    job_env = {e["name"]: e.get("value") for e in migrate_job["spec"]["template"]["spec"]["containers"][0]["env"]}
    assert job_env["SKIP_MIGRATIONS"] == ""
    assert job_env["DB_SECRET_ID"].endswith("/database-ab")
    assert job_env["DB_IAM_AUTH_RUNTIME"] == "false"
    # The owner Job runs before identity activation, so it skips the runtime gate.
    assert job_env["SHIFTER_IDENTITY_MAINTENANCE"] == "true"
    assert json.loads(job_env["AWS_DATABASE_IAM_USERS_JSON"])["portal"] == "portal_web"
    # Catalog content follows identity activation; the schema Job never initializes it.
    assert migrate_job["spec"]["template"]["spec"]["containers"][0]["args"][-1] == (
        "python manage.py reconcile_aws_database_duties && python manage.py seed_raes_image_registry"
        " && python manage.py acquire_feature_artifacts"
    )
    # Guacamole provisioning: the guacamole-db + json-auth secrets are read, and the
    # provisioner Job is awaited to completion before Helm runs.
    read_secret_ids = [
        cmd[cmd.index("--secret-id") + 1]
        for cmd in calls
        if cmd[:3] == ["aws", "secretsmanager", "get-secret-value"] and "--secret-id" in cmd
    ]
    assert any("guacamole-db" in sid for sid in read_secret_ids)
    assert any("guacamole-json-auth" in sid for sid in read_secret_ids)
    assert any(cmd[:2] == ["kubectl", "wait"] and "job/guacamole-db-provision" in cmd for cmd in calls)
    # The provisioning Job sends the master password only over verified TLS.
    provision_job = next(
        m for m in manifests if m.get("kind") == "Job" and m["metadata"]["name"] == "guacamole-db-provision"
    )
    provision_env = {e["name"]: e["value"] for e in provision_job["spec"]["template"]["spec"]["containers"][0]["env"]}
    assert provision_env["DB_SSLMODE"] == "verify-full"
    assert base64.b64decode(provision_env["DB_SSL_ROOT_CERT_PEM_B64"]) == _RDS_CA
    controller_cmd, controller_values = next(
        (cmd, json.loads(values))
        for cmd, values in secret_stdin_calls
        if cmd[:4] == ["helm", "upgrade", "--install", "aws-load-balancer-controller"]
    )
    assert controller_cmd[controller_cmd.index("--version") + 1] == "3.2.2"
    assert controller_values["region"] == "us-east-2"
    assert controller_values["clusterName"] == "shifter-dev-eks"
    assert [
        "kubectl",
        "rollout",
        "status",
        "deployment/aws-load-balancer-controller",
        "--namespace",
        "kube-system",
        "--timeout=5m",
    ] in calls
    autoscaler_cmd, autoscaler_values = next(
        (cmd, json.loads(values))
        for cmd, values in secret_stdin_calls
        if cmd[:4] == ["helm", "upgrade", "--install", "cluster-autoscaler"]
    )
    assert "autoscaler/cluster-autoscaler" in autoscaler_cmd
    assert "--version" in autoscaler_cmd
    assert autoscaler_values["autoDiscovery"]["clusterName"] == "shifter-dev-eks"
    assert autoscaler_values["awsRegion"] == "us-east-2"
    assert [
        "kubectl",
        "rollout",
        "status",
        "deployment/cluster-autoscaler-aws-cluster-autoscaler",
        "--namespace",
        "kube-system",
        "--timeout=5m",
    ] in calls
    assert any(
        cmd[:4] == ["helm", "upgrade", "--install", "shifter"] and {"--atomic", "--wait", "--values", "-"} <= set(cmd)
        for cmd, _values in secret_stdin_calls
    )
    helm_values_calls = [
        values for cmd, values in secret_stdin_calls if cmd[:2] == ["helm", "lint"] or cmd[3:4] == ["shifter"]
    ]
    apply_stdin_calls = [values for cmd, values in secret_stdin_calls if cmd[:4] == ["kubectl", "apply", "-f", "-"]]
    assert len(helm_values_calls) == 2  # helm lint + upgrade --install; template feeds the ceremony
    assert len(apply_stdin_calls) == 3  # guacamole-runtime Secret + migration prerequisites + Job, over stdin
    # Helm values stream the secret references over stdin, never argv or disk.
    assert all('"secretReferences"' in values for values in helm_values_calls)
    # Secret references never reach run_cmd argv (they flow only through the stdin path).
    assert not any("shifter/dev/app" in token for call in calls for token in call)
    assert not any("destroy" in cmd for cmd in calls)
    irsa_verify.assert_called_once()
    security_verify.assert_called_once()
    assert evidence["backend"] == "aws"
    assert evidence["profile"] == "dev"
    assert evidence["health_url"] == "https://shifter.example.com/health/"


def test_teardown_is_scoped_to_the_eks_root_and_fails_without_valid_aws_config(tmp_path, monkeypatch):
    config_path = tmp_path / "shifter.yaml"
    config_path.write_text("placeholder")
    calls: list[list[str]] = []
    monkeypatch.setattr(aws_rollout, "load_root_config", lambda _path: _config())
    monkeypatch.setattr(aws_rollout, "run_cmd", lambda cmd, **kwargs: calls.append(cmd))
    backend_config_path = tmp_path / "dev.s3.tfbackend"
    backend_config_path.write_text('bucket = "state"\n')
    terraform_inputs_path = tmp_path / "eks.tfvars.json"
    terraform_inputs_path.write_text(json.dumps(_terraform_inputs()))

    aws_rollout.teardown_eks(
        config_path,
        backend_config_path=backend_config_path,
        terraform_inputs_path=terraform_inputs_path,
        aws_profile="operator",
        dry_run=False,
    )

    root = str(aws_rollout.eks_root())
    assert calls[0][:4] == ["helm", "uninstall", "shifter", "--namespace"]
    assert [
        "terraform",
        f"-chdir={root}",
        "init",
        "-input=false",
        "-reconfigure",
        f"-backend-config={backend_config_path}",
    ] in calls
    assert [
        "terraform",
        f"-chdir={root}",
        "destroy",
        "-auto-approve",
        f"-var-file={terraform_inputs_path}",
    ] in calls
    # Signed packages live in S3, so teardown needs no local rotation package.
    assert not any(token.startswith("-var=openfga_rotation_package=") for call in calls for token in call)
    assert not any("/portal" in token or "/range" in token for call in calls for token in call)


def test_protected_input_reader_rejects_paths_outside_approved_roots(tmp_path):
    approved_root = tmp_path / "approved"
    approved_root.mkdir()
    outside = tmp_path / "outside.json"
    outside.write_text("{}")

    with pytest.raises(ValueError, match="approved protected-input root"):
        aws_rollout._read_json_mapping(
            outside,
            label="test input",
            allowed_roots=(approved_root,),
        )


def test_protected_input_reader_rejects_symbolic_links(tmp_path):
    target = tmp_path / "target.json"
    target.write_text("{}")
    link = tmp_path / "link.json"
    link.symlink_to(target)

    with pytest.raises(ValueError, match="symbolic link"):
        aws_rollout._read_json_mapping(
            link,
            label="test input",
            allowed_roots=(tmp_path,),
        )


# --- Negative-path coverage for the deploy-safety guards (#1828 test-quality cycle 1) ------
# These lock the failure branches of the aws_rollout validation guards: replacing any raise below
# with a no-op must fail a test. Without them a refactor could silently drop the region/domain
# cross-check that stops a mismatched Terraform var-file from applying against the wrong
# shifter.yaml, the protected-input JSON hardening, or the IRSA precondition checks.


def test_validate_config_rejects_non_aws_backend():
    config = _config()
    config.backend = "gcp"
    with pytest.raises(ValueError, match=r"requires shifter\.yaml backend: aws"):
        aws_rollout._validate_config(config)


def test_validate_config_rejects_unsupported_profile():
    config = _config()
    config.deployment.profile = "staging"
    with pytest.raises(ValueError, match="supports only dev and prod"):
        aws_rollout._validate_config(config)


def test_validate_terraform_inputs_rejects_missing_required_key(tmp_path):
    payload = _terraform_inputs()
    del payload["domain_name"]
    inputs = tmp_path / "eks.tfvars.json"
    inputs.write_text(json.dumps(payload), encoding="utf-8")
    config = _config()
    with pytest.raises(ValueError, match="input file is missing"):
        aws_rollout._validate_terraform_inputs(inputs, config, allowed_roots=(tmp_path,))


def test_validate_terraform_inputs_rejects_region_mismatch(tmp_path):
    payload = _terraform_inputs()
    payload["aws_region"] = "us-west-2"  # shifter.yaml settings.region is us-east-2
    inputs = tmp_path / "eks.tfvars.json"
    inputs.write_text(json.dumps(payload), encoding="utf-8")
    config = _config()
    with pytest.raises(ValueError, match=r"region does not match shifter\.yaml"):
        aws_rollout._validate_terraform_inputs(inputs, config, allowed_roots=(tmp_path,))


def test_validate_terraform_inputs_rejects_domain_mismatch(tmp_path):
    payload = _terraform_inputs()
    payload["domain_name"] = "attacker.example.net"  # shifter.yaml domain is shifter.example.com
    inputs = tmp_path / "eks.tfvars.json"
    inputs.write_text(json.dumps(payload), encoding="utf-8")
    config = _config()
    with pytest.raises(ValueError, match=r"domain does not match shifter\.yaml"):
        aws_rollout._validate_terraform_inputs(inputs, config, allowed_roots=(tmp_path,))


def test_read_json_mapping_rejects_non_json_suffix(tmp_path):
    bad = tmp_path / "inputs.txt"
    bad.write_text("{}")
    with pytest.raises(ValueError, match=r"must use a \.json suffix"):
        aws_rollout._read_json_mapping(bad, label="test input", allowed_roots=(tmp_path,))


def test_read_json_mapping_rejects_oversized_file(tmp_path):
    big = tmp_path / "big.json"
    big.write_text("x" * (aws_rollout._MAX_PROTECTED_JSON_BYTES + 1))
    with pytest.raises(ValueError, match="exceeds the"):
        aws_rollout._read_json_mapping(big, label="test input", allowed_roots=(tmp_path,))


def test_read_json_mapping_rejects_invalid_json(tmp_path):
    bad = tmp_path / "bad.json"
    bad.write_text("{ not valid json")
    with pytest.raises(ValueError, match="must be valid JSON"):
        aws_rollout._read_json_mapping(bad, label="test input", allowed_roots=(tmp_path,))


def test_read_json_mapping_rejects_non_object_payload(tmp_path):
    arr = tmp_path / "arr.json"
    arr.write_text("[1, 2, 3]")
    with pytest.raises(ValueError, match="must contain a JSON object"):
        aws_rollout._read_json_mapping(arr, label="test input", allowed_roots=(tmp_path,))


def test_verify_effective_irsa_rejects_missing_probe_identity():
    roles = dict.fromkeys(aws_rollout._IRSA_PROBE_IDENTITIES, "arn:aws:iam::123456789012:role/x")
    del roles["provisioner"]
    with pytest.raises(ValueError, match="missing IRSA probe identities"):
        aws_rollout._verify_effective_irsa(roles, "repo@sha256:" + "a" * 64)


def test_verify_effective_irsa_rejects_non_string_role_arn():
    roles = dict.fromkeys(aws_rollout._IRSA_PROBE_IDENTITIES, "arn:aws:iam::123456789012:role/x")
    roles["provisioner"] = 12345
    with pytest.raises(ValueError, match="must be strings"):
        aws_rollout._verify_effective_irsa(roles, "repo@sha256:" + "a" * 64)


def test_cli_exposes_the_github_less_aws_lifecycle_commands(monkeypatch):
    import cli

    parser = cli._build_parser()
    deploy = parser.parse_args(["aws-deploy", "--store", "s3://example-config", "--profile", "operator"])
    destroy = parser.parse_args(["aws-destroy", "--inputs", "bundle", "--confirm", "example"])

    assert deploy.command == "aws-deploy"
    assert destroy.command == "aws-destroy"
    assert not hasattr(deploy, "branch")
    for removed in ("eks-deploy", "eks-teardown", "bootstrap", "terraform", "full"):
        with pytest.raises(SystemExit):
            parser.parse_args([removed])


def test_aws_eks_module_import_does_not_depend_on_caller_cwd(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    monkeypatch.syspath_prepend(str(Path(aws_rollout.__file__).parent))
    sys.modules.pop("aws_rollout", None)
    __import__("aws_rollout")


def test_validated_runtime_env_allows_empty_optional_but_rejects_empty_required():
    # Optional keys (e.g. DC_DOMAIN_NAME with no Windows DC scenario) may be empty
    # by the Terraform contract; required keys must be present and non-empty.
    from installation.runtime_inventory_aws import AWS_EKS_REQUIRED_RUNTIME_ENV_KEYS

    base = {key: f"value-for-{key}" for key in AWS_EKS_REQUIRED_RUNTIME_ENV_KEYS}

    ok = {**base, "DC_DOMAIN_NAME": ""}
    result = aws_rollout._validated_runtime_env({"runtime_env": {"value": ok}})
    assert result["DC_DOMAIN_NAME"] == ""

    bad = {**base, "AWS_REGION": ""}
    with pytest.raises(ValueError, match="must be non-empty"):
        aws_rollout._validated_runtime_env({"runtime_env": {"value": bad}})


def test_runtime_plugin_pool_labeler_follows_the_pool_toggle():
    """The trusted node-pool labeler (#2526) renders only with the plugin pool's node role."""
    disabled = aws_rollout.render_aws_values(_config(), _terraform_outputs(), _images(), rds_ca_bundle=_RDS_CA)
    assert disabled["runtimePluginPool"] == {"labeler": {"enabled": False, "nodeGroupAsg": ""}}
    assert "nodePoolLabeler" not in disabled["identity"]["serviceAccountRoleArns"]

    outputs = _terraform_outputs()
    labeler = "arn:aws:iam::123456789012:role/shifter-dev-node-pool-labeler"
    node_group = "eks-runtime-plugins-1234-abcd"
    outputs["workload_role_arns"]["value"]["nodePoolLabeler"] = labeler
    outputs["runtime_plugin_node_group_asg"] = {"value": node_group}
    enabled = aws_rollout.render_aws_values(_config(), outputs, _images(), rds_ca_bundle=_RDS_CA)
    assert enabled["runtimePluginPool"] == {"labeler": {"enabled": True, "nodeGroupAsg": node_group}}
    assert enabled["identity"]["serviceAccountRoleArns"]["nodePoolLabeler"] == labeler

    # Exactly one of the identity and the pool role means a misconfigured environment.
    del outputs["runtime_plugin_node_group_asg"]
    with pytest.raises(ValueError, match="enabled together"):
        aws_rollout.render_aws_values(_config(), outputs, _images(), rds_ca_bundle=_RDS_CA)
    pool_only = _terraform_outputs()
    pool_only["runtime_plugin_node_group_asg"] = {"value": node_group}
    with pytest.raises(ValueError, match="enabled together"):
        aws_rollout.render_aws_values(_config(), pool_only, _images(), rds_ca_bundle=_RDS_CA)


def test_feature_artifact_acquisition_is_enabled_only_by_the_acquirer_identity(monkeypatch):
    """The artifactAcquirer role enables acquisition Jobs (#2463); without it they stay off."""
    disabled = aws_rollout.render_aws_values(_config(), _terraform_outputs(), _images(), rds_ca_bundle=_RDS_CA)
    assert disabled["capabilities"]["featureArtifactAcquisition"] is False
    assert disabled["runtimeEnv"]["FEATURE_ARTIFACT_JOB_IMAGE"] == ""
    assert "artifactAcquirer" not in disabled["identity"]["serviceAccountRoleArns"]

    outputs = _terraform_outputs()
    acquirer = "arn:aws:iam::123456789012:role/shifter-dev-artifact-acquirer"
    outputs["workload_role_arns"]["value"]["artifactAcquirer"] = acquirer
    enabled = aws_rollout.render_aws_values(_config(), outputs, _images(), rds_ca_bundle=_RDS_CA)
    assert enabled["capabilities"]["featureArtifactAcquisition"] is True
    assert enabled["runtimeEnv"]["FEATURE_ARTIFACT_JOB_IMAGE"] == _images()["platform"]
    assert enabled["identity"]["serviceAccountRoleArns"]["artifactAcquirer"] == acquirer

    images = _images()
    images.pop("platform")
    with pytest.raises(ValueError, match="platform"):
        aws_rollout.render_aws_values(_config(), outputs, images, rds_ca_bundle=_RDS_CA)

    probed: list[tuple[str, str]] = []

    def runner(cmd, **_kwargs):
        if cmd[:3] == ["kubectl", "apply", "-f"]:
            manifest = json.loads(Path(cmd[3]).read_text())
            probed.append((manifest["metadata"]["namespace"], manifest["spec"]["serviceAccountName"]))
            runner.identity = manifest["metadata"]["labels"]["shifter.dev/irsa-check"]
        if cmd[:2] == ["kubectl", "logs"]:
            return SimpleNamespace(stdout=f"IRSA_OK:{runner.identity}\n")
        return SimpleNamespace(stdout="")

    monkeypatch.setattr(aws_rollout, "run_cmd", runner)
    aws_rollout._verify_effective_irsa(outputs["workload_role_arns"]["value"], _images()["platform"])
    assert ("shifter-acquisition", "artifact-acquirer") in probed


def test_applied_rotation_schedules_stay_on_in_one_plan(tmp_path, monkeypatch):
    calls: list[list[str]] = []

    def runner(cmd, **kwargs):
        calls.append(cmd)
        if cmd[-2:] == ["output", "-json"]:
            outputs = {**_terraform_outputs(), "openfga_rotation_scheduled": {"value": True}}
            return SimpleNamespace(stdout=json.dumps(outputs), returncode=0)
        if cmd[2] == "show":
            return SimpleNamespace(stdout='{"resource_changes": []}')
        return SimpleNamespace(stdout="", returncode=0)

    monkeypatch.setattr(aws_rollout, "run_cmd", runner)
    monkeypatch.setattr(aws_rollout, "_reconcile_primary_egress", Mock())
    package = tmp_path / "openfga-rotation.zip"
    scheduled = aws_rollout._apply_eks_terraform(
        tmp_path,
        backend_config=tmp_path / "dev.s3.tfbackend",
        terraform_inputs=tmp_path / "eks.tfvars.json",
        rotation_package=package,
        target=aws_rollout.AwsTarget("", "us-east-2"),
        dry_run=False,
    )
    assert scheduled is True
    plan = next(cmd for cmd in calls if "plan" in cmd)
    assert "-var=openfga_rotation_schedule=true" in plan


def test_new_cluster_applies_and_reconciles_egress_before_the_full_plan(tmp_path, monkeypatch):
    commands = []
    calls = iter([{}, {"primary_group_egress": {"value": {}}}])

    def run(cmd, **kwargs):
        commands.append(cmd[2:])
        if cmd[2] == "output":
            return SimpleNamespace(stdout=json.dumps(next(calls)))
        if cmd[2] == "show":
            return SimpleNamespace(stdout='{"resource_changes": []}')
        return SimpleNamespace(stdout="")

    def reconcile(outputs, **kwargs):
        assert "primary_group_egress" in outputs
        commands.append(["reconcile"])

    monkeypatch.setattr(aws_rollout, "run_cmd", run)
    monkeypatch.setattr(aws_rollout, "_reconcile_primary_egress", reconcile)
    aws_rollout._apply_eks_terraform(
        tmp_path,
        backend_config=tmp_path / "state.s3.tfbackend",
        terraform_inputs=tmp_path / "aws.tfvars.json",
        rotation_package=tmp_path / "rotation.zip",
        target=aws_rollout.AwsTarget("", "us-east-2"),
        dry_run=False,
    )
    assert [command[0] for command in commands] == [
        "init",
        "output",
        "plan",
        "apply",
        "output",
        "reconcile",
        "plan",
        "show",
        "apply",
    ]
    assert commands[2][-1] == "-target=module.eks.terraform_data.primary_group_egress"
    assert not any(arg.startswith("-target=") for arg in commands[6])


@pytest.mark.parametrize("converges", [True, False])
def test_cluster_replacement_reconciles_new_egress_before_full_apply(tmp_path, monkeypatch, converges):
    commands = []
    replacement = {
        "resource_changes": [
            {"address": "module.eks.aws_eks_cluster.this", "change": {"actions": ["delete", "create"]}},
        ]
    }
    plans = iter([replacement, {"resource_changes": []} if converges else replacement])

    def run(cmd, **kwargs):
        commands.append(cmd[2:])
        if cmd[2] == "output":
            return SimpleNamespace(stdout=json.dumps({"primary_group_egress": {"value": {}}}))
        if cmd[2] == "show":
            return SimpleNamespace(stdout=json.dumps(next(plans)))
        return SimpleNamespace(stdout="")

    def reconcile(_outputs, **_kwargs):
        commands.append(["reconcile"])

    monkeypatch.setattr(aws_rollout, "run_cmd", run)
    monkeypatch.setattr(aws_rollout, "_reconcile_primary_egress", reconcile)
    args = {
        "backend_config": tmp_path / "state.s3.tfbackend",
        "terraform_inputs": tmp_path / "aws.tfvars.json",
        "rotation_package": tmp_path / "rotation.zip",
        "target": aws_rollout.AwsTarget("", "us-east-2"),
        "dry_run": False,
    }
    if converges:
        aws_rollout._apply_eks_terraform(tmp_path, **args)
    else:
        with pytest.raises(ValueError, match="still creates an EKS cluster"):
            aws_rollout._apply_eks_terraform(tmp_path, **args)
    assert commands[5][-1] == "-target=module.eks.terraform_data.primary_group_egress"
    sequence = ["init", "output", "reconcile", "plan", "show", "plan", "apply", "output", "reconcile", "plan", "show"]
    assert [command[0] for command in commands] == sequence + (["apply"] if converges else [])


def test_first_publication_status_probe_gets_the_portal_rds_iam_login(tmp_path):
    """The unbound cutover probe clones portal-web, so it must carry its own RDS IAM login."""
    from installation.gcp_identity_cutover import render

    # Other tests redirect the repository root, so locate the chart from this file.
    chart = Path(__file__).resolve().parents[3] / "platform" / "charts" / "shifter"
    secret_prefix = "arn:aws:secretsmanager:us-east-2:123456789012:secret:shifter/dev/eks"
    values = {
        "rdsIam": {
            "enabled": True,
            "databaseUsers": {
                "portal": "portal_web",
                "workers": "portal_workers",
                "ctf-scheduler": "ctf_scheduler",
                "provisioner-launcher": "provisioner_launcher",
            },
        },
        "runtimeEnv": {"AWS_REGION": "us-east-2"},
        "identity": {"serviceAccountRoleArns": {"policyCredentialRefresh": "arn:aws:iam::123456789012:role/refresh"}},
        "network": {"kubernetesApiCidrs": ["10.42.0.0/24"]},
        # Documented first publication: OpenFGA runs, store and model are not yet published.
        "openfga": {
            "enabled": True,
            "storeId": "",
            "modelId": "",
            "databaseCidrs": ["10.0.0.0/16"],
            "runtimeDatabaseUser": "openfga_runtime",
            "adminDatabaseUser": "openfga_admin",
            "migrationDatabaseUser": "openfga_migrator",
            "passwordDatastore": {
                "enabled": True,
                "host": "db.example.test",
                "caBundleB64": base64.b64encode(b"synthetic-ca").decode(),
                "secretArns": {
                    duty: f"{secret_prefix}/openfga-{duty}-datastore" for duty in ("runtime", "admin", "migrator")
                },
            },
        },
    }
    generated = tmp_path / "values.json"
    generated.write_text(json.dumps(values))
    rendered = subprocess.run(
        ["helm", "template", "shifter", str(chart), "-f", str(chart / "values-aws-dev.yaml"), "-f", str(generated)],
        check=True,
        capture_output=True,
        text=True,
    ).stdout
    job = render(rendered, job_name="identity-cutover-status", status_only=True)
    container = job["spec"]["template"]["spec"]["containers"][0]
    env = {item["name"]: item.get("value") for item in container.get("env", [])}
    assert env["DB_AUTH_MODE"] == "rds-iam"
    assert env["DB_USER"] == "portal_web"
    assert env["DB_SECRET_ID"] == ""
    assert env["SHIFTER_IDENTITY_MAINTENANCE"] == "true"
    assert "OPENFGA_STORE_ID" not in env


def test_live_notification_capability_follows_the_shared_redis_host():
    """Live CTF notifications need a shared channel layer across pods (ADR-072)."""
    without_redis = aws_rollout.render_aws_values(_config(), _terraform_outputs(), _images(), rds_ca_bundle=_RDS_CA)
    assert without_redis["runtimeEnv"]["WEBSOCKET_NOTIFICATIONS_ENABLED"] == "false"

    outputs = _terraform_outputs()
    outputs["runtime_env"]["value"]["REDIS_HOST"] = "dev-portal-redis.abcdef.cache.amazonaws.com"
    with_redis = aws_rollout.render_aws_values(_config(), outputs, _images(), rds_ca_bundle=_RDS_CA)
    assert with_redis["runtimeEnv"]["WEBSOCKET_NOTIFICATIONS_ENABLED"] == "true"


def test_reconcile_database_never_rotation_cancels_rds_default(monkeypatch):
    calls: list[list[str]] = []

    def fake_run_cmd(cmd, *, capture=False, profile=None, aws_region=None):
        calls.append(list(cmd))
        if cmd[2] == "describe-secret":
            return SimpleNamespace(stdout='{"RotationEnabled": true}')
        return SimpleNamespace(stdout="")

    monkeypatch.setattr(aws_rollout, "run_cmd", fake_run_cmd)
    cfg = _config()
    cfg.settings["secret_rotation"] = {"database": "never"}
    aws_rollout._reconcile_database_never_rotation(cfg, _terraform_outputs(), region="us-east-2", aws_profile=None)

    assert len(calls) == 2
    assert calls[0][:3] == ["aws", "secretsmanager", "describe-secret"]
    assert calls[1][:3] == ["aws", "secretsmanager", "cancel-rotate-secret"]


def test_reconcile_database_never_rotation_skips_when_interval_set(monkeypatch):
    calls: list[list[str]] = []
    monkeypatch.setattr(aws_rollout, "run_cmd", lambda cmd, **_kw: calls.append(list(cmd)))
    cfg = _config()
    cfg.settings["secret_rotation"] = {"database": 7}
    aws_rollout._reconcile_database_never_rotation(cfg, _terraform_outputs(), region="us-east-2", aws_profile=None)
    assert calls == []
