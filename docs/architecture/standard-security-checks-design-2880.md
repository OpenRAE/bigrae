# Standard security checks design (#2880)

This explanation records how standard tools replace three custom ADR guard checks.
The [preflight](standard-security-checks-preflight-2880.md) records the source assessment and tool probes.
The baseline revision is `abd6a5255`.

## Decision

Conftest evaluates the ADR-006-R2 and ADR-006-R3 rules as Rego policy on the rendered chart.
zizmor enforces ADR-037-R1 action pinning on every workflow, composite action, and Dependabot file.
The `k8s-deployment-security-context`, `k8s-network-policy-coverage`, and `workflow-action-sha-pinning` checks are removed.
No custom Python check stays for these rules.

The preflight advised against a new policy language.
This design overrides that advice for these reasons:

- KubeLinter 0.7.2 and Checkov have no rule for positive `runAsGroup`, pod-level seccomp placement, or the exact capability shape.
- No built-in linter rule checks namespace default-deny coverage or the egress proxy exception.
- The OPA documentation names Conftest as the usual tool for configuration files in CI.
- The Conftest `--combine` option is the documented offline method for cross-document rules.
- Kyverno and Gatekeeper document cross-resource rules for a cluster, not for files.

## Components

| Component | Purpose |
| --- | --- |
| `platform/charts/policy/render.rego` | Groups documents by rendered file. Fails a render with no Deployment. |
| `platform/charts/policy/pod_security.rego` | ADR-006-R2 pod and container `securityContext` rules. |
| `platform/charts/policy/network_policy.rego` | ADR-006-R3 default-deny coverage, broad egress, and the proxy exception. |
| `platform/charts/policy/*_test.rego` | Pass and mutation cases for each rule (`conftest verify`). |
| `.github/zizmor.yml` | Requires a full commit SHA for every remote `uses:` reference. |
| `chart-lint-security` CI job | Renders five profiles, then runs `conftest verify` and `conftest test --combine`. |
| `workflow-lint` CI job | Runs actionlint and zizmor with `--pedantic` and `--strict-collection`. |
| `chart-policy` and `zizmor` pre-commit hooks | Run the same commands on local changes. |

Conftest 0.71.1 and zizmor 1.33.1 are pinned.
The Conftest archive digest comes from the release `checksums.txt` file and is pinned in the workflow (ADR-037-R3).

## Rule mapping

| Custom rule | Standard rule |
| --- | --- |
| Pod `seccompProfile.type` is `RuntimeDefault` | Conftest `pod_security.rego` |
| Each container and init container: `allowPrivilegeEscalation: false`, `readOnlyRootFilesystem: true`, not privileged | Conftest `pod_security.rego` |
| `capabilities.drop` is exactly `[ALL]` and `capabilities.add` is absent | Conftest `pod_security.rego` |
| Container `seccompProfile.type`, when set, is `RuntimeDefault` | Conftest `pod_security.rego` |
| Effective `runAsNonRoot` is true; effective `runAsUser` and `runAsGroup` are positive integers | Conftest `pod_security.rego` |
| Malformed `securityContext`, pod spec, and container lists fail | Conftest `pod_security.rego` |
| Each declared or referenced `shifter-` namespace has a default-deny policy for both directions | Conftest `network_policy.rego` |
| No `0.0.0.0/0` or `::/0` egress, except the designated proxy boundary | Conftest `network_policy.rego` |
| No egress rule with a missing or empty `to` list | Conftest `network_policy.rego` |
| Every remote action in a credentialed workflow pins a 40-hex SHA | zizmor `unpinned-uses` with `"*": hash-pin` |
| Docker actions pin an OCI `sha256` digest | zizmor `unpinned-images` (pedantic) |
| An unparseable workflow fails | zizmor `--strict-collection` and actionlint |

Five rules become stronger.
zizmor checks every workflow and composite action, not only credentialed workflows.
Conftest checks the default `values.yaml` profile in addition to the four provider profiles.
The capability rule also rejects an empty `add` list and extra `drop` entries, which the custom check accepted.
The egress rule rejects a missing or empty `to` list, which Kubernetes reads as allow-all.
Each proxy ingress peer must name its client components; the custom check accepted an empty pod selector.

