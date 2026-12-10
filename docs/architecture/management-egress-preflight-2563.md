# Management and control-plane egress (#2563)

This note records the original boundary analysis. The
[implementation design](./management-egress-design-2563.md) owns the current
contracts and maintainer decisions, including the four GCP waivers and the
open AWS acceptance gap.

## Security boundary

Give each management source access to the private services it uses. Send any
required public traffic through an approved, destination-filtered path. Prefer
service endpoints and existing artifact mirrors. Use a proxy for supported
clients or inspected routing for clients that require it. NAT can carry
traffic from an enforcement point. NAT alone provides address translation.

Keep the allow policy with the Terraform module that owns the source network.
Use existing service identities, security group references, endpoints, and
network topology outputs. Keep public destinations and ports in one policy per
traffic class.

The extension point is a typed, deployment-owned binding to an
approved private endpoint or gateway, with a distinct destination set for each
source. For example, a tenant package mirror changes the build policy and does
not grant the deploy runner the same access. Missing or invalid required
bindings must fail closed. Keep provider-specific rules in their own modules.

## Scope in this checkout

| Surface | Boundary and dependencies |
| --- | --- |
| AWS runner | `global/github-runner` owns the host group. `modules/github-runner-network` owns the managed VPC. Keep the existing placement checks for managed and supplied networks. Preserve SSM, CloudWatch health, AWS APIs, registries, package sources, and GitHub runner traffic. Preserve TCP 443 to the private EKS API over the existing peering, including TLS hostname verification. A runner-free deploy path under #2573 does not retire the existing build, deploy, and promotion jobs by itself. |
| GCP runner | `gcp/global/github-runner` uses `gcp/modules/github-runner-network`. Replace implied egress with a default deny and scoped allows. Keep the dedicated VPC, IAP and OS Login, Private Google Access, and the runner VM identity for logs and metrics. Account for runner updates, Actions downloads and redirects, OS packages, Docker, and the assigned deployment jobs. |
| GCP image build | `gcp/modules/image-build-network` under `gcp/global/cicd-oidc` is the current owner. #2668 removed `packer-build-infra`. Build VMs use package, artifact, and Google API paths. Validators run candidate code with no attached service account or OAuth scopes. Give validators their own egress policy. The build workflow's `default` network and `false` internal-IP fallbacks can bypass a policy attached to the foundation network. Protected builds must resolve to the approved private network. |
| GCP platform | `platform-core` composes `portal/vpc` and `portal/gke`. The VPC owns DNS, routing, NAT, and its firewall. GKE owns node placement and startup. Use the existing Private Google Access route and DNS. Check the actual registry hostnames, including `pkg.dev` or `gcr.io` where used. Keep the private control plane, fleet access, DNS, peer traffic, and private data services reachable. Cover the temporary default pool as well as every permanent pool. |
| AWS EKS | The dev and prod roots use `modules/portal/eks`. Reuse `aws_endpoints.tf` and the scoped OpenFGA and operator access rules that #2566 shipped. Inspect EKS's service-created primary group on control-plane ENIs and every managed node pool. An additional group cannot cancel a grant from the primary group. Preserve private API access, kubelet, DNS, admission webhooks, and node startup and image pulls. Verify effective rules after cluster and node updates. |
| AWS NGFW management | Constrain the management interface independently of the dataplane. Reuse existing private AWS paths where applicable. Qualify the vendor management path for initial bootstrap, licensing, updates, and cloud management. A proxy configured only after enrollment cannot satisfy an earlier bootstrap dependency. Preserve the management group and subnet references consumed through SSM and `eks-provisioner-env`. |

The AWS dev-box root and helper script were removed in #2566. There is no
resource to restore. Deployment state for retired installations needs separate
operator evidence. [Blocking Trivy configuration design](./blocking-trivy-config-design-2566.md)

The image export step also starts a Daisy worker. Check its subnet and Storage
access separately from the Packer VM and validation VM. Preserve the existing
foundation state moves and the split between build and validation authority.

