# Native foundation contract derivation

Status: accepted security design adjustment for issue #3094 on 2026-12-12.
The maintainer approved: "Approve the proposed native bootstrap contract derivation."
The implementation must supply the scoped admission controls and their evidence.

## Problem

RKE2's Helm controller inserts a configuration hash and current Helm release revision into installation Jobs.
DaemonSet controllers insert node-specific affinity and tolerations into Pods.
A public release cannot contain customer host identities or predict retained installation state.
Copying these controller implementations into the deployer would add a second behavioral authority.

## Decision

Use the native RKE2 and Helm outputs to derive exact system Pod contracts during the closed initial bootstrap.
Keep restricted admission as the default without username, namespace, or RuntimeClass exemptions.
Keep application namespaces closed to privileged workloads throughout bootstrap.

First verify the release signature, complete artifact digests, host identity, encrypted backing, and installation ownership.
Permit no unexpected admission webhook or additional operator-controlled configuration source.
Start the authenticated control plane with its packaged chart Jobs blocked by restricted admission.
Only the admitted installation operator and native control-plane identities have management access.

Bind each chart Job to its exact protected RKE2 chart definition, configured values, image digest, namespace, and service account.
Derive its complete Pod specification from that native controller output.
Record the specification and its admitted inputs in private, generation-bound operator custody before activation.
Install fail-closed admission for only those recorded chart Job specifications and their actual controller callers.

After the native chart installation, verify its exact chart version, configured values, and retained Helm release manifest.
Derive the Cilium and DNS workload contracts from that verified release manifest.
Derive node-specific transformations from the admitted inventory and the matching Kubernetes controller behavior.
Record these contracts before permitting their Pods.
Add the first-party kube-vip contracts from the existing deterministic renderer.

Full Pod specifications constrain images, commands, arguments, environments, credentials, mounts, capabilities, and auxiliary execution.
Projected service-account token volume names receive only their documented API-generated name substitution.
Controller identity and effective RBAC remain independent checks.
Static Pods retain host-file, executable, configuration, and observed-image checks because API admission cannot stop their execution.

Reruns use the retained contracts and compare actual state against them.
They never relearn a contract from a changed live workload.
A release, inventory, chart, ownership, or generation mismatch closes readiness and requires a separate update or recovery decision.
Interrupted stages retain their input and contract hashes for reconciliation.

## Trust and limits

This decision trusts admitted release code and the physical installation administrator during first bootstrap.
It does not trust a submitted application Job or a tenant-controlled workload.
It does not introduce a general learning mode, arbitrary system components, or a blanket namespace exemption.
Rook and CSI remain outside P02's allowed duties.

Verification must cover an interrupted first bootstrap, forged chart ownership, wrong images, changed values, contract tampering, and rerun drift.
Actual allowed controller Pods and denied modified Pods must exercise the installed policy.
Physical host and support qualification remain with P18.
