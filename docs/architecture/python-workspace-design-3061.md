# Python uv workspace: design (#3061)

Status: implementation design. Date: 2026-12-12.

This design records the decisions for issue #3061.
The [preflight](python-workspace-preflight-3061.md) records the constraints.
ADR-004 owns the quality routing rules, and ADR-037 owns the image supply chain rules.

## Decisions

1. A virtual root `pyproject.toml` defines one uv workspace.
   It has no `[project]` table and lists each member explicitly.
2. Thirteen packages are members and share the root `uv.lock`.

   | Paths | Project names |
   | --- | --- |
   | `shifter/engine/provisioner`, `shifter/engine/openvpn` | `provisioner`, `shifter-openvpn` |
   | `shifter/installation` | `installation` |
   | `shifter/shifter_adapter_sdk`, `shifter/shifter_client` | `bigrae-adapter-sdk`, `bigrae-client` |
   | `scripts/bootstrap`, `scripts/gcp` | `bootstrap`, `gcp-scripts` |
   | `scripts/check_layer_imports`, `scripts/check_rds_pending_modifications` | `check-layer-imports`, `check-rds-pending-modifications` |
   | `scripts/assert_portal_inspection`, `scripts/handle_sd_replacement` | `assert-portal-inspection`, `handle-sd-replacement` |
   | `uat/event-load-harness`, `uat/range-functional-smoke` | `event-load-harness`, `range-functional-smoke` |

3. Three packages keep their own `uv.lock`.
   A workspace has one `requires-python`, the intersection of the member values.

   | Package | Reason |
   | --- | --- |
   | `shifter/shifter_platform` | It requires Python 3.14. The provisioner and GCP deployer images run Python 3.12. |
   | `shifter/packer` | It requires Python 3.14 for the same reason. |
   | `platform/terraform/modules/portal/eks/lambda` | Its `==3.12.*` requirement would limit every member to Python 3.12. The Lambda package has its own runtime and wheel target. |

4. Each member-to-member dependency uses a `{ workspace = true }` source.
   The edges do not change: bootstrap, GCP scripts, and the event-load harness use `installation`.
   The harness uses `range-functional-smoke`, the provisioner uses `shifter-openvpn`, and the SDK uses `bigrae-client`.
5. The first workspace lock keeps the versions that the old locks resolved.
   Where two old locks have different versions of one package, the workspace uses the higher version.
   Ruff is the exception: the lock uses 0.15.18, the version that `.pre-commit-config.yaml` pins.
   Ruff 0.16 removes some S310 and BLE001 findings that 0.15 reports, so two versions give different results for one file.
   The production exports of the provisioner and the GCP deployer install the same package set as before.
   Two optional sets add one package each, because a shared package moves to the higher version:

   | Member and selection | Added package | Cause |
   | --- | --- | --- |
   | Provisioner `dev` group | `ast-serialize` | `mypy` moves to the OpenVPN version |
   | Functional smoke `gcp` extra | `opentelemetry-api` | The Google Cloud client packages move to the event-load harness versions |
6. Each member keeps its tool settings, test settings, groups, and extras in its own `pyproject.toml`.
7. Dependabot has one `uv` entry at `/` and one for each excluded package.
8. A change to the root `pyproject.toml` or `uv.lock` starts the full quality matrix.
9. A root command that does not use a member runs with `uv run --no-project`.

## Architecture

uv finds the nearest `pyproject.toml`, and then the workspace root above it.
In a member directory, `uv sync` and `uv run` select that member.
`uv sync --package <name>` and `uv export --package <name>` select a member from any directory.
`uv run --project <path>` selects the member at that path.
The CI jobs and the Makefile run in the member directory, so their commands do not change.

All members share one environment at the root `.venv`.
An exact `uv sync` replaces the package set of the previous member.
A CI job uses one checkout, so this does not change the CI result.
An excluded package keeps its own `.venv` and lock.

A root command without `--no-project` selects the virtual root.
uv then installs every member into the root environment.
uv also rejects an interpreter below Python 3.12, for example `--python 3.11`.
The ADR guard, the chart tests, the stack smoke, and the documentation build are root commands.

`uv build` in a member writes to the root `dist/` directory.
The SDK build sets `--out-dir dist` to keep its output in the SDK directory.

### Images

