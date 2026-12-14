# ADR-064: Range guests get default-on, keyless model access

## Status

Amended by [ADR-068](068-model-access-broker-parked.md): issue #2909 removed the broker, so every range uses the keyless guest identity.

Accepted for [#2275](https://github.com/Brad-Edwards/bigrae/issues/2275),
2026-09-19. Supersedes ADR-059's "no-service-account guest default" decision
(ADR-059-R3) for GCP. Restores the default-on model-access enablement removed
by the ADR-059 direct guest-credential retirement, without reintroducing
guest-held provider keys.

## Context

ADR-059 introduced the deployment-owned model broker and, in migration, retired
the direct guest model-access path: the range guest Vertex service-account role
and the AWS guest Bedrock authority were removed, and both GCE plan builders set
`attach_service_account: False`.

The broker is the right control where mandatory spend, rate and request
enforcement is required, but it is not turnkey. Enabling it requires
operator-supplied TLS (broker and control secrets), a CA trust bundle, a private
VIP and DNS hostname, a KMS fingerprint signing key, a v3 priced catalog, and a
provider inventory, and it is disabled by default. The net effect of the
retirement was that a fresh tenant has **no** model access at all until a
heavyweight broker bring-up is completed, and range model-access *enablement*
became coupled to whether a specific scenario declared a model need.

That coupling is wrong. Whether a scenario uses a model is independent of whether
a deployment's ranges are *able* to reach one. Most deployments expect their own
project's Vertex (or AWS Bedrock) to be reachable by ranges by default, with only
per-model enablement in the provider console left as a manual step, the posture
that existed before the retirement.

## Decision

Range guests receive a **default-on, keyless** model-invocation identity,
decoupled from scenario model-need.

On GCP, the range host service account carries a predict-only Vertex custom role
(`aiplatform.endpoints.predict`) in the platform project (same-project by
default), and the provisioner attaches it to range guests through Workload
Identity. The guest obtains short-lived tokens from the metadata server; **no key
material is created, minted, or delivered to the guest.** This resolves the
original ADR-059 concern (Vertex keys placed in the guest, many keys
authenticating one principal) while restoring reachability.
`aiplatform.googleapis.com` is enabled by default. Enabling a specific model (for
example Claude in Vertex Model Garden) remains the only manual, provider-console
step.

On AWS, the range instance role mirrors this with default-on Bedrock invoke
(`bedrock:InvokeModel`, `bedrock:InvokeModelWithResponseStream`); enabling a
specific model in the Bedrock console remains manual. AWS is delivered
separately and requires its own qualification, per ADR-059.

Direct default-on access and the ADR-059 broker are **mutually exclusive per
range**. When the broker is the guest model path (`MODEL_BROKER_GUEST_VIP` set),
the provisioner leaves guests identity-less and model access crosses the broker
only, preserving its source-preserving keyless isolated egress. When no broker
guest path is configured, the keyless guest identity is attached.

## Alternatives

| Alternative | Disposition |
| --- | --- |
| Keep model access broker-only, off by default | Reject: leaves every fresh tenant with no model access and couples enablement to a heavyweight per-tenant TLS/DNS/KMS/catalog bring-up. |
| Restore per-range Vertex **keys** (the retired path) | Reject: reintroduces guest-held key material and the 10-key-per-principal / 24-slot limit. Keyless Workload Identity attachment gives the same reachability without keys. |
| Make the broker turnkey and default-on | Not selected now: the broker's required TLS, CA, VIP/DNS, fingerprint KMS and priced catalog cannot be sensibly auto-defaulted. The strategic turnkey path is the AI-gateway work (milestone: AI Gateway, [#2274](https://github.com/Brad-Edwards/bigrae/issues/2274)). |

## Consequences

Range guests reach approved models by default with no key material and least
privilege (predict-only invocation plus telemetry writes). A compromised guest
can call approved models directly under this identity: direct-path invocations
are **not** subject to the broker's mandatory request/spend/rate enforcement.
Deployments that require that enforcement enable the broker, which switches
ranges to the mediated, identity-less path. This is the deliberate tradeoff:
reachable by default for the common case, broker-mediated where enforcement is
required.

Network reachability (Private Google Access or external egress) is the operator's
unchanged range egress posture and is orthogonal to identity: the old key path
needed the same reachability.

The workload IAM scope guard is unchanged. The range host identity still holds no
project storage or secret roles; only predict-only model invocation and
logging/monitoring writes are added, so participant-reachable guests gain no
project storage, secret, or cross-tenant access.

## Audit telemetry clarification (#2535)

The [GCP range telemetry preflight](https://github.com/OpenRAE/bigrae/blob/a1dbd59ec1b869200779bd822184cb1dcce4ede5/docs/_deprecated/architecture/gcp-range-audit-telemetry-preflight-2535.md)
records the intended default-on network and Vertex Data Access logging boundary.
Provider audit configuration belongs to deployment Terraform in the model target
project; guest subnet/NAT settings belong to their existing infrastructure owner.
Logging grants no new guest model permission, project IAM authority or log-read
access, and does not enforce spending or identify a human behind a shared guest
principal. Cloud Logging routing/retention remains project-operator policy.
The broker stays parked under ADR-068. This clarification is design guidance;
rendered configuration and live record evidence remain #2535 delivery work.

## Summary

Restores default-on, keyless range model access removed by the ADR-059 direct
guest-credential retirement, without reintroducing guest-held keys. GCP range
guests receive a predict-only Vertex invocation identity
(aiplatform.endpoints.predict) in the platform project attached via Workload
Identity with no key material, decoupled from whether a scenario declares a
model need; aiplatform.googleapis.com is enabled by default and per-model
provider-console enablement is the only manual step. AWS mirrors this with
default-on Bedrock invoke on the range instance role, delivered separately.
Direct default-on access and the ADR-059 broker are mutually exclusive per
range: when MODEL_BROKER_GUEST_VIP is set guests stay identity-less and model
access crosses the broker only. This supersedes ADR-059-R3's no-service-account
guest default for GCP. Direct-path invocations are not subject to broker
request/spend/rate enforcement, which remains the reason to enable the broker.

## Scope

`shifter_platform`

## Rules

### ADR-064-R1

Range guests receive a keyless model-invocation identity by default, independent
of scenario model-need. On GCP the range host service account carries a
predict-only Vertex custom role (aiplatform.endpoints.predict) in the platform
project and is attached to guests via Workload Identity with no key material
minted or delivered; aiplatform.googleapis.com is enabled by default. On AWS the
range instance role carries default-on Bedrock invoke. Only per-model
provider-console enablement remains manual. The identity is least privilege: it
never grants cloud management, project storage, secrets, another range, or the
portal API.

### ADR-064-R2

Direct default-on model access and the ADR-059 broker were mutually exclusive
per range. Issue #2909 removed the broker, so every range uses the keyless guest
identity and no broker guest path exists. Direct-path invocations are not
metered or limited.

## Enforcement

- agent-policy
- ci

## Evidence

- `https://github.com/Brad-Edwards/bigrae/issues/2275`
- `docs/adr/064-default-range-model-access.md`
- [GCP range audit telemetry preflight (#2535)](https://github.com/OpenRAE/bigrae/blob/a1dbd59ec1b869200779bd822184cb1dcce4ede5/docs/_deprecated/architecture/gcp-range-audit-telemetry-preflight-2535.md)
- `platform/terraform/gcp/modules/portal/iam/main.tf`
- `platform/terraform/gcp/modules/platform-core/main.tf`
- `shifter/engine/provisioner/realization/gcp/plan.py`
- `shifter/engine/provisioner/gcp/range_cell/scenario.py`
- `shifter/engine/provisioner/tests/test_raes_gcp_plan.py`
- `scripts/check_tf_gcp_iam_resource_scope/check_tf_gcp_iam_resource_scope.py`
