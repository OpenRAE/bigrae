# ADR-070: GCP deployments run from published releases without GitHub

## Status

Accepted 2026-10-28. Amended 2026-10-29 by
[#2659](https://github.com/Brad-Edwards/bigrae/issues/2659): the release
registry is public. Amended 2026-10-30 by
[#2679](https://github.com/Brad-Edwards/bigrae/issues/2679): one command
installs a tenant from a release and one bundle. Amended 2026-12-11 by
[#2672](https://github.com/OpenRAE/bigrae/issues/2672): the GitHub Actions GCP
deploy-to-tenant adapter is retired. Amends ADR-003-R5, ADR-003-R6, ADR-004-R5, ADR-004-R23, ADR-006,
ADR-007, ADR-033-R2, ADR-035-R3, ADR-037, ADR-053-R3, and ADR-069-R3. Issue
[#2571](https://github.com/Brad-Edwards/bigrae/issues/2571) records the work.
The [design](https://github.com/Brad-Edwards/bigrae/blob/dev/docs/architecture/github-less-gcp-deployment-design-2571.md)
and the [retirement design](https://github.com/OpenRAE/bigrae/blob/dev/docs/architecture/deploy-to-tenant-retirement-design-2672.md)
record the architecture, the data flows, and the security controls.

## Context

Before #2571, each GCP deployment update depended on GitHub:

- `.github/workflows/_gcp-dev.yml` held most of the deploy logic as inline
  shell and Python steps.
- GitHub Environments held the root config, the project, the hostname, the
  operator password, the image references, and the range settings.
- GitHub OIDC tokens were the only path to the purpose identities, and a
  self-hosted runner ran each deploy.
- The deploy verified image provenance through the GitHub attestation API.
- Each deploy built the control-plane images from a repository checkout.
- A new deployment needed committed Terraform values, a Kustomize overlay, and
  workflow entries in this repository.

The local `gdc-bootstrap` path installed without Actions, but it did not run the
ADR-037 release gates. It rendered with the Helm chart, while CI rendered with
Kustomize.

An operator must be able to stand up, update, and tear down a GCP deployment
without GitHub. Issue #2572 tracks the live test of this path. Issue #2573
tracks the AWS path.

## Decision

1. **A release is built once.** `.github/workflows/release-gcp.yml` runs only
   from protected `refs/heads/main`, `refs/heads/dev`, or
   `refs/heads/deploy-test`. Two events start it. The `release-gcp` job of
   `release-please.yml` calls it (`workflow_call`) when a release tag points at
   the pushed `main` commit (#2660). The maintainer dispatches it
   (`workflow_dispatch`) for test builds or to publish a release again. It runs on
   GitHub-hosted runners in the `gcp-release` Environment. It builds the five
   control-plane images (portal, provisioner, guacd, guacamole-client, and
   openvpn) and the deployer image. It pushes each image by digest to the
   public release registry `ghcr.io/<owner>/<repository>` with the workflow
   `GITHUB_TOKEN`. It uses no cloud identity. For each digest it signs build provenance with an SBOM and
   stores the attestation with the image (`push-to-registry: true`). The release
   manifest (`bigrae.gcp-release.v1`) inside the deployer image names the source
   revision, the chart version, and the exact image identities. It also names
   the guest images of decision 8. Before it builds anything, the workflow
   verifies each guest that it names. It never builds, exports, or attests a
   guest image (#2668). Before it attests
   the deployer image, the workflow scans that exact digest with the blocking
   Trivy gate. The only accepted exposures are time-boxed vendor-binary entries
   in `platform/deployer/gcp/trivyignore.yaml`. Each entry stops applying on its
   expiry date.
   The deployer builds `gke-gcloud-auth-plugin`, `kubectl`, `helm`, and `oras`
   from pinned upstream release commits with a digest-pinned Go toolchain. It
   raises `golang.org/x/net` with each project's own dependency tooling where no
   vendor build has the fix. Go verifies the module checksums. These tools have
   no scan exceptions. Return to a vendor binary when it passes the blocking
   deployer scan without exceptions.
2. **One deploy implementation serves every deploy.** `deploy.py gcp-deploy` is
   the deploy for the first install and for each update. An operator runs it from
   the deployer image or from a clean checkout of the release revision. No GitHub
   Actions workflow deploys or tears down a GCP tenant (#2668, #2672). The Helm
   chart is the only GCP Kubernetes renderer.
   The S8 identity cutover (#2321) uses this same command. A conclusive identity
   probe precedes workload changes. The command drains old application
   processes before migration, runs policy schema/publication and immutable
   administrator bootstrap before activation, and restores application
   workloads only after verification. Reviewed mapping and bootstrap facts
   enter through paired owner-only file paths, never through bundle content.
3. **Deployment inputs stay outside this repository and outside GitHub.** A
   deployment keeps its deployment input bundle in its deployment config bucket
   or in a local directory. The bundle holds `bigrae.yaml`, `terraform.tfvars`
   and `terraform.tfvars.json`, `range-images.json`, and optional inputs. Secret
   values stay in Secret Manager. `bigrae.yaml` refers to them by reference. The
   commands read no per-deployment file from this repository, so a new deployment
   needs no repository change. The CI input adapter (`scripts/gcp/render_ci_deployment_inputs.py`)
   is retired with `.github/workflows/_gcp-dev.yml` (#2672).
4. **Operators use the purpose identities through impersonation.** Each command
   stage runs as the deploy, release-scan, or destroy identity through
   service-account impersonation. No service-account key exists. Only the
   principals in `impersonation_principals` receive the token-creator role, each
   only on the identity of its own purpose. GitHub federation is optional: an
   empty `purpose_contexts` creates no Workload Identity pool or provider.
   `purpose_contexts` admits only the guest-image `build` and `validate`
   purposes; federated `deploy`, `release_scan`, and `destroy` bindings are
   removed (#2668, #2672). The release scanner may hold only
   `roles/serviceusage.serviceUsageConsumer` at project scope, on its configured
   deployment project (#2789). This permits quota use; it grants no access to
   stored evidence or images. Its data access remains at repository, bucket,
   and object-prefix scope. The trust checker rejects other project roles.
5. **The command runs the ADR-037 gates and fails closed.** Before rollout, the
   release-scan identity scans each exact digest for HIGH and CRITICAL findings.
   Every rollout scans, also with `--stage rollout`.
   The deploy then verifies the Sigstore bundle that is stored with each image.
   The policy binds the GitHub Actions issuer and the immutable repository and
   owner IDs in `settings.release_trust`. It also binds the release revision, the
   exact digest subject, and the SLSA provenance v1 predicate. `gcp-images`
   applies the same policy to each guest image at its recorded build revision
   before it imports anything (#2668). After rollout, the command
   compares each running workload and container with the approved digests. No
   gate has a bypass. The raw evidence and the redacted verdicts go to the private
   release-evidence bucket, not to Actions artifacts.
6. **Release tooling runs one deploy at a time.** `gcp-deploy` and `gcp-destroy`
   run only from tooling whose source revision equals the release revision.
   Exception (#2689): `gcp-deploy --allow-unreleased-tooling` accepts tooling at
   another clean commit, only when `settings.deployment_tier` is `test`. A
   production deployment refuses the flag. Each such run stores
   `tooling-override.json` with the release and tooling revisions under the
   `deployments/` prefix of the release-evidence bucket, before any change. The
   flag is never the default, and it does not change the release-image gates.
   Every stage needs the release manifest. Before any change, it checks the
   tooling revision and verifies the release images. A lock object in the
   deployment config bucket allows one deploy or destroy at a time. Generation
   preconditions create and remove the lock.
7. **Teardown uses the destroy identity.** `gcp-destroy` requires `--confirm`
   with the deployment name. It removes the platform resources and keeps the
   foundation identities and the state, evidence, and config buckets. The
   release tooling check replaces the protected-branch rule of the retired
   destroy workflow (#2668).
8. **Guest images ship as releases (#2668).** A developer builds and validates
   the guest images with their own GitHub repository and a build project that
   they supply. `deploy.py gcp-foundation` creates the build project with only
   the build and validate purposes and writes the `gcp-image-build` and
   `gcp-image-validate` Environments of that repository. `packer-gcp.yml`
   publishes a guest image only after `packer-gcp-validate.yml` passes for the
   exact numeric image ID in the same run. The image goes to
   `ghcr.io/<owner>/<repository>/gce-<role>` with the tag
   `run-<run number>.<attempt>` and a Sigstore attestation of its exact digest.
   Each release names the newest publication of each role in `base_images`
   (decision 10), so a guest changes only when a developer builds it again.
   The release workflow, `gcp-deploy`, and `deploy.py gcp-images` verify every
   role before any change: the artifact contract and a Sigstore bundle that
   satisfies the trust anchor at the build revision of the artifact, from
   `refs/heads/dev` or `refs/heads/main`. The import holds the deployment lock,
   reuses an unchanged image, and writes `range-images.json`. A mirror changes
   only the transport. No BigRAE deployment creates image-build resources. The
   [guest image design](https://github.com/OpenRAE/bigrae/blob/dev/docs/architecture/gcp-guest-images.md) records the
   components.
9. **The release registry is public.** One release serves every deployment.
   A deployment trusts a release only through the provenance policy of
   decision 5, not through the owner of the registry. The commands send the
   Google access token only to Artifact Registry hosts. Any other registry
   gets anonymous pulls. An operator who cannot reach the public registry
   copies the release images by digest, with their referrers, to a mirror. The
   operator then passes `--release-source`, and the commands verify, scan, and
   import the mirror copy of each digest.
10. **A release installs a tenant with one command.** The release manifest
    pins the base range images by digest and carries the release's OpenFGA
    authorization model. `gcp-install` applies the foundation from the bundle
    and the operator's identity, creates the initial operator password, publishes
    the bundle, and runs the first install. That deploy imports the pinned base
    images as the operator, generates the OpenFGA credentials, and publishes the
    authorization model; each later deploy publishes the release model again
    and reuses an unchanged one. On an empty database, the deploy derives the
    identity facts from the configured operator account. A database with users
    still needs the reviewed legacy conversion facts. A tenant platform creates
    no image-build infrastructure (decision 8). The current release requires native SQL and OpenFGA, so a setting that
    disables either fails before any change.

Catalog initialization is an application operation after verified native
activation and readiness. It uses the existing content services with an actual
native bearer proof; cloud IAM and deployment control do not grant application
permission. The proof is a credential supplied through
`--catalog-credential-file`, or, when the configured operator is the
bootstrap administrator that the cutover recorded, a credential that the
catalog Job issues for that administrator (#2679). That credential holds only
the installation content actions, lasts 15 minutes, never leaves the Job, and
is revoked after the registration. The content services check the
administrator's own policy for each step. The schema Job must not create a
legacy catalog actor or unscoped content. A failed or skipped registration
leaves catalog work pending with a warning while the active application remains
available for administrator login. Private credential files and transient
Secret mounts stay outside the deployment input bundle and logs.

## Environment and GitHub deploy retirement (#2668, #2672)

The GitHub-deployed tenants `balrog`, `gcp-dev`, `orthanc`, and `sauron` do
not exist. Issue #2668 removes their committed values, workflow choices,
GitHub Environments, and the `orthanc` and `sauron` branches. It also removes
`gcp-dev-destroy.yml` and `packer-gcp-promote.yml`. The validated release of
decision 8 replaces promotion. Issue #2672 retires the GitHub Actions
deploy-to-tenant adapter on GCP (`.github/workflows/_gcp-dev.yml`, the `gcp-dev`
job in `deploy.yml`, `scripts/gcp/render_ci_deployment_inputs.py`, and
`docs/dev/gcp-ci-adapter.md`) while keeping AWS operator-only under
[ADR-073](073-github-less-aws-deployment.md). `deploy.yml` runs validation only;
`release-gcp.yml`, `packer-gcp.yml`, and `packer-gcp-validate.yml` remain the
GitHub Actions build and publication workflows. The generic Helm profiles and
the operator deploy commands stay. `cicd-oidc`, `cicd-oidc-identity`, and
`gcp_foundation.py` remove federated `deploy`, `release_scan`, and `destroy`
bindings so only `build` and `validate` may federate. Existing GCP tenant
projects that previously federated lifecycle identities must re-apply
`deploy.py gcp-foundation` with GitHub-less inputs and read back live IAM to
confirm zero Workload Identity pools and zero `roles/iam.workloadIdentityUser`
bindings remain on the `deploy`, `scan`, and `destroy` service accounts.

## Consequences

- An operator can deploy, update, and tear down a GCP deployment from a public
  release. A deployment that cannot reach GHCR deploys from a mirror, with no
  GitHub, GHCR, or github.com access.
- A new deployment needs no change to the release workflow, no GitHub
  Environment, and no release identity.
- A deployment trusts releases through `settings.release_trust`, not through a
  GitHub token or the GitHub API.
- No GitHub Actions workflow deploys or tears down a GCP or AWS tenant (#2573,
  #2668, #2672). Every deployment runs the deploy commands from a release.
- A release with unchanged guest images carries the same guest digests, and an
  import reuses the images that it created before.
- The `release-workflow-provenance` and `workflow-action-sha-pinning` ADR guard
  checks and the `shifter_gcp_wif_trust` Checkov policies enforce the decision. The deploy
  workflow guard tests, the bootstrap unit tests, and the native Terraform tests
  of the identity root also enforce it.

## Summary

A GCP deployment runs from a published release, not from a repository checkout
or GitHub. release-gcp.yml builds the five control-plane images and the deployer
image once from protected main, dev, or deploy-test. It publishes each image by
digest to one public release registry (GHCR), stores the provenance of each
image with the image, and embeds the release manifest in the deployer image. A
deployment trusts a release through settings.release_trust, not through the
registry, and copies each image into its own Artifact Registry. One command,
deploy.py gcp-deploy, installs and updates a deployment for operators; no GitHub
Actions workflow deploys or tears down a GCP tenant (#2668, #2672). It renders
only with the Helm chart and reads the deployment input bundle and Secret
Manager references. It runs each stage as its purpose identity, and it runs the
ADR-037 gates without the GitHub API. gcp-destroy tears down the platform as the
destroy identity. A new deployment needs no repository change.

## Scope

`gcp`

## Rules

### ADR-070-R1

A GCP release is built once by .github/workflows/release-gcp.yml, which starts
only through workflow_dispatch or through workflow_call from the release-gcp job
of release-please.yml (#2660), from protected refs/heads/main, refs/heads/dev,
or refs/heads/deploy-test, and runs on GitHub-hosted runners in the gcp-release
Environment. It pushes the five control-plane images (portal, provisioner,
guacd, guacamole-client, openvpn) and the deployer image by digest to the public
release registry ghcr.io/\<owner>/\<repository> with the workflow GITHUB_TOKEN
and no cloud identity (#2659). It signs SBOM-bearing build provenance for each
digest and stores the attestation with the image (push-to-registry: true). The
release manifest (bigrae.gcp-release.v1) inside the deployer image names the
source revision, the chart version, the exact image identities, and the guest
images (base_images, #2679). Before it builds anything, the workflow selects the
newest publication of each guest role and verifies its provenance with deploy.py
gcp-images --resolve (#2668). It never builds, exports, or attests a guest
image. Before it attests the deployer image, the workflow scans that exact
digest with the blocking Trivy gate for HIGH and CRITICAL findings that have a
fix. The only accepted exposures are time-boxed vendor-binary entries in
platform/deployer/gcp/trivyignore.yaml, which stop applying on their expiry
date.

### ADR-070-R2

deploy.py gcp-deploy is the only GCP deploy implementation, for the first
install and for each update. An operator runs it from the deployer image or from
a clean checkout of the release revision. No GitHub-deployed GCP tenant exists
after #2668, and both gcp-dev-destroy.yml (#2668) and \_gcp-dev.yml (#2672) are
removed. The Helm chart is the only GCP Kubernetes renderer. The deploy workflow
guard tests (scripts/adr_guard/tests/test_deploy_workflow.py) and the bootstrap
unit tests enforce this.

### ADR-070-R3

A deployment keeps its deploy inputs outside this repository and outside GitHub.
The deployment input bundle (bigrae.yaml, terraform.tfvars and
terraform.tfvars.json, range-images.json, and optional inputs) lives in the
deployment config bucket or in a local directory. Secret values stay in Secret
Manager, and bigrae.yaml refers to them by reference
(settings.operator_bootstrap.admin_password_secret_ref). The commands read no
per-deployment file from this repository, so a new deployment needs no
repository change. scripts/gcp/render_ci_deployment_inputs.py is retired with
\_gcp-dev.yml (#2672).

### ADR-070-R4

Operators run each command stage as the deploy, release-scan, or destroy purpose
identity through service-account impersonation, with no service-account key.
Only the principals in impersonation_principals receive
roles/iam.serviceAccountTokenCreator, each only on the identity of its own
purpose (ADR-004-R23). GitHub federation is optional: an empty purpose_contexts
creates no WIF pool or provider, and `purpose_contexts` admits only the
developer guest-image `build` and `validate` purposes—federated `deploy`,
`release_scan`, and `destroy` bindings are removed (#2668, #2672). Existing GCP
projects that previously federated lifecycle purposes must re-apply `deploy.py
gcp-foundation` with GitHub-less inputs and read back live IAM to confirm zero
WIF pools and zero `roles/iam.workloadIdentityUser` bindings remain on lifecycle
service accounts. The release-scan identity may hold only
roles/serviceusage.serviceUsageConsumer at project scope on its configured
deployment project for quota-billed API calls (#2789); repository, bucket, and
object-prefix grants still bound all data access. The Checkov policies in
scripts/checkov_policies/shifter_gcp_wif_trust.py and the native Terraform tests
enforce the identity contract.

### ADR-070-R5

gcp-deploy runs the ADR-037 gates and fails closed, with no bypass. Before
rollout the release-scan identity scans each exact digest for HIGH and CRITICAL
findings with the pinned Trivy. Every operator rollout scans, also with --stage
rollout. The deploy then verifies the Sigstore bundle that is stored with each
image (ADR-037-R6). The policy binds the GitHub Actions issuer and the immutable
repository and owner IDs in settings.release_trust. It also binds the release
revision, the exact digest subject, and the SLSA provenance v1 predicate.
deploy.py gcp-images applies the same policy to each selected guest image at its
recorded build revision before any import (#2668). After rollout it compares
each running workload and container with the approved digests (ADR-037-R8). Raw
evidence and redacted verdicts go to the private release-evidence bucket under
the release-scans/ and deployments/ prefixes, not to Actions artifacts.

### ADR-070-R6

gcp-deploy and gcp-destroy run only from tooling whose source revision equals
the release revision. That tooling is the deployer image
(BIGRAE_SOURCE_REVISION) or a clean checkout at that revision. Exception
(#2689): gcp-deploy --allow-unreleased-tooling accepts tooling at another clean
commit only when settings.deployment_tier is test; a production deployment
refuses the flag. Each such run stores tooling-override.json with the release
and tooling revisions under the deployments/ prefix of the release-evidence
bucket before any change. The flag is never the default and does not change the
release-image gates. Every operator stage of gcp-deploy, and gcp-destroy, needs
the release manifest. Before any change it checks the tooling revision and
verifies the provenance of the release images. A lock object (locks/deploy.lock)
in the deployment config bucket allows one deploy or destroy at a time.
Generation preconditions create and remove it, and --break-lock removes a stale
lock.

### ADR-070-R7

gcp-destroy runs as the destroy identity and requires --confirm with the
deployment name. It renders the same Terraform inputs as the deploy and lifts
Cloud SQL deletion protection. It removes the exact permanent KMS key rings and
keys from state and runs terraform destroy with bounded retries. It keeps the
foundation identities and the state, evidence, and config buckets. The release
tooling check (ADR-070-R6) and a release provenance check replace the retired
destroy workflow's protected-branch rule (#2668).

### ADR-070-R8

Guest images ship as releases (#2668). A developer builds and validates them
with their own repository and a build project that deploy.py gcp-foundation
creates with only the build and validate purposes; the bootstrap writes the
gcp-image-build and gcp-image-validate Environments of that repository after
verifying the dedicated VPC and subnet. Build, validation, scanning, and export
verify the bound numeric VPC ID and private regional subnet before creating
resources. Foundation and the export job require an effective policy that denies
external IPv4 addresses for VMs in the export project. packer-gcp.yml publishes
an image only after packer-gcp-validate.yml passes for its exact numeric image
ID in the same run (ADR-037-R8, R9). Each release names the newest verified
publication of each role, so a guest changes only when a developer builds it
again. gcp-deploy and deploy.py gcp-images import the guest images of the
release manifest, verify every role before any change, hold the deployment lock,
reuse unchanged images, and record the exact references in range-images.json in
the deployment input bundle. A mirror changes only the transport. No BigRAE
deployment creates image-build resources; the platform root has no image-build
module.

### ADR-070-R9

The release registry is public (#2659). A deployment trusts a release only
through the provenance policy of ADR-070-R5, so any registry that holds the
exact digests and their attestation referrers can serve the release. gcp-deploy,
gcp-destroy, and gcp-release-scan send the Google access token only to Artifact
Registry hosts; any other registry gets anonymous pulls through the distribution
bearer-token flow. An operator who cannot reach the public registry copies the
release images by digest, with their referrers, to a mirror and passes
--release-source; the commands then verify, scan, and import the mirror copy of
each digest.

### ADR-070-R10

A release installs a tenant with one command (#2679). The release manifest pins
the base range images by digest and carries the release's OpenFGA authorization
model. deploy.py gcp-install applies the GitHub-less foundation from the bundle
and the operator's identity, creates the initial operator password secret,
publishes the bundle, and runs gcp-deploy --first-install. That deploy imports
the pinned base images as the operator (the deploy identity holds no image
administration), generates the OpenFGA CA, server certificates, and preshared
keys into Secret Manager without overwriting an existing secret, and publishes
the authorization model through a bounded openfga-publisher Job; each later
deploy publishes the release model again and reuses an unchanged one. On an
empty database the deploy derives the identity facts from the configured
operator account; a database with users still needs the reviewed legacy
conversion facts. Catalog registration acts as the recorded bootstrap
administrator through a credential that holds only the installation content
actions, lasts 15 minutes, and is revoked; a failed registration is a warning. A
tenant platform creates no image-build infrastructure (#2668), and the
foundation creates the image-builder identity only for a build purpose or an
image-build network. The current release requires native SQL and OpenFGA:
settings that disable either fail before any change.

## Enforcement

- ci
- pre-commit
- agent-policy

## Evidence

- `https://github.com/Brad-Edwards/bigrae/issues/2571`
- `docs/adr/070-github-less-gcp-deployment.md`
- `docs/architecture/github-less-gcp-deployment-design-2571.md`
- `docs/architecture/retired-gcp-environments-preflight-2668.md`
- `docs/architecture/deploy-to-tenant-preflight-2672.md`
- `docs/architecture/deploy-to-tenant-retirement-design-2672.md`
- `docs/runbooks/rb023-gcp-deployment.md`
- `docs/technical/handbook/gcp-github-less-deployment.md`
- `.github/workflows/release-gcp.yml`
- `.github/workflows/release-please.yml`
- `platform/deployer/gcp/Dockerfile`
- `scripts/bootstrap/gcp_cli.py`
- `scripts/bootstrap/gcp_deploy.py`
- `scripts/bootstrap/gcp_deploy_stages.py`
- `scripts/bootstrap/gcp_destroy.py`
- `scripts/bootstrap/gcp_inputs.py`
- `scripts/bootstrap/gcp_identity.py`
- `scripts/bootstrap/gcp_lock.py`
- `scripts/bootstrap/gcp_provenance.py`
- `scripts/bootstrap/gcp_release_scan.py`
- `scripts/bootstrap/gcp_foundation.py`
- `shifter/installation/gcp_release.py`
- `shifter/installation/settings_gcp_deploy.py`
- `platform/terraform/gcp/modules/cicd-oidc-identity/main.tf`
- `platform/terraform/gcp/global/cicd-oidc/github_less.tftest.hcl`
- `scripts/checkov_policies/shifter_gcp_wif_trust.py`
- `scripts/adr_guard/_guard/checks/release_workflow.py`
- `scripts/adr_guard/tests/test_release_workflow.py`
- `scripts/adr_guard/tests/test_deploy_workflow.py`
