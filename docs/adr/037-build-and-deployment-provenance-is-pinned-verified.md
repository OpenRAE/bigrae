# ADR-037: Build and deployment provenance is pinned, verified, and attested

## Status

Accepted.

## Scope

`shifter_platform`

## Decision

Build provenance is a delivery-plane security control. It is layered on the
GitHub Actions build and release workflows, the Dockerfiles, the image-reference
renderers, and the GCP deploy command. It is not a new API, datastore, custom
signer service, or second deployment framework. Remote actions in every
workflow are SHA-pinned; committed Docker FROM stages are
digest-pinned and refreshed via Dependabot; downloaded executables and Python
runtime dependencies are integrity-verified before use; release OCI images carry
an SBOM and a GitHub OIDC-signed provenance attestation for the exact repository
and digest; and deployment verifies that attestation and the exact image@sha256
before it mutates any runtime. On GCP the attestation is stored with the image.
The deploy command verifies it with the Sigstore trust root and the trusted
repository and owner IDs of the deployment, without the GitHub API (ADR-070).
The existing image digest remains the sole deployment identity, and there is no
trust-bypass mode.

## Rules

### ADR-037-R1

Every non-local uses: action and reusable workflow MUST pin a full 40-hex
commit SHA, including actions/\*. This applies to every workflow and composite
action, not only to cloud-credentialed workflows. A docker:// action and a job
or service container image MUST pin an OCI sha256 digest. A readable
'# \<version>' comment is retained for Dependabot. zizmor enforces this rule in
the workflow-lint CI job and in pre-commit. It runs with --pedantic and
--strict-collection, and .github/zizmor.yml sets the hash-pin policy for every
action. A mutable ref or an unparseable workflow fails the job.

### ADR-037-R2

Every committed Docker FROM (builder, runtime, and scenario stages) MUST resolve
to an image@sha256 digest; a tag may appear only in an adjacent human-readable
comment, never as the resolved build input. Digest refresh is a reviewed
Dependabot docker-ecosystem change, not a floating-tag rebuild. Where a scanner
rejects a digest-only FROM, the control is retained honestly and any waiver is a
dated docs/adr/exceptions.yaml entry.

### ADR-037-R3

Executable payloads downloaded by credentialed build paths (CLI binaries such as
Terraform, Pulumi, kubeconform, kube-linter; installer scripts; agent packages)
MUST be integrity-verified against an official published checksum or signature
before execution. A version-pinned URL alone is not a verifier.

### ADR-037-R4

Python runtime dependencies baked into deployable images MUST install from a
reviewed lock with hash enforcement (uv export --frozen, which emits hashes by
default, then pip or uv pip install --require-hashes), matching the
shifter_platform and provisioner images. Exact-version requirements without
hashes are insufficient.

### ADR-037-R5

Release OCI image builds MUST produce an SBOM and maximum build provenance and
MUST create a GitHub OIDC-signed artifact attestation bound to the exact
repository and image@sha256 digest. GCP release builds (`release-gcp.yml`) MUST
store the attestation with the image (push-to-registry: true). A deployment then
verifies it from the registry without the GitHub API. The
release-workflow-provenance check enforces this for release-gcp.yml. Build jobs
receive only the narrow attestation/id-token permissions; no long-lived signing
key or PAT is introduced, and credentials are never passed as Docker build
arguments. Packer AMI/GCE artifacts are not OCI application images and MUST NOT
be represented as OCI application-image provenance. A qcow2 VM-disk artifact may
use OCI distribution only when its media type, digest-pinned consumption
contract, and VM-disk boundary are explicit.

### ADR-037-R6

