# GitHub tenant deployment retirement design (#2672)

Status: implementation design. Date: 2026-12-11.

This design records the architecture for issue [#2672](https://github.com/OpenRAE/bigrae/issues/2672).
Neither AWS nor GCP retains a GitHub Actions deploy-to-tenant path.
Operators install, update, and tear down every AWS and GCP tenant from a published release with `scripts/bootstrap/deploy.py`.
[ADR-070](../adr/070-github-less-gcp-deployment.md) and [ADR-073](../adr/073-github-less-aws-deployment.md) hold the binding decisions.
The [architecture preflight](deploy-to-tenant-preflight-2672.md) records the repository baseline.

## Context and starting state

AWS and GCP enter this decision from different repository states.

| Provider | Starting state | Reason for retirement |
| --- | --- | --- |
| AWS | ADR-073 already removed all AWS deploy, teardown, runner, and Packer workflows. The AWS deploy role has no GitHub OIDC trust. | Restoring an Actions deploy path would reverse an accepted operator-only trust boundary without an operator need. |
| GCP | Issue #2668 removed the four retired environments and `gcp-dev-destroy.yml`. `.github/workflows/_gcp-dev.yml` and `scripts/gcp/render_ci_deployment_inputs.py` remain unreachable behind `run_gcp=false`. | The retained adapter requires removed committed `terraform.tfvars` files, builds images during prepare instead of deploying a release, omits `base_images` and `authorization_model`, and uses `--lock external`. |

Product release and guest-image build workflows are separate from tenant deployment.
Those build workflows stay in GitHub Actions.

## Decision summary

1. AWS keeps its ADR-073 operator-only deployment boundary with no GitHub Actions deploy-to-tenant workflow.
2. GCP retires `.github/workflows/_gcp-dev.yml`, the `gcp-dev` job and dispatch flags in `.github/workflows/deploy.yml`, `scripts/gcp/render_ci_deployment_inputs.py`, `scripts/bootstrap/gcp-foundation.example.tfvars.json`, and `docs/dev/gcp-ci-adapter.md`.
3. `.github/workflows/deploy.yml` becomes a validation-only entry point for pull requests, merge groups, protected pushes, and manual dispatches.
4. `scripts/bootstrap/preflight.py` checks zero GitHub Actions deploy secrets for both AWS and GCP.
5. `.github/workflows/release-gcp.yml`, `.github/workflows/packer-gcp.yml`, and `.github/workflows/packer-gcp-validate.yml` remain the GitHub Actions build and publication workflows.
6. Existing Terraform roots under `platform/terraform/gcp/global/cicd-oidc` and `platform/terraform/gcp/global/github-runner` remain intact for operator impersonation, developer guest-image builds, and state compatibility.

## Architecture

### Component boundaries

| Component | Disposition | Interface and contract | Failure behavior and rationale |
| --- | --- | --- | --- |
| `.github/workflows/deploy.yml` | Retained, narrowed to quality | Runs `changes`, `precommit`, `quality`, `accessibility`, and `pr-gate`. Accepts `workflow_dispatch` with no deploy inputs. | Fails closed on missing or skipped required checks (`PR Gate`). Removes unreachable `gcp-dev` secret forwarding and elevated `id-token`, `attestations`, and `issues` scopes. |
| `.github/workflows/_gcp-dev.yml` and `scripts/gcp/render_ci_deployment_inputs.py` | Removed | No GitHub Actions job renders a tenant input bundle or mutates a tenant. | Eliminates duplicate-key YAML normalization drift, incomplete release manifests, and unserialized `--lock external` runs. |
| `scripts/bootstrap/deploy.py` (`gcp-install`, `gcp-deploy`, `gcp-images`, `gcp-release-scan`, `gcp-smoke`, `gcp-destroy`, `aws-foundation`, `aws-config`, `aws-deploy`, `aws-destroy`) | Retained canonical lifecycle | Consumes an external deployment input bundle (`gs://`, `s3://`, or local directory) and an immutable published release manifest. | Fails closed on provenance, Trivy scan, tooling-revision, or generation-lock errors before mutating infrastructure or workloads. |
| `scripts/bootstrap/preflight.py` | Retained, local-bundle model | `Mode.LOCAL` validates required operator CLI tools and the external deployment bundle. `Mode.CI` returns an empty secret list for both clouds. | Fails fast before side effects when operator tools or bundle inputs are invalid. |
| `.github/workflows/release-gcp.yml`, `packer-gcp.yml`, `packer-gcp-validate.yml` | Retained product build plane | Publishes digest-pinned control-plane images, the deployer image, and validated guest disk artifacts to GHCR with Sigstore provenance referrers. | Fails closed on ref gates, Trivy findings, or missing validation verdicts. |
| `shifter/installation/bundle_gcp.py` and `published_contract/backend-bundle-contract.json` | Updated ownership | `owned_files.workflows` lists `release-gcp.yml`, `packer-gcp.yml`, and `packer-gcp-validate.yml`. | `shifter-config contract check` fails closed on drift or unversioned schema breaks while preserving frozen `v1` and `v2` snapshots. |

### Workflow and deployment boundary diagram

```mermaid
flowchart TB
  subgraph gha["GitHub Actions (Product Build and Quality Plane)"]
    qual["deploy.yml + _quality.yml"]
    rel["release-gcp.yml"]
    pkr["packer-gcp.yml + packer-gcp-validate.yml"]
  end
  subgraph reg["Public Release Registry (GHCR)"]
    oci[("Signed OCI Images, Manifest, and Guest Tarballs")]
  end
  subgraph gcp["GCP Tenant Project"]
    gstore[("GCS Config, State, and Evidence Buckets")]
    gplane["GKE, Cloud SQL, Memorystore, and Range Cells"]
  end
  subgraph aws["AWS Tenant Account"]
    astore[("S3 Config and State Buckets")]
    aplane["EKS, RDS, ElastiCache, and Range VPCs"]
  end
  op["Authorized Operator"]

  rel -->|"push by digest + Sigstore bundle"| oci
  pkr -->|"validated guest tarball + attestation"| oci
  op -->|"verify provenance + scan + deploy.py gcp-deploy"| gplane
  op -->|"impersonate purpose SA + lock"| gstore
  op -->|"assume MFA role + deploy.py aws-deploy"| aplane
  op -->|"conditional lock + read bundle"| astore
  oci -->|"anonymous pull by digest"| op
```

## Data flow diagram

The data flow diagram below covers release publication and operator tenant deployment after GitHub Actions tenant deployment is removed.
The detailed provider runtime flows remain in the [GCP deployment design](github-less-gcp-deployment-design-2571.md) and the [AWS deployment design](github-less-aws-deployment-design-2573.md).

```mermaid
flowchart LR
  subgraph tb_gh["Trust Boundary: GitHub Repository and Hosted Runners"]
    p_qual["P1: CI Quality Gate (deploy.yml)"]
    p_build["P2: Release and Guest Publisher"]
  end

  subgraph tb_reg["Trust Boundary: Public OCI Registry"]
    ds_reg[("D1: Release Images, Manifest, and Sigstore Referrers")]
  end

  subgraph tb_op["Trust Boundary: Operator Host or Deployer Container"]
    e_op["E1: Tenant Operator"]
    p_cli["P3: deploy.py Lifecycle Runner"]
  end

  subgraph tb_cloud["Trust Boundary: Tenant Cloud Account or Project"]
    ds_cfg[("D2: Config and Lock Bucket (GCS or S3)")]
    ds_sec[("D3: Secret Store (Secret Manager or Secrets Manager)")]
    ds_ev[("D4: Private Evidence and Terraform State")]
    p_rt["P4: Private Cluster and Platform Workloads (GKE or EKS)"]
  end

  p_build -->|"F1: digest-pinned artifacts + SLSA provenance"| ds_reg
  e_op -->|"F2: bundle reference + cloud principal credentials"| p_cli
  ds_reg -->|"F3: OCI manifest, layers, and Sigstore bundles"| p_cli
  ds_cfg <-->|"F4: validated bundle + generation or conditional lock"| p_cli
  ds_sec -->|"F5: secret references (no raw values in bundle)"| p_rt
  p_cli -->|"F6: saved Terraform plans + private evidence"| ds_ev
  p_cli -->|"F7: digest-pinned Helm release + running-image check"| p_rt
```

Process `P1` has no data flow to `D2`, `D3`, `D4`, or `P4`.

## Systems security engineering

Assets that require protection are tenant cloud identities, deployment input bundles, platform secrets, Terraform state, private release evidence, and running cluster workloads.

| Asset and protection need | Trust boundary | Threat | Control | Verification |
| --- | --- | --- | --- | --- |
| Tenant cloud credentials (integrity and confidentiality) | GitHub runners to tenant cloud | A pull request or repository workflow acquires tenant deploy authority | AWS deploy roles carry zero GitHub OIDC trust (ADR-073). GCP `cicd-oidc` removes federated `deploy`, `release_scan`, and `destroy` bindings; `deploy.yml` holds no cloud-deploy job. | `deploy-trust.tftest.hcl`, `github_less.tftest.hcl`, `inventory.tftest.hcl`, `test_deploy_workflow.py` |
| Self-hosted runner isolation (integrity) | Untrusted pull request to runner host | A `pull_request` workflow executes on a custom or computed self-hosted runner | `_dw_is_self_hosted` fails closed for every non-GitHub-hosted or computed `runs-on` selector across all workflows, enforcing `pull_request` denial. zizmor enforces action SHA pinning in every workflow. | `check_deploy_runner_exposure`, zizmor `unpinned-uses`, `test_deploy_workflow.py` |
| Release artifacts and guest images (integrity and authenticity) | Public registry to operator host | A tampered or unverified image enters a tenant | `deploy.py` verifies Sigstore SLSA v1 provenance against `settings.release_trust`, runs blocking HIGH/CRITICAL Trivy scans, and checks running workload image IDs. | `test_gcp_release_gates.py`, `test_verify_running_image_ids.py`, `test_aws_deploy.py` |
| Deployment configuration and secrets (confidentiality and integrity) | Operator host to tenant cloud | Per-tenant secrets leak through argv, logs, or duplicate-key YAML drift | `installation.loader` rejects duplicate keys; `ProcessRunner` and private `0700`/`0600` helpers keep secrets out of argv and bundles; secrets stay in cloud secret stores. | `test_gcp_inputs_store.py`, `test_settings_gcp_deploy.py`, `test_deploy_workflow.py` |
| Concurrent lifecycle state (integrity and availability) | Concurrent operators to state and cluster | Overlapping deploys corrupt Terraform state or Helm rollouts | Bucket lock objects (`locks/deploy.lock`) serialize deploys and teardowns with GCS generation preconditions or S3 conditional puts; `--lock external` has no CI caller. | `test_gcp_deploy_stages.py`, `test_aws_deploy.py` |
| Developer guest-image build isolation (least privilege) | Developer GitHub repo to build GCP project | Retiring tenant Actions deploy accidentally weakens or breaks image-builder WIF | `gcp_foundation.py` and `cicd-oidc` preserve exact numeric repo/owner IDs and protected-ref `build` and `validate` Environments independently of tenant deploy. | `test_check_tf_gcp_wif_trust.py`, `test_gcp_foundation.py`, `test_packer_gcp.py` |

Residual risks and cloud cutover:

- Repository changes do not mutate live cloud IAM. Operators with a legacy federated GCP project must re-apply `deploy.py gcp-foundation` in GitHub-less mode.
- After that apply, operators read back `gcloud iam workload-identity-pools list` and service-account IAM policies to confirm zero federated lifecycle bindings remain.
- Static repository verification proves workflow, guard, contract, and CLI behavior; it does not qualify a live cloud rollout (#2572).

## Policy-as-code, architecture-as-code, and ADR boundaries

- **ADR-070 and ADR-073**: ADR-070 records the #2672 retirement of `_gcp-dev.yml`, `render_ci_deployment_inputs.py`, `deploy.yml` `gcp-dev`, and federated GCP lifecycle bindings. ADR-073 records the matching AWS boundary.
- **ADR registry and enforcement guides**: `docs/adr/index.yaml`, `docs/adr/README.md`, and `docs/technical/dev/adr-enforcement.md` align `ADR-003`, `ADR-004`, `ADR-007`, `ADR-035`, `ADR-037`, `ADR-050`, `ADR-069`, and `ADR-070`.
- **ADR guard and WIF checker**: `_dw_is_self_hosted` fails closed on non-GitHub-hosted `runs-on` labels. `check_tf_gcp_wif_trust` restricts GitHub federation to `build` and `validate` and allows GitHub-less WIF deletion.
- **Standalone preflight**: `scripts/bootstrap/preflight.py` defaults to `local` mode, validates tools and the GCP deployment bundle, and fails closed when invoked with `--mode ci`.
- **Backend bundle contract**: `GCP_BUNDLE.owned_files.workflows` retains only `release-gcp.yml`, `packer-gcp.yml`, and `packer-gcp-validate.yml`. Regenerated `backend-bundle-contract.json` preserves the frozen `v1` and `v2` snapshots.
- **Requirement traceability**: `PLAT-005` drops links to the removed CI input adapter and its test. `PLAT-2004` reflects validation-only `deploy.yml` alongside explicit CLI bundle selection.

## Document review

This document uses ASD-STE100 Simplified Technical English.
Each sentence states one fact.
Descriptive sentences stay within 25 words.
The document describes the architecture, security controls, data flows, and policy boundaries without embedding an implementation task list.
