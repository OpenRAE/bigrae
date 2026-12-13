# Cloud Adapters

This reference describes the cloud interfaces and their ownership.
Use the [architecture handbook](../architecture.md) for system context and deployment support limits.
A conforming adapter does not by itself qualify a live backend.

## How It Works

The installation registry defines supported backends and their declared capabilities.
The platform composition root validates `CLOUD_PROVIDER` once through `config._cloud.resolve_cloud_provider`.
Factories consume the validated Django setting and check the required capability before constructing an adapter.
They do not independently choose an AWS fallback.
An unsupported capability raises `CloudProviderNotImplementedError`.

The provisioner resolves its backend through `cloud.provider.resolve_cloud_provider` and the same installation registry.
Resolution rejects registered bundles that have no runtime capabilities.
It has no Django dependency.
Shared cloud services (`EventBus`, `SecretsStore`, `ObjectStorage`) and shared exceptions live once under `shifter/shifter_platform/shared/contracts/cloud/` without Django imports; each caller's composition layer passes resolved configuration values in.
Platform-only and provisioner-only ports remain in their owning packages.

Portal application code imports no cloud SDK.
Only `shared.cloud` and `shared.contracts.cloud` import `boto3`, `botocore`, `google`, or `firebase_admin` (ADR-005-R4).
The `cloud-sdk-confined-to-adapters` contract in repository-root `.importlinter` enforces this rule.

## Shared Contracts Adapters

Source: `shifter/shifter_platform/shared/contracts/cloud/types.py`.
Exceptions: `shifter/shifter_platform/shared/contracts/cloud/exceptions.py`.

| Protocol | Methods | AWS | GCP |
| --- | --- | --- | --- |
| `ObjectStorage` | `upload_file`, `upload_new_object`, `delete_object`, `copy_object`, `copy_object_conditional`, `object_exists`, `head_object`, `read_object_header`, `download_object`, `generate_presigned_upload_url`, `generate_presigned_download_url`, `tag_object` | S3 | GCS |
| `SecretsStore[SecretContext]` | `get_secret`, `read_or_create`, `delete_all` | Secrets Manager | Secret Manager |
| `EventBus` | `publish` | SNS | Pub/Sub |

## Platform Adapters

Source: `shifter/shifter_platform/shared/cloud/types.py` (re-exports `EventBus`, `SecretsStore`, `ObjectStorage`).
Factories: `shifter/shifter_platform/shared/cloud/__init__.py`.

| Protocol | Methods | AWS | GCP |
| --- | --- | --- | --- |
| `TaskRunner` | `run_task`, `get_task_status`, `delete_completed_task`, `interrupt_task` | EKS Kubernetes Job | GKE Kubernetes Job |
| `QueueConsumer` | `receive_messages`, `delete_message` | SQS | Pub/Sub |
| `QueuePublisher` | `send_message` | SQS | Pub/Sub |
| `CapacityInventory` | `observe` | AWS capacity observations | GCP capacity observations |
| `MetricPublisher` | `put_metric_data` | CloudWatch | Cloud Monitoring |

Factories include `get_object_storage`, `get_task_runner`, `get_queue_consumer`, `get_queue_publisher`, and `get_secrets_store`.
`get_event_bus` and `get_capacity_inventory` expose the additional platform protocols.
`get_metric_publisher` and `metric_publisher_factory` select the metric publisher from `CLOUD_PROVIDER`; metric publication needs no declared capability.
`MetricSeriesNaming` sets the Cloud Monitoring series names and label keys that each caller already publishes.
GCE preparation also has the tenant-bound `get_preparation_task` and `get_preparation_readback` factories.

Storage preconditions bind reads and conditional copies to the observed object identity.
Bounded downloads reject oversized or replaced objects.
Task interruption reports control disposition; it does not report range-lifecycle success.
Capacity observation is read-only and reports unavailable observations with a reason code.
Use the source protocol signatures for exact arguments and failure contracts.

## Single-Provider Integrations

A provider service with no counterpart stays one module outside the `aws/` and `gcp/` directory pair.
The application keeps its policy; the module does only the provider operation.

