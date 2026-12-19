# Dedicated messaging preflight (#3098)

This explanation constrains P06 before implementation; it is not an implementation plan.
Baseline: `23afcb96f6a1d0b8c04ac71c9d4c3865d3a9e7a0`, inspected on 2026-12-18.
It applies [ADR-075](../adr/075-dedicated-on-premises-deployment.md), the [accepted design](on-prem-deployment-design-3083.md), and its [delivery boundaries](on-prem-deployment-delivery-3083.md).
P06 supplies RabbitMQ quorum queues and authenticated TLS Redis, using completed P03 storage and P04 OpenBao services.
It grants no runtime capability, admission exception, or qualified deployment support.

## Ownership and reuse

| Concern | Canonical incumbent and boundary |
| --- | --- |
| Installation input | `shifter/installation/loader.py`, `schema.py`, `settings_onprem.py`, and `onprem_inventory.py` own closed typed intent and network bindings. |
| Published contracts | `publication.py`, `contract/_specs.py`, `contract/_outputs.py`, and `published_contract/` own shapes, sensitivity, destinations, and parity. |
| Release trust | `onprem_release.py`, `scripts/bootstrap/onprem_artifacts.py`, and `gcp_provenance.py` own pins, verified bytes, and configured signing trust. |
| Execution | `scripts/bootstrap/deploy.py`, `verified-deploy.sh`, `cli.py`, `onprem_access.py`, and release-owned `onprem/` Ansible roles own operator effects. |
| Persistence | `onprem_state.foundation_state`, `FoundationState.checkpoint`, and `onprem_contract_custody.ContractCustody` own locking, generations, binding, and retained contracts. |
| Private custody | `gcp_inputs.private_workdir`/`write_private_file`, `onprem_state.read_private_bytes`/`write_private_bytes`, and `onprem_access.reference_value` own protected files and references. |
| Certificates and secrets | `onprem_openbao_client.py`, `onprem_openbao_pki.py`, and `onprem_openbao.py` own scoped authentication, issuance, trust, and overlap rotation. |
| Cluster controls | `onprem_kube.py`, `onprem_policy.py`, `onprem_storage_policy.py`, ADR-006, and `platform/charts/shifter` retain their respective admission boundaries. |
| Messaging contracts | `shared/cloud/types.py` owns `QueueConsumer`/`QueuePublisher`; `shared/contracts/cloud/types.py` owns `EventBus`. Existing AWS/GCP adapters show call shapes. |
| Domain authority | Engine SQL outbox/inbox records, `engine/services/_launch/outbox.py`, and existing drain commands retain lifecycle and delivery ownership under ADR-025/043. |
| Redis consumers | `config/_redis.py`, `config/_channels.py`, `shared/rate_limit.py`, and `mission_control/api/rate_limit.py` own connection posture and consumer failure policy. |
| Errors and reporting | `InstallationConfigError`/`ConfigIssue`, `DeploymentInputError`, and `gcp_process.ProcessRunner` own installer errors. Existing cloud exceptions and `shared/api/errors.py` retain runtime ownership. |

Paths beginning with `shared`, `config`, or `engine` above are under `shifter/shifter_platform/`.
Do not import Django or application services into the installation package.
GCP-prefixed deployment helpers already serve other backends; do not copy them merely to rename them.

## Service semantics and topology

Run three RabbitMQ members on separate platform hosts with durable Ceph-backed PVCs and stable broker names.
Verify actual three-member quorum placement for each required queue; a three-Pod StatefulSet alone does not establish replicated queues.
Use disruption budgets and serialized maintenance; do not make minority-quorum health failures trigger restart storms or destructive reinitialization.

Use durable queues, persistent publications, explicit publisher confirms, and bounded timeouts.
An unroutable publication requires explicit failure detection; a confirm alone does not establish delivery to the intended queue.
Lost confirms permit duplicates, so SQL inbox/outbox idempotency remains necessary.
Acknowledgement follows handler success; automatic acknowledgement cannot substitute for that contract.

