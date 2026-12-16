# Build and Deployment Provenance

Status: active

Issue: [#1519](https://github.com/Brad-Edwards/bigrae/issues/1519)

ADR: [ADR-037](../adr/index.yaml)

This is the operator reference for the supply chain provenance controls Shifter
applies to its build and deployment pipelines. The trust-boundary rationale is in
[REV1 Build And Deployment Provenance Preflight (#1519)](https://github.com/OpenRAE/bigrae/blob/a1dbd59ec1b869200779bd822184cb1dcce4ede5/docs/_deprecated/architecture/rev1-build-deployment-provenance-preflight-1519.md);
the enforced rules are `ADR-037-R1..R6`.

## Controls at a glance

| Control | Where | Enforcement |
| --- | --- | --- |
| Third-party actions pinned to a full commit SHA | credentialed `.github/workflows/*` | `workflow-action-sha-pinning` adr_guard check (`ADR-037-R1`), fail-closed |
| Container bases pinned to `@sha256` digests | every committed `Dockerfile` `FROM` | digest-only `FROM` + Dependabot `docker` (`ADR-037-R2`) |
| Downloaded CLIs integrity-verified | provisioner `terraform` (and `kubectl`/`virtctl` in the GDC build), `kubeconform`, `kube-linter` | `sha256sum -c` before use (`ADR-037-R3`) |
| Python runtime deps hash-pinned | provisioner image | `pip install --require-hashes` from reviewed locks (`ADR-037-R4`) |
| Build-only Python package manager removed | portal and deployer images | Remove `pip` after dependencies are installed, including its vendored libraries; exact-image vulnerability scans still block rollout. |
| SBOM + signed provenance for release images | portal, provisioner, guacd, guacamole-client builds | `docker/build-push-action` `provenance: mode=max` + `sbom: true`, then `actions/attest-build-provenance` (`ADR-037-R5`) |
| Deploy verifies attestation before rollout | AWS ECS (portal, provisioner, guacd, guacamole-client) | `gh attestation verify oci://<image@digest> --repo "$GITHUB_REPOSITORY" --signer-repo "$GITHUB_REPOSITORY"` (`ADR-037-R6`) |
| Deploy verifies attestation before rollout | GKE (portal, provisioner, guacd, guacamole-client, openvpn) | `gcp-deploy` verifies the registry-stored Sigstore bundle of each digest with the Sigstore trust root, with no GitHub API (`ADR-037-R6`, ADR-070) |

## Refresh procedures

### GitHub Actions SHA pins

Dependabot's `github-actions` ecosystem opens PRs bumping the pinned SHA and its
`# <version>` comment together. The `workflow-action-sha-pinning` check keeps
every credentialed workflow SHA-pinned; a Dependabot PR that only moves a tag
would fail the check, so pins stay full SHAs.

### Container base-image digests

Every `FROM` is `image@sha256:<digest>` with the human-readable tag on the
preceding `# base image:` comment line.
A Docker Hub image is pulled through Google's mirror, for example `mirror.gcr.io/library/python@sha256:<digest>`.
The mirror keeps the Docker Hub digest. Digest-only (no tag on the `FROM`)
satisfies SonarCloud `docker:S8431` ("specify either version tag or digest").

To refresh a base image digest, resolve the current digest for the recorded tag
and update both the `FROM` and its comment:

```sh
docker buildx imagetools inspect <image>:<tag> --format '{{.Manifest.Digest}}'
```

Then make sure that the mirror serves the new digest:

```sh
docker buildx imagetools inspect mirror.gcr.io/library/<image>@sha256:<digest>
```

The mirror serves only the images that it has in its cache.

The `.github/dependabot.yml` `docker` ecosystem covers every image directory.
Dependabot refreshes a digest-only pin on a best-effort basis.
It opens an initial PR, but it does not always replace that PR when newer digests ship
([dependabot-core#7387](https://github.com/dependabot/dependabot-core/issues/7387)).
It cannot add a digest to a tag-only pin.

The command above is the authoritative refresh. Run it on a reviewed schedule, or when a CVE causes a rebuild.
Dependabot is the reminder, not the guarantee.

### Downloaded CLIs

`shifter/engine/provisioner/Dockerfile` builds `terraform` from the commit of
its release tag, with a fixed Go toolchain and `klauspost/compress` 1.20.2.
The build checks the fetched commit. Only the GDC build (`INSTALL_KUBEVIRT=true`)
installs `kubectl`, verified against the published `kubectl.sha256`, and
`virtctl`, verified against a pinned SHA-256 value.

The GCP deployer
image (`platform/deployer/gcp/Dockerfile`) verifies `terraform` and `trivy`
against SHA-256 values pinned in that Dockerfile. Change each version and its
SHA-256 value together. It builds `gke-gcloud-auth-plugin`, `kubectl`, `helm`,
and `oras` from pinned upstream commits. Each build checks the fetched commit
and relies on `go.sum` and the Go checksum database for each module.

`kubeconform` is verified against its release `CHECKSUMS` manifest.
`kube-linter` publishes a cosign `.sig` but no SHA manifest.
Its tarball SHA-256 is pinned in `_quality.yml` (`KUBE_LINTER_SHA256`) and verified before extraction.
Change that value with the version.

### Python locks (portal and provisioner)

A `uv.lock` is the only Python dependency lock for each image.
The portal uses `shifter/shifter_platform/uv.lock`.
The provisioner uses the root workspace `uv.lock`.
The GCP SDKs are base dependencies in each `pyproject.toml` (#2868).
Each Dockerfile exports the lock at build time.
The portal export:

```sh
uv export --no-emit-project --frozen --no-default-groups --no-dev \
  --output-file requirements.txt
```

The provisioner export:

```sh
uv export --package provisioner --frozen --no-emit-workspace --no-default-groups \
  --no-dev --output-file requirements.txt
```

The export contains a hash for each package.
The portal installs it with `uv pip install --require-hashes`.
The provisioner installs it with `pip install --require-hashes`.
The provisioner runs the export in a separate stage, so uv is not in the runtime image.
The provisioner build context is the repository root; `Dockerfile.dockerignore` limits it.

To change a dependency, edit `pyproject.toml` and run `uv lock` in the package directory.
Commit `pyproject.toml` and `uv.lock` together.
CI runs `uv sync --locked`, which fails when the lock is stale.

## Attestation and verification

Release image builds embed an SBOM and maximum BuildKit provenance.
They also create a GitHub OIDC-signed attestation (`actions/attest-build-provenance`).
The attestation binds to the fully qualified image name and the exact `@sha256` digest. The AWS deployment verifies
that attestation with `gh attestation verify` against the fixed
`Brad-Edwards/bigrae` repository identity and the exact digest before it mutates
any runtime. Any verifier failure, missing attestation, repository mismatch, or
digest mismatch is a hard `::error::` and non-zero exit; there is no bypass.

The image-building reusable workflows request the `attestations` token scope, so
`deploy.yml` grants `attestations: write` to the jobs that call
`_shifter-engine.yml`, `_shifter-platform.yml`, and `_gcp-dev.yml`. A reusable
workflow cannot request a broader `GITHUB_TOKEN` scope than its caller, so
omitting this grant fails the run at startup.

The GCP path stores each attestation with its image (#2571, ADR-070). The
release workflow (`release-gcp.yml`) and the CI build in `_gcp-dev.yml` attest
with `push-to-registry: true`, so the Sigstore bundle is an OCI referrer of the
image digest. `gcp-deploy` reads the referrers from the registry and verifies
each bundle with the Sigstore public-good trust root. The policy requires:

- the GitHub Actions OIDC issuer;
- the immutable source repository ID and owner ID (`settings.release_trust`, or
  the GitHub context in CI);
- a source revision equal to the release manifest revision.

The in-toto statement must name the exact image digest and use the SLSA
provenance v1 predicate. Any failure stops
the deploy before the rollout; there is no bypass.

## Scope: OCI images vs. Packer VM images

The attestation and verification controls apply to the **OCI** release images
(portal, provisioner, guacd, guacamole-client; on GCP also openvpn and the
deployer image). Packer AMI/GCE artifacts are
**not** OCI images and are **not** represented as OCI provenance.
The action SHA-pin control (`ADR-037-R1`) covers their credentialed workflows.
The OCI attestation flow makes no claim about the immutable Packer manifest keyed
by the AMI/GCE image identifier. [Packer installer downloads](#packer-installer-downloads)
describes the download controls inside Packer provisioning.

### Guacamole image identity

guacd / guacamole-client are version-pinned upstream bases on immutable ECR
repositories. Each has the tag `<version>-<git-tree-hash>` of its build context,
so that the attestation stays honest on immutable ECR.
The tag changes only when the image content changes.
Changed content gives a newly built and attested image. Unchanged content reuses the attested image.

The guac module's `data.aws_ecr_image` resolves that tag to its immutable `@sha256` digest.
It pins that digest in the task definition.
The deploy resolves the same deterministic tag, so the attested digest is the deployed digest.

## Packer installer downloads

Packer provisioning verifies each network download before it runs (#3062).
Apt sources use signed repositories, and each signing key has a pinned SHA-256.
The Windows installers, the SSM Agent package, and the uv archive have pinned SHA-256 digests.
Caldera is pinned to a commit, which also pins its submodules.
`TestVerifiedDownloads` in `shifter/packer/tests/test_packer.py` rejects an unverified download, a download piped into a shell, and an unpinned clone.
