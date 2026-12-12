# Image dependencies from uv.lock: design (#3060)

Status: implementation design. Date: 2026-12-12.
Diataxis purpose: explanation for contributors.

This design applies the [architecture preflight](uv-image-dependencies-preflight-3060.md) for [issue #3060](https://github.com/OpenRAE/bigrae/issues/3060).
ADR-037-R2 and ADR-037-R4 govern it. No new ADR is necessary.

## Architecture

| Component | Decision |
| --- | --- |
| `shifter/shifter_platform/pyproject.toml` | The `gcp` extra declares Pub/Sub, Secret Manager, Storage, and Kubernetes. `google-auth` stays a base dependency. |
| `shifter/engine/provisioner/pyproject.toml` | The `gcp` extra declares `google-auth`, Compute, IAM, Pub/Sub, Secret Manager, Storage, and `pycdlib`. |
| `[tool.uv].constraint-dependencies` | The platform `pyproject.toml` and the root workspace `pyproject.toml` set the `oauthlib>=4.0.1` security floor. uv reads this setting only from the workspace root, so the provisioner floor is at the root (#3061). |
| `uv.lock` | The platform has its own lock. The provisioner is a member of the root workspace and uses the root `uv.lock`. Each lock resolves the base dependencies, the `gcp` extra, and the `dev` group together. |
| Portal Dockerfile | The builder stage exports the lock and installs it in one hash-enforced call. |
| Provisioner Dockerfile | The build context is the repository root, limited by `Dockerfile.dockerignore`. A digest-pinned uv stage exports the provisioner member from the root lock. Only the requirements file goes into the runtime stage. pip installs it with `--require-hashes`. |
| CI lint jobs | `uv sync --locked` fails when the lock is stale against a `pyproject.toml`. |

An extra is the standard way to declare an optional runtime capability of a package.
Dependency groups are for development tools.
The images select the extra explicitly, so a future extra does not enter an image by default.

The portal export command:

```sh
uv export --no-emit-project --frozen --no-default-groups --no-dev --extra gcp \
  --output-file requirements.txt
```

The provisioner export command selects the workspace member and omits the workspace packages:

```sh
uv export --package provisioner --frozen --no-emit-workspace --no-default-groups \
  --no-dev --extra gcp --output-file requirements.txt
```

A frozen export reads the lock and does not resolve.
The provisioner export stage needs only the root `pyproject.toml`, the root `uv.lock`, and the provisioner `pyproject.toml`.

A failed export or install stops the image build.

## Data flow

```mermaid
flowchart LR
  subgraph repo[Reviewed repository]
    pyproject[(pyproject.toml)]
    lock[(uv.lock)]
  end
  subgraph ci[CI lint job]
    check[uv sync --locked]
  end
  subgraph build[Image build]
    export[uv export stage]
    reqs[(requirements.txt with hashes)]
    install[pip or uv pip install --require-hashes]
  end
  pypi[(PyPI)]
  image[(Runtime image)]
  scan[Image vulnerability scan]

  pyproject -- declarations --> check
  lock -- locked resolution --> check
  lock -- pins and hashes --> export
  export -- generated file --> reqs
  reqs -- pins and hashes --> install
  pypi -- wheels, untrusted --> install
  install -- verified packages --> image
  image -- package inventory --> scan
```

The trust boundary is between PyPI and the install step.
The install step accepts a wheel only when its hash is in the reviewed `uv.lock`.

## Systems security engineering

| Threat | Control | Verification |
| --- | --- | --- |
| A tampered or substituted wheel from the index | `--require-hashes` and `--only-binary :all:` against hashes in the reviewed `uv.lock` | Tests assert a hash on each exported line. The image build fails on a hash mismatch. |
| A stale lock: `pyproject.toml` changes, but the image installs old pins | `uv sync --locked` in the portal and provisioner lint jobs | The CI lint job fails. |
| Development tools in a production image | `--no-default-groups` and `--no-dev` | Tests assert that `pytest`, `ruff`, `mypy`, and `debugpy` are not in the export. |
| A known-vulnerable `oauthlib` from re-resolution | `oauthlib>=4.0.1` constraint in the platform and root `pyproject.toml` | `tests/test_dependency_security.py` and the provisioner export test. |
| Other repository content in the provisioner build context | `Dockerfile.dockerignore` admits only the files that the build copies | `tests/test_dockerfile.py` |
| A vulnerable package in the built image | Existing exact-image Trivy scan | CI image scan. |
| A floating builder image | Digest-pinned uv builder images (ADR-037-R2) | Existing Dependabot docker updates. |
| CVE-2026-116591 in `klauspost/compress` 1.19.1 in the provisioner Terraform binary | The Terraform build stage pins `klauspost/compress` 1.20.2 with `go mod edit`, records its hash with `go mod download`, and builds in read-only module mode | `tests/test_dockerfile.py` and the image scan. |

The build needs no cloud or tenant credentials.
The change adds no runtime input, endpoint, or authority.

## Package set

The package names in each image do not change.
New resolution selects newer allowed versions for the GCP SDKs and their transitive dependencies.
For the provisioner, the root workspace lock resolves `grpcio` and `grpcio-status` 1.84.0.
