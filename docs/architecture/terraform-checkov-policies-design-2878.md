# Terraform Checkov custom policies: design (#2878)

Status: implementation design. Date: 2026-12-17.

This design records the decisions for issue #2878.
The [preflight note](terraform-checkov-policy-preflight-2878.md) holds the rule inventory and the boundary analysis.
ADR-004-R11 stays the governing rule: Checkov on Terraform is a blocking CI gate.

## Decisions

| Subject | Decision | Reason |
| --- | --- | --- |
| Policy form | Checkov Python resource checks, loaded as external checks | The rules examine IAM statements and relations between blocks. Checkov YAML checks cannot express them. |
| Source access | Each check parses its source file again with the HCL grammar that Checkov bundles (`bc-python-hcl2`) | Checkov 3.2.494 keeps ten `jsonencode` policies as unparsed strings, and rendering replaces source references. A check on rendered values would pass those policies. |
| Unreadable source | The check fails | A parser gap must not pass a guarded resource. |
| Module-wide rules | A file contract runs on the first resource of its target file | Variables, outputs, locals, and required resources have no resource callback. |
| Scan targets | `platform/terraform/` and `shifter/engine/provisioner/terraform/` | The provisioner modules are Terraform runtime roots. The second target runs every built-in check as well. |
| Disabled resources | A policy also checks a resource with `count = 0` | Checkov skips such a resource, but a later input can turn it on. |
| Expression text | A parenthesized expression keeps its parentheses | The bundled transformer drops them and changes the meaning of the text. |
| IAM actions | Action patterns match without case, and only `*` and `?` are wildcards. An `Allow` statement with `NotAction` grants every action that it does not exclude. | AWS evaluates actions this way. A literal match lets an equivalent grant pass. |
| GCP principals | A principal check follows `local` references, also through other locals | Terraform resolves a local alias to the same principal. |
| Legacy AWS range module | Removed with the code and IAM grants that only it used | No legacy-plan range remains. AWS ranges use the native `ec2` backend. |
| Inventory and plan code | `check_tf_roots` moves to `scripts/terraform/`. The saved-plan verifier moves to `scripts/bootstrap/`. | Neither is a Terraform source rule. Their behavior stays the same. |

## Architecture

### Components

| Component | Purpose |
| --- | --- |
| `scripts/checkov_policies/shifter_terraform_source.py` | Parses a Terraform file, finds the scanned resource through the Checkov graph, and gives the `SourcePolicy` base class. |
| `scripts/checkov_policies/shifter_<family>.py` | Policies of one retired checker. Each class has one `CKV_SHIFTER_<n>` identifier. |
| `scripts/tests/checkov_policies/` | Tests. They run the Checkov Terraform runner on synthetic Terraform text. |
| `security-iac` job | Runs the policy tests in the pinned Checkov image. Then it scans both targets with the canonical configuration. |
| `check_checkov_invocation_parity.py` | Requires both scans, both external-check directories, the pinned Checkov action commit, and no skip of a `CKV_SHIFTER_*` policy. It accepts only an allowlist of step inputs and configuration keys, so no path, check, or framework selection can remove Terraform from a scan. |
| `checkov-policies-lint-security` job | Runs Ruff and Bandit on the policy package. The `checkov_policies` quality unit routes it and `security-iac`. |

The `jsonencode` argument stays a structure: a `DictTransformer` subclass returns the argument of `jsonencode` unchanged.
Every other expression keeps its source text, for example `${local.region}`.
A literal `true` stays a Boolean and a variable stays text, so a literal-value rule can tell them apart.

### Sequence

```mermaid
sequenceDiagram
    participant CI as security-iac job
    participant CK as Checkov 3.2.494
    participant SP as SourcePolicy
    participant G as Checkov graph
    participant H as HCL grammar
    CI->>CK: scan target with config and external checks
    CK->>SP: scan_resource_conf(rendered conf)
    SP->>G: find file path of the resource address
    SP->>H: parse source file
    H-->>SP: structured definitions
    SP-->>CK: PASSED, FAILED with reasons, or UNKNOWN
    CK-->>CI: report and exit status
```

UNKNOWN means that the policy does not apply to the resource. Checkov does not report it.

### Failure behavior

