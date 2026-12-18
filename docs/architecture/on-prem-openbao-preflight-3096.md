# Dedicated OpenBao preflight (#3096)

This explanation constrains P04, [issue #3096](https://github.com/OpenRAE/bigrae/issues/3096), before implementation.
Source baseline: `48ef2bf08879954855ea631a6f7404f7a4b21a51`, inspected on 2026-12-17.
It applies [ADR-075](../adr/075-dedicated-on-premises-deployment.md) and the [accepted design](on-prem-deployment-design-3083.md).
The [delivery boundaries](on-prem-deployment-delivery-3083.md) remain authoritative.
This record adds no executable behavior, implementation sequence, admission exception, or support claim.

## Ownership and existing contracts

P04 supplies OpenBao Raft, independent manual recovery, scoped workload JWT authentication, internal PKI, renewal, and rotation mechanisms.
P10 owns runtime secret/config adapters and database authentication; P11 owns application projections and admission parity.
P16 owns complete release lifecycle orchestration; P17 owns coordinated backups and monitoring; P18 owns qualification.
P04 must supply operable foundation mechanisms without activating the application or claiming those later deliveries.

| Concern | Canonical incumbent and required reuse |
| --- | --- |
| Operator intent | `shifter/installation/loader.py`, `schema.py`, `settings_onprem.py`, and `onprem_inventory.py` own closed, validated installation inputs. Derive execution data from their objects. |
| Reference grammar and publication | `bundle_onprem.py`, `contract/_specs.py`, `contract/_outputs.py`, and `publication.py` own references, sensitivity, destinations, and published contract parity. |
| Release identity | `onprem_release.py`, `scripts/bootstrap/onprem_artifacts.py`, and `gcp_provenance.py` own pins, verified bytes, and configured signing trust. |
| Operator execution | `scripts/bootstrap/deploy.py`, `cli.py`, `onprem_bootstrap.py`, `onprem_access.py`, and the release-owned `onprem/` Ansible directory own foundation effects. |
| Private material | `gcp_inputs.private_workdir` and `write_private_file`, plus `onprem_state.read_private_bytes` and `write_private_bytes`, own private execution files and durable custody. |
| Ownership and recovery | `onprem_state.foundation_state`, `FoundationState.checkpoint`, and `onprem_contract_custody.ContractCustody` own locking, generations, installation identity, and foundation contracts. |
| Kubernetes controls | `onprem_kube.py`, `onprem_policy.py`, `onprem_config.py`, ADR-006, and `platform/charts/shifter` own their respective foundation and application security boundaries. |
| Runtime ports | `shared.contracts.cloud.types.SecretsStore`, provisioner `cloud.types.ConfigStore` and `DBAuth`, and `shared.contracts.cloud.exceptions` own existing runtime contracts. P10 extends adapters through these owners. |
| Credential delivery | `installation.openfga_bundles` already validates separate administration/runtime bundles and public-only CA publication. Existing credential-refresh modules illustrate consumer restart/readback obligations. |
| Runtime shape | `installation.runtime_inventory`, `config/env-manifest.json` under `shifter/shifter_platform`, `shared.cloud.sensitive_env`, and Engine/Kubernetes Job builders own process-specific delivery. |
| Errors and reporting | `InstallationConfigError`/`ConfigIssue`, `DeploymentInputError`, `gcp_process.ProcessRunner`, and the bootstrap CLI own sanitized installation failures. `shared.api.errors` and `shared.errors` retain HTTP ownership. |
| Verification ownership | `docs/dev/testing.md`, installation/bootstrap tests, `scripts/admission_apiserver`, `.github/quality-path-filters.yaml`, and the ADR guard own existing checks. |

Do not create another installer, editable inventory, backend registry, secret interface, exception family, or generic rotation controller.
GCP-prefixed helper names already serve other backends; their names do not justify copying behavior or adding a cloud dependency.
Installation code must not import Django, Engine services, or application internals.
Shared runtime contracts remain Django-free under `shared.contracts`, subject to `.importlinter`.

The current secret port supports read, ownership-bound read-or-create, and exact deletion.
It does not express PKI issuance, lease renewal, or arbitrary overwrite rotation.
Keep OpenBao administrative operations behind the foundation boundary; do not distort that port or treat a denial as an absent secret.
Use native OpenBao mechanisms for leases, JWT authentication, versioned KV, and PKI rather than recreating them.

## Bootstrap, persistence, and recovery boundaries

P04 depends on P02, not P03.
OpenBao must therefore start without Ceph, RGW, CloudNativePG, Keycloak, OpenFGA, or application admission.
Use three Raft members on distinct platform hosts with durable node-bound storage on verified encrypted host backing.
An operator-created local PersistentVolume can supply that storage without a privileged OpenBao hostPath mount or another storage provisioner.
Reserve and validate its capacity and ownership explicitly; P03's raw data disks remain reserved for Ceph.

Do not silently select a default StorageClass, ephemeral volume, or shared Raft directory.
Ceph-backed storage instead requires an explicit dependency/design revision before implementation.

Retain stable Raft node identities, peer addresses, volume ownership, and cluster identity across retries and Pod recreation.
Schedule one member per host with bounded resources; serialize member changes and restarts to preserve quorum.
Never initialize each replica independently or erase data to repair readiness.
A lost volume, divergent initialized cluster, stale journal, or ownership mismatch requires reconciliation rather than automatic adoption.
Raft replication is not backup; encrypted snapshots and their independent unseal material have separate custody requirements.
P17 owns the complete recovery set and measured restore objectives.

Use manual Shamir unseal with separate operator-held shares and a recorded threshold/custody policy.
In OpenBao terminology these are unseal shares; auto-unseal recovery keys cannot replace an unavailable auto-unseal mechanism.
Do not add cloud KMS, transit auto-unseal, or a cluster-hosted key dependency to this profile.
No workload, input bundle, or journal may hold the complete unseal threshold as a routine credential.
Keep the offline root CA key separate from unseal shares and bootstrap tokens.

Use the existing reference grammar for necessary private inputs; `prompt` is not implemented by `onprem_access.reference_value`.
Noninteractive execution must refuse unavailable references before effects, rather than inventing a prompt or logging material.

Bootstrap listener TLS and its trust must be available before OpenBao can issue certificates.
Retain an independently usable operator renewal/recovery path if OpenBao's own listener certificate expires while sealed.
Do not make OpenBao's listener, unseal, Raft recovery, or Kubernetes Secret decryption depend on its own live PKI.
Initial intermediate signing occurs with the operator-held offline root; never import that root's private key into OpenBao.
Operator SSH trust, cluster signing trust, OpenBao listener trust, and application authorization are separate authorities.

Use the existing exclusive installation lock and generation checks for effects, with durable component custody tied to that installation.
The current journal binding hashes the root configuration, including its release digest.
Adding settings or changing a release can therefore invalidate the retained binding; never discard custody or silently rewrite it to continue.
Define the narrow authorized binding transition needed for P04, preserving prior installation and host identities, rather than inventing another installation journal.

`ContractCustody` accepts only P02's fixed duties and refuses additions after completion.
It is not a general service registry or a mutable certificate store.
OpenBao component state must not invalidate completed P02 contracts, and routine certificate changes must not rewrite those contracts.

Keep secrets out of the ordinary stage journal; record safe identities, fingerprints, generations, and completion evidence only.
Initialization, signing, token revocation, and rotation must tolerate interruption without repeating destructive or identity-changing effects.
A server initialized before custody capture succeeds is an explicit recovery condition, not permission to initialize it again.
Do not print newly returned initialization material as an operator handoff.
Use private, deliberate custody and verify receipt before claiming recovery readiness.

Revoke the bootstrap root token only after audit, scoped access, and independent recovery access are verified.
Verify those paths again after revocation, including denial of the old root token.
Root-created child tokens can be revoked with their parent; test the actual surviving access path, not only pre-revocation success.
Do not retain a root token in a Kubernetes Secret, Helm release, token-helper file, or journal for later convenience.
Recovery-generated root authority is an exceptional operator ceremony with explicit cleanup, not routine automation.

## Authentication, policy, and certificate boundaries

Use OpenBao JWT authentication with an explicitly projected, short-lived Kubernetes service-account token and a dedicated audience.
Keep automatic API-token mounts disabled for application workloads.
A custom-audience token grants no Kubernetes API or application authority.
Do not substitute Keycloak client credentials, an application session, or a default Kubernetes API token.

Bind each role to the admitted cluster issuer, trusted signing keys, required audience, and exact namespace/service-account subject.
Choose explicit supported signature algorithms and bounded expiry/clock-skew settings for the pinned release.
The caller's requested role is not authority: its claims must satisfy that role independently.
Avoid wildcard subjects, permissive default roles, group-derived permissions, and broad default policies.
Separate workload read/issue/renew rights from administrator policy, mount, issuer, and root-management rights.
Bound secret paths to the intended deployment and duty; naming a path or supplying an identifier does not establish ownership.

Obtain issuer/JWKS trust through the admitted RKE2 installation, with verified TLS and exact endpoint ownership.
P02 disables anonymous Kubernetes API authentication; do not assume public issuer discovery is available.
Prefer public verification keys obtained through authenticated operator access, with explicit signing-key overlap and refresh ownership.
Any discovery alternative must prove its authenticated reachability without giving workload tokens Kubernetes API authority or relaxing P02 authentication.
Do not assume the default issuer URL is reachable or its CA is in the image trust store.

JWT verification does not perform Kubernetes TokenReview; deleted Pods can leave signed tokens valid until expiry.
Document that bound together with the issued OpenBao token TTL, renewal limit, and incident revocation procedure.
Do not add token-review RBAC unless the accepted authentication design changes.
A signing-key outage must deny new unverifiable identities without permitting indefinite stale-key acceptance.

PKI roles restrict DNS/IP SANs, usages, algorithms, validity, and issuer authority to declared service identities.
No unrestricted common-name issuance, arbitrary URL fetching, self-signed trust substitution, or disabled hostname verification is acceptable.
Use an installation intermediate beneath the offline root, with issuer expiry bounding leaf validity.

Certificate replacement, token renewal, dynamic lease renewal, stored-secret rotation, and unseal rekey are distinct operations.
A certificate is replaced through issuance; a KV version does not acquire lease-renewal semantics.
A renewable token still has a maximum lifetime; renew failure must trigger bounded reauthentication or safe refusal.

Rotation requires publish, consumer adoption/readback, and retirement of the previous material.
Keep old and new trust valid during a bounded overlap, then prove old-material rejection.
Do not revoke the previous credential merely because a Secret update or issuance call succeeded.
An interrupted rollout retains enough version/serial identity to resume or recover without silently reverting authority.
Define ownership and bounds for retries, deadlines, certificate renewal lead time, overlap, and old-version retention.
Avoid retry storms, unbounded historical versions, and renewal past an expired issuer.

Publish public trust separately from private keys, following the existing OpenFGA bundle boundary where applicable.
Mount private keys through named Secrets with least-privilege file permissions; public CA ConfigMaps contain no private material.
Trust propagation must cover Python, Java, PostgreSQL, Redis, RabbitMQ, registry, and hypervisor clients as their owning deliveries arrive.
A PEM file suitable for Python does not establish Java truststore loading or database hostname verification.
Define CRL/issuer endpoints and certificate-revocation limits; token revocation does not automatically invalidate an already issued certificate.
P04 proves overlap with real representative consumers; later integrations must establish reload/restart and connection-drain behavior for their consumers.

## Cross-cutting gates the implementation must pass

| Layer | Required treatment |
| --- | --- |
| Input parsing | Use the canonical loader, duplicate/merge rejection, closed nested models, reference grammar, IPv4/network checks, and safe validation diagnostics. Add only necessary typed OpenBao intent there. No raw YAML or arbitrary Ansible/Helm override interface. |
| Contract publication | Regenerate current settings/release schemas and contract artifacts when models change. Preserve frozen snapshots and run schema/Python parity checks. Secret references, secret values, and public certificates remain distinct classifications. |
| Artifact trust | The current `components.openbao` pin does not enumerate its chart, image, helper images, or configuration. Bind every consumed executable/template to verified release bytes and configured signing trust. No floating chart dependencies, install hooks, network installers, or synthetic pins used as real artifacts. |
| Secret destinations | `GeneratedOutput` forbids secret values in Helm values, ConfigMaps, Terraform variables, generated-file outputs, plans, and dry runs. Private deployment custody is separate from published runtime outputs. Helm's stored release must not retain init responses or private keys. |
| OS/process exposure | Use fixed argv, private files/stdin, `ProcessRunner`, bounded timeouts, isolated child environments, and `sensitive=True`. This flag suppresses streams, not argv logging or OS visibility. Never pass tokens, shares, keys, credential JSON, or secret-bearing remote commands in argv. Disable token helpers, shell tracing, Ansible secret diffs, and sensitive callbacks. |
| Files and interpretation | Reuse confined references and owner/mode/non-symlink checks, 0700 directories, 0600 files, atomic durable custody, and temporary-copy cleanup. Serialize structured inputs; operator text cannot become Jinja, shell, plugin paths, or connection options. |
| Kubernetes admission | Prefer restricted non-root Pods, read-only filesystems, bounded writable volumes, no host networking, no privileged mode, and no broad API privileges. The P02 system-duty list is closed and does not authorize OpenBao. Do not append it casually or place it in `kube-system` to bypass application controls. |
| Native OpenBao settings | Verify the pinned image/chart's UID, file permissions, writable paths, Raft memory/swap behavior, and mlock settings against restricted admission. A requested `IPC_LOCK` capability or privileged init container needs explicit review; silently relaxing Pod Security is forbidden. Include StatefulSets, init/sidecar containers, probes, and hooks in validation. |
| Network and listener policy | Reuse P02 default denial and host controls. Allow only declared clients, DNS, issuer/JWKS retrieval, and peer Raft flows; distinguish client TLS and cluster transport. No participant access, public ingress/UI, NodePort, or broad egress merely to make probes pass. Verify SANs and trust on every management connection. |
| Runtime environment shapes | Keep `bundle_onprem.capabilities` empty and startup/factory denial intact. P10/P11 must reconcile process roles, env manifest, sensitive-env splitting, chart schema, Job builders, launcher RBAC, and exact admission allowlists together. Do not use `neutral`, AWS, or Google fallbacks to start a demonstration. |
| Error envelopes | Keep configuration errors in `ConfigIssue`, execution refusals at the bootstrap boundary, and runtime failures in existing port exceptions. Suppress foreign parser/HTTP/Ansible bodies and exception chains. Test sentinels through stderr, text/JSON output, traceback, and retained reports; no raw JWT, token, reference value, key, or certificate request body. |
| Observability | Enable native OpenBao audit before normal use, with protected local storage, sensitive-field hashing, bounded retention, and audit-sink failure behavior. Bootstrap/unseal paths need safe operator stage evidence separately. Reuse bootstrap reporting; record outcomes and safe expiry/lease/serial metadata, never credential payloads. P17 owns final alerts and collection. |
| Health and authority | Sealed/standby/uninitialized and unavailable-audit states need explicit treatment; HTTP success alone does not establish readiness. Probe through inventory-authorized verified SSH/Kubernetes access. Do not weaken `_doctor_seams` private-address/redirect SSRF protection. Health cannot grant application or recovery authority. |
| Persistence and policy | Native OpenBao owns Raft, token/lease state, KV versions, and issuers. Kubernetes owns mounted Secret delivery; the installation journal owns operator progress. No application SQL model, Engine operation envelope, broker workflow, or second state machine for this foundation work. |
| Quality routing | Extend existing installation/bootstrap and policy owners for actual new paths. Validate upstream rendered StatefulSets and native configuration, not only application Deployments. Guardrail changes require matching ADR registry/enforcement documentation; preserve all existing gates. |

The sensitive-environment classifier does not classify every token-shaped name as secret.
For example, `BAO_TOKEN` does not match its current explicit names or sensitive suffixes.
Prefer projected token files; any future token environment binding needs an explicit classifier check and admission parity in P10/P11.
Neither an identifier-like suffix nor a private execution directory authorizes embedding secret values in a public runtime projection.

The extensibility seam is typed installation/release data, not editable command fragments.
Parameterize admitted endpoints/SANs, issuer trust, exact role subjects/audiences and paths, storage bindings, and bounded lifetime/overlap settings at their existing owners.
Keep observed state and secret values outside those inputs.
A normal certificate rollover, service-role addition, or approved version change should change validated data rather than fork the deployment script.
Do not provide arbitrary policy text, executable adapters, or generic extra-values escape hatches for hypothetical integrations.

## Evidence and limits

Use the existing recording-runner seam for interruption, concurrency, custody, sanitization, and argv/environment tests.
Exercise meaningful mutation checks around role/path denial, ownership, expiry, generation, and root revocation.
Native OpenBao tests must cover sealed restart/unseal, three-member identity retention, scoped policies, expiry, wrong audience/issuer/role, and independent recovery.
Include renewal past maximum TTL, temporary outage, signing-key rotation, failed adoption, interrupted rotation, and old-credential denial after overlap.
Certificate tests need real TLS handshakes with old/new trust and hostname failures, not only matching rendered certificate strings.
Test inability to read sibling paths, administer policies, or obtain Kubernetes/application privileges.

Use the existing API-server harness for admission compilation and tampered requests; it cannot prove kubelet, Raft, Cilium, or host-storage behavior.
Verify allowed and denied same-node/cross-node network traffic with reachable positive controls.
Record real-host encryption, capacity, quorum restart, sealed recovery, and audit failure evidence before claiming those acceptance criteria.
Missing live evidence remains unproved; unit tests and rendered files cannot open qualified support.
Run applicable native checks from `AGENTS.md` and `docs/dev/testing.md`, contract parity, explicit-path prose checks, and the full ADR guard.
Do not run unrelated application suites as evidence for OpenBao behavior.

## Non-goals

No application backend activation, Keycloak installation, runtime secret adapter, database credential adapter, or application authentication redesign belongs to P04.
No customer infrastructure integration, air-gap support, automated offline-root custody, auto-unseal service, or arbitrary topology is introduced.
No universal certificate controller, new secret schema family, or duplicate authorization/persistence workflow is needed.
Keep private scenario assets, identities, locations, and recovery evidence in their owning repositories; use synthetic fixtures here.

## Upstream references

These upstream references explain service semantics, not qualification of an unselected release.
Verify APIs and defaults against the exact release pins during implementation.

- [Seal/unseal](https://openbao.org/docs/concepts/seal/): distinguishes manual unseal from auto-unseal recovery authority.
- [Kubernetes JWT verification](https://openbao.org/docs/auth/jwt/oidc-providers/kubernetes/): explains issuer trust and the absence of TokenReview revocation checks.
- [JWT role API](https://openbao.org/docs/api/auth/jwt/): defines role claims, audiences, and lifetime configuration.
- [PKI considerations](https://openbao.org/docs/secrets/pki/considerations/): covers issuer hierarchy, rotation, revocation, and consumer obligations.
- [Audit devices](https://openbao.org/docs/audit/): describes hashed sensitive fields, unaudited bootstrap endpoints, and audit-sink failure behavior.
