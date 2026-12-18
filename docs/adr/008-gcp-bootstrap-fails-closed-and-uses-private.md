# ADR-008: GCP bootstrap fails closed and uses private operator access

## Status

Accepted.

## Scope

`gcp`

## Decision

Internet-facing GCP Shifter deployments must start in the secure posture:
production Django DEBUG disabled independently of edge certificate readiness,
managed TLS, a real public hostname, authorized admin CIDRs for the public GKE
control-plane endpoint, explicit least-privilege VPC firewall policy for
platform/range networks, Cloud Armor on public backends, secure session/CSRF
cookies, and IAP-based access to private GDC operator hosts.

## Rules

### ADR-008-R1

Bootstrap and runtime renderers must reject insecure GCP inputs instead of
falling back to public debug or dev-login behavior.

### ADR-008-R2

GDC operator hosts must be private-only and reached through IAP rather than
public SSH.

### ADR-008-R3

Production DJANGO_DEBUG and secure session/CSRF cookie settings must not be
derived from managed TLS certificate readiness, DNS convergence, or identity
secret availability.

### ADR-008-R4

GCP platform and range VPC reachability must be explicit, least-privilege
Terraform policy: range ingress defaults closed, platform-to-range access is
limited to documented provisioner/participant paths, and SSH/RDP are never
opened from world or broad external CIDRs. Platform, runner, and image-build VPC
egress defaults closed: a lowest-precedence deny replaces the implied allow-all
egress rule, and explicit allow rules name each destination class and port
(#2563).

### ADR-008-R5

Terraform-owned GCP GCS buckets (portal/gcs, cicd-oidc-identity,
image-export-storage and raes-package-storage) use a bucket default
customer-managed key from the gcs-cmek module: one key ring for each owner and
location, one 90-day rotating key for each bucket role, prevent_destroy, and a
grant to the bucket project's Storage service agent before the bucket uses the
key. Foundation keys never depend on platform keys. gcp-destroy removes the
exact platform key ring and key addresses from state, and gcp-deploy adopts them
again. The deploy and destroy identities hold custom KMS roles that can not
destroy, disable or delete keys or key versions. gcp-deploy, gcp-foundation and
gcp-cmek-migrate rewrite each live object that does not use the bucket key, with
a generation precondition, and report noncurrent, soft-deleted, retention-locked
and wildcard-named objects as residuals. Native registered-project Terraform
state retains its existing per-lease customer-supplied encryption: only the
exact raes/project-state/\<32 lowercase hexadecimal lease
digits>/default.tfstate path with authoritative GCS AES256 metadata and a
canonical 32-byte Base64 SHA-256 key hash qualifies. These objects remain
unchanged and are counted separately; a path alone or malformed encryption
metadata never passes. Issue #2787 records this state-key contract. The
bootstrap-owned Terraform state bucket keeps its pre-init ownership and
Google-managed encryption. Issue #2564 supersedes the #962 decision; see
docs/architecture/gcp-gcs-cmek-design-2564.md.

### ADR-008-R6

GCP Memorystore for the platform control-plane cache must run with auth_enabled =
true and transit_encryption_mode = SERVER_AUTHENTICATION. The AUTH token and the
Memorystore server CA both flow through Secret Manager and are hydrated by the
runtime entrypoint exactly like the DB and app secrets; neither value may appear
in ConfigMaps, generated env files, or process argv. Django Channels consumes
the cache via a TLS (rediss://) channels_redis dict-form host carrying
ssl_cert_reqs=required and ssl_ca_data set to the Memorystore CA. STANDARD_HA is
the default production tier (high-availability posture); auth/TLS posture is
independent of tier and is always-on at the module level.

### ADR-008-R7

Ordinary GCP application workload identity defaults (portal, workers, CTF
scheduler, and provisioner) must not receive project-level Secret Manager
payload/admin, Cloud Storage object-admin, or service-account IAM-admin
(`iam.serviceAccounts.create`/`delete`/`setIamPolicy`) roles, whether predefined
or via an equivalent project-level custom role. Static runtime access is bound
on each named secret or bucket from the resource-owning module's outputs
(portal/secrets `runtime_secret_ids`, portal/gcs `assets_bucket_name`), driven
by a single canonical workload/resource matrix in
`platform/terraform/gcp/modules/portal/iam/main.tf`. Before S7, dynamic
provisioner-created secret lifecycle is isolated in one dedicated range-secret
project per Shifter deployment, never a project per range/workspace/user and
never a project shared by unrelated deployments. S7 (#2320, ADR-066) also
supports an explicit single-project topology; a separate deployment-owned
project remains supported and contains only ephemeral dynamic secrets. A
creation broker is not selected. The provisioner receives an unconditioned
create-only custom role on that parent because Google authorizes
`secretmanager.secrets.create` before the new resource exists. That grant can
create an arbitrary empty Secret resource inside the explicitly selected project
and is bounded by monitoring, quota, and bootstrap/operator cleanup; it must not
permit creation in any unrelated project. In S7 single-project deployments this
is deliberately parent-scoped creation, not prefix restriction or a separate
incident/quota boundary; payload and existing-secret lifecycle grants remain
narrow. Every existing-secret lifecycle permission is limited by the closed
Secret Manager-only role and the fully qualified canonical
`shifter-{environment}-dynamic-` resource prefix. Secret and SecretVersion calls
use the same name boundary without a resource.type predicate; live GKE
qualification for #1583 rejected the additional type predicate despite correct
audit resource attributes. Participant suffix checks extract the secret ID from
the version resource name before matching, including numbered and latest
versions. The portal's read-only permission is narrower: it is conditioned on a
finite, centrally classified set of canonical participant-access name classes,
excludes Vertex keys, VPN issuer/server and non-published bootstrap/directory
material, and does not admit future families by default; the migration-only
legacy condition composes each known legacy prefix with only its published
credential shapes, explicitly excludes the
`shifter-range-{range}-raes-domain-...` namespace through supported
`resource.name.extract(...)` classification, never uses a broad suffix list, and
must remain at or below Google IAM's hard limit of 12 logical operators per
binding. Participant-controlled range hosts retain only per-secret access.
Static runtime/operator secrets remain in their owning project with named
bindings. The single `dynamic_secret_project_id` operator/Terraform/runtime seam
remains explicit and omission fails closed. Before S7 equality with the platform
project is migration-only; S7 supersedes that mandatory separation and supports
deliberate persistent equality with the same named/prefix-conditioned access
boundaries; canonical naming also requires a non-empty lowercase single-hyphen
`ENVIRONMENT` namespace and has no implicit `dev` fallback. Platform, Vertex
API, shared-key source, compute-host, and dynamic-secret project IDs must not be
conflated. Read-before-create reconciliation probes every exact legacy/canonical
container after a missing latest version and waits boundedly on an existing
empty container, so migration cannot mint a competing canonical credential.
Repo-native Terraform guards parse and enforce the exact IAM-condition local
inputs and compositions; static effective-permission tests and live API probes
under the real workload identities must cover direct, binding/policy, local-map,
IAM-condition, cross-project, equivalent custom-role, positive, and negative
shapes; parent-scoped create inside the dedicated project must not be
misreported as prefix-restricted. The Checkov policies CKV_SHIFTER_300 to
CKV_SHIFTER_312 in `scripts/checkov_policies/shifter_gcp_iam_resource_scope.py`
implement the check. The blocking `security-iac` job in
`.github/workflows/_quality.yml` runs them. The job also runs their tests and
the effective-permission oracle. These are in
`scripts/tests/checkov_policies/test_gcp_iam_resource_scope.py`. The implementation removes the former portal
`roles/secretmanager.secretAccessor` and provisioner `roles/secretmanager.admin`
platform-project residuals; the guard admits only the named migration and
dedicated-project bindings and has no permanent residual exemption. The
provisioner holds no project-level `iam.serviceAccounts.setIamPolicy` custom
role and creates no service accounts: participant OpenVPN terminates on the
shared pool (ADR-039-R10, #2480), whose one Terraform-managed identity reads
only its own server and release secrets, and the provisioner only reads the
issuer secret. Preconfigured GCE range hosts follow the bounded-identity rule
through a no-role `sh-range-host-<slot>` pool selected by the range's existing
allocation index; Terraform grants the provisioner `serviceAccountUser` only on
each specific member, and `GCP_RANGE_HOST_IDENTITY_POOL_SIZE` must match the
Terraform `range_host_identity_pool_size`. This removes all runtime
service-account administration from the provisioner with no cross-project or
org-policy dependency (single isolated tenant), so the guard also fails a
project-level service-account IAM-admin custom role attached to a workload
identity. Separately and deliberately assigned project-admin operator authority
is supported under ADR-066/#2320, including a second explicit full-application
grant to the same service; ordinary workload defaults do not inherit it. Protect
credential use, impersonation and identity attachment rather than silently
removing chosen powers. S7 reconciles the Terraform guard through
positive/negative tests for both project topologies. Native SQL bindings require
the exact installation instance, normalized attached GSA logins and only
connector/login roles; the directory role contains only firebaseauth.users.get
and is attached only to the portal, workers, CTF scheduler and provisioner
launcher, which recheck session credentials (#2313). The guard rejects widening
any of these bindings. Recorded by the architecture preflights for #1517, #1586, #1896, #2083,
and #2320.

### ADR-008-R8

The GCP-native self-hosted GitHub Actions runner (issue #1546) must be in a
dedicated custom-mode VPC, never in the project default network. The instance
must be private-only, with no external IP. SSH ingress must come only from the
Google IAP relay range (35.235.240.0/20) and must target the runner service
account. Cloud NAT supplies egress. This rule mirrors the AWS ADR-004-R20
default-VPC guard for GCP, so that the runner cannot go on a shared or default
network without notice.

The built-in Checkov policies do not assert the runner-specific network
invariants. The Shifter Checkov policies CKV_SHIFTER_10 to CKV_SHIFTER_12 in
`scripts/checkov_policies/shifter_gcp_runner_network.py` enforce them: the
dedicated custom VPC, IAP-scoped SSH, and no runner firewall ingress from
`0.0.0.0/0`. The blocking `security-iac` job in `.github/workflows/_quality.yml`
runs them. The built-in Checkov policies cover the external-IP and
world-open-SSH invariants. The architecture preflight for #1546 records this
rule.

### ADR-008-R9

A service account attached to a participant-controllable GCE guest or range host
must not have project-wide Cloud Storage access. OAuth cloud-platform scope and
container metadata blocking are not authorization boundaries for a root-on-host
attacker. Exact host bootstrap artifacts use the existing provisioner
signed-delivery boundary; Terraform guards and effective-permission tests reject
project storage grants for attachable range-host identities. Recorded by the
architecture preflight for #1644.

### ADR-008-R10

Ephemeral GCP provisioner Jobs must authenticate to PostgreSQL as the dedicated
provisioner_runtime login, inheriting only the reviewed provisioner_lambda
capability role. The credential bundle is a named Secret Manager resource
readable only by the provisioner-launcher workload identity; portal runtime
credentials must not be projected into provisioner Jobs. The launcher must fail
closed when the dedicated bundle is missing, and admission must bind the Job's
DB_USER to the generated PROVISIONER_DB_USER runtime parameter.

### ADR-008-R11

Cloud Armor SQLi and XSS inspection remains enabled for the public edge. The
authenticated tenant-pack upload endpoint may bypass preconfigured raw-body
inspection only for POST requests to the exact UUID-scoped packs route with a
multipart/form-data content type, because Cloud Armor treats multipart archives
as an undecoded byte string and valid archives can match attack signatures.
Authentication, CSRF, upload-size, and archive-schema validation remain enforced
by the application; every other method, path, and content type remains
WAF-inspected.

## Enforcement

- agent-policy
- pre-commit
- ci

## Evidence

- `scripts/bootstrap/deploy.py`
- `scripts/gcp/render_runtime_env.py`
- `platform/terraform/gcp/modules/platform-core/main.tf`
- `platform/terraform/gcp/modules/portal/cloud-sql/main.tf`
- `platform/terraform/gcp/modules/portal/iam/main.tf`
- `platform/charts/shifter/templates/validatingadmissionpolicy-provisioner-jobs.yaml`
- `platform/terraform/gcp/modules/platform-core/variables.tf`
- `platform/charts/shifter/templates/portal-backendconfig.yaml`
- `platform/charts/shifter/templates/guacamole-backendconfig.yaml`
- `platform/terraform/gcp/README.md`
- `docs/architecture/github-less-gcp-deployment-design-2571.md`
- `docs/technical/platform_infrastructure/networking.md`
- `shifter/shifter_platform/config/settings.py`
- `shifter/shifter_platform/entrypoint.sh`
- [GKE Control-Plane Access Preflight](https://github.com/OpenRAE/bigrae/blob/a1dbd59ec1b869200779bd822184cb1dcce4ede5/docs/_deprecated/architecture/gke-control-plane-access-preflight.md)
- [GCP VPC Firewall Preflight](https://github.com/OpenRAE/bigrae/blob/a1dbd59ec1b869200779bd822184cb1dcce4ede5/docs/_deprecated/architecture/gcp-vpc-firewall-preflight.md)
- [GCP Cloud SQL Deletion Protection Preflight](https://github.com/OpenRAE/bigrae/blob/a1dbd59ec1b869200779bd822184cb1dcce4ede5/docs/_deprecated/architecture/gcp-cloud-sql-deletion-protection-preflight.md)
- [GCP workload resource IAM preflight](https://github.com/OpenRAE/bigrae/blob/a1dbd59ec1b869200779bd822184cb1dcce4ede5/docs/_deprecated/architecture/gcp-workload-resource-iam-preflight-1517.md)
- [GCP range-secret project boundary preflight (#1586)](https://github.com/OpenRAE/bigrae/blob/a1dbd59ec1b869200779bd822184cb1dcce4ede5/docs/_deprecated/architecture/gcp-range-secret-project-boundary-preflight-1586.md)
- [GCP native identity and operator authority preflight (#2320)](https://github.com/OpenRAE/bigrae/blob/a1dbd59ec1b869200779bd822184cb1dcce4ede5/docs/_deprecated/architecture/gcp-native-identity-authority-preflight-2320.md)
- [GCP range-host artifact delivery preflight](https://github.com/OpenRAE/bigrae/blob/a1dbd59ec1b869200779bd822184cb1dcce4ede5/docs/_deprecated/architecture/gcp-range-host-artifact-delivery-preflight-1644.md)
- `scripts/checkov_policies/shifter_gcp_iam_resource_scope.py`
- [GCP GCS CMEK Preflight](https://github.com/OpenRAE/bigrae/blob/a1dbd59ec1b869200779bd822184cb1dcce4ede5/docs/_deprecated/architecture/gcp-gcs-cmek-preflight.md)
- `docs/architecture/gcp-gcs-cmek-design-2564.md`
- `platform/terraform/gcp/modules/gcs-cmek/main.tf`
- `scripts/bootstrap/gcp_storage_cmek.py`
- [GCP Redis AUTH/TLS Preflight](https://github.com/OpenRAE/bigrae/blob/a1dbd59ec1b869200779bd822184cb1dcce4ede5/docs/_deprecated/architecture/gcp-redis-auth-tls-preflight.md)
- `scripts/checkov_policies/shifter_gcp_runner_network.py`
- `platform/terraform/gcp/modules/github-runner-network/main.tf`
- `platform/terraform/gcp/global/github-runner/main.tf`
- [GCP-Native GitHub Runner Preflight (#1546)](https://github.com/OpenRAE/bigrae/blob/a1dbd59ec1b869200779bd822184cb1dcce4ede5/docs/_deprecated/architecture/gcp-native-github-runner-preflight-1546.md)