GKE relies on implied egress for system paths. Preserve control-plane TCP 443
and Konnectivity TCP 8132 where active. Test the node and pod ranges that the
firewall actually sees. GKE Dataplane V2 and EKS VPC CNI still enforce the shared
Helm NetworkPolicies. Image pulls, node agents, and host-network components also
need their own network paths. [GKE firewall rules](https://docs.cloud.google.com/kubernetes-engine/docs/concepts/firewall-rules)

On GCP, check firewall policy precedence and every applicable target. The
shared VPN pool already uses scoped egress allows above a targeted deny. Reuse
that rule pattern. Keep the platform and image network policies independent.
Check which DNS names use Private Google Access before allowing its VIP.
[Private Google Access](https://docs.cloud.google.com/vpc/docs/configure-private-google-access)

The EKS primary group has a public outbound default. AWS can restore self
rules on cluster updates. Give any removal of public egress a single lifecycle
owner with repeatable readback. Check both address families, every attached
group, and the difference between the Kubernetes API and AWS service APIs.
Registry auth, image layers, and role credentials can use different endpoints.
[EKS security groups](https://docs.aws.amazon.com/eks/latest/userguide/sec-group-reqs.html), [EKS private clusters](https://docs.aws.amazon.com/eks/latest/userguide/private-clusters.html)

Qualify third-party image pulls as well as first-party releases. The shared
chart defaults to a Docker Hub image for optional OpenFGA. Keep digest and
provenance verification in the existing release and mirror paths. GitHub
Actions endpoints can use redirects and CNAMEs. A point-in-time IP list cannot
express that dependency. [GitHub runner communication](https://docs.github.com/en/actions/reference/runners/self-hosted-runners)

## Contracts that carry the change

- **Inputs and state.** Reuse the Terraform root and module variables and the
  `platform-core` network overlap precondition. Validate destination shape,
  address family, port range, and placement at their owning boundaries. If a
  supported deployment input is required, use `shifter/installation` and the
  existing AWS protected inputs or GCP deployment bundle loader. Keep Terraform
  state isolated by owner. Keep AWS cross-stack values in native lookups and SSM.
- **Identity and credentials.** Preserve protected workflow environments, exact
  OIDC and WIF identities, EKS workload roles, GKE Workload Identity, and private
  operator access. Private network access still requires IAM authorization.
  Keep credentials out of Terraform, firewall policy, user data, and proxy URLs.
  Keep the image-validation VM without a cloud identity. Use the existing secret
  reference and protected handoff paths.
- **Host and client settings.** Runner services, package managers, Docker and
  containerd, cloud agents, and bake tools can use different settings. Check
  each client at first boot and after restart. Verify how private endpoints and
  metadata avoid the proxy. Retain IMDS and workload metadata controls. Keep
  credentials out of local and remote command arguments and shell traces. Use
  the bootstrap redaction and private-file or stdin helpers where applicable.
- **Errors and telemetry.** Use the existing Terraform and bootstrap diagnostics.
  Report the source, destination class, and failed stage. Use sanitized
  `ConfigIssue` paths if the installation input contract changes. Keep raw
  plans, provider responses, tokens, and signed URLs out of logs and CI artifacts.
  Reuse VPC flow logs, firewall and NAT logs, and AWS runner health signals.
  Flow logs alone cannot show hostname decisions. Use policy decision logs for
  that evidence without collecting payloads.
- **Workflows and state changes.** Keep the existing saved-plan lifecycles. The
  foundation image-network reconciliation guard allows only its named migration.
  Use the normal foundation owner for other changes. Verify first install and
  update with fresh connections and cold image pulls. Runner user data changes
  can replace AWS hosts and require registration. Keep an operator recovery path
  independent of the runner and the path being changed.

Allow paths must survive node churn and normal deployment bursts. Check gateway
capacity, DNS and NAT connection limits, and service availability in the source
network. A proxy failure must fail closed. Use existing health signals to
detect a failure before deploy jobs queue behind an unreachable runner.

## Acceptance evidence

Use the blocking Checkov and Trivy jobs in `_quality.yml`, the canonical
`.checkov.yaml`, and the digest-pinned Trivy checks bundle. #2566 already
removed the global CKV_AWS_382 skip.

Remove the exact management waivers for AWS-0104 and CKV_AWS_382 with their
ADR-004-R11 records when the paths are narrowed or retired. The Trivy waivers
are inline. The dataplane rationale belongs to its own record.
[ADR exception register](../adr/exceptions.yaml)

Reuse `validation-inventory.yaml`, the runner placement guards, and the EKS,
GKE, runner, and foundation Terraform contract tests. Assert the resolved
allow and deny sets and their targets. Provider-created rules and implied
allows require independent evidence.

Use live positive and negative probes for the current source classes. Cover
direct public connections, alternate DNS, unapproved proxy destinations, and
applicable IPv6 paths. Record external provider limits, including
AmazonProvidedDNS traffic outside SG filtering.
[AWS security group rules](https://docs.aws.amazon.com/vpc/latest/userguide/security-group-rules.html)

## Non-goals

Range and NGFW dataplane policy belongs to ADR-017 and ADR-020. Keep separate
the Helm content-egress proxy for organizer-selected destinations and the
management gateway policy. Preserve that product path and supported optional
integrations where a node firewall also affects them. Keep runtime settings,
application APIs, DTOs, persistence, and workflow entry points out of the change
unless a proven dependency needs an existing contract extended.

A world CIDR on TCP 443, split world CIDRs, public fallback, and a new
scanner suppression do not establish destination scope. Do not use
application proxy code for runner or node egress.