P06 native probes establish broker semantics without implementing the P09 (#3101) application adapter.
That adapter must retain bounded connection/channel-owned receive handles until acknowledgement or requeue.
A disconnect invalidates old handles; never reinterpret an AMQP delivery tag as a globally reusable SQS receipt.
Keep launch delivery, result application, and notifications separate; do not add a broker-owned lifecycle state machine or promise processing without duplicates.

Set bounded message sizes, queue bytes/counts, connection/channel limits, prefetch, retry budgets, and dead-letter retention.
Reject new publications under pressure rather than silently deleting authoritative pending work.
Account for broker memory/disk alarms and Ceph near-full behavior separately from queue quotas.
Bound dead-letter storage too; report a blocked dead-letter destination without dropping the source message.
Prevent cyclic dead-letter routing and automatic replay of poison messages.
Replay remains an explicitly authorized operator action through existing domain contracts.

Redis remains advisory and cannot recover or authorize lifecycle state.
Preserve Channels database 0 and admission-cache database 1; Redis Cluster is incompatible with that existing multi-database shape.
Use a private single-endpoint Redis service initially; do not imply Redis host-failure continuity or add Sentinel/client discovery without a separate demonstrated need.
Declare resource limits, maximum memory, eviction policy, TTLs, and restart behavior explicitly.
Eviction and Redis loss can reset admission counters; assess that exposure before choosing an eviction policy.

Launch admission currently fails closed with bounded 503 responses when its cache is unavailable.
“Advisory” does not authorize changing that policy or introducing a production LocMem fallback.
Channel interruption instead requires clients to recover authoritative state through existing application reads.
If Redis persistence is enabled, protect its PVC, snapshots, and recovery data as application data; do not call it authoritative backup.

## Cross-cutting gates

| Layer | Required design treatment |
| --- | --- |
| Input parsing | Extend the existing closed Pydantic settings only for necessary endpoints, duties, references, capacity, and policy bounds. Reject unknown keys, duplicate duties, malformed references, and inconsistent capacities. |
| Publication | Regenerate current settings/release schemas through existing publication helpers and verify parity. Preserve frozen snapshots. `GeneratedOutput` forbids secret values in Helm values, ConfigMaps, Terraform variables, and generated public files. |
| Artifact verification | Existing RabbitMQ/Redis component pins do not enumerate configuration, image archives, helper images, charts, or hooks. Bind every consumed artifact to verified release bytes. No floating dependencies or synthetic pins used as real artifacts. |
| Deployment entry | Integrate the command with both `deploy.py` release gating and `verified-deploy.sh`. A CLI subcommand alone must not bypass checkout verification. |
| Journal binding | Require completed storage and OpenBao dependencies. Extend the existing authorized predecessor transition for their combined binding; reject stale, foreign, or altered state. Preserve retained contracts across retries and interruption. |
| Secret custody | Separate administrator, publisher, consumer, probe, and cluster-join authority. Persist generated winners before use; never generate new passwords or Erlang cookies on rerun. Use scoped OpenBao duties, not its root token. |
| Auth and authorization | Restrict RabbitMQ vhosts and configure/write/read permissions by duty; disable default guest access. Redis credentials must support the current password-only client shape. Do not silently add an ACL username the client cannot send. |
| TLS | Verify CA, SAN/hostname, validity, and key matching for clients and management probes. Protect broker peer traffic and Redis replication if used. Test certificate overlap and credential rotation with consumer readback. |
| Native configuration | Redis TLS client-certificate requirements must match actual password-based consumers. Restrict command/key/channel ACLs using real Channels and rate-limit commands, including Lua, rather than an invented minimal command list. |
| OS/process | Use fixed argv, private files/stdin, isolated child environments, bounded timeouts, and `ProcessRunner`. `sensitive=True` hides streams, not OS-visible argv. Never put passwords, credential URLs, cookies, or tokens in argv. |
| Interpretation | Disable tracing, Ansible secret diffs, and sensitive callbacks. Serialize structured configuration; references must not become shell, Jinja, plugin paths, or connection options. Preserve owner/mode/non-symlink checks and cleanup. |
| Kubernetes | Use restricted dedicated service namespaces and service accounts, no host networking or privileged init containers. Validate StatefulSets, probes, init containers, sidecars, hooks, writable paths, UID, and image defaults. Existing closed foundation/storage duties do not authorize a new exception. |
| Network | Preserve default denial. Permit only declared clients, peer flows, DNS, issuer access, and protected management. No public ingress, participant reachability, NodePort, or broad egress to make probes succeed. |
| Future runtime projection | P10/P11 must reconcile `bundle_onprem`, runtime inventory, `config/env-manifest.json`, `shared/cloud/sensitive_env.py`, entrypoints, chart schemas, Job builders, launcher RBAC, and admission allowlists together. P06 keeps runtime capabilities empty. |
| Error envelopes | Keep sanitized installer errors; suppress foreign tool/parser/HTTP bodies and exception chains. Test sentinels through stdout, stderr, JSON, tracebacks, and retained reports. Never echo connection URLs, secret values, cookies, or message bodies. |
| Observability | Reuse bootstrap stage reporting and native service metrics. Record quorum, confirms/nacks, unacked backlog, redelivery, dead-letter pressure, disk/memory alarms, TLS expiry, and cache failures without payloads or credentials. P17 owns complete collection and alerts. |

Do not duplicate Redis connection validation in another application client helper.
The sensitive-environment classifier does not recognize every credential name; an Erlang-cookie binding requires an explicit classification check or protected file delivery.
The current `_redis.py` URL builder interpolates passwords directly; generated credentials must be URI-safe until the owning client adds correct encoding.
Verify hostname checks for the selected client library and private-CA mode; do not infer them from CA validation alone.
Runtime error translation must reuse existing exceptions without copying adapters' raw vendor exception messages into public envelopes.

The extensibility seam is typed installation/release data at the existing owners.
Parameterize service DNS/SANs, duty-scoped topology, quotas, storage capacity, credential references, and bounded rotation timing.
A normal version update, capacity adjustment, or new admitted queue duty should change validated data, not fork the installer.
Do not expose arbitrary Helm values, policy text, executable fragments, or customer integration settings.

## Evidence and boundaries

Reuse installation/bootstrap tests and their recording-runner seam for custody, argv/environment, sanitization, interruption, concurrent invocation, and drift refusal.
Use native service tests for wrong credentials, wrong trust/hostname, expired certificates, forbidden vhosts/commands, and old credentials after rotation.
Exercise confirmed publication, unroutable publication, lost confirms, duplicate handling, channel loss, poison delivery, quotas, and unavailable dead-letter destinations.
Test one-node loss, majority loss, recovery, Pod recreation, stable identity, and retained queued messages through real brokers and storage.
Never erase PVCs, reset a cluster, or force a minority to recover automatically.
Definitions exports omit queued messages; P17 recovery requires clean broker shutdown and preservation of node names, data, and dead letters.

Use API-server admission tests for rendered and tampered requests; those tests cannot establish Cilium, kubelet, Ceph, or service availability.
Use reachable positive controls for same-node/cross-node network denials and real TLS handshakes for certificate tests.
Record live evidence before claiming acceptance; rendered manifests and unit tests cannot open P18 support.
Run applicable native checks from `AGENTS.md`, contract parity, existing quality routing, explicit-path prose checks, and the full ADR guard.
Mutation testing remains CI-only.

P10 owns runtime queue/event/secret adapters; P11 owns application projections and admission parity.
P16 owns release lifecycle orchestration; P17 owns coordinated recovery and monitoring; P18 owns qualification.
No new domain DTO, schema family, HTTP controller, repository, exception hierarchy, queue abstraction, or generic workflow controller is needed for P06.
Customer infrastructure, air-gap deployment, application backend activation, automatic message replay, and Redis HA redesign are non-goals.
Use synthetic fixtures; keep private scenario assets, identities, locations, and evidence in their owning repositories.

## Native reference constraints

Validate semantics against the selected release, not current upstream defaults.
[RabbitMQ quorum queues](https://www.rabbitmq.com/docs/quorum-queues) documents at-least-once dead lettering with `reject-publish` and version-dependent delivery limits.
[Redis security](https://redis.io/docs/latest/management/security/) and [ACLs](https://redis.io/docs/latest/management/security/acl/) define transport and command authorization controls.
These references do not establish qualification of an installation.
