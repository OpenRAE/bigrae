# Dedicated PostgreSQL architecture preflight

This explanation constrains P05, [issue #3097](https://github.com/OpenRAE/bigrae/issues/3097), before implementation.
It applies [ADR-075](../adr/075-dedicated-on-premises-deployment.md) and the [accepted design](on-prem-deployment-design-3083.md).
It is design guidance, not an implementation plan or evidence of delivered service behavior.

## Ownership and service boundary

CloudNativePG owns PostgreSQL replication, promotion, and database instance reconciliation.
The existing release deployer owns installation effects, verified artifacts, exclusive locking, custody, and safe progress reporting.
P03 owns encrypted Ceph volumes and scoped RGW storage; P04 owns internal PKI and secret custody.
Do not introduce a database lifecycle controller, application model, generic credential framework, or second installation journal.

Use three host-separated database instances on retained P03 block volumes.
Explicitly define promotion, replication, disruption, and connection limits for the pinned release.
Three PostgreSQL replicas on three-replica Ceph multiply capacity and write costs; reserve space for WAL, backups, rebuilds, and service growth.
Readiness requires effective placement and writable storage, not merely three requested replicas.
Replication availability and acknowledged-transaction durability are separate claims; record the chosen synchronous policy and measured failure behavior.
Do not promise zero transaction loss from replica count alone.

Distinct databases isolate application, policy, identity, and existing remote-access state where used.
Application and provisioner duties share the existing application tables through restricted grants.
They must not become separate copies of application state or independently migrated schemas.
Separate databases on one PostgreSQL cluster do not isolate against its superuser or the trusted cluster administrator.
Do not claim separate physical clusters are required by the issue, or that database separation creates a hostile-tenant boundary.

## Canonical incumbents

| Concern | Existing owner and required reuse |
| --- | --- |
| Operator intent | `shifter/installation/loader.py`, `settings_onprem.py`, and closed `_ContractModel` models; use typed settings and existing confined references |
| Release identity | `onprem_release.py`, its published schema, and `scripts/bootstrap/onprem_artifacts.py`; verify copied bytes, digest, signing identity, and source revision |
| Effects and access | `scripts/bootstrap/deploy.py`, `onprem_access.py`, `onprem_kube.py`, and release-owned Ansible conventions; use admitted SSH/Kubernetes identities |
| Execution and custody | `gcp_process.ProcessRunner`, `isolated_env`, `gcp_inputs` private files, `onprem_state.py`, and `onprem_contract_custody.py` |
| Application SQL authority | Platform Engine migrations, especially `0045`, `0047`, `0083`, and `0084`; preserve current revocations, coordination functions, and exact table grants |
| Duty reconciliation | `shared/gcp_native_identity/database_duties.py`; its application/policy reconciliation already checks inherited administrative authority and cross-database access |
| Password provisioning | `shared/contracts/aws_database_duties.py` SCRAM verifier and safe SQL composition patterns; reuse provider-independent behavior without RDS IAM dependencies |
| Policy database | `shared/management/commands/provision_openfga_database.py`, existing OpenFGA duty reconciler, and `platform/charts/shifter/templates/openfga.yaml` |
| Runtime consumers | Platform `config/_database_settings.py`, provisioner `db/connection.py`, and existing OpenFGA/Guacamole database setup; runtime adaptation belongs to P10/P11/P07 as applicable |
| Verification | Installation/bootstrap recording-runner tests, API-server policy harness, and existing PostgreSQL effective-privilege integration tests |

Paths beginning `shared/` and `config/` above are relative to `shifter/shifter_platform/`.
The provisioner connection path is relative to `shifter/engine/provisioner/`.
Extract only necessary provider-independent SQL behavior at its existing shared boundary if direct reuse would import cloud assumptions.
Do not copy the grant matrix into installer SQL or edit historical migrations to establish new installation behavior.
The OpenFGA provisioning command explicitly refuses non-AWS providers; reuse its SQL and sanitization patterns without invoking its AWS secret-store path.

## Duties and privilege invariants

The six duties in the issue are authority categories, not a requirement for exactly six login roles.
Keep distinct workload logins attached to the existing `portal_runtime` and `provisioner_lambda` duties.
The provisioner retains only released coordination and result-writing privileges, with no general application DML or migration authority.
Do not grant provisioner access to all tables, all sequences, or broad future objects to make deployment probes pass.

Preserve OpenFGA runtime, administration, migration, and non-login owner separation.
OpenFGA administration is not PostgreSQL superuser authority, and its migration role must not own the application schema.
Identity persistence belongs to Keycloak, with no application or policy database access.
P05 establishes its bounded database prerequisite; P07 owns Keycloak installation and behavior.
Guacamole's existing database-owner setup is a separate compatibility concern, not permission to grant ownership to provisioner or portal logins.

Migration identities may acquire their own schema-owner authority only through the controlled migration path.
Mission Control migration `0041` and its squashed equivalent create the application runtime duty and establish its default grants.
Verify fresh and upgraded migration order under the actual migration login, including role creation prerequisites and object ownership.
Do not solve a bootstrap ordering failure by permanently granting CREATEROLE or superuser authority to a runtime identity.

Runtime Pods, probes, and regular refresh jobs must never receive owner, migration, backup, or recovery credentials.
Check memberships, inherited privileges, database CONNECT/TEMP/CREATE, schema CREATE, sequence rights, functions, and PUBLIC defaults.
Review SECURITY DEFINER ownership, fixed search paths, and EXECUTE grants through the existing subnet-coordination boundary.
Test effective authority after fresh migrations and reruns; role names and direct grants alone do not prove denial.
Use `psycopg.sql.Identifier` and bound values rather than interpolated identifiers or arbitrary operator SQL.

Define one writer for each role, password, database, and certificate.
CloudNativePG managed roles, bootstrap SQL, an installer reconciler, and OpenBao rotation must not compete over the same state.
Bootstrap owner creation is not routine credential rotation.
P05 must establish protected credential custody and a usable service verification path without implementing P10's runtime adapter.
Do not assume P04's KV read and PKI issue roles already provide a dynamic PostgreSQL secret engine.
Leased database credentials require explicit P10 role, renewal, expiry, revocation, and consumer reconnection behavior.

## Cross-cutting gates

| Layer | Required treatment |
| --- | --- |
| Input and config shapes | Extend existing closed settings/release models only where needed. Preserve duplicate-key rejection, bounded names/counts, reference grammar, sanitized `ConfigIssue` errors, published-schema parity, and frozen contract snapshots. Reject incomplete P03/P04 prerequisites before effects. |
| Release supply chain | Existing component pins do not enumerate all operator charts, CRDs, image archives, backup plugins, helper images, and configuration. Bind every consumed artifact to verified release bytes. No floating dependencies or download-at-start scripts. |
| Journal and ownership | Root settings and release digests affect retained bindings. Authorize a narrow predecessor transition that preserves installation identity, generations, P02 contracts, P03 storage custody, and P04 custody. Never delete or relearn state to bypass drift. Record database system identity and retained-volume ownership before accepting reruns. |
| Secret classification | Reuse `GeneratedOutput` destination checks and `shared/cloud/sensitive_env.py`. Secret values cannot enter Helm values, ConfigMaps, release history, plans, generated public files, or stage journals. Public CA bundles, secret references, private keys, and passwords remain distinct. |
| OS exposure | Use fixed argv, private stdin/files, isolated child environments, bounded timeouts, and sensitive execution. `sensitive=True` hides failure streams, not process argv. No credential URI, SQL password, token, or private-key payload in argv, shell commands, Ansible diffs, or callbacks. Disable inherited libpq service/options overrides. |
| File custody | Reuse confined references, owner/mode/non-symlink checks, 0700 directories, 0600 files, atomic durable writes, and temporary-copy cleanup. Preserve independently usable offline recovery custody. |
| Kubernetes authority | Restrict operator and CR mutation identities. Database CR write access can create executable workloads or privileged SQL roles. Validate CR inputs and resulting Pods, Jobs, init containers, sidecars, hooks, images, mounts, service accounts, and plugin choices. No arbitrary pod patches or SQL escape hatches. |
| Admission and storage | Use restricted namespaces and P03 retained StorageClasses. Do not extend the closed foundation/storage privileged-duty lists for convenience. Verify exact CRD/schema compatibility, server-side admission, runtime UID, filesystem permissions, writable paths, and volume attachment after host loss. |
| Network and auth | Reuse default denial, Cilium and host rules. Permit only declared clients, replication, operator/API control, DNS, OpenBao, and backup destinations. No participant access, public ingress, NodePort, or blanket namespace access. Kubernetes service-account identity does not itself grant SQL authority. |
| TLS | Use P04-scoped SAN/usage issuance and public trust distribution. Verify server hostname and CA on every SQL, management, and RGW connection; require encrypted authenticated replication. Explicitly deny plaintext SQL through the effective HBA rules. Do not equate `sslmode=require` with identity verification. |
| Runtime projections | Keep experimental capabilities empty. P10/P11 must reconcile the env manifest, process-role projections, secret splitting, chart schema, Job builders, launcher RBAC, and exact provisioner admission allowlists together. Existing AWS/GCP startup paths cannot be reused by setting a false provider identity. |
| Error envelopes | Reuse `InstallationConfigError`/`ConfigIssue`, `DeploymentInputError`, and existing process/runtime exception boundaries. Suppress foreign SQL/HTTP/tool bodies and exception chains that contain credentials. Test text, JSON, stderr, tracebacks, and saved reports with synthetic secret sentinels. |
| Observability | Reuse bootstrap stage reporting and native PostgreSQL/operator metrics. Report safe duty, generation, replication lag, capacity, certificate expiry, archive failure, and backup age. Scrub SQL statements, DSNs, passwords, verifiers, and secret-bearing parameters from all logs. P17 owns complete collection and alarms. |

The current platform password mode does not universally require verified TLS.
`PGPASSWORD` does not match the current sensitive-env classifier's explicit names or underscore suffix rules.
Prefer private credential files for installer probes; any later environment projection requires explicit classification and admission parity.

The provisioner password path rejects non-AWS remote connections, and its password-free path selects cloud authentication.
P05 must not weaken these guards to demonstrate a running application.
Use scoped installation verification clients; record the consumer limitations for P10/P11.
Existing OpenFGA cloud-proxy URI and RDS CA mounts also need their owning integration changes before on-prem runtime use.

Platform `entrypoint.sh` runs migrations unless `SKIP_MIGRATIONS` is set.
P10/P11 must preserve separate migration execution and prevent application startup from receiving owner credentials.

For TLS rollover, prove consumer adoption before retiring old trust or credentials.
Server certificates, replication client certificates, SQL passwords, OpenBao tokens, and backup keys have separate renewal and revocation semantics.
Do not put the offline root key into the database operator namespace.

The data path is admitted workload identity, duty-specific credential custody, verified SQL TLS, restricted database role, then retained encrypted Ceph volume.
The management path is authorized operator access, verified release artifacts, locked installation custody, admitted database CR, then operator-managed Pods.
The recovery path is scoped native backup access, verified RGW TLS, encrypted recovery material, then independent P17 custody.
No path grants application authorization from storage credentials, Kubernetes identity, or a successful health probe.

## Recovery, failure, and extensibility

P05 supplies a native base-backup/WAL path and proves backup readiness against a declared, scoped destination.
Replication, a retained PVC, and a snapshot on the same Ceph failure domain are not independent recovery copies.
P17 owns the separate backup server, coordinated recovery set, retention authority, and measured restoration objectives.
Do not claim its append-only recovery guarantee from an RGW bucket or successful archive command alone.
Runtime database credentials must not delete all backup generations or administer retention.
Prove restore readability, encryption-key custody, WAL continuity, and sufficient backup privileges with synthetic data before claiming recoverability.

Use the backup mechanism supported by the exact operator release; pin any required plugin and its images alongside the operator.
Avoid building on deprecated backup APIs without an explicit release compatibility decision.
Failover verification must use the stable writable endpoint, distinguish planned switchover from host loss, and prove old-primary fencing.
Check acknowledged writes, bounded reconnect behavior, interrupted transactions, replication recovery, and unavailable-quorum refusal.
Do not replay arbitrary application transactions or redefine domain inbox/outbox idempotency in the installer.
Do not reverse database migrations through Helm rollback or delete retained data through component teardown.

The extensibility seam is typed installation/release data at the existing owners.
Parameterize database names and workload-to-duty bindings, bounded storage/connection budgets, admitted SANs, rotation overlap, and backup destination references.
Keep the duty privilege policy fixed in canonical SQL ownership, not arbitrary operator grants or free-form templates.
An approved version change, certificate rollover, or additional conforming workload binding should not require editing canonical deployment commands.
Customer database integration and arbitrary topologies remain outside this profile.

## Evidence and non-goals

Use real PostgreSQL effective-privilege tests for own-duty success and sibling-duty denial, including migration-only DDL and membership escalation refusal.
Include wrong CA/hostname, plaintext refusal, expired credentials, rotation interruption, archive outage, full storage, and restart/rerun preservation.
Use reachable positive controls so network failure cannot masquerade as authorization denial.
Recording-runner tests cover argv, custody, sanitization, concurrency, and interruption, not native database behavior.
The API-server harness proves policy behavior, not Cilium enforcement, Ceph recovery, SQL privileges, or failover.
Record live three-host evidence before claiming those acceptance criteria; missing evidence remains unproved.

Run relevant installation/bootstrap, PostgreSQL, rendered-manifest, policy, schema-parity, and explicit-path documentation checks.
Run the full ADR guard; apply the stack-native checks in `AGENTS.md` to the actual changed subsystems.
Extend existing quality-path ownership for new production paths without weakening gates.
Mutation testing remains in CI.

P05 does not activate the application backend, install Keycloak or OpenFGA services, implement runtime secret adapters, or deliver coordinated disaster recovery.
It does not add customer infrastructure integration, air-gap support, application schema redesign, or a new persistence abstraction.
P18 alone opens qualified dedicated-profile support.
Use synthetic fixtures; keep private scenario content and operational evidence in their owning repositories.

## Upstream semantics

Verify these interfaces against the selected release, not an unpinned current documentation page.
CloudNativePG distinguishes operator-generated and user-provided certificate custody in its [certificate documentation](https://cloudnative-pg.io/docs/1.26/certificates/).
Its [security documentation](https://cloudnative-pg.io/docs/current/security/) explains operator authority, SQL password logging, and protected management endpoints.
Its [backup documentation](https://cloudnative-pg.io/docs/1.26/backup/) describes native backup choices and plugin integration.
These references do not establish qualification of the installation.
