# ADR-043: Provisioner persistence crosses a versioned operation boundary, not Django tables

## Status

Accepted.

## Scope

`shifter_platform`

## Decision

Engine owns the request, range, instance, app, subnet, allocation, outbox, and
audit persistence schemas. The separately deployed provisioner integrates
through one operation-shaped boundary anchored to the existing
ProvisionerLaunchIntent operation_id: an immutable versioned input projection
consumed by the provisioner and an append-only versioned result inbox consumed
by an Engine-owned applier. The applier validates ownership, lifecycle
generation, contract version, ordering, idempotency, and payload shape before
applying domain state, audit intent, and any ADR-025 RangeEventOutbox
notification in a platform-owned transaction. Direct provisioner reads/writes of
Django domain tables and direct inserts into the range-event outbox are
compatibility shims to be removed with their grants; synchronous subnet
reservation must remain serialized but move behind an Engine-owned stable
coordination contract rather than remain an undocumented table exception.

## Rules

### ADR-043-R1

The provisioner MUST NOT use Django model tables, columns, joins, migration
history, arbitrary field updates, or the range-event outbox as its service API.
At completed cutover its database principal may read only the immutable
operation-input integration surface and the bounded plugin response projection
defined in ADR-043-R8, append only to the result inbox, and use an explicitly
reviewed stable coordination surface for synchronous reservations; all legacy
domain-table and outbox grants MUST be revoked by forward migration and proved
absent with PostgreSQL effective-privilege tests.

### ADR-043-R2

Provisioner command, input, and result contracts MUST be operation-shaped,
provider-neutral, versioned independently of application releases, bounded,
runtime-validated at every process boundary, secret-free except for existing
encrypted envelopes and provider-native secret references, and anchored to the
existing operation_id generation. AWS and GCP MUST NOT use different generation
or persistence contracts. Unknown versions, stale generations, wrong ownership,
invalid transitions/order, oversized payloads, and a repeated result id with a
different digest MUST fail closed without domain mutation.

### ADR-043-R3

Engine is the sole result applier. Applying a provisioner result, recording its
idempotent disposition, writing Engine domain state and system audit intent, and
enqueueing any ADR-025 notification MUST share one platform-owned transaction.
Delivery is at-least-once with idempotent application; launch retry,
result-apply retry, range-event delivery, and CMS/Mission Control reconciliation
remain distinct workflows and MUST NOT share tables, payloads, status meanings,
or DLQ semantics.

### ADR-043-R4

Operation payloads MUST compose the existing shared persisted RangeSpec/RAES
ProvisioningPlan, range-cell, backend-admission, remote-access, RAES
content/evidence, ResourceStatus, NGFW attachment, audit, error, and logging
contracts. They MUST NOT introduce table-shaped DTOs, a second authored/runtime
state model, duplicate validators/status enums/event constants/exception
hierarchies, raw provider-response persistence, or a generic
repository/query/patch interface. Native RAES plan inputs MAY use the bounded 4
MiB transport profile; registration, ordinary envelopes and results retain their
existing limits, and the native payload parser remains mandatory.

### ADR-043-R5

Process argv is limited to the canonical resource/operation, request or legacy
identifiers, and optional operation-generation UUID correlation; payloads,
capabilities, credentials, database tokens, signed URLs, VPN profiles, provider
responses, and environment maps MUST NOT enter argv, logs, audit context, range
error text, events, or public error envelopes. Existing IAM/Cloud SQL DB auth,
TLS, sensitive-env projection, env inventories/renderers, admission policy,
shared.log_sanitize/provisioner log_redact, and shared API error envelopes
remain authoritative.

### ADR-043-R6