| Module | Provider | Operation |
| --- | --- | --- |
| `shared/cloud/cognito_directory.py` | AWS | Cognito `AdminGetUser` state for the session recheck |
| `shared/cloud/rds_iam_auth.py` | AWS | RDS IAM token signing with one client for each region |
| `shared/cloud/s3_audit_archive.py` | AWS | Create-only, checksum-verified audit archive objects |
| `shared/cloud/ses_email.py` | AWS | SES client limits, the deadline `before-send` hook, and the SES error code |
| `shared/cloud/google_identity.py` | GCP | Google ID-token verification with a bounded certificate request |
| `shared/cloud/firebase_identity.py` | GCP | Identity Platform token verification and user state |
| `shared/contracts/cloud/aws_session.py` | AWS | A session that bounds credential-chain HTTP |

The Django-free `aws/artifact_store.py` and `gcp/artifact_store.py` under `shared/contracts/cloud/` hold the feature-artifact Job writers.

## Provisioner Adapters

Source: `shifter/engine/provisioner/cloud/types.py` (re-exports `EventBus`, `SecretsStore`, `ObjectStorage`).
Factories: `shifter/engine/provisioner/cloud/__init__.py`.

| Protocol | Methods | AWS | GCP |
| --- | --- | --- | --- |
| `ConfigStore` | `get_parameter` | SSM Parameter Store | Secret Manager |
| `DBAuth` | `generate_auth_token` | RDS IAM authentication | Cloud SQL IAM authentication |
| `NetworkInventory` | `list_subnet_cidrs`, `publish_subnet_exhaustion_alarm` | EC2 VPC API | GCE Compute or GDC Kubernetes API |

Factories are `get_event_bus`, `get_config_store`, `get_db_auth`, `get_secrets_store`, `get_object_storage`, and `get_network_inventory`.
An explicit object version binds a signed download URL to that immutable version.
A download file name makes the signed response an attachment with that name; an unsafe header value is refused.
`upload_new_object` refuses replacement of an existing object.
The protocol defines bounded download and identity-precondition failures.

`read_or_create` returns the published winner without replacing an existing credential.
`delete_all` removes exact locations and ignores only provider absence.
The context type retains each provider's lifecycle controls.
AWS `OwnedSecretContext` binds the exact name, tags, KMS key, and permission to create.
GCP `SecretLocations` binds legacy reads, the creation target, and exact deletion locations.
AWS does not interpret GCP migration locations.

The GCP adapter also owns publication waits, existing-value reads, and presence checks.
`AWSOwnedSecretsStore` owns metadata checks, current-value reads, staging, promotion, and exact deletion.
Native EC2 code uses `AWSSecretsStore.open` to retain bounded client configuration and closure.
Domain code keeps credential naming, password policy, key derivation, and guest installation order.
See the [provisioner secret boundary](../../architecture/provisioner-secret-boundary-2872.md) for invariants and data flows.

Password database authentication retains the provider transport controls.
Remote AWS password connections require `verify-full` and the configured RDS CA.
GCP password connections require the existing native Cloud SQL connector and its IAM login.
Plaintext password development requires a literal loopback address and the established runtime-default predicate.
An insecure remote password configuration fails before connection.

## Adding a New Provider

This how-to section describes the code boundary, not permission to add a backend.
Use the authorized design and current installation contracts first.

1. Register the backend and its actual capabilities in the installation registry.
2. Implement the required protocols in the owning platform or provisioner provider module.
3. Add explicit factory branches for those declared capabilities.
4. Keep cloud-specific conditions inside the adapter and composition boundaries.
5. Add behavioral tests for capability refusal, configuration failure, and the provider's external boundary.
6. Run targeted tests, import checks, and ADR checks for the changed paths.

Do not make business code select behavior by cloud, pack name, or private scenario identity.
Do not report deployment qualification from protocol conformance alone.

## File Locations

| Owner | Location |
| --- | --- |
| Canonical shared adapters and protocols | `shifter/shifter_platform/shared/contracts/cloud/` |
| Platform protocols and factories | `shifter/shifter_platform/shared/cloud/` |
| Platform-only implementations | `shared/cloud/aws/`, `shared/cloud/gcp/` within the platform package |
| Platform single-provider integrations | `shared/cloud/*.py` within the platform package |
| Provisioner protocols and factories | `shifter/engine/provisioner/cloud/` |
| Provisioner-only implementations | `cloud/aws/`, `cloud/gcp/` within the provisioner package |
| Backend registry and capability contract | The `installation.registry` and `installation.contract` modules under `shifter/installation/` |

The [API conventions](api.md) and [installation configuration](installation-config.md) describe adjacent interfaces.
