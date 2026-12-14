# ADR-017: Range network egress uses one provider-neutral policy vocabulary on AWS and GCP

## Status

Accepted.

## Scope

`repository`

## Decision

Range egress uses one provider-neutral vocabulary (`mode` + `allowed_cidrs`)
validated by shifter/installation/range_egress.py and translated into each
cloud's native controls. `settings.range_egress` in shifter.yaml remains the
deployment baseline and its provider Terraform inputs remain internal bridges. A
workspace may select only the compatibility posture or the canonical `none`
posture; CMS resolves that selector against the normalized deployment baseline
at the locked launch-admission seam, pins one effective mode on the Engine
range, and delivers it through the exact operation-generation input. The default
preserves each backend's existing posture. CIDRs are non-secret operator
configuration and remain deployment-global unless a later decision adds a
workspace-owned allowlist shape.

## Rules

### ADR-017-R1

The public deployment-configuration surface for range egress is
`settings.range_egress` in shifter.yaml; provider-specific Terraform variables
(`victim_allowed_cidrs` on AWS, `range_egress_allowed_cidrs` on GCP) are
internal bridges and must validate the same shape (well-formed CIDR, not
0.0.0.0/0 or ::/0) that shifter/installation/range_egress.py enforces. A
workspace administrative selector may reference the canonical
compatibility/`none` vocabulary but must not duplicate the policy or accept
provider fields/CIDRs.

### ADR-017-R2

Per-deployment range egress allowlist values must not be committed to the
repository. Provider bridge values live only in gitignored deployment override
files such as `local.auto.tfvars` (or any `*.auto.tfvars.local`) alongside the
env's `terraform.tfvars`; the committed Terraform baseline ships an empty
allowlist. `.gitignore` blocks the prior committed forms
(`victim_allowed_cidrs*.auto.tfvars`, `range_egress*.auto.tfvars`) from being
re-introduced.

### ADR-017-R3

Default behavior when `settings.range_egress` is omitted (or `mode: status-quo`)
is documented per backend: AWS retains the existing Network Firewall posture
(enabled by default, deny-all with documented allow lanes); GCP retains its
existing Cloud NAT egress (no enforcement). `mode: deny-all` and `mode:
allowlist` apply the documented platform contract uniformly on both clouds
(deny-all base on the range VPC; HTTPS allow on TCP 443 to the operator-declared
CIDRs).

### ADR-017-R4

Deploy-time or local renderer paths for range egress must consume the normalized
`settings.range_egress` policy from `shifter/installation/range_egress.py` /
`load_root_config` and render provider-specific Terraform bridge variables from
that policy. Operators must not maintain a separate CIDR allowlist copy in both
root config and tfvars; provider variables remain internal and Terraform
validation remains a direct-use backstop.

### ADR-017-R5

A workspace egress selector is resolved at CMS launch admission while holding
the policy workspace mutation mutex. Ordinarily the policy workspace is the
range's authorized ownership workspace. For a server-derived CTF participant or
managed-spare launch, the immutable event workspace may instead supply policy
while the range remains bound to its individual owner's workspace; event
ownership and current event-workspace authority must be checked, and public
callers may not supply this override. The compatibility value inherits the
normalized deployment baseline and `none` selects ADR-026 zero egress. The
resulting closed mode is persisted on Engine Range, replay-verified, and
transported in the exact operation-generation input beside (never inside)
scenario/RAES contracts. Workspace identity and mutable policy documents do not
cross into Engine provider adapters, task argv/environment, labels, events, or
guest metadata.

## Enforcement

- pre-commit
- ci
- agent-policy

## Evidence

- `shifter/installation/range_egress.py`
- `shifter/installation/loader.py`
- `shifter/installation/tests/test_range_egress.py`
- `shifter/installation/examples/aws.yaml`
- `shifter/installation/examples/gcp.yaml`
- `platform/terraform/modules/range/vpc/firewall.tf`
- `platform/terraform/modules/range/vpc/variables.tf`
- `platform/terraform/environments/dev/range/variables.tf`
- `platform/terraform/environments/dev/range/local.auto.tfvars.example`
- `platform/terraform/environments/prod/range/variables.tf`
- `platform/terraform/environments/prod/range/local.auto.tfvars.example`
- `platform/terraform/gcp/modules/platform-core/main.tf`
- `platform/terraform/gcp/modules/platform-core/variables.tf`
- `platform/terraform/gcp/environments/platform/variables.tf`
- `platform/terraform/gcp/environments/platform/main.tf`
- `docs/architecture/range-egress-ip-allowlist.md`
- [Range Egress Allowlist Render Preflight (#958)](https://github.com/OpenRAE/bigrae/blob/a1dbd59ec1b869200779bd822184cb1dcce4ede5/docs/_deprecated/architecture/range-egress-allowlist-render-preflight-958.md)
- [Workspace Network Egress Policy Preflight](https://github.com/OpenRAE/bigrae/blob/a1dbd59ec1b869200779bd822184cb1dcce4ede5/docs/_deprecated/architecture/workspace-network-egress-policy-preflight-1945.md)
- `docs/dev/deploy-secrets.md`
- `.gitignore`
