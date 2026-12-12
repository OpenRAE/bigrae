# Installation Config

`bigrae.yaml` is the root installation config. It selects one backend bundle
and provides deployment-level settings. For local runs it lives at the
repository root. A GCP deployment that runs without GitHub keeps it in its
deployment input bundle (see the
[GitHub-less GCP deployment guide](../handbook/gcp-github-less-deployment.md)).

The authoritative parser is `shifter/installation`.

## Validate

Run from the repository root:

```bash
uv run --project shifter/installation bigrae-config validate bigrae.yaml
```

The command exits `0` when the file is valid. It exits `1` and prints all
detected issues when validation fails.

## Doctor

`validate` checks only the shape of `bigrae.yaml`. To validate the selected
backend before applying infrastructure (required tools, secret references,
generated env, owned repository paths, and the backend bundle's credential-free
validation checks, plus opt-in read-only health probes), run `doctor`:

```bash
uv run --project shifter/installation bigrae-config doctor bigrae.yaml
```

Every check is labelled local-only, cloud-read-only, or deployment-mutating, and
`doctor` is non-mutating by default. See [Setup](setup.md) for the full setup and
validation flow.

## Start From An Example

Scaffold a starting `bigrae.yaml` for a backend, or copy an example directly:

```bash
# Scaffold ./bigrae.yaml from the checked example (omit --backend to list backends).
uv run --project shifter/installation bigrae-config init --backend gcp
# Or copy the example directly:
cp shifter/installation/examples/gcp.yaml bigrae.yaml
```

Run `validate` and `doctor` after you edit the generated GCP configuration.

## Supported Backends

| Backend | Profiles | Required secrets |
| --- | --- | --- |
| `aws` | `prod`, `dev` | `django_secret_key`, `db_password` |
| `gcp` | `prod`, `dev` | `django_secret_key` |

The experimental `onprem/dedicated` contract has no runtime capabilities or qualified deployment support.
See the [dedicated contract reference](onprem-installation-contract.md) and [validation guide](../../how-to/validate-onprem-contract.md).

`validate` checks `settings` against the selected backend. GCP settings reject unknown keys. Range egress, warm pool, and Mission Control lease blocks each use their own schema.

The GCP deployment settings are closed blocks too. Before #2571, GitHub
variables and secrets held most of these inputs.

| Block | Holds |
| --- | --- |
| `range_cells` | `backend` (`gce` or `gdc`), `zone`, `zones`, `project_id`, `host_identity_pool_size`, `private_google_access`, `image_key_profiles`, and `worker_vcpu`. A GCE range needs `zone`. `worker_vcpu` (default 8) is the vCPU draw of one disposable worker. |
| `participant_openvpn` | The participant OpenVPN opt-in (`enabled`). It deploys the shared participant OpenVPN pool. The default is `false`. |
| `ctf_content_bucket` | The optional private CTF content bucket name, when the app secret carries CTF content references |
| `operator_bootstrap` | The first operator and the first administrator (`enabled`, `admin_email`, `admin_password_secret_ref`), and the staff and superuser email lists. `gcp-deploy` requires this block. `enabled` defaults to `true` and then requires `admin_email`. `admin_password_secret_ref` defaults to the secret that `gcp-install` creates. |
| `openfga` | Optional override block. The deploy always configures OpenFGA. Leave unset for generated credentials and the release model. For overrides, set all three `*_secret_ref` values; `store_id` and `model_id` are optional. |
| `cloud_sql_iam_auth` | Native SQL login. It defaults to `true`, which the current source requires. |
| `post_deploy_smoke` | The portal account that owns the smoke range (`user_email`). The smoke creates the account when it does not exist. An empty value skips the smoke. |
| `release_trust` | The immutable numeric repository and owner IDs of the repository that publishes and signs releases (`github_repository_id`, `github_owner_id`) |
| `deployment_tier` | `production` (the default) or `test`. Only a test deployment accepts `gcp-deploy --allow-unreleased-tooling` (#2689) |

`operator_bootstrap.admin_password_secret_ref` is a versionless Secret Manager
reference (`projects/<project>/secrets/<id>`), never the password.

## Fields

| Key | Required | Notes |
| --- | --- | --- |
| `version` | no | Defaults to `1`. Only `1` is accepted. |
| `backend` | yes | `aws` and `gcp` are executable bundles. `onprem` recognizes an experimental contract only. |
| `deployment.name` | yes | Lowercase letters, digits, and internal hyphens. Length: 1-40 characters. |
| `deployment.domain` | yes | Lowercase DNS hostname with at least two labels. IP literals, schemes, trailing dots, and bare hostnames are rejected. |
| `deployment.profile` | no | Defaults to `prod`. Must be supported by the selected backend. |
| `secrets` | no | Mapping of logical secret name to a reference. Values must be references, not secret values. |
| `settings` | no | Backend-specific mapping, validated against the selected backend's settings schema. |

Secret names must match `^[a-z][a-z0-9_]*$`.

The literal secret reference `prompt` is valid for every required secret. It
records that the value must be supplied during deployment.

## Validation Rules

Validation rejects:

- missing config files
- invalid YAML
- duplicate YAML mapping keys
- YAML merge keys (`<<`)
- non-mapping top-level YAML
- unknown top-level fields
- unknown `deployment` fields
- missing required fields
- unknown backend names
- unsupported profile/backend combinations
- malformed deployment names or domains
- malformed secret names or references
- missing required backend secrets
- secret names not used by the selected backend

Validation messages identify paths and do not echo rejected input values.

## Secret Handling

`bigrae.yaml` stores secret references only.

Do not put passwords, tokens, private keys, or service-account JSON in
`bigrae.yaml`.

Secret references are checked for recognizable raw secret material, including
PEM blocks, multi-line values, and implausibly long values. Short raw values can
look like references, so `gitleaks` is still required.
