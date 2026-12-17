# Native RAES AWS and governed power operations (#2069)

Status: architecture preflight, not implementation or qualification evidence.
Date: 2026-12-16. Source baseline: `abd6a5255`.
Diataxis purpose: explanation for contributors.

[Issue #2069](https://github.com/OpenRAE/bigrae/issues/2069) covers native AWS realization and governed pause/resume on AWS and GCE.
ADRs [039](../adr/039-provider-neutral-range-substrate.md), [043](../adr/043-provisioner-persistence-crosses-a-versioned.md), and [058](../adr/058-raes-participant-control-uses-explicit-review-and.md) already establish the boundaries.
This record identifies integration gaps and decisions that implementation must resolve.
It adds no runtime support, new portable contract, or implementation plan.

Paths beginning with `engine/`, `cms/`, `ctf/`, `mission_control/`, `shared/`, or `config/` below are relative to `shifter/shifter_platform/`.
Provisioner paths are relative to `shifter/engine/provisioner/`.

## Current code changes the starting point

The issue's AWS description predates the current native runtime.
`shared/contracts/range_instantiation_policy.py` already registers `ec2` with live-fire admission.
Provisioner `realization/range/backend.py` selects `Ec2RangeBackend` or `GceRangeBackend` from immutable input.
`realization/ec2/runtime.py` already implements native cold provision and destroy.
Build on these owners and [native EC2 runtime constraints](native-ec2-runtime.md), rather than introducing another AWS path.
Registration and mock tests do not establish released conformance or live qualification.

Keep launchability in CMS `_range_backend_admission.py` and `_raes_range_create.py`, alongside artifact/image resolution and workspace egress admission.
EC2 currently rejects allowlist egress, authored addressing, and other unsupported realization shapes; native AWS admission must not erase those restrictions.

The historical `engine/services/_lifecycle.py` has moved.
The current gaps span several owners:

| Existing owner | Gap relevant to this issue |
| --- | --- |
| `engine/services/_principal_lifecycle/lifecycle.py` | `prepare_range_lifecycle` refuses native pause/resume. Its resource selection would otherwise choose `raes-range`, while commit already emits `range`. |
| `engine/services/_range_lifecycle/compatibility.py` | Native capability projection always returns unsupported. |
| `shared/contracts/range_lifecycle_capability.py` | Legacy AWS assets use `aws/vm_runtime_vm`; native projection uses backend `ec2` and asset `aws/ec2_vm`. Neither native value is admitted by this policy. |
| `engine/services/_launch/operation_inputs.py` | `resource=range` selects a legacy `range_spec` payload, even when the stored configuration is a native plan. |
| Provisioner `db/operation_input.py` | `get_raes_operation_input` fixes the resource discriminator to `raes-range`. Reuse exact-generation loading without falsifying that discriminator. |
| Provisioner `range_ops/_classify.py` | Power targets come from direct `engine_instance` SQL, not native `Range.provisioned_instances`. These reads conflict with ADR-043 cutover. |
| `shared/contracts/operation_result_payloads.py` and `engine/services/_operation_apply/domain.py` | Instance outcomes require UUIDs and update `Instance` rows. Native member identities are authored handles such as `node#0`. |
| `shared/contracts/operation_envelope.py` | The larger native-plan budget currently applies to `raes-range` and credential rotation, not `range` power inputs. |

Removing the first refusal alone leaves the other gates unsatisfied.
The legacy power worker's early status no-op also returns without a terminal result.
Durable native operations require a terminal disposition even when provider readback shows the target state already holds.

## Decisions and ownership boundaries

Native provision/destroy retain `raes-range`; native pause/resume use `resource=range`, as ADR-058 requires.
The Python command codec, chart admission policy, and result registry currently accept some `raes-range` power combinations that the CLI does not implement.
Acceptance by those vocabularies is not a second supported route.
Keep command, authority, input, worker, result, and applier discriminators consistent end to end.

Engine owns native member inventory and projects a bounded, immutable operation input under the existing operation reservation.
Compose existing native plan, member identity, backend, and resource-generation contracts; do not dump ORM state or invent a topology schema.
Participant endpoint projections are not complete provider power targets: GCE also needs trusted project/zone addressing.
Resolve placement through the existing provider configuration and retained ownership evidence, never browser-supplied addresses or current image aliases.
Validate the full nonempty expected member set, including members without participant channels, before any mutation.
Reject missing, duplicate, foreign, mixed-backend, or incompletely observed members.

Keep provider effects behind the existing backend selection boundary and reuse provider power/readback helpers.
The native power extension must preserve the separate legacy path without rebuilding native members as synthetic `Instance` rows.
Extend the existing closed power result contract only where native member outcomes require it.
Keep legacy UUID validation intact; do not relax `UuidText` into arbitrary strings to accommodate authored handles.

Engine must match native outcomes against the reserved generation's exact member set before applying them.
Do not pass native outcomes through the existing ORM-instance updater unchanged.
Retain in-flight producer/consumer compatibility and immutable input until recovery ends; do not reinterpret a retained payload under a new shape.

`ResourceStatus` remains the public lifecycle vocabulary.
RAES operation success describes an operation, not a guarantee that the range is READY.
Provisioner `realization/plan/snapshot.py` records provisioned topology and composition proof, not current power-state inventory.
Do not overwrite that evidence with provider payloads or use its coarse status as power readback.

Operation UUID and resource-generation UUID have different lifetimes.
Every pause/resume reserves an operation; EC2 ownership retains the original write-once `resource_generation`.
Never retag resources with the power operation ID or infer ownership from an instance name.
Reuse EC2 ownership scopes and bounded observations in `realization/ec2/cleanup.py` and `guest_instance.py`.
GCE retains its request-owned allocation and provider ownership checks.

The existing Terraform `platform/terraform/modules/provisioner-iam/native_ec2.tf` already grants tag-scoped EC2 start/stop.
Keep those IAM conditions and the stronger per-request ownership proof; do not substitute deployment-wide tag permission for request authority.

## SDL permission is a decision prerequisite

Substrate capability, caller authorization, SDL permission, and participant-control approval are independent gates.
All applicable gates must permit the operation before CMS or Engine changes state or queues work.
The same native gate must cover direct Engine entry points and product bridges, not only an API handler or disabled SPA button.
Recheck the admitted facts under the existing row locks and generation fences.

At this baseline, no native SDL-to-range-power permission mapping exists in `shared.raes`.
The pinned dependency is `raes==12.0.0`, with `raes-env-packs==7.2.3`.
The installed `raes.time_model.Clock.supports_pause` describes a clock capability; it does not establish authorization to stop an entire range.
Likewise, execution-recovery `resume` and participant pause windows do not authorize native resource actions.
The provisioning serializer retains provisioning-domain resources, not the full scenario's control semantics.
Absence of a permission in that serialized plan therefore cannot establish permission.

Implementation must identify the exact released SDL contract and its verified mapping to whole-range pause and resume through `shared.raes`.
If the release supplies no suitable mapping, resolve that contract gap before enabling the operation.
Do not invent `allow_pause` YAML, infer permission from clock support, or treat missing policy as permission.
Retain the governing package identity/digest and the validated decision inputs with the generation.
Do not reread a mutable package registration to change an existing range's policy.
Any necessary native projection must remain bounded and reference the canonical semantics rather than copy a portable schema or interpreter.

An active participant-control binding additionally requires ADR-058 and #1968 admission, exact proposal correlation, mandatory permits, audit, and invocation fencing.
Until that integration exists, refuse affected operations; ordinary owner authority cannot bypass it.
ADR-058's selected participant-control profile is GCE-only.
Adding ordinary AWS power operations does not extend that profile to AWS or advertise a control mechanism.
Older design notes' dependency pins are historical; verify released artifacts against the current lock before making support claims.

## Cross-cutting layers the design must pass

| Layer and canonical incumbents | Required behavior |
| --- | --- |
| Authentication and authorization: `shared.credentials`, `shared.authorization.policy`, CMS `_unified_authorization`, CTF authorization and `ctf.bridges` | Preserve current credential, tenant/workspace, owner and event-action checks. API adapters retain bearer/session, scope, and CSRF enforcement. Keep initiating principal separate from participant identity. |
| Policy and product state: CMS `_scoped_range_lifecycle.py`, Engine prepared lifecycle, shared lifecycle capability | Evaluate SDL permission and full resource capability before mutation. Keep CMS/Engine status, strict audit and operation reservation within the existing transactional boundaries. Refusal must not leave CTF in `stopping` or `resuming`. |
| Plan and wire shapes: `shared.raes`, `shared/contracts`, provisioner `realization/plan` | Reuse released scenario validation, closed Pydantic contracts, plan parser, finite collection bounds and canonical digests. Preserve duplicate-member rejection at parsers where JSON text enters. Unknown fields, versions and backends fail closed. |
| Immutable transport: `OperationInput`, `operation_envelope`, `db/operation_input.py` | Read the exact operation/request/resource/action pair. Validate flattened discriminators and authority digest. Deliberately budget any native power projection; do not globally enlarge ordinary envelopes or result bounds. |
| Reservation and dispatch: `ProvisionerLaunchIntent`, `_launch/intents.py`, `_launch/outbox.py`, `_launch_authority`, worker ownership | Preserve locks, current authority, generation and dispatch suppression. For an active control binding, fence each provider invocation as ADR-058 requires; rejecting stale results after mutation is insufficient. |
| Configuration and environment: `shifter/installation/contract/`, `runtime_inventory_aws.py`, `runtime_inventory_gcp.py`, platform `config/env-manifest.json`, Engine `ecs/_config.py` and `_env.py`, provisioner `config/` | Reuse installed backend/placement/timeouts and exact forwarded environment inventories. No new setting is needed merely to select an already persisted backend. A necessary setting must pass installation validation, renderers, inventory parity, platform settings and provisioner parsing together. |
| Host and Job boundary: `engine/launch_commands.py`, provisioner `main.py`, `shared/cloud/kubernetes/_job_manifest.py`, chart validating-admission policy | Preserve the exact image, launcher identity/RBAC, structured argv, secret/env allowlists, volumes, network policy and hardened pod profile on EKS/GKE. Argv contains only resource/action and request/operation identifiers. No shell, policy blob, owner, token, or credentials in argv. |
| Secret handling: `shared/cloud/sensitive_env.py`, existing cloud secret adapters, EC2 `guest_secrets.py`, GCE secret operations | Keep values in provider secret stores or existing per-Job Secret delivery. Transport only admitted references. Management keys stay separate from participant credentials; power operations do not regenerate missing identities. Secret references also stay out of public errors and evidence. |
| Provider security: native EC2 runtime and GCE range-cell owners | Prove installation/request/generation ownership before start/stop. Preserve private-only guests, management/participant separation, isolation, metadata/IAM restrictions, and shared-resource ownership. Start must not introduce new routes, public addresses or relaxed firewall rules. |
| Persistence and results: `OperationResultInbox`, `_operation_apply/applier.py`, `domain.py`, existing step registry | Append bounded outcomes; Engine alone applies domain state, audit and ADR-025 notifications. Reject stale, foreign, conflicting or incomplete member results. No provisioner domain-table grants, new queue, repository facade or second result workflow. |
| Errors and observability: existing `CMSError`, CTF/Engine errors, `shared.contracts.exceptions`, `shared.api.errors`, `shared.log_sanitize`, provisioner `utils/log_redact.py` | Preserve classified failures and authored public messages. Use request/operation correlation and bounded counts, not raw SDK errors, inventories, credentials or sensitive references. Truncation alone does not sanitize. Existing inbox lag/rejection and reconciliation signals remain authoritative. |

Reuse provisioner `realization/range/contract.py::_classify_failure` for authored diagnostics where applicable.
Keep policy, prerequisite, unsupported, conflict and uncertain-provider outcomes distinguishable through the existing reason-code contracts.
Do not copy legacy `str(exception)` result diagnostics or raw traceback logging into the native path.
`safe_log_value` prevents log injection; it does not redact secret values.

## Convergence and access postconditions

Observe every owned member before deciding replay or completion.
Repeated target-state operations succeed without repeating effects, but still settle the durable operation.
Concurrent conflicting mutations and changed intent fail before mutation.
Timeout, missing readback, partial failure, or worker loss retains an honest uncertain outcome for reconciliation.
Do not blindly rerun the entire mutation after a timeout or fabricate whole-range success from successful siblings.
Bound concurrency and provider waits; do not create an unbounded thread pool from inventory length.

Stop/start preserves the admitted persistent disks and resource identity, not RAM, application execution, or a world clock.
Reject unsupported ephemeral storage, external restart controllers, unobserved resources, or stronger preservation guarantees before stopping any member.
NGFW and remote-access dependencies belong to the full substrate contract.
Preserve shared-NGFW ownership and ordering; never reuse a legacy nonfatal cascade result as evidence of complete native convergence.
ADR-058's initial bound profile excludes attached NGFW cascades entirely.

Reuse `cms/services/_range_access.py`, `shared/range_access_authority.py`, Mission Control's SSH/Guacamole authorization and session machinery, and Engine `_vpn/sessions.py`.
The concrete session incumbents are `mission_control/consumers.py`, `guacamole_authority.py`, and `guacamole_bootstrap.py`.
Leaving READY must reject pending access and revoke or boundedly expire established sessions.
Bootstrap-token expiry alone does not terminate an established Guacamole connection.
Resume exposes access only after complete provider readback, current ownership, declared channel membership, and readiness checks succeed.
Do not recreate the range, reset participant history, or silently rotate credentials to emulate power operations.

A provider RUNNING state alone does not establish guest or access readiness.
Reuse pinned management/readiness checks without rerunning provisioning composition or reinstalling adapters during resume.

AWS interactive access must use the existing declared-channel projection and provider secret resolution.
EC2 currently refuses the OpenVPN capability pending #2481; native AWS realization must not silently enable the retired per-range gateway.
Warm activation remains unsupported on EC2.
Ownership-neutral launch input is necessary but does not prove fresh-owner eligibility: guest state and credentials must satisfy the separate reassignment contract.
An active VPN binding still forbids in-place reassignment under ADR-039.

Reuse `engine/services/_principal/range_owner.py` and the existing `range-credentials rotate` operation for their respective ownership and credential responsibilities.
Never rewrite the immutable plan to insert a new owner or claim successful rotation without guest/provider readback.

## Extensibility, evidence, and exclusions

The extension seam is the persisted registered backend plus operation and admitted resource mix, with injected provider clients and bounded timeout/concurrency settings.
Keep cloud selection in `realization/range/backend.py` and effects in its provider owners.
Keep SDL interpretation in `shared.raes`; use the existing shared capability decision for CMS, read models and worker defense in depth.
The next backend or resource variation should extend that registration and its evidence, not add cloud branches throughout CMS, CTF, Mission Control or the SPA.
Capability availability must remain server-computed and must agree with the admission gate.

Extend existing CMS principal-lifecycle, Engine input/applier/generation, shared lifecycle-policy, and provisioner range-power tests.
Include native handle/UUID separation, EC2 asset vocabulary, exact input selection, oversized/invalid projections, stale authority, and refusal without state or queue changes.
Exercise empty/partial inventories, replay, racing destroy or reassignment, provider timeout after mutation, and crash before result append.
Check session revocation and resume readiness across SSH, Guacamole and enabled VPN access.

Use the released conformance harness and synthetic public fixtures, with mutation checks for critical admission/fencing rules.
Mock/provider-contract checks cannot replace live AWS cleanup, ownership eligibility, or GCE/AWS pause/resume and SDL-refusal evidence.
The backend validation command and existing conformance tests are the incumbents; do not create a second conformance verdict.
In particular, reuse `run_raes_backend_validation` and `tests/shared/raes/test_backend_conformance_gate.py` for their existing provisioning scope.
Passing that provisioning-only gate proves neither four-operation substrate conformance nor participant-control conformance.

Non-goals are AWS warm activation, the AWS OpenVPN pool, a new participant-control profile, GDC/Azure support, RAM suspension, and new portable effect tags.
Also excluded are replacement auth, topology, status, exception, event, secret-store, or workflow systems.
Do not add scenario-name branches, executable pack-selected adapters, private pack details, or raw operational evidence to public guidance or metadata.
Do not weaken image/argv/env admission, database grants, import rules, or resource ownership checks to make the new path run.
Existing ADRs suffice; this preflight creates no exception or broader support claim.