- A parser or file error gives FAILED with the error type.
- A missing graph node gives FAILED.
- An import error in a policy module makes Checkov log and skip the module.
  The policy tests load the directory through the same loader and require every identifier, so CI fails.
- A test environment without Checkov fails at import. No test skips.

## Security engineering

### Assets and threats

| Asset | Threat | Control | Verification |
| --- | --- | --- | --- |
| IAM, network, and trust rules of the retired checkers | A Terraform change widens access | One policy for each rule; FAILED blocks the job | Ported positive and negative tests for each rule |
| Policy strength | A skip comment or a `skip-check` entry turns off a policy | The parity checker rejects skips of `CKV_SHIFTER_*` | Parity checker tests |
| Scan coverage | A `skip_path` input, an `env` entry, or a configuration key removes Terraform from a scan | The parity checker accepts only allowlisted step inputs and configuration keys, and requires `framework: [terraform]` | Parity checker tests |
| Scan coverage | A step names another action, so the step does not run Checkov | The parity checker requires the pinned `bridgecrewio/checkov-action` commit on both scan steps | Parity checker tests |
| IAM and GCP policies | An equivalent spelling, `NotAction`, or a `local` alias hides a grant | Shared IAM action semantics and transitive local resolution | Action-semantics and local-alias tests |
| AWS IAM policies | An action is an expression, such as `local.x` or `var.x` | A whole local reference in `Action` or `NotAction` resolves through the module locals. An action that stays an expression counts as `*` | Computed-action tests for each policy family |
| GCP workload IAM | A principal uses a computed workload key or a value outside the module | `CKV_SHIFTER_300` and `302` fail a project grant whose principal does not resolve to a known identity | Unattributed-principal tests |
| IAM policies | A condition key is present but does not bound the grant (`Null`, a wildcard, or another value) | A condition bounds a grant only under a positive operator with literal values. Ownership tags must have the Shifter values. `iam:PassedToService` and `kms:ViaService` must name exact AWS service endpoints | Condition-bound tests |
| Deploy role | An `iam:AttachRolePolicy` grant attaches an unapproved policy, or targets an unapproved role | `CKV_SHIFTER_203` checks each grant: role resources in the approved namespaces, and `iam:PolicyArn` values in the closed allowlist under a positive operator | Attach-allowlist tests |
| GCP runner network | A decoy network or rule satisfies the check while the runner uses another network or ingress | `CKV_SHIFTER_10` requires one custom network that all module network resources attach to, and a runner instance on the module subnet output. `CKV_SHIFTER_11` requires each ingress allow rule to be TCP 22 from only the IAP range to target service accounts. The checks read every file of the module | Runner network tests, with a firewall in a sibling file |
| CI role boundary | A changed condition makes the IAM deny ineffective | `CKV_SHIFTER_207` requires one `StringNotEquals` clause on `iam:PassedToService` with the exact reviewed service set | Boundary condition tests |
| PassRole grants | A grant names an account-wide or other role | `CKV_SHIFTER_201` requires each resource to be in the closed set of approved role namespaces or the NGFW role input | PassRole namespace tests |
| Load Balancer Controller | The controller role gets an action that is not an ELB action | `CKV_SHIFTER_107` compares the full Allow-action set with the reviewed inventory | Controller inventory tests |
| Range SSM grants | An ARN names `range_id` but does not use it as the range segment | `CKV_SHIFTER_50` requires the exact range-bound ARN structure | Range SSM tests |
| GCP workload IAM | A role or custom-role permission set is behind a local or a variable | `CKV_SHIFTER_300` to `306` resolve roles and permissions through locals and `for_each`. A guarded grant with a role or permission set that does not resolve to literals fails | Indirect-role tests |
| Federated build and validate identities | A role or permission is added to a purpose that GitHub workflows can use | `CKV_SHIFTER_417` to `419` hold the role and permission defaults to exact sets, and `CKV_SHIFTER_409` holds their grant sources exact and rejects root overrides. The resolved-plan verifier holds each build and validate grant and custom role to the same sets | Exact-set tests and resolved-plan tests |
| GCP CI identity | A project IAM grant, custom role, or key gives a principal authority outside the purpose identities | `CKV_SHIFTER_409` requires the closed inventory of project IAM grants and custom roles. Each grant names its own purpose identity. The policy rejects authoritative IAM, keys, and IAM above the project. The resolved-plan verifier requires each planned project IAM grant to be in the configured project and to name a purpose identity | Inventory tests and resolved-plan tests |
| Policy loading | A broken module fails to load and Checkov continues | The policy tests require every identifier and run in CI | Registry test |
| Scan coverage | A rule target is outside the scan | Both targets are scanned; a live-tree test requires a result for each identifier | Live-tree test |
| CI runner | Repository Python runs in the scan | The job keeps `contents: read`, no secrets, and the Checkov image runs with `--network none` | Workflow review and actionlint |

