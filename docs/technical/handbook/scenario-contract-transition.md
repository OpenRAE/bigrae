# Scenario contracts: CyberScript, ACES and RAES

Reference for current producer compatibility, cleanup readers, and the historical contract transition.

This page records the transition requested by #1531 and the current supported
contract. Return to the [current-state handbook](../architecture.md).

## Current state

CyberScript is retired. Current authoring, package registration, catalog, API,
persistence and new provisioning use RAES. The platform currently pins
`raes==12.0.0` and `raes-env-packs==7.2.3` in its
[package manifest](https://github.com/OpenRAE/bigrae/blob/dev/shifter/shifter_platform/pyproject.toml)
and lockfile. Check those files when upgrading; a historical page is not a
second pin registry. Other dependencies in that manifest, such as the Markdown
parser added for #2090, do not change these pins.

Invitation delivery uses the manifest's direct `idna` dependency for
internationalized email domains.

Repository-wide maintenance can change this manifest without a change to the
scenario contract. The 2026-10-25 dependency security refresh changed only
supporting framework and tool dependencies. In that manifest, the 2026-10-28 logging and exception-handling cleanup (#2569) changed only Ruff lint rules. The 2026-11-29 CMS import cleanup (#2867) also changed only Ruff lint rules.
The 2026-12-11 Ruff consolidation (#3054) moved the shared Ruff settings to the root `ruff.toml`.

The 2026-12-14 module-level import change (#2868) changed Ruff lint rules and made the GCP SDKs base dependencies.
It also declared the direct PyJWT dependency. It did not change the RAES package pins or the serialized plan versions.

The 2026-12-16 CI change (#2881) changed only the Bandit exclusions in this manifest.
It did not change the RAES package pins or the serialized plan versions.

The 2026-12-16 model factories change (#2876) added the `factory-boy` development dependency.
It did not change the RAES package pins or the serialized plan versions.

The 2026-10-28 CI change (#2582) added the `pytest-split` test dependency and raised
the `autobahn` floor for CVE-2026-116579. These changes did not alter the RAES
package pins, the serialized plan versions, the ownership boundary, or the
migration contract on this page.

The 2026-10-28 WebSocket security update requires Autobahn 26.10.1 and its
CPython `cbor2` dependency update. It changes transport dependencies only; the
RAES pins, serialized plans, authoring contract and cleanup reader remain the
same. The related Node adapter lock updates affect the MCP HTTP transport.

The 2026-10-31 dependency security update (#2696) raised the `pyasn1` floor to
0.6.5. It did not change the RAES package pins, the serialized plan versions,
the ownership boundary, or the migration contract.

The 2026-11-13 dependency security update raised the `opentelemetry-api` floor
to 1.45.2 for CVE-2026-126360. It did not change the RAES package pins, the
serialized plan versions, the ownership boundary, or the migration contract.

The December 2026 security update moves the platform, Packer, and provisioner
locks to `semver` 3.1.3. The provisioner image lock uses the same version.
The platform lock also moves to `filelock` 4.3.0. The RAES package pins and
supported producer tuples stay the same.

The 2026-12-12 dependency security update (#3047) raised the Django floor to
6.0.10 for GHSA-cc89-hg86-h2hx and GHSA-gmp6-3w93-2w6x, and #2869 raised it to
6.0.11 for CVE-2026-115868. It did not change the RAES package pins, the
serialized plan versions, the ownership boundary, or the migration contract.

The 2026-12-12 image dependency change (#3060) moved the GCP SDKs into the
`gcp` extra and added an `oauthlib` constraint. It did not change the RAES
package pins, the serialized plan versions, the ownership boundary, or the
migration contract.

The 2026-12-23 dependency security update raised the `sqlparse` floor to 0.6.1
for CVE-2026-112307. It did not change the RAES package pins, the serialized
plan versions, the ownership boundary, or the migration contract.

The 2026-12-23 identity change (#3099) raised the `ujson` floor to 6.0.0
for CVE-2026-145573. It did not change the RAES package pins, the serialized
plan versions, the ownership boundary, or the migration contract.

The 2026-12-13 plan validation change (#2874) replaced the hand-written plan
checks in the provisioner with Pydantic models. It rejects a wrong resource
domain and malformed present values. It did not change the RAES package pins,
the serialized plan versions, the wire format, or the ownership boundary.

Only `shared.raes` and `shared.contracts.raes` import the released RAES module family. That boundary validates and
compiles authored intent into the RAES ProvisioningPlan. The independent
provisioner `realization.plan` package validates and reads plain serialized data,
not a second authored schema. New realization accepts `raes-provisioning-plan-v2` with producer `12.0.0`.
Images, cloud resources, secrets and backend realization remain BigRAE-owned.

## Transition history

| Stage | Status and meaning |
| --- | --- |
| CyberScript | Retired local authoring/provisioning implementation. Do not install it or import its former packages. |
| ACES integration | Historical contract name and earlier migration plans. Old parallel-rollout flags, aliases and parity inventories describe that period. |
| RAES hard cut | Current accepted ADR-024/031/032 contract. One package/catalog/API/provisioning vocabulary; no CyberScript fallback, dual reader or reversible selector. |

Existing content must be republished as a current environment pack and registered
through the normal CMS validator. Renaming old payload keys or labeling old
bytes as a new producer is not migration. Retired source/sidecar records are
removed by cutover migrations; terminal opaque historical envelopes remain
factual and inert.

Cleanup alone accepts the exact `raes-provisioning-plan-v2` / `11.0.1`, `v2` / `10.7.2`, `v2` / `10.6.0`,
`v2` / `10.2.0` and `v2` / `3.5.0` pairs through the current wire checks. It also accepts the exact
`raes-provisioning-plan-v1` / `2.0.0` pair through its isolated cleanup view. This preserves cleanup identities
without allowing old producers for new realization. It does not revive the
retired CyberScript or ACES path.

## Target and remaining qualification

The target stays one released RAES contract, with backend capabilities advertised
only when their admitted shapes have real guest effects and readback evidence.
The current
[backend manifest](https://github.com/OpenRAE/bigrae/blob/dev/shifter/shifter_platform/shared/raes/backend-manifest.json)
and realization envelope bound claims. Parsing a field, retaining a projection,
or passing unit conformance is not proof of live scenario support. Private packs
and executable adapters remain separately owned and authorized.

The registered-project implementation (#2716) adds constrained identity-authority
and platform-application support, with configuration readback from the provider.
The published manifest matches that capability builder; synthetic native plans
must produce nonempty account, policy, audit and secret work behind those claims.
Unsupported shapes are rejected before effects. RAE 10.7.2 includes the owning
fixes for large-authority admission and scalar-only delegation
([RAE #1885](https://github.com/OpenRAE/rae/issues/1885) and
[RAE #1886](https://github.com/OpenRAE/rae/issues/1886)). Preparation uses the
same published finite plan-authority profile; live scenario qualification
remains outstanding.

Package upgrades require coordinated producer/consumer pins, serialized-plan
parity, genuine guest-effect verification and cleanup compatibility. Do not
advertise full catalog parity from a language/package rename.

## Rollback

Cutover waits until retired provisioning work is terminal and fails closed when
it cannot establish that condition. Rollback is an operator-controlled restore
of the preceding release and matching pre-cutover database backup, with workers
stopped. There is no in-process mixed-schema rollback flag.

Before restoration, obtain data-owner approval and record the exact source, image digests, backup, and retained range inventory.
Keep old and new writers stopped during reconciliation.
Verify identity, policy, object references, cleanup authority, and provider resources before reopening admission.
Do not infer rollback safety from an atomic Helm upgrade or a source-only test.

The [hard-cut decision](https://github.com/OpenRAE/bigrae/blob/dev/docs/architecture/raes-migration-adr.md)
and [ADR records](https://github.com/OpenRAE/bigrae/tree/dev/docs/adr)
retain the detailed migration and realization constraints. Earlier preflights
are historical records and do not override them.


## Dependency release transition

The RAES 10.6.0 / env-packs 7.2.2 update adds parser contracts for scope-owned
audit logs and provider-qualified secret replication. Parser acceptance does
not add a backend capability. Unsupported effects still fail before dispatch.

The 10.7.2 update admits bounded full-size authorities and preserves scalar-only
delegation. Runtime and Packer dependencies, the worker producer gate and the
retained dependency tuple move together. RAE requires `rpds-py==2026.9.1` in
this release; no unrelated dependency versions change.

Before a future deployment, drain old provision/activate work and settle its
pending completion results. The completion validator also requires the installed
producer version. Preserve original plans; never relabel or replay them as the
new version. Retained ranges keep their cleanup-only reader. Deployment and
live tenant qualification require explicit user approval.

The 11.0.1 update (#2834) uses the released fix for bounded verification of
large secret plans. It retains the existing verification rules and adds
10.7.2 to the cleanup-only producer list. See the
[adoption design](https://github.com/OpenRAE/bigrae/blob/dev/docs/architecture/large-plan-release-adoption-2834.md).

The 12.0.0 update (#2954) adopts runtime step dispatch and shared PostgreSQL
run ledgers. It adds 11.0.1 to the cleanup-only producer list.