Conftest parses YAML numbers as JSON numbers.
A UID written as `1000.0` therefore passes as the integer `1000`.
The UID stays positive, and the Kubernetes API rejects a fractional value in an `int64` field.

## Data flow

```mermaid
flowchart LR
    V[(Chart and values files)] -->|templates and values| H(helm template)
    H -->|one rendered file per profile| C(conftest test --combine)
    P[(platform/charts/policy Rego)] -->|rules and tests| C
    P -->|test cases| T(conftest verify)
    W[(Workflows, composite actions, dependabot.yml)] -->|YAML| Z(zizmor offline)
    Z -->|findings and exit code| G{CI job result}
    C -->|denials and exit code| G
    T -->|test results| G
    G -->|blocking status| R[PR Gate]
```

Text alternative: Helm renders each profile from repository files.
Conftest checks each render against the repository policy, and `conftest verify` tests that policy.
zizmor reads the workflow files offline.
Each tool exit code sets the result of its blocking CI job, which the PR Gate requires.

All processing runs on a GitHub-hosted runner with `contents: read`.
No step uses cloud credentials, secrets, or a live cluster.
zizmor runs with `--offline`, so no workflow content leaves the runner.

## Threats and controls

| Threat | Control | Verification |
| --- | --- | --- |
| A chart change weakens a pod security field | `pod_security.rego` denies on a missing or wrong value | Mutation tests in `pod_security_test.rego` |
| A new namespace has no default-deny policy | `network_policy.rego` checks each declared or referenced namespace | Mutation tests in `network_policy_test.rego` |
| A wildcard egress rule or proxy peer opens the network boundary | `network_policy.rego` denies an empty `to` list and an unnamed proxy peer | `test_egress_rule_without_destinations_fails`; `weakened_proxies` cases |
| One profile hides a gap in another | Rules group documents by rendered file | `test_profiles_are_evaluated_independently` |
| An empty or failed render passes | Render rule denies a file with no Deployment; Helm and Conftest errors stop the job | `test_render_without_deployment_fails`; `set -euo pipefail` |
| A mutable tag runs remote code | zizmor `unpinned-uses` and `unpinned-images` | Blocking `workflow-lint` job |
| A tampered scanner binary runs | Pinned SHA-256 digest check before extraction | `sha256sum -c` step |
| A policy edit skips its gate | `platform/charts/**` routes to `chart-lint-security`; `.github/zizmor.yml` forces the full matrix | Quality ownership contract |

A residual risk is a defect in Conftest, OPA, or zizmor.
Version pins and the mutation tests limit that risk.

## Workflow findings

The pedantic zizmor run found 149 findings in the existing workflows.
This change fixes each finding in the workflows, so the gate starts green without inline suppressions.
Local `uses:` references keep the `./` form, and `.github/zizmor.yml` disables the `self-repository` audit.
actionlint 1.7.12 validates the inputs, secrets, and outputs of `./` calls, but it rejects the `$/` form (rhysd/actionlint#711).
GitHub loads a `./` reusable workflow from the caller's commit.
Each `./` local action runs from a checkout of the caller's commit, and no earlier step writes files into `.github/actions/`.

## Architecture records

ADR-004-R1 adds zizmor; ADR-004-R5 adds Conftest.
ADR-006-R2, ADR-006-R3, and ADR-037-R1 name their new checks.
The ADR registry maps ADR-006-R2/R3, ADR-037-R1, ADR-042-R5, ADR-044-R4, and ADR-070-R1 to the new check identifiers.

| Reference | Version or section | Application |
| --- | --- | --- |
| [OPA in CI/CD](https://www.openpolicyagent.org/docs/cicd) | Current | Conftest for configuration files |
| [Conftest options](https://www.conftest.dev/options/) | `--combine`, `verify` | Cross-document input and policy tests |
| [Kubernetes Pod Security Standards](https://kubernetes.io/docs/concepts/security/pod-security-standards/) | Restricted profile | Baseline that ADR-006-R2 extends |
| [zizmor audits](https://docs.zizmor.sh/audits/) | 1.33.1 | Pinning and workflow audits |
| [actionlint issue #711](https://github.com/rhysd/actionlint/issues/711) | Open | Reason to keep `./` references |