| Image | Python dependency source | Change |
| --- | --- | --- |
| GCP deployer | `uv export --package bootstrap` from the root lock | The build context adds the root `pyproject.toml` and `uv.lock` |
| Provisioner | `uv export --package provisioner` from the root lock (#3060) | The build context is the repository root, limited by `Dockerfile.dockerignore` |
| Portal, Packer preparation | Their own `uv.lock` | None |
| OpenVPN | No Python dependencies | None |
| Lambda package | Its own `uv.lock` | None |

`uv export --frozen` reads the lock and does not resolve.
It does not need the `pyproject.toml` of the members that are not in the build context.
Issue #3060 replaced the provisioner requirements locks with an export from the root `uv.lock`.

## Systems security engineering

The change affects the dependency resolution of the members and the inputs of two images.
It does not change a runtime trust boundary, credential, or service.

| Asset | Threat | Control | Verification |
| --- | --- | --- | --- |
| Member dependency sets | The unified lock adds or removes a package for a member | The first lock keeps the old versions as preferences | Compare the export of each member from the old and new locks |
| Security floors | A floor in a member stops having effect | uv reads `constraint-dependencies` only from the root. The root sets the `oauthlib` floor (#3060). The platform keeps its floors in its own lock | Read the root and member `[tool.uv]` tables |
| Image installs | An image installs packages that are not hash-pinned | The deployer and provisioner installs keep `--require-hashes` | The provisioner Dockerfile tests and the deployer image job |
| Deployer build context | The root files open the context to other source | The Dockerfile-specific ignore file adds only `pyproject.toml` and `uv.lock` | Read the ignore file |
| Dependency updates | No update tool watches a lock | Dependabot has one entry for each lock root | `test_dependabot_owns_every_python_package_root` |
| CI enforcement | A root lock change does not start the member jobs | `force_full_matrix` includes the root files | The quality-ownership test for the root files |
| Vulnerability scan | The OSV scan misses a lock | The scan finds each `uv.lock` in the checkout | `test_osv_scans_every_owned_lockfile_and_fails_on_findings` |

Residual risk: one Dependabot update now changes the versions of all members.
The full quality matrix tests each member for that change.

## Data flow

```mermaid
flowchart LR
  bot[Dependabot]
  author[Contributor]
  index[(Package index)]
  subgraph repo[Reviewed repository content]
    root[(Root pyproject.toml)]
    members[(Member pyproject.toml files)]
    lock[(Root uv.lock)]
    own[(Excluded package locks)]
  end
  subgraph ci[CI runner]
    classify[Classify changed paths]
    jobs[Member lint and test jobs]
    deployer[Deployer image build]
    provisioner[Provisioner image build]
  end
  author -->|reviewed change| repo
  bot -->|update pull request| repo
  index -->|metadata and hashes| lock
  root -->|member list| lock
  members -->|requirements| lock
  lock -->|frozen member export| jobs
  lock -->|hashed bootstrap export| deployer
  lock -->|hashed provisioner export| provisioner
  classify -->|full matrix for root files| jobs
```

The trust boundaries are the review of repository content, the package index, and the CI runner.
The package index is outside the boundary; the lock hashes protect the downloads.

## Policy and architecture as code

| File | Change |
| --- | --- |
| `pyproject.toml`, `uv.lock` | Add the workspace and its lock |
| Member `pyproject.toml` files | Replace path sources with workspace sources |
| Member `uv.lock` files | Remove |
| `.github/dependabot.yml` | One workspace entry and one entry for each excluded package |
| `.github/quality-path-filters.yaml` | Add the root files to `force_full_matrix` |
| `.github/workflows/_quality.yml`, `Makefile`, `scripts/stack-smoke/` | Add `--no-project` to root commands. Keep the SDK build output in its directory |
| `.github/workflows/deploy.yml` | Start the GCP deployment for a root lock change |
| `platform/deployer/gcp/` | Export the bootstrap closure from the root lock |
| `scripts/check_provisioner_locks/`, `.pre-commit-config.yaml` | Compare the provisioner locks with the root lock |
| `scripts/adr_guard/tests/test_deploy_workflow.py` | Require one Dependabot entry for each lock root |
| `scripts/setup-worktree.sh` | Remove the link to the provisioner `.venv` |
| `docs/adr/README.md`, `docs/technical/dev/adr-enforcement.md`, `docs/technical/architecture.md` | Describe the workspace lock |
| `README.md`, `docs/ops/gcp-event-capacity.md`, `shifter/shifter_adapter_sdk/README.md` | Use `--no-project` for root commands and `--out-dir dist` for the SDK build |

No ADR changes. The ADR-037-R4 hash rule applies without change.

## References

- [uv workspaces](https://docs.astral.sh/uv/concepts/projects/workspaces/)
- [uv project export](https://docs.astral.sh/uv/concepts/projects/export/)
- [uv in Docker: workspaces](https://docs.astral.sh/uv/guides/integration/docker/#intermediate-layers-in-workspaces)
- [Dependabot support for uv workspaces](https://github.com/dependabot/dependabot-core/issues/12072)