Subnet/CIDR reservation is synchronous pre-mutation coordination, not an
eventual provisioner result. Its Engine-owned boundary MUST accept only current,
operation-appropriate range or raes-range generations and preserve the existing
PostgreSQL serialization, uniqueness, cloud-drift observation, ownership,
release, and failure-compensation semantics. A current raes-range activation
generation MAY read the request-owned realization projection needed to reconcile
an existing warm cell, but MUST NOT reserve or release capacity; release remains
limited to failed-provision compensation and verified-absent destroy. Realized
CIDRs MUST live in allocation/subnet state and operation contracts; the
provisioner MUST NOT continue mutating authored range_config as runtime scratch
state.

### ADR-043-R7

The operation boundary MUST retain immutable input until terminal recovery is no
longer possible, support an explicit rolling producer/consumer version window,
and provide bounded retry/DLQ plus operator-visible signals for inbox lag,
unsupported versions, stale/conflicting results, and operations lacking terminal
results. A crash after cloud mutation but before result append MUST be
recoverable through idempotent re-drive or provider/Terraform reconciliation;
ADR-025 projection reconciliation alone is insufficient.

### ADR-043-R8

Runtime plugin planning MUST remain anchored to the existing operation
generation and immutable range pin. Engine creates bounded SDK requests in the
launch transaction; the isolated controller validates ownership, exact input
digest, phase and expiry and rechecks generation under the range lock before
recording terminal output. The provisioner may SELECT only invocation id,
operation_id, state, input_digest and result from the operation response
projection; it receives no registry or controller-input reads, writes, or
Job-launch authority. It MUST reauthorize every plan against its original input
before cloud or guest mutation. Configure and verify execute only on
core-resolved pinned guests inside the existing cleanup boundary; planning
success alone cannot imply readiness. PostgreSQL effective-privilege tests must
prove both the narrow grant and denied mutations.

### ADR-043-R9

Private VM management access is an explicit, bounded target capability in
immutable operation input. The provisioner returns its closed
credential-reference projection outside participant members. The Engine applier
requires exactly the admitted targets and retains accepted
operation/resource-generation bindings in private Engine state; participant and
public range projections never carry the management credential reference.

## Enforcement

- agent-policy

## Evidence

- `https://github.com/Brad-Edwards/bigrae/issues/478`
- [Provisioner Persistence Boundary Preflight (#478)](https://github.com/OpenRAE/bigrae/blob/a1dbd59ec1b869200779bd822184cb1dcce4ede5/docs/_deprecated/architecture/provisioner-persistence-boundary-preflight-478.md)
- [Provisioner Subnet Coordination Preflight (#1838)](https://github.com/OpenRAE/bigrae/blob/a1dbd59ec1b869200779bd822184cb1dcce4ede5/docs/_deprecated/architecture/provisioner-subnet-coordination-preflight-1838.md)
- [RAES GCE shared-VPC subnet allocation: architecture preflight #2219](https://github.com/OpenRAE/bigrae/blob/a1dbd59ec1b869200779bd822184cb1dcce4ede5/docs/_deprecated/architecture/raes-gce-shared-vpc-subnet-allocation-preflight-2219.md)
- [GCP Provisioner Launch Boundary Preflight (#1518)](https://github.com/OpenRAE/bigrae/blob/a1dbd59ec1b869200779bd822184cb1dcce4ede5/docs/_deprecated/architecture/gcp-provisioner-launch-boundary-preflight-1518.md)
- [Range Event Delivery Preflight (#476)](https://github.com/OpenRAE/bigrae/blob/a1dbd59ec1b869200779bd822184cb1dcce4ede5/docs/_deprecated/architecture/range-event-delivery-preflight-476.md)
- `shifter/shifter_platform/engine/services/_launch/intents.py`
- `shifter/shifter_platform/engine/models`
- `shifter/shifter_platform/engine/services`
- `shifter/shifter_platform/shared`
- `shifter/engine/provisioner/db/core.py`
- `shifter/engine/provisioner/db/state.py`
- `docs/architecture/native-ec2-runtime.md`
- `shifter/shifter_platform/shared/range_management.py`
- `shifter/shifter_platform/engine/services/_range_management.py`
- `shifter/engine/provisioner/realization/members.py`
