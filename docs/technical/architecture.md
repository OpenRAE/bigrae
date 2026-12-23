# Current-state architecture handbook

BigRAE runs authorized cyber-range exercises through one application control
plane and separately isolated guest workloads. Start here for the current
architecture; subsystem guides provide detail.

The [supported interface reference](../reference/interfaces.md) maps native routes, SDK exports, commands, and schemas to their maintained sources.
Its documentation correction preserves the runtime boundaries described here.

**Owner:** [Brad Edwards](https://github.com/Brad-Edwards), assigned through
[CODEOWNERS](https://github.com/Brad-Edwards/bigrae/blob/dev/.github/CODEOWNERS).

**Source review:** 2026-12-14 at `a6302ce32931e35034fbda1b12976c8cecfaf819`.
This explanation describes source boundaries, not live deployment qualification.
The 2026-11-04 review covered native provider account lookup (#2771) and registered-project IAM requests (#2773), after one-command GCP installation (#2679).

Portal and deployer images install dependencies during the build and remove
`pip` and its vendored libraries from the runtime image. The shared deployment
preflight owns tool checks, including the Git exemption for a sealed release
with an embedded source revision; required security tools remain mandatory.
The [OpenFGA operations guide](../ops/openfga.md) describes staged replacement
of retained TLS certificates through the existing provider secret bundles.
Clients receive both CA certificates before server rotation; authentication
keys and policy records remain unchanged.
Strict live-server verification and client migration precede removal of the
old CA and the next authorization-model publication.
GCP rollout restarts and readiness checks consume the same closed release
Deployment inventory, including background workers.

BigRAE is the current product name. Public BigRAE config, SDK, client and plugin
names converge on their existing validation and execution owners; legacy names
remain compatible. Conflicting old/new configuration fails before use. The
[identifier ledger](https://github.com/OpenRAE/bigrae/blob/dev/docs/architecture/bigrae-rename-inventory.md) distinguishes
branding from persisted, wire and infrastructure identity, and the
[cutover procedure](../how-to/bigrae-rename-cutover.md) verifies GitHub repository
configuration and future-deployment templates.

Existing deployments require their own verified trust and workload migration.
Plugin jobs
remain isolated and receive one Secret-backed invocation input under either
exact supported name.

The source preparation does not change deployed resource
names, authorization, internal imports, historical provenance or metric identity.
The [identity and lifecycle contracts](shifter_platform/identity-lifecycle-contracts.md)
define the DFDs, state transitions, failure recovery and lock order.
The S8 proposal records integration corrections and verification limits.

The [dedicated on-premises design](../architecture/on-prem-deployment-design-3083.md) defines a third deployment target under ADR-075.
The maintainer accepted the full stack; implementation follows the delivery plan.
It does not change current AWS/GCP support or qualify the retained GDC validation path.

P01 now recognizes the experimental `onprem/dedicated` installation contract.
The [contract reference](dev/onprem-installation-contract.md) covers closed inventory, secret references, and exact release pins.
Runtime resolvers, cloud factories, and secret hydration reject this contract-only selection.
Local validation grants no runtime capabilities or qualified support.

## System context and trust boundaries

The diagram shows browser, identity, control-plane, worker, guest, and access boundaries.
Browsers request authorized actions through the application.
Workers dispatch immutable operations; guests remain untrusted.
Remote-access services reach only authorized targets.


```mermaid
flowchart LR
    Human[Operator or participant browser] -->|HTTPS session and CSRF| App[BigRAE application]
    Client[External API client] -->|HTTPS authenticated API| App
    IdP[Identity provider] -->|Verified identity| App
    App -->|Authorized domain services| Workers[Application workers]
    Workers -->|Immutable operation and workload identity| Job[Provisioner Job]
    Job -->|Scoped cloud API and guest management| Guest[Untrusted range guests]
    Job -->|Closed generation-bound results and safe host observations| Workers
    Human -->|Authorized terminal or VPN session| Access[Guacamole or access gateway]
    Access -->|Bound target and allowed channels| Guest
    Guest -->|Configured scenario telemetry| Telemetry[Operator selected integrations]
```

The browser and external clients request effects; they never own lifecycle
truth. Authentication, current credential permissions, application policy,
resource ownership and tenant ancestry are separate checks. Provider identity
claims and UI selections cannot establish a resource's owner or tenant.
Cloud IAM grants workload/provider authority, independently of application roles.

`management` owns human/service identity; `workspaces` owns customer ancestry
and membership. CMS owns content and desired lifecycle; Engine owns realized
resources and operation state. CTF adds event and participant authority through
CMS services.

The shared principal directory binds management-owned callbacks during startup.
It validates all incoming callbacks before assignment and rejects conflicting
registrations. Repeated registration of the same callbacks is safe. Omitting an
optional callback preserves its earlier binding.

Portal secret rotation policy is shared between the installer and platform
through `shared/contracts/secret_rotation`, with revisioned runtime overrides
and symmetric provider adapters in `shared/cloud/aws/secret_rotation.py` and
`shared/cloud/gcp/secret_rotation.py` (#3032, #3066). Field encryption uses a
`MultiFernet` key ring (`FIELD_ENCRYPTION_KEY_FALLBACKS`) with bounded-batch
re-encryption in `cms/services/field_encryption_rotation.py`.
See [secrets rotation strategy](../architecture/secrets-rotation-strategy.md).

Event membership, organization/workspace membership, range
ownership, application administration and cloud administration remain distinct.

After provider login, the shared invitation handoff calls the workspace policy
acceptor. Staging and login use the same typed invitation claim.
Workspaces checks the recipient's verified identity and the inviter's
current authority. It then commits the membership and invitation consumption in
one transaction. If the recipient already has membership, the invitation is
still consumed.

The policy administration routes issue invitations. A resend requires the
original inviter to retain authority. Workspace membership removal revokes
matching invitations and prevents the removed principal from using earlier
invitations.
See [workspace member invitations](shifter_platform/workspace-member-invitations.md).

Disposable trial workers reuse Engine's native lifecycle and capacity ledger.
A trial archive carries a LilRAE trial record or a partial RAES run record under the SDK's `TrialSeal`.
SDK 0.4.0 also defines assigned-trial contracts (`trial.assigned`), which dispatch does not use.
BigRAE, not the worker, records the cleanup of each trial.

Only the provisioner reads host-management keys and runs the fixed bounded SSH probe.
The shared result/member parsers validate the closed observation shape.
Engine validates credential-free host observations against the accepted
operation, generation, membership, apparatus profile and freshness.

Numeric VM
identity comes from authenticated provider readback. PostgreSQL prevents reuse of
VM, machine or Docker identity.

The portal's participant-secret grant stays
unchanged; no additional identity or Job type is needed. The
[worker guide](shifter_platform/disposable-workers.md) describes holds, exact
cleanup and the migration that retires the old management-reference projection.

[ADR-066](../adr/066-account-principal-resource-scope.md) defines Accounts,
independent Principals and explicit ResourceScope. Issue #2321 implements S8 as
one coordinated hard cut. Referenced credentials and the pinned OpenFGA model become mandatory.
Owning-domain service facades convert retained SQL state.
Runtime admission stays closed until the cutover journal reaches its verified terminal state. There is no legacy authorization fallback or mixed runtime mode.

Communication target discovery asks OpenFGA ListObjects for the caller's permitted events before it orders candidates (#3076).
The provider accepts only a provably complete list, as the [OpenFGA operations guide](../ops/openfga.md) describes.
Its ListObjects client uses the server ListObjects deadline as its request timeout.

The one-time converter preserves stable resource identifiers and stops on ambiguous ownership or provider facts.
It verifies relationship readback and bootstraps one exact provider-bound administrator.
It invalidates pre-cutover sessions and API tokens before activation.

On an empty database, a preparation
step before the plan creates that administrator's user, principal, and provider
binding from the bootstrap facts (#2671). It creates nothing when any user
already exists. Human login resolves that exact native provider binding before
legacy profile fields, so the first administrator keeps its original account,
principal and grants (#2771).
Account and principal lifecycle checks still apply.

Repository and clean/legacy fixture evidence alone does not establish live-cloud
acceptance.
[Content/range authority](shifter_platform/content-range-authority.md) and
[account administration](shifter_platform/account-administration.md) explain the
implemented slices. ADR-054's dedicated-customer model is superseded by ADR-066;
it is not the current target for all installations.

`/admin/` serves only the read-only `PolicyAdminSite`. It admits a human browser
session that holds `installation.inspect_operations` on the installation. Engine and CTF
supply their operator inspection registrations through their service facades.
No module registers on Django's default admin site.

Workspaces persists each new hierarchy parent edge before policy publication.
Its bounded recovery command resumes the recorded intent without rebuilding
objects.
Range workspace administration checks access to the source before it evaluates
the destination. A source that the caller cannot access returns the same
response as a missing source.
Principal range moves record the new SQL ancestry and the OpenFGA publication
in one transaction. A retry confirms the OpenFGA parent after SQL commits.

Integration discovery uses exact organization or installation actions
and credential ceilings, independently of parent account-read permission.

CTF keeps new events
unavailable until their recorded content initialization commits; recovery
revalidates the original credential and pinned content before completing it.
Permanent event deletion commits native cleanup for each retained range before
removing its aggregate records.

Failed cleanup admission preserves those records.

Participant recovery also submits failed old ranges to authorized native cleanup
(#2783). A failed status does not prove that resources or project reservations
are absent. Verified native cleanup controls reservation release.
Owner-handoff recovery can read back its exact admitted revoke after the source loses administrative authority.
It requires the original live credential and does not replay a provider write.

CMS validates the complete event owner/action/target tuple before reserving a
launch; non-event sources reject those fields. Engine separates current policy
admission from local credential, ancestry and generation checks. Prepared first
dispatch and replay lock ancestry before the native range, then recheck exact
membership, custody and the retained creation receipt under the final locks.
The domain authority boundaries remain stable.
Focused modules own policy reads, durable receipts, locked projections, and cleanup.
See the lifecycle contracts for their
module responsibilities and recovery invariants.

Private content images follow the same native policy boundary. Staff collection
access requires exact challenge-management permission; participant access also
requires current eligible participation and visible content. Provider failure
cannot become a membership fallback, and normal HTTP caches must not retain
protected image responses after permission changes.

The shared cloud adapters in `shared.contracts.cloud` implement event-bus, secrets, and object-storage operations without Django imports.
Caller factories in the platform and provisioner pass resolved configuration, capability checks, and `AWS_ACCOUNT_ID` bucket-owner bindings into those adapters.
The provisioner's `cloud/` package retains provisioner-only ports (`ConfigStore`, `DBAuth`, `NetworkInventory`) and validated provider selection.
Credential domain code supplies exact names, ownership metadata, migration locations, and value factories.
It retains guest installation and rotation ordering.

Portal application code imports no cloud SDK; only `shared.cloud` and `shared.contracts.cloud` import one.
An Import Linter contract in `.importlinter` enforces this boundary (ADR-005-R4).
The [cloud adapter reference](dev/cloud-adapters.md) defines the shared and caller-specific operations.

## Deployables and cloud boundaries

| Process or workload | Owner and responsibility |
| --- | --- |
| Django ASGI web and React SPA | `config` composes HTTP/WebSocket routes; domain APIs and Mission Control serve the application from one origin |
| Domain workers | CMS, Engine and Mission Control consume cloud subscriptions and update their own projections |
| Schedulers and reconcilers | CTF scheduling, leases, launch delivery, result application and event-outbox delivery run as separate worker commands. The CTF communication worker delivers ledger messages to participants and to event organizers (ADR-065-R4) |
| Provisioner Jobs | Independently packaged `shifter/engine/provisioner`; exact image, service account and namespace binding; provider effects and guest readback |
| Plugin/preparation Jobs | Explicitly installed, isolated executable images; separate administrator grants and pinned worker/verifier identities |
| Guacamole and guacd | Remote-access services. BigRAE authorizes each target and session. Guacamole has separate database credentials. It reads them from read-only Secret files (#2565). It reads its JSON authentication key in the same way. guacd uses a bounded writable home for FreeRDP and a read-only root filesystem. The Guacamole web application runs one replica. It keeps each session token in the memory of the replica that issued it (#2518). guacd scales out for capacity. |
| Optional access services | Deployment-selected VPN and other integrations have their own identities and support conditions |
| Content egress proxy | Credential-less CONNECT proxy; the only platform pod with public HTTPS egress. The CTF scheduler copies organizer images and the portal sends CTF webhooks through it |

The canonical control-plane package is the shared Helm chart, hosted on GKE for
GCP or EKS for AWS. Provisioner Jobs use the selected cluster; CI runner placement
is a separate concern. Retired ECS/EC2 portal files and operator tools do not define the current AWS package.

The AWS bundle owns the Terraform modules and the four parameterized roots under
`platform/terraform/environments/aws`. Vendor connector templates are not part
of the package. An AWS deployment runs from a published release through
`deploy.py aws-deploy` (ADR-073). The command reads the deployment input bundle
from the deployment config bucket or a local directory.

GCP uses one Terraform execution root with separate environment values and state metadata.

See [deployment configuration](../dev/deployment-configuration.md) for selection and recovery.
A GCP deployment runs from a published release with no GitHub Actions deploy-to-tenant workflow (#2672).
Operators use the `deploy.py gcp-deploy` command, which reads the deployment input bundle from the
deployment config bucket or a local directory.

Secret values stay in Secret
Manager (ADR-070, [GitHub-less GCP deployment guide](handbook/gcp-github-less-deployment.md)).

A release also names one signed guest image for each published range role.
A developer builds and validates those images in a build project that they
supply.

Each release takes the newest verified publication of each role, and
the deploy imports the release guests after it verifies them
([GCP guest images](https://github.com/OpenRAE/bigrae/blob/dev/docs/architecture/gcp-guest-images.md), #2668). Keep platform hosting separate from the range guest backend.

Each Terraform-owned GCS bucket
uses a customer-managed key in its location, and the owner command rewrites the
live objects with that key (ADR-008-R5, [GCS CMEK](https://github.com/OpenRAE/bigrae/blob/dev/docs/architecture/gcp-gcs-cmek-design-2564.md)).
`gcp-destroy` keeps the Artifact Registry, platform bucket, and Pub/Sub key rings
and keys, which GCP cannot delete. A later install adopts them with import blocks.

The range network peers with the platform network after the Service Networking connection.
GCP runs one peering operation for each network at a time (#2643). `deploy.py gcp-install` installs a tenant from a
release and one bundle with no checkout (#2679). The release manifest pins the
base range images and carries the OpenFGA authorization model.

The first deploy
generates the OpenFGA credentials, publishes the model, and creates the first
administrator from the configured operator account. A tenant platform creates no
image-build infrastructure; only maintainer build environments opt in.

After each rollout, the deploy checks the image of every running platform
container (#2698).

Release containers must run the release images. The OpenFGA
servers and the Cloud SQL proxy sidecars must run the images that the release
chart pins.

| Boundary | GCP | AWS |
| --- | --- | --- |
| Control-plane compute | GKE | EKS |
| Participant guest compute | GCE range cells | EC2 ranges |
| Durable database | Cloud SQL PostgreSQL | RDS PostgreSQL |
| Cache and channels | Memorystore Redis | ElastiCache Redis |
| Event transport | Pub/Sub topic/subscriptions | SNS/SQS |
| Artifacts and secrets | GCS / Secret Manager | S3 / Secrets Manager and SSM |
| Human provider authentication | Identity Platform | Cognito/OIDC |
| Human session recheck | Identity Platform user state | Cognito `AdminGetUser` |
| Service principal proof | Google service ID token | STS `GetWebIdentityToken` JWT |
| Runtime SQL login | Cloud SQL IAM through the Auth Proxy | RDS IAM, one login per workload |
| Policy datastore login | Cloud SQL IAM | Rotated password logins |
| Operator Kubernetes API path | Connect Gateway | Session Manager tunnel |

Both providers use the same principal, credential and OpenFGA contracts. The
[AWS native identity contract](platform_infrastructure/aws-native-identity.md)
records the AWS bindings and their approved deviations.
The dedicated on-premises backend has a separate [Keycloak identity reference](dev/onprem-keycloak.md).
That backend stays closed until its support profile opens.
Each provider selection keeps the local login backend for temporary CTF users.

On GCP, the browser gateway uses its dedicated Google workload identity to
call the portal's HTTPS authority endpoint. Deployment obtains that identity's
email and immutable subject from Terraform and sets the endpoint as the token
audience. The portal checks both identity claims before it checks access to
the requested session. The gateway sends HTTPS through the existing
`content-egress` CONNECT proxy on port 3128. This path adds no project role
and keeps the default denial of direct public egress.

GCP shared-VPC range cells use per-range subnet/tag firewall policy and explicit
NAT membership. Guests have no external NIC. Any attached identity is
participant-visible and must have no management or cross-range authority;
keyless, predict-only model access follows ADR-064. GDC VM Runtime and scenario
Pods are operator validation paths, not participant containment boundaries.
See [GCP deployment](../dev/gcp-range-cell-deploy.md) for exact supported modes
and image prerequisites. GCE does not support the NGFW range capability.

The optional shared-guest layout moves the range access, egress and OpenVPN
rules to fixed tag-keyed rules. Each range then keeps one isolation rule.

The platform namespace denies public egress. Under ADR-006-R3, designated
egress proxies are the only exception: they admit DNS names on port 443, reject
nonglobal addresses and carry no cloud identity. The portal enforces one
code-owned Content Security Policy (ADR-036). Browsers load images only from the
portal origin, so organizer images from other hosts are copied into platform
storage first; see the [CSP enforcement design](https://github.com/Brad-Edwards/bigrae/blob/dev/docs/architecture/browser-csp-enforcement-design-2090.md).

On AWS, the EKS management helpers have no internet egress. The OpenFGA
rotation function and the operator access node reach AWS APIs only through
private-DNS VPC interface endpoints for Secrets Manager and Session Manager.
The portal Redis rotation function uses the portal VPC endpoints in the same
way. AWS has no self-hosted GitHub runner (#2573).

The EKS primary group allows cluster traffic, portal database traffic,
traffic to the peered range VPC, and HTTPS to approved destinations. Nodes
pull images through the regional ECR and S3 endpoints. The deployer checks
the scoped rules and removes the unrestricted AWS defaults before it starts
managed nodes. It checks the rules again after each apply.

On GCP, the platform, runner, and image-build networks deny egress by default.
Explicit allow rules name each destination class. The platform allows its own
GKE ranges, private services, and the peered range VPC. It also allows the
control plane on TCP 443 and 8132, and public TCP 443. The runner allows public TCP 80 and 443.

In the image-build network, only the Packer build identity gets public egress.
The protected build, validation, scan, and export steps check the VPC ID and
its private regional subnet before they create cloud resources. The export
step also requires the effective organization policy to deny external IPv4.

ADR-056 defines provider-enforced guest containment. ADR-057 separates GKE
Dataplane V2 NetworkPolicy reachability, Google Workload Identity, Job admission,
and application authorization. The Helm chart renders the NetworkPolicies.

Each
BigRAE namespace denies traffic by default, and explicit policies allow each
required path, for example the portal to the in-cluster Guacamole token API.

The session cleanup worker also needs that API to close expired native sessions.
Its separate ingress and egress rules permit only gateway pods in the same
namespace on TCP 8080. Other workers gain no gateway access.

See the
[session cleanup network design](https://github.com/OpenRAE/bigrae/blob/dev/docs/architecture/session-cleanup-network-2837.md).
These controls do not provide authenticated
pod-to-pod mTLS; a service mesh remains unadopted.

No documentation or unit-test
result proves complete escape detection or live containment qualification.

On GCP, the external Application Load Balancer reaches the portal and Guacamole
through container-native network endpoint groups. Each BackendConfig sets an
explicit health check: `/health/` on port 8000 for the portal and `/guacamole/`
on port 8080 for Guacamole. The check does not depend on the pods that exist
when GKE creates the backend.

The load balancer closes a WebSocket when it reaches the backend timeout, also
when the session is active. The GCP capacity profiles set the portal and
Guacamole backend timeouts to 8 hours. Guacamole ends a session with no open
connection after 15 minutes (`API_SESSION_TIMEOUT`). A session with an open
connection does not time out.

The `guacamole-bootstrap-prune` worker revalidates open Guacamole sessions and
deletes expired bootstrap rows. It refreshes its liveness heartbeat after each
session and each batch, because one cycle can take minutes under event load.
The p300 capacity profile runs 8 OpenFGA servers. With 4 servers, gateway
authority renewals at that load exceeded the portal's 5-second limit.

The portal's WebSocket opening deadline is 30 seconds, including access checks
and SSH setup. The gateway authority HTTP read deadline is 10 seconds, which
allows the portal's bounded Google certificate lookup and range authorization.
The enclosing gateway token exchange has a 30-second HTTP deadline.

These transport deadlines retain the existing identity checks, keepalive and
authority lease expiry.

Terminal session and range checks have a finite 15-second budget, including
serialized validation work. Other socket routes keep their five-second budget.

Checks still run before opening, input, and protected output; timeout and denial
close the socket. See the [terminal authority design](https://github.com/OpenRAE/bigrae/blob/dev/docs/architecture/terminal-authority-budget-2818.md).

Control-plane workloads run as the non-root runtime identity UID 10001, with a
read-only root filesystem, dropped capabilities, and the `RuntimeDefault` seccomp
profile. The admission policies pin that identity for the provisioner,
preparation, and acquisition Jobs. The Cloud SQL proxy keeps its own 65532
identity.

The provisioner Job policy admits only the canonical operation and identifier
argument grammar. The `worker-trial` family admits `run` and `collect` with UUID
request, trial, and operation IDs. See
[provisioner operations](shifter_platform/experiment-dispatch.md#provisioner-operations).

The provisioner Job policy inlines the platform-runtime values as its
parameters, because GKE 1.36 and EKS do not resolve ConfigMap parameters (#2633).
The repository tests render deployment-owned runtime values into each supported
policy form, then evaluate the unchanged CEL against valid and tampered Jobs.
The expected configuration is independent of the submitted Job.

The inline map
must equal the runtime ConfigMap; the optional parameter reference must retain
its namespace and deny-on-missing behavior.

Tests cover both delivery forms,
image-pin changes and native database sidecar restrictions. These Python CEL
checks follow the [Kubernetes parameter and variable contracts](https://kubernetes.io/docs/reference/access-authn-authz/validating-admission-policy/).
They do not prove that a policy compiles on the Kubernetes API server.

Kubernetes Checkov is a blocking gate for the rendered Helm chart of each supported values file. A scoped waiver uses a chart template annotation
with a matching `docs/adr/exceptions.yaml` entry (ADR-004-R11).

Issue #2909 removed the model-access broker and its model-access control subsystem, as recorded in
[ADR-068](../adr/068-model-access-broker-parked.md).
Keyless-direct is the only guest model path. A proposed gateway does not provide current budget enforcement or proxy guarantees.

## Commands, results and events

The sequence shows a client request entering CMS, Engine reserving an operation, and a provisioner returning results.
Engine validates those results before applying state and publishing events.
Workers expose authorized projections to clients.


```mermaid
sequenceDiagram
    participant C as Browser or API client
    participant M as CMS service
    participant E as Engine
    participant DB as PostgreSQL
    participant P as Provisioner Job
    participant Q as Event transport
    participant W as Domain workers
    C->>M: Authorized launch or lifecycle command
    M->>E: Validated immutable intent through public facade
    E->>DB: Reserve generation, OperationInput and launch intent
    E->>P: Dispatch pinned command for operation UUID
    P->>DB: Read exact input and append bounded result
    E->>DB: Validate result and atomically apply state, audit, outbox
    E->>Q: Drain committed outbox
    Q->>W: At-least-once event delivery
    W-->>C: Authorized HTTP projections and advisory WebSocket updates
```

This is the authoritative path for the declared RAES, pause/resume and NGFW
operation families. `shared.contracts.operation_results` declares supported step contracts;
`engine.services._operation_apply.applier` fences versions, ownership, generation,
digests and legal ordering. Undeclared compatibility families remain
validation-only shadow results while their incumbent writer is retained; do not
assume all direct provisioner SQL is gone.

Ranges with a retained operation ID take lifecycle state from the result applier.
The compatibility event handler locks the row and refuses state writes for those
ranges, including legacy-user ranges. A delayed notification cannot overwrite
accepted teardown.

A launch acknowledgment, queue delivery or successful cloud command is not
READY. Required guest verification and accepted Engine results establish
realized state. Retry identity recovers an existing operation; it never creates
a client-owned generation. Destroyed status alone is not verified absence:
cleanup readback, residual obligations and retained recovery records matter.
See [retry-safe operations](shifter_platform/retry-safe-range-operations.md).

[Range-event delivery](https://github.com/OpenRAE/bigrae/blob/a1dbd59ec1b869200779bd822184cb1dcce4ede5/docs/_deprecated/architecture/range-event-delivery-preflight-476.md)
is an implementation record. The current input/result definitions are
[Engine operation models](https://github.com/Brad-Edwards/bigrae/blob/dev/shifter/shifter_platform/engine/models/_operation_io.py),
with shared [wire envelopes](https://github.com/Brad-Edwards/bigrae/blob/dev/shifter/shifter_platform/shared/operation_envelope.py).

Pydantic models in `shared.contracts` validate the envelope and each step result
payload. A rejected value gives the contract's own exception with the field
location and without the input value. `canonical_payload_digest` is the one
canonical JSON digest function in `shared`. It calls the adapter SDK
`canonical_digest`.

Reconciliation, bounded retries and dead-letter handling repair delivery;
WebSocket notifications are projections and can be recovered by an authorized read.

Supported GCP deployments turn on the shared WebSocket notification capability.
The AWS EKS root reads the portal Redis posture from SSM Parameter Store. AWS
turns the capability on only when that posture names a shared Redis host. Each CTF
event selects its live notification kinds, so an event that selects none does no
work. The `notification-prune` CronJob deletes expired notification rows in
bounded batches (ADR-072, [live notifications design](https://github.com/OpenRAE/bigrae/blob/dev/docs/architecture/ctf-live-notifications-design-665.md)).

## Data ownership and recovery

| Store | Authority, access and recovery owner |
| --- | --- |
| Application PostgreSQL | Domain-owned business rows; Engine immutable inputs, append-only results and outbox; `shared.audit` owns durable audit; domain services/migrations own writes and grants; operators own backups/restores |
| Guacamole PostgreSQL | Remote-access service data, independently credentialed; restore must agree with application/access bindings |
| Object storage | Validated assets and immutable digest-bound packs/artifacts. Owning content services control admission and access; operators control storage retention |
| Redis | Cache, channels and coordination; not durable range or permission truth |
| Topics/subscriptions/queues | At-least-once event transport and delivery backlog; workers deduplicate and reconcile against durable state |
| Cloud secret stores | Workload-scoped secret material and persisted references; application/runtime owners enforce audience and lifecycle. On AWS, each product secret rotates automatically, and the provisioner rotates the per-range credentials (ADR-073). Never use guest access as a management credential |
| Terraform state | Infrastructure ownership and recovery inputs; privileged operator data, separate from application operation truth |

Use request/operation/generation identifiers for correlation. The portal keeps a
client `X-Request-ID` only when it is a token of 64 or fewer safe characters, and
replaces any other value. Audit attribution trusts only the load balancer's own
`X-Forwarded-For` hops: one on the AWS ALB and two on the GCP external Application
Load Balancer (`AUDIT_TRUSTED_PROXY_HOPS`, set by the GCP runtime renderer).

Existing structured
logging and sanitized error builders exclude raw provider responses, credentials,
signed URLs and private scenario material. Audit evidence is not a work queue.
Platform services record current audit events through `shared.audit.audit_log()`.
The legacy `management.models.ActivityLog` table retains historical activity records.
Engine capacity decisions use the shared capacity-assessment audit vocabulary
and the same validated, append-only store as other administrative events.

Engine owns the per-user usage ledger (`engine_usage_interval`).
The operation result applier writes it in the transaction that applies a range or NGFW result.
Owner, scope, and workspace moves split open intervals in the move transaction.
Holders of `installation.read_usage` read the totals through the
[usage metering report](shifter_platform/usage-metering.md).

Backup existence is not evidence of a successful restore rehearsal.

### Disposable VM workers

Engine owns disposable VM workers through its native range lifecycle.
Account-scoped worker identities use Engine's SQL ancestry through the composition root.
Worker and CMS public identities cannot overlap.

Each worker retains one apparatus profile, one experiment reference, and at most one trial reference.

Global count limits and enforcing capacity draws precede durable launch.
Active worker draws survive capacity-window expiry until exact-generation provider absence.

Ready workers can carry caller-owned evidence holds that fence native destructive admission and dispatch.
Overdue holds and exhausted cleanup retain tracked custody for explicit operator recovery.

Optional installed software uses the existing isolated adapter machinery with explicit apparatus identity.

The generic management probe requires no experiment runtime.
Native result validation preserves guest count limits, unique identities, and the separate private management boundary.

Engine's qualification command selects the recorded bootstrap administrator through exact private facts.

Management issues short-lived native credentials for fixed actions and exact targets, then revokes them on exit.
The command creates no identity or policy grant and preserves ordinary scope, membership and authorization checks.

The apparatus pins the numeric provider image identity and a capacity partition that matches deployment placement.

Linux image capture clears machine and Docker identities before independent workers boot.
See [disposable workers](shifter_platform/disposable-workers.md) for contracts, data flows, controls, and references.

## Package and dependency ownership

The authoritative dependency map is
[`.importlinter`](https://github.com/OpenRAE/bigrae/blob/dev/.importlinter).
Import Linter enforces it, and model-boundary checks complement it. The following is its reader's map.
Inside `engine`, imports are at module level and the package has no import cycle (ADR-001-R5).

Inside `cms`, imports are at module level and the package has no import cycle (ADR-001-R6).
The same rule applies to `shared`, `config`, `mission_control`, `workspaces`, `management` and the provisioner (ADR-001-R6).
Django `apps.py` startup imports that load models are the recorded exceptions.

| Package/root | Owns | Supported dependency seam |
| --- | --- | --- |
| `mission_control` and `frontend` | Presentation and browser state | Owning public API/services; CMS lifecycle; only allowlisted Engine terminal/access functions |
| `cms` | Catalog, assets, authored scenarios, desired lifecycle | `cms.services`; Engine/Management/Workspaces public facades and shared contracts |
| `engine` | Realized ranges, dispatch, operation/result application | `engine.services`; shared contracts and allowed Management/Workspaces facades |
| `ctf` | Events, participants, challenges, scoring, scheduling | `ctf.services`; CMS lifecycle and allowed identity/tenancy facades |
| `management` | Identity, credential and user administration | `management.services`; shared contracts |
| `workspaces` | Account/organization/workspace ancestry and membership | `workspaces.services`; shared contracts |
| `shared` | Neutral contracts (`shared.contracts`), auth primitives, audit, cloud interfaces | Public contracts; no domain/model imports. `shared.contracts` forbids Django and DRF imports (ADR-001-R7). Only `shared.raes` imports RAES |
| `config` | Settings, provider adapters, root routing, composition | Explicit public composition seams; no domain model imports |
| `shifter/engine/provisioner` | Independent provider/guest executor, with one package for each responsibility | Versioned immutable inputs/results in `shared.contracts` and standalone plain-data RAES reader; ships only `shared.contracts` with no Django/domain ORM dependency |
| `shifter/environment-packs` | BigRAE-owned bootstrap and validation content | Current RAES packs registered through the same CMS validation boundary as external content |
| `shifter/installation` | Root config, backend bundles, runtime inventories | Typed bundle validation/rendering; backend selection before mutation |
| `shifter/shifter_client` | Native Google service transport | Renewable provider credentials and relative authenticated API calls; no application internals |
| `shifter/shifter_adapter_sdk` | Independent adapter ABI | Public verification, runtime and preparation contracts; no application imports |
| `mcp/*`, `scripts/*`, `shifter/packer` | Tool clients, operator/build automation and image recipes | Their declared APIs and package dependencies; no alternate business-state owner |

The root uv workspace resolves the provisioner, OpenVPN, installation, client, SDK, script and UAT packages in one `uv.lock`.
The platform, Packer and the OpenFGA rotation Lambda keep their own locks because their Python requirements differ (#3061).
Workspace membership shares a dependency resolution. It does not permit an import between packages.

Cross-domain access uses public service facades and validated scalar identifiers,
not another app's model or a private split-package module. Concrete per-symbol
allowlists remain authoritative when a table entry is broader.

`engine.services` keeps its implementation in private layer packages,
for example `engine.services._range` and `engine.services._range_lifecycle`.
Each package initializer exports nothing; Engine code imports the owning leaf module.
The leading underscore keeps these packages inside the private-module rule.
`.importlinter` states the Engine package layers (ADR-001-R5).

Inside `ctf`, every import is at module level, and no CTF module can import itself again (ADR-001-R6).
The `ctf.services.<package>` sub-packages re-export nothing; a module imports the module that defines a name.
An Import Linter contract counts the parent-package `__init__` modules that Python runs before a submodule.

The identity-cutover command composes the tenancy-owned hierarchy verifier
directly through `workspaces.services.verify_identity_cutover_hierarchy`.
The same sanctioned facade supplies the typed `IdentityCutoverStateView` for
the command's bounded state response.
ADR-001's exact composition allowlist sanctions this import; CMS does not forward
tenancy verification through its own service facade.

## API and extension contracts

Temporary participants access only their own assigned range through the
existing event participation permission. Their credentials stay bound to that
event. Both range owners check live participation, assignment and native custody
before remote access. See the [participant access design](https://github.com/OpenRAE/bigrae/blob/dev/docs/architecture/temporary-participant-range-access-2785.md).

OpenVPN certificate operations use provisioner Jobs with an exact operation and
identifier grammar. Profile endpoints check the shared actor delivery budget
without consuming it before private material is resolved. They consume the
budget only when a ready profile proceeds to delivery, so preparation responses
do not exhaust the participant's download allowance.
When principal authority is enabled, each pool server loads and refreshes the
signed revocation list before it admits individual profiles.
Profiles issued through a browser retain the issuing principal and admitted
limits after that browser transport ends. Connections and heartbeats still
recheck live principal, policy, participation, assignment, range, and
certificate state.

Delivered profiles enforce a conservative tunnel MSS for private range paths,
including profiles stored before that setting was added.

The versioned application API is `/api/v1/`, composed by `config/api_urls.py`.
It mounts `config/account_admin_urls.py` first. That configuration gives each
administration route one handler. `/api/v2/`, composed by `config/api_v2_urls.py`,
holds only operations whose v1 contract changed. It holds the two communication
target discovery routes (#3076), the tenant pack upload, and the challenge file
upload (#2875). Their v1 routes stay available. v2 request and response
components are separate (`SPECTACULAR_V2_SETTINGS`), so a file field is binary.

Authenticated `/api/v1/schema/` and `/api/v1/docs/` expose OpenAPI and Swagger;
the [published contract](https://github.com/Brad-Edwards/bigrae/blob/dev/shifter/shifter_platform/openapi/v1.json)
is generated. `/api/v2/schema/` and `openapi/v2.json` do the same for v2. Schema filtering means it is not a complete inventory of mounted
routes. [API development](dev/api.md) describes serializers, scopes, session/CSRF
and sanitized errors. Credential migration is subject to ADR-066 activation;
clients must use the deployed credential contract and service authorization.
Public static documentation does not make API access anonymous.

Use the [client transport](https://github.com/Brad-Edwards/bigrae/tree/dev/shifter/shifter_client)
for its documented native-Google service use case. It does not authorize
application or cloud effects, and does not automatically replay mutations after
a credential failure. Use the API's operation/retry contract where provided.

| Extension | Contract owner and installation boundary |
| --- | --- |
| Scenario content | Released RAES environment packs; CMS validates identity, inventory and digest. Authored intent is compiled by `shared.raes`; provisioner consumes the serialized plan without importing RAES |
| Runtime adapter | Independent SDK runtime factory, exact distribution/version/entry point and image digest; administrator installation; isolated worker plans actions that the host validates and executes |
| Artifact preparation | Independent SDK preparation protocol, separately approved cloud grant and worker/verifier images; independent readback before inventory admission |
| Scenario verification | Public verification contracts and explicitly selected installed plugin in a dedicated operator environment; not a portal-startup plugin |
| Cloud backend | Installation bundle/runtime inventory and public cloud interfaces; a new backend needs corresponding host support and evidence |

See [artifact preparation](../ops/artifact-preparation.md),
[verification plugins](shifter_platform/scenario-verification.md) and the
[adapter SDK](https://github.com/Brad-Edwards/bigrae/blob/dev/shifter/shifter_adapter_sdk/README.md).
GCE runtime image profiles carry explicit NIC, disk-interface, and Secure Boot choices.
See [guest hardware profiles](https://github.com/OpenRAE/bigrae/blob/dev/docs/architecture/gce-guest-hardware-profiles.md).
Pack content never authorizes executable installation. Private content, adapters,
image recipes, answers and acceptance evidence stay in their owner's repository.
A compatibility probe, buildable SDK, or accepted manifest proves neither a
published package release nor a qualified live range.

Runtime adapter workers complete every response byte and flush stdout before
they report success. This includes short writes with unbuffered Python output
(#2781). Preparation output stays encrypted, with the same response format and
size limits.

Named adapter input files use CMS's existing content scope, signed upload,
immutable object installation, quota and cleanup. Administrators manage them in
Mission Control → Assets → Files and bind declared input names to logical file
identities in the pack assignment. New launches pin the active immutable version;
replacement or retirement cannot substitute bytes for an admitted range.
CMS retains the original non-secret read authority and reauthorizes it before
each planning invocation. The composition root connects this CMS service through
a neutral material port; Engine imports no CMS implementation.

Only SHA-256, size and exact version references enter the operation pin.
The worker receives bounded bytes through its own Job-owned immutable Secret,
mounted read-only at `/run/plugin-inputs`. The aggregate limit is 512 KiB across
at most 16 inputs. Missing files, revoked authority or changed material prevent
worker dispatch. File inputs grant no network access or cloud credentials.
See the [named-file design](https://github.com/OpenRAE/bigrae/blob/dev/docs/architecture/named-file-assets-2719.md) for the
trust boundaries, retention and admission checks.

Adapters declaring `provision.prepare` may propose bounded scalar values and
literal UTF-8 secret payloads for explicitly declared provisioning concerns.
SDK 0.4.0 accepts at most 2048 distinct secret payload selections per response.
Each value is limited to 64 KiB, and the complete clear response remains limited to 512 KiB.

The host checks the original invocation and declared authority before it uses any selection.

Secret payload selection addresses an unbound native version; it cannot replace
an authored Content reference. Core checks every original RAES
authority, including overlapping exact constraints, before accepting a result.

The worker encrypts its response with an invocation-specific key; accepted values
remain encrypted in the existing range binding and invocation projection.
Provisioning uses an execution-only copy, reports original addresses, and cleanup
uses the retained selection. See the [pre-provisioning design](https://github.com/OpenRAE/bigrae/blob/dev/docs/architecture/adapter-pre-provisioning-2718.md)
for first-effect, retry and cancellation boundaries.

The 2026-10-28 logging and exception-handling cleanup (#2569) changed only the
Ruff lint rules in the SDK package manifest. It did not change the adapter ABI,
the public contracts, or the installation boundary on this page.

The 2026-12-16 CI change (#2881) added the Bandit settings to the SDK package
manifest. It did not change the adapter ABI, the public contracts, or the
installation boundary on this page.

The 2026-11-01 move to RAES 10.2 (#2712) changed the in-box manifest only to
upgrade the smoke packs to new revisions and digests. It did not change the
registration path or the scenario content boundary on this page.

## Install, exercise and maintain

Start with [Install on Google Cloud](../getting-started/install-gcp.md).
The [contract transition](handbook/scenario-contract-transition.md) explains
CyberScript → ACES → RAES, current release pins and rollback constraints.
[Support](../reference/support.md) describes response limits and private security
contact. Validate the selected backend and exact artifact/guest behavior before
advertising scenario support; #2080's review did not perform a fresh live deployment.

The documentation maintainer reviews this page when an architecture boundary
changes. `documentation-coverage` enforces the `drift_sources` associations in
[the coverage manifest](https://github.com/Brad-Edwards/bigrae/blob/dev/docs/adr/documentation-coverage.yaml).
Mapped dependency, wire, authority, persistence, backend, deployable and extension
changes must include review/update of the associated handbook page. Record a
review date and the inspected source revision when wording remains accurate.
Internal changes outside those declared interfaces do not force prose edits.

CI owns the full application and service verification. Six PostgreSQL shards
feed one coverage gate; separate jobs prove Redis, released OpenFGA, browser
and built-image behavior. Local changed-line checks use Git's changed paths
to select owned Python files without walking installed dependencies. The same
pinned quality checker, rule set and zero-violation threshold still apply.
The wrapper owns this fixed policy and rejects command-line arguments before
running Git or the checker.
See the [test contract](../dev/testing.md) and
[enforcement details](dev/adr-enforcement.md) for each gate's scope.

The guard checks structure and paired changes; maintainers review accuracy and
support claims. New boundaries extend the manifest. Run the
[ADR guard](dev/adr-enforcement.md) and `mkdocs build --strict`, then inspect
links and diagrams. Historical
[preflights and reviews](https://github.com/Brad-Edwards/bigrae/blob/dev/docs/architecture/index.md)
explain implementation decisions; they are not prerequisites or current authority.

### Registered range-project custody

The implementation for #2716 adds an installation-authorized project registry
owned by Engine. The portal queues native metadata capture through the existing
provisioner outbox/input/result boundary; it gains no project IAM client.
Encrypted baseline metadata stays in the existing private object store, with
only original bucket/generation and integrity references retained in leases.

PostgreSQL guards enforce exclusive unreleased project use and require current
applied destroy/restoration evidence before release. The worker lowers admitted
native cloud declarations to data-only Terraform using the pinned provider.
State stays encrypted in the existing private bucket under the lease identity.

The GCP IAM module gives only the provisioner prefix-limited baseline creation
and state object access (#2775). Baseline creation cannot overwrite or delete;
state access supports replacement and lock removal. Other assets retain their
existing access rules.

The Terraform validation inventory classifies this runtime root under the
provisioner's Terraform version with the Google provider family.
CI validates its committed provider lock without credentials.

Independent inventory and payload readback must match the baseline plus overlay;
teardown releases custody only after exact baseline restoration.

Cloud-only
nodes retain their native identities without allocating extra guest VMs.
These routes have local contract and lifecycle checks; live qualification is still required.

Native provisioning inputs have a 16 MiB transport limit; other
operation inputs retain the existing 256 KiB limit. See the
[registered-project contract](shifter_platform/registered-gcp-range-projects.md).

Project inventory reads permit at most 4096 secrets and 4 MiB of metadata in total.
Each response remains limited to 1 MiB. The original clear baseline remains limited to 1 MiB.
Admission checks the combined baseline and planned resource counts before provider changes.

## Experiment admission

CMS retains immutable experiment inputs through released env-packs and RAES contracts.
A native management command admits an installed tenant pack without dispatch.
Operational claims and worker observations remain separate from scientific inputs.
The current compiler permits serial execution; configured concurrency grants no provider capacity.
See the [service contract](shifter_platform/experiment-admission.md) and [operator guide](../how-to/admit-pack-experiments.md).

A backend participant owner runs in the organization's installed adapter (`participant.validate`).
CMS replays its returned configurations and never imports owner code.

Native task observation reads the normal Job resource, including its status.
It uses the existing Job permission.
Completed-task removal retains exact workload identity checks.
See [Native Job status reads](https://github.com/OpenRAE/bigrae/blob/dev/docs/architecture/native-job-status-read-2827.md).

Administrator delegation inventories exclude ranges in the destroying and destroyed states.
Engine retains their runtime records and cleanup proofs.
Live range ancestry checks and direct binding reads are unchanged.
See [Retiring range delegation](https://github.com/OpenRAE/bigrae/blob/dev/docs/architecture/retiring-range-delegation-2824.md).

A retained cleanup task can be retried after its exact provider workload fails.
The owning range transaction verifies terminal failure and workload identity, then reserves a fresh operation.
Unknown or active tasks retain custody. Only verified provider absence releases the target.
See the [failed cleanup retry design](https://github.com/OpenRAE/bigrae/blob/dev/docs/architecture/failed-cleanup-retry-2822.md).

Ordinary native ranges retain project custody when cleanup inventory is incomplete.
The existing range reconciler uses the Engine cleanup retry service and its current
generation checks and delay. See [automatic cleanup verification retry](https://github.com/OpenRAE/bigrae/blob/dev/docs/architecture/ordinary-cleanup-retry-2841.md).

## Decisions and historical evidence

The [architecture record guide](https://github.com/OpenRAE/bigrae/blob/dev/docs/architecture/index.md) separates current designs, accepted decisions, superseded decisions, requirements, and dated evidence.
Accepted decisions retain authority until amended or superseded.
A proposal, test result, or `ACTIVE` requirement does not establish delivery or live qualification.
Historical records retain their original dates, baselines, findings, and limits.