Residual risk: the CI scan executes repository Python. The same risk exists for the current compatibility adapter.

### Data flow

```mermaid
flowchart LR
    subgraph Runner[GitHub-hosted runner: contents read]
        SRC[(Terraform source)]
        POL[(Policy modules)]
        CK[Checkov process]
        REP[(Job log and exit status)]
    end
    SRC -- Terraform text --> CK
    POL -- Python checks --> CK
    CK -- results with reasons --> REP
```

The scan uses no credentials, state, plans, or network access to cloud APIs.
The saved-plan verifier is a separate flow in bootstrap and does not change.

## Rule placement

| Retired checker | Policy module | Identifiers |
| --- | --- | --- |
| `check_tf_rds_security` | `shifter_rds_security.py` | `CKV_SHIFTER_1` to `2` |
| `check_tf_gcp_runner_network` | `shifter_gcp_runner_network.py` | `CKV_SHIFTER_10` to `12` |
| `check_tf_iam_ec2_scope` | `shifter_iam_ec2_scope.py` | `CKV_SHIFTER_30` to `33` |
| `check_tf_iam_ssm_range_scope` | `shifter_iam_ssm_range_scope.py` | `CKV_SHIFTER_50` |
| `check_tf_kms_secrets_grant` | `shifter_kms_secrets_grant.py` | `CKV_SHIFTER_60` to `61` |
| `check_tf_iam_elb_scope` | `shifter_iam_elb_scope.py` | `CKV_SHIFTER_100`, `102`, `104`, `106` to `111` |
| `check_tf_iam_role_naming` | `shifter_iam_role_naming.py` | `CKV_SHIFTER_200`, `201`, `203` to `207` |
| `check_tf_gcp_iam_resource_scope` | `shifter_gcp_iam_resource_scope.py` | `CKV_SHIFTER_300` to `312` |
| `check_tf_gcp_wif_trust` | `shifter_gcp_wif_trust.py` | `CKV_SHIFTER_400` to `423` |

Each family keeps unused identifiers in its range for a new rule.
The ranges are 1 to 9, 10 to 19, 30 to 39, 50 to 59, and 60 to 69.
The IAM and GCP ranges are 100 to 149, 200 to 249, 300 to 349, and 400 to 449.

### Retired rules

These rules have no subject after the legacy AWS range module removal. No rule replaces them.

| Rule | Former subject |
| --- | --- |
| `check_tf_sg_cidrs` (`CKV_SHIFTER_20`) | Security group ingress in the legacy range module |
| `check_tf_iam_ssm_scope` (`CKV_SHIFTER_40` to `41`) | The provisioner `ssm_run_command` policy |
| VPN NLB statement shape (`CKV_SHIFTER_101`) | The provisioner `shifter-vpn-*` ELB grants. `CKV_SHIFTER_100` now rejects such a grant. |
| VPN NLB action contract (`CKV_SHIFTER_103`) | The same ELB grants |
| VPN listener tags (`CKV_SHIFTER_105`) | The VPN listener in the legacy range module |
| VPN gateway identity policy (`CKV_SHIFTER_202`) | The provisioner `vpn_gateway_role_management` policy |

`CKV_SHIFTER_207` now requires the CI role permissions boundary to deny `iam:*` on every resource.
The boundary no longer excludes the VPN gateway role namespaces.

### Accepted risk

The provisioner scan reports `CKV2_AWS_57` on the NGFW admin SSH key secret.
The maintainer accepted this risk on 2026-12-17 while #1772 waits on #2645.
An inline skip and an ADR-004-R11 exception record it. The exception expires on 2027-01-16.
