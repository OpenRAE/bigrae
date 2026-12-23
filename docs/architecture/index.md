# Architecture records

Read the [current-state architecture handbook](../technical/architecture.md)
for the runtime, ownership and support model. It is published through the
single MkDocs site and linked from the root README.

This directory contains explanations of designs and references to implementation evidence.
Git history and the owning issues keep removed historical issue records.
Preflights record constraints at an issue's review baseline.
Their status notes apply at direct links as well as through this index.
They do not prove implementation, activation, support, or live qualification.
Original evidence and paths remain available for traceability.

The [Terraform Checkov policy preflight (#2878)](terraform-checkov-policy-preflight-2878.md)
records rule parity, scan coverage, and deployment authorization boundaries before checker retirement.

The [#3050 retirement boundary](design-record-retirement-boundary-3050.md) explains the proposed cleanup of retired design records.
It records constraints, not completed removal decisions.

Accepted ADRs and durable designs also live here.
They retain their stated authority until amended or superseded.
An accepted ADR can retain constraints first recorded in a preflight.
The filename alone does not determine a decision's authority.
Read the [decision guide](../adr/README.md), source code, and current handbook together.

## Choose a record

The [GCP secret rotation preflight (#3066)](gcp-secret-rotation-preflight-3066.md) records credential ownership, consumer adoption, and security gates.
The [GCP secret rotation design (#3066)](gcp-secret-rotation-design-3066.md) records the secret inventory, #3032 reuse seam, data flows, and security controls.

The [deployer CI repair preflight (#3152)](deployer-ci-repair-preflight-3152.md) records Python compatibility and ADR parser preservation boundaries.

| Reader question | Route and applicability |
| --- | --- |
| How does the current system work? | [Current architecture](../technical/architecture.md): maintained explanation with source and qualification limits |
| Which design boundary applies? | [External runtime design](external-scenario-runtime-design.md): durable explanation; runtime support still needs evidence |
| Where should infrastructure rules run? | [Infrastructure policy preflight (#2877)](infrastructure-policy-preflight-2877.md): tool ownership, preserved behavior tests, and migration boundaries |
| Which decision is accepted? | [ADR-070](../adr/070-github-less-gcp-deployment.md): release-based GCP deployment decision |
| Which decision was superseded? | [ADR-067](../adr/067-model-access-enforcement-optional.md) links its replacement, [ADR-068](../adr/068-model-access-broker-parked.md) |
| What is required? | [Requirement reference](../requirements/README.md): normative statements and traceability; `ACTIVE` does not mean delivered |
| What did an audit find? | [Audit reference](../audit/README.md) and [REV1 review](rev1/README.md): dated findings with baseline limits |
| What did the research suggest? | [Research reference](../research/README.md) and [CTF studies](../ctf/README.md): results, recommendations, and estimates |
| Where are visual examples explained? | [Design explanations](../design/README.md), including maintained HTML/CSS artifact descriptions |

## Dedicated on-premises design

The [range-host preflight (#3104)](on-prem-range-host-preflight-3104.md) records Proxmox bootstrap, custody, privilege, storage, and network-slot boundaries before P12 implementation.

The [installation contract](on-prem-installation-contract.md) explains the experimental P01 settings and release data.
It grants no runtime capabilities or qualified support.

The [on-prem deployment preflight (#3083)](on-prem-deployment-preflight-3083.md)
records deployment boundaries, required decisions, and existing contracts before design agreement.
The [dedicated design](on-prem-deployment-design-3083.md) defines the supplied stack that the maintainer accepted.
The [delivery plan](on-prem-deployment-delivery-3083.md) lists one-PR implementation boundaries and dependencies.
[ADR-075](../adr/075-dedicated-on-premises-deployment.md) records agreement on the complete design.
The [installation contract preflight (#3093)](on-prem-installation-contract-preflight-3093.md)
records P01 schema, capability, release, and security boundaries before implementation.

The [platform foundation preflight (#3094)](on-prem-platform-foundation-preflight-3094.md)
records host ownership, encryption, system privileges, and network enforcement boundaries for P02.
The [platform foundation](on-prem-platform-foundation.md) explains the P02 host, RKE2, Cilium, and admission controls.

The [storage preflight (#3095)](on-prem-storage-preflight-3095.md)
records P03 disk ownership, admission, credential, recovery, and consumer boundaries.
The [dedicated Ceph storage](on-prem-storage.md) explanation defines the P03 block, object, custody, and admission design.

The [OpenBao preflight (#3096)](on-prem-openbao-preflight-3096.md)
records independent recovery, scoped JWT roles, PKI rotation, and cross-cutting validation boundaries for P04.
The [OpenBao and certificate explanation](on-prem-openbao-services.md)
defines the restricted Raft topology, offline custody, JWT roles, PKI hierarchy, and overlap rotation controls.
The [range-host bootstrap architecture](on-prem-range-hosts.md)
describes the P12 Proxmox VE host admission, encrypted ZFS mirror, API confinement, and slot baseline implementation.

The [messaging preflight (#3098)](on-prem-messaging-preflight-3098.md)
defines P06 broker durability, Redis compatibility, credential custody, and cross-cutting validation boundaries.
The [messaging services explanation](on-prem-messaging.md)
defines the restricted RabbitMQ quorum-queue topology, authenticated TLS Redis, credential custody, and probe boundaries.

The [RGW adapter preflight (#3100)](on-prem-rgw-preflight-3100.md)
explains version checks, atomic writes, signed access and cleanup after competing writes in P08.
The [RGW storage adapters](on-prem-rgw.md) explanation defines the shared `RGWObjectStorage` implementation, data flows, controls, and limits.

The [PostgreSQL preflight (#3097)](on-prem-database-preflight-3097.md)
defines P05 database duties, custody, TLS, admission, backup, and runtime integration boundaries.
The [dedicated PostgreSQL services](on-prem-database.md) explanation defines the P05 CloudNativePG topology, six duty categories, admission policies, and operating limits.
The [dedicated Keycloak design](on-prem-keycloak.md) explains P07 login, bootstrap, service proofs and revocation.

## Find implementation history

The [performance budget preflight (#717)](performance-budget-preflight-717.md)
records measurement semantics, bundle accounting, existing browser infrastructure, and security boundaries for ADR-077.
The [performance budget design (#717)](performance-budget-design-717.md)
records the measurement architecture, data flows, and security analysis for ADR-077.

The [usage metering preflight (#325)](usage-metering-preflight-325.md) records measurement meanings, attribution, evidence ownership, and report security boundaries before implementation.

The [GitHub tenant deployment preflight (#2672)](deploy-to-tenant-preflight-2672.md)
records the existing AWS/GCP boundaries and conditions for the pending deployment decision.
The [GitHub tenant deployment retirement design (#2672)](deploy-to-tenant-retirement-design-2672.md)
records the decision to retire GitHub Actions tenant deployment on both clouds.

The [release fragment retirement preflight (#3048)](release-fragment-retirement-3048.md) records the release evidence and documentation boundaries for fragment removal.
The [User branch removal preflight (#3042)](dead-user-branches-preflight-3042.md)
records caller reachability, credential boundaries, and retained system paths.
The [retired AWS portal operations design (#3051)](aws-retired-portal-ops-design-3051.md)
records removal boundaries and deferred diagnostics before implementation.
The [unused script code boundary (#3046)](dead-script-code-boundary-3046.md) distinguishes removable helpers from retained validation and workflow behavior.

The [root Ruff configuration design (#3054)](root-ruff-config-design-3054.md) explains how packages extend the shared Ruff policy.
The [Python workspace preflight (#3061)](python-workspace-preflight-3061.md) records resolution domains, runtime isolation, and dependency-consumer boundaries.
The [Python workspace design (#3061)](python-workspace-design-3061.md) records the workspace members, the excluded packages, and the lock consumers.
The [platform Node.js toolchain boundary (#3056)](node-toolchain-boundary-3056.md) records lint, test, coverage, and runtime constraints for consolidation.
The [MCP npm workspace boundary (#3062)](mcp-workspace-boundary-3062.md) records dependency, quality-routing, and server-process constraints before consolidation.

The [Packer behavior-test preflight (#3063)](packer-behavior-tests-preflight-3063.md) records native-tool ownership, script isolation, and security-coverage boundaries before replacement of source-text assertions.

The [legacy CTF notification removal preflight (#3059)](legacy-ctf-notification-removal-preflight-3059.md)
records data-retirement conditions, scheduler fences, and the retained communication ledger boundaries.

The [communication target discovery design (#3076)](communication-target-discovery-design-3076.md)
records the bounded scan window, the encrypted continuation cursor, and live admission.

The [schema-bound browser API preflight (#2875)](typed-openapi-client-preflight-2875.md)
records generated path typing, shared security controls, multipart encoding, and bounded download behavior.

The [platform model factories preflight (#2876)](platform-model-factories-preflight-2876.md)
records fixture identity, model validation, tenancy, and test-isolation boundaries before consolidation.

The [platform model factories design (#2876)](platform-model-factories-design-2876.md)
records the factory contracts, the shared user fixture, and the named fixture variants.

The [unused Terraform boundary (#3055)](terraform-unused-boundary-3055.md) records output readers, credential retirement, and provider/state safety before cleanup.

The [image dependency preflight (#3060)](uv-image-dependencies-preflight-3060.md) records lock ownership, build integrity, and cross-cutting boundaries before dependency consolidation.
The [image dependency design (#3060)](uv-image-dependencies-design-3060.md) records the `gcp` extras, the export stages, and their security controls.

The [provisioner secret boundary preflight (#2872)](provisioner-secret-boundary-2872.md)
records provider resolution, secret lifecycle, and cross-cutting validation constraints before implementation.

The [provisioner plan validation preflight (#2874)](raes-plan-pydantic-preflight-2874.md)
records Pydantic validation ownership, wire compatibility, trusted execution context, and safe error boundaries before implementation.

The [range backend interface preflight (#2870)](range-backend-interface-preflight-2870.md)
records backend selection, shared verification, and cleanup constraints before implementation.

The [unified cloud adapter preflight (#3058)](unified-cloud-adapters-preflight-3058.md)
records shared adapter ownership, contract differences, configuration boundaries, and security constraints before consolidation.

The [cloud SDK confinement preflight (#2871)](cloud-sdk-confinement-preflight-2871.md)
records application adapter boundaries, existing security gates, and behavior-preservation constraints before implementation.

The [Engine service package design](engine-service-packages-preflight-2863.md) records the package boundaries for issue #2863.
The [Engine import structure](engine-import-design-2865.md) design replaces that grouping with layer packages.

The [CMS import preflight](cms-imports-preflight-2867.md) records the startup and lint boundaries for issue #2867.
The [CMS import design](cms-import-design-2867.md) records the layers and cycle removal for issue #2867.

The [remaining package imports preflight](remaining-package-imports-preflight-2868.md) records the startup, SDK, and enforcement boundaries for issue #2868.
The [remaining package imports design](remaining-package-imports-design-2868.md) records the cycle removal and enforcement for the other platform packages and the provisioner.

The [Django-free contracts preflight (#2869)](django-free-contracts-preflight-2869.md) records package, image, and cross-cutting validation boundaries before extraction.
The [Django-free contracts design (#2869)](django-free-contracts-design-2869.md) records the `shared.contracts` boundary, lock hygiene, and Import Linter rules.

The [shared contract validation preflight (#2873)](shared-contract-validation-preflight-2873.md)
records Pydantic compatibility, digest profiles, and cross-cutting validation boundaries before implementation.
The [shared contract validation design (#2873)](shared-contract-validation-design-2873.md)
records the Pydantic model boundary, the canonical digest entry point, and the verification.

The [Guacamole credential-file preflight (#2565)](guacamole-secret-files-preflight-2565.md)
records the image, Secret, parser, and verification boundaries before implementation.
The [Guacamole credential-file design (#2565)](guacamole-secret-files-design-2565.md)
records the chosen file-delivery contract.

Use the issue number or subject to locate a record without treating it as
installation guidance:

```shell
rg --files docs/architecture | rg 'preflight|review'
```

REV1 and later adoption reviews are dated assessments. Their evidence limits and
superseding decisions matter. Do not infer a live release claim from a proposed
control or an earlier passing test. This directory remains excluded from the
public MkDocs site; exclusion is not a confidentiality boundary.

The [CTF range-status preflight (#2577)](ctf-range-status-commit-boundary-2577.md)
explains the commit boundary clarified in ADR-025 and the remaining delivery risks.

Issue #3045 removed the `operation_policy.py` modules; where a note names one, update the [authorization surface inventory](../../shifter/shifter_platform/tests/contracts/identity_authorization_surfaces.json) instead.

- [Package quality workflow reuse preflight (#2881)](quality-package-reuse-preflight-2881.md): execution reuse, routing preservation, and CI security boundaries.
- [Package quality workflow reuse design (#2881)](quality-package-reuse-design-2881.md): reusable package workflows, job map, Bandit configuration, and trust boundaries.

## Durable design notes

These retain their stated design authority and are not historical preflights:

- [Artifact preparation](raes-in-tenant-artifact-preparation-design-1583.md)
- [RAES hard cut](raes-migration-adr.md)
- [RAES 10.6 contract-pair adoption boundary](raes-contract-pair-adoption-2722.md)
- [Tenant trial archive intake boundary](experiments-trial-archive-intake-boundary-2740.md)
- [Disposable trial worker boundary](disposable-trial-workers-boundary-2741.md)
- [Engine import structure](engine-import-design-2865.md)
- [Pack experiment admission boundary](experiment-admission-boundary-2742.md)
- [Admitted trials on disposable workers](parallel-trial-dispatch-boundary-2743.md)
- [Trial archive custody design](trial-archive-custody.md)
- [Retained experiment result exports](experiment-result-exports.md)
- [External runtime boundary](external-scenario-runtime-design.md)
- [Named file assets and adapter inputs](named-file-assets-2719.md)
- [Adapter values before provisioning](adapter-pre-provisioning-2718.md)
- [Registered GCP range projects](registered-gcp-range-projects-2716.md)
- [Temporary participant range access](temporary-participant-range-access-2785.md)

- [Shared deployment configuration](deployment-root-consolidation-2089.md)
- [Verification and adoption ownership](verification-adoption-ownership-design-2090.md)
- [Browser CSP enforcement](browser-csp-enforcement-design-2090.md)
- [GCS CMEK](gcp-gcs-cmek-design-2564.md)

- [Team captain controls (#646)](ctf-team-captain-preflight-646.md)

- [Pack experiment admission design](experiment-admission-design-2742.md): retained inputs, security boundaries, and claim persistence.
- [Shared documentation tool boundary (#2804)](documentation-tool-adoption-2804.md)
- [User documentation boundary (#2805)](user-documentation-boundary-2805.md)
- [User guide reader routes and data flows](user-guide-entry-paths-2805.md)
- [Architecture and historical documentation boundary (#2808)](architecture-history-documentation-2808.md)
- [Contributor documentation boundary (#2809)](contributor-documentation-design-2809.md)
- [Parallel trial dispatch design](parallel-trial-dispatch-design-2743.md): worker trials, native operations, data flow, and controls.

- [Interface documentation boundary (#2807)](interface-documentation-design-2807.md)

- [Standard security checks design (#2880)](standard-security-checks-design-2880.md): Conftest chart policy and zizmor workflow checks.
- [Standard security checks preflight (#2880)](standard-security-checks-preflight-2880.md): scanner parity requirements and tool probes.