Before mutating Kubernetes rollout, deployment MUST verify provenance for the
exact fully qualified image@sha256 it will deploy. The AWS deploy (`deploy.py
aws-deploy`, ADR-073) and the GCP deploy (`deploy.py gcp-deploy`, ADR-070) read
the Sigstore bundles stored with each release image as OCI referrers and verify
them with the Sigstore public-good trust root, without the GitHub API. The
policy requires the GitHub Actions OIDC issuer and the immutable source
repository and owner IDs from `settings.release_trust` in the deployment bundle
(no CI deploy fallback exists after #2573 and #2672). The policy also requires
the source revision of the release manifest, an in-toto subject equal to the
exact digest, and the SLSA provenance v1 predicate. A valid signature for
another repository, a tag resolving to a digest, or a digest merely matching the
expected shape is insufficient. Any verifier failure, missing attestation,
subject/repository mismatch, or digest mismatch is a hard failure and a non-zero
exit; there is no first-deploy, continue-on-error, or other bypass.

### ADR-037-R7

Cloud-credentialed validation workflows that mint trusted labels (for example,
validated=passed) MUST be restricted to protected integration branches at two
independent enforcement layers: (1) a ref-allowlist in the workflow job that
rejects non-protected refs before cloud auth is attempted (defense-in-depth),
and (2) a ref condition in the OIDC/WIF attribute_condition that rejects tokens
from any ref outside the allowlist at the provider level—outside any
branch-controlled workflow code. The GCP WIF module enforces this through the
exact ref and workflow_ref of each purpose_contexts tuple
(platform/terraform/gcp/modules/cicd-oidc-identity). The GCP release workflow
uses no cloud credential (#2659). A step rejects every ref except
refs/heads/main, refs/heads/dev, and refs/heads/deploy-test before the registry
login (release-workflow-provenance), and the gcp-release Environment branch
policy admits the same refs. GitHub environment deployment-branch protection
MUST also be configured for the target environments so that GitHub rejects runs
from non-protected refs before the job starts. Any exception requires a
docs/adr/exceptions.yaml entry with owner, justification, and expiry.

### ADR-037-R8

A GCP exact-release decision binds source revision to the five built OCI
digests, their SBOM/provenance attestations, a blocking HIGH/CRITICAL
vulnerability scan of each exact digest before rollout, and a closed inventory
of every running GKE workload and normal/init/ephemeral container after rollout.
Every Deployment in that same closed component inventory MUST converge and every
superseded release Pod MUST finish terminating before evidence is sampled; a
partial rollout wait or a terminating old identity cannot establish runtime
identity. Every declared image and runtime image ID MUST equal its approved full
repository@sha256 identity; unexpected workloads or containers fail closed. For
GCE guests, the build producer MUST bind its protected source revision to the
server-assigned numeric image ID in immutable private evidence before
validation. Protected validation MUST collect a non-empty SPDX JSON package
inventory outside the candidate trust domain by attaching an exact
candidate-derived disk read-only to a separate credentialless trusted scanner,
mounting it read-only/noexec/nosuid/nodev, and using a source-pinned scanner
archive digest. Versioned validation evidence binds the SBOM SHA-256, scanner
version and identity, external collection boundary, numeric candidate image ID,
and source revision. Publication MUST need the successful validation job of the
same protected run, recheck that the validated numeric image ID equals the built
ID and that the candidate carries the matching validation labels, and only then
export and publish the disk (#2668). Retired promotion no longer copies images
between projects. Tags, families, labels, source locks, OCI SBOMs,
candidate-executed tools, and source-only tests never substitute for the
matching running-workload or guest-image evidence. For a GCP deployment,
deploy.py gcp-deploy runs the scan as the release-scan identity and the
running-image check after rollout (ADR-070). It stores each redacted verdict
next to its raw evidence in the release-evidence bucket, under the
release-scans/ and deployments/ prefixes, not as an Actions artifact.

### ADR-037-R9

Protected Packer GCE builds in a developer build project (#2668) may publish
only the validated Kali, Ubuntu, and pre-promoted DC base set as GCE-native
disk.raw tarballs to ghcr.io/\<owner>/\<repository>/gce-\<role> through the
publish job of packer-gcp.yml. That job binds the gcp-image-build Environment,
rejects every ref except refs/heads/dev and refs/heads/main before
authentication, runs on a GitHub-hosted runner, and signs the exact OCI manifest
digest with actions/attest-build-provenance and push-to-registry: true. Each
publication carries the tag run-\<run number>.\<attempt>. release-gcp.yml names
the highest-tagged publication of each role in base_images of the release
manifest, and only after that publication verifies. The tenant import
(gcp-deploy and deploy.py gcp-images) MUST take the guest images from the
release manifest, never from a tag, a family, or a registry listing. Before any
change it MUST verify every role: the manifest digest, the OCI
artifact/layer/role contract, and a Sigstore bundle that satisfies
settings.release_trust at the build revision of the artifact, from
refs/heads/dev or refs/heads/main (ADR-037-R6). A mirror (--release-source)
changes the transport only. It sends a Google access token only to Artifact
Registry hosts and reads other registries anonymously. It MUST pull by digest,
import or reuse a digest-derived native GCE image that it created for the same
canonical reference, and require READY. It holds the deployment lock while it
imports and records the exact image resources in range-images.json (--store)
only after every role is ready, or prints them; it never writes a GitHub
Environment. Transfer buckets, objects, and any proven-necessary temporary
access MUST be narrowly scoped, retry-convergent, and removed on success and
failure. The import MUST NOT dispatch Packer or fall back to a tenant bake.

## Enforcement

- pre-commit
- ci
- agent-policy

## Evidence

- `https://github.com/Brad-Edwards/bigrae/issues/1519`
- [REV1 Build And Deployment Provenance Preflight (#1519)](https://github.com/OpenRAE/bigrae/blob/a1dbd59ec1b869200779bd822184cb1dcce4ede5/docs/_deprecated/architecture/rev1-build-deployment-provenance-preflight-1519.md)
- `docs/architecture/rev1-build-deployment-provenance.md`
- `scripts/adr_guard/adr_guard.py`
- `.github/zizmor.yml`
- `scripts/adr_guard/tests/test_deploy_workflow.py`
- `scripts/gcp/verify_running_image_ids.py`
- `scripts/gcp/tests/test_verify_running_image_ids.py`
- `.github/workflows/packer-gcp-validate.yml`
- `.github/workflows/packer-gcp.yml`
- `docs/architecture/gcp-guest-images.md`
- [GHCR VM Guest Images Preflight (#2297)](https://github.com/OpenRAE/bigrae/blob/a1dbd59ec1b869200779bd822184cb1dcce4ede5/docs/_deprecated/architecture/ghcr-vm-guest-image-preflight-2297.md)
- [Foundation-Only GCP Image Bootstrap Preflight (#2338)](https://github.com/OpenRAE/bigrae/blob/a1dbd59ec1b869200779bd822184cb1dcce4ede5/docs/_deprecated/architecture/gcp-foundation-image-bootstrap-preflight-2338.md)
- `docs/architecture/retired-gcp-environments-preflight-2668.md`
- `docs/architecture/ubuntu-php-security-refresh-preflight-2556.md`
- `docs/architecture/php-security-floor-design-2556.md`
- `shifter/engine/provisioner/config/_gdc.py`
- `shifter/packer/tests/test_packer_gcp.py`
- `.github/dependabot.yml`
- `https://docs.github.com/en/actions/security-for-github-actions/using-artifact-attestations/using-artifact-attestations-to-establish-provenance-for-builds`
- `https://docs.docker.com/build/ci/github-actions/attestations/`
- `.github/workflows/release-gcp.yml`
- `platform/deployer/gcp/Dockerfile`
- `scripts/bootstrap/gcp_provenance.py`
- `scripts/bootstrap/gcp_release_scan.py`
- `scripts/bootstrap/gcp_evidence.py`
- `scripts/bootstrap/gcp_rollout.py`
- `scripts/bootstrap/gcp_base_images.py`
- `scripts/bootstrap/tests/test_gcp_release_gates.py`
- `scripts/adr_guard/_guard/checks/release_workflow.py`
- `scripts/adr_guard/tests/test_release_workflow.py`
- `docs/architecture/github-less-gcp-deployment-design-2571.md`
