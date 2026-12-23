# Dedicated installation contract reference

`onprem/dedicated` is an experimental installation contract under ADR-075.
It has no application deploy command, runtime capabilities, or qualified support.
The [foundation bootstrap](onprem-platform-foundation.md) reads the optional foundation inputs below.
Only P18 can open the dedicated support profile after measured qualification.
Use the [validation guide](../../how-to/validate-onprem-contract.md) for local contract checks.

## Settings

The canonical root loader reads `bigrae.yaml`; `shifter.yaml` remains a compatibility filename.
Set `backend: onprem` and `deployment.profile: dedicated` explicitly.
Every backend-owned nested record rejects unknown fields.

| Setting | Contract |
| --- | --- |
| `inventory.platform_hosts` | Exactly three dedicated platform hosts. |
| `inventory.range_hosts` | One to 1,024 separate range hosts. |
| `inventory.backup_host` | One separate backup host. |
| Host identity | `name`, `hardware_id`, `management_address`, `ssh_host_key_sha256`, and `boot_disk_serial`. |
| Platform bindings | Optional `platform_address` and `platform_interface` on each platform host. Supply both or neither. |
| Platform and backup data | `data_disk_serial` differs from the boot serial. |
| Range data | `data_disk_serials` contains at least two distinct serials, separate from the boot serial. |
| Range capacity | Positive `vcpu_limit`, `memory_gib_limit`, `range_limit`, and `network_slot_limit`. Each is at most 1,048,576. Booleans fail validation. |
| `network` | Distinct `management_cidr`, `platform_cidr`, `participant_cidr`, `range_transit_cidr`, `pod_cidr`, and `service_cidr`. All use IPv4. |
| `network.platform_vip` | Usable address within `platform_cidr`. |
| `network.range_pool_start`, `network.range_pool_end` | Ordered, usable address bounds within `range_transit_cidr`. |
| `ca_bundle_ref` | External CA bundle reference. No verification bypass setting exists. |
| `release_manifest_digest` | `sha256:` followed by 64 lowercase hexadecimal characters. It binds the separate release manifest bytes. |
| `release_trust` | Existing numeric `github_repository_id` and `github_owner_id` signing-trust settings. |
| `foundation` | Optional foundation bootstrap inputs: `operator_user`, `operator_cidrs`, `dns_servers`, `time_servers`, and `mtu`. |
| `storage` | Optional [storage](onprem-storage.md) inputs: `rgw_hostname`, `rgw_tls_cert_ref`, `rgw_tls_key_ref`, pool quotas, full ratios, and `buckets`. |
| `openbao` | Optional [OpenBao and PKI inputs](onprem-openbao-services.md#settings): storage capacities, dedicated `jwt_audience`, token TTLs, KV version limit, `pki`, and `jwt_roles`. Requires `foundation`. |
| `database` | Optional [PostgreSQL inputs](onprem-database.md): instance storage/WAL sizes, quorum settings, database names, PKI role names, backup bucket/prefix, and `workload_bindings`. Requires `foundation`, `storage`, and `openbao`. |
| `identity` | Optional [Keycloak inputs](onprem-keycloak.md#installation-settings): realm, public hostname, server PKI role, administrators, and service clients. Requires `database` with both Keycloak duties. |

Names, physical identities, and management endpoints must be unique across all host roles.
Management addresses must be usable addresses within the management segment.
Network and broadcast addresses cannot become a host address, virtual IP, or pool boundary.
Loopback, link-local, multicast, and unspecified addresses are rejected at those boundaries.

Platform addresses must be distinct, usable addresses within `platform_cidr`, and cannot be the virtual IP.
When `foundation` is present, all three platform hosts need bindings and Kubernetes-compatible names.

`operator_user` cannot be `root`.
Each operator source network has a prefix length of 8 or more.
It cannot overlap the participant, range transit, Pod, or Service networks.
DNS and time servers must be usable addresses in the management or platform segment.
`mtu` is from 1,280 to 9,000.

Inventory declarations do not establish physical separation, free disks, host ownership, or measured capacity.
They cannot authorize disk erasure.

## Secrets and classification

The root `secrets` mapping requires `operator_ssh_key` and `recovery_material`.
Their accepted references are `env:NAME`, `file:relative/path`, or the existing `prompt` sentinel.
`ca_bundle_ref` uses the same reference grammar, without `prompt`.
File references reject absolute paths and traversal segments.
Reference parsing performs no secret resolution or file access.

OpenBao references are rejected because bootstrap recovery custody must remain independent of the installation services.
The installation procedure must retain independent operator recovery material under the accepted design.

Inventory, trust locations, and references are private operator inputs even though they contain no secret payloads.
Do not publish real inputs through examples, logs, or diagnostics.
The bundle generates no runtime output and has no secret-value destination.
Future projections must use the existing `OutputSensitivity` and destination checks.

## Release manifest

`OnpremReleaseManifest` uses schema identifier `bigrae.onprem-release.v1`.
It requires `backend: onprem`, `profile: dedicated`, an exact `version`, and a full `source_revision`.
Its closed `components` record requires all 28 entries in the published schema.
These cover OS media, Proxmox packages, cluster components, service operators and charts, and application images.
Each pin contains `version`, `origin`, `architecture`, and `digest`.
Origins use HTTPS or OCI addresses without credentials, queries, or fragments.

The optional `foundation` record pins `rke2_images`, `system_configuration`, `probe_image`, and `coredns_chart`.
The foundation bootstrap requires all four.
The optional `storage` record pins `rook_chart`, `storage_images`, and `storage_configuration` for `onprem-storage`.
The optional `openbao` record pins `image_archive` and `configuration` for the [OpenBao command](onprem-openbao-services.md).
The optional `database` record pins `cnpg_chart`, `database_images`, and `database_configuration` for the [database command](onprem-database.md).
One OpenBao JWT role can read only one identity credential duty.
The optional `identity` record pins `keycloak_images` for the [identity command](onprem-keycloak.md).

The initial architecture is `amd64`.
Native Debian epochs and revisions are accepted; floating version labels and ranges are rejected.
The digest identifies exact artifact bytes; it does not prove provenance or compatibility.

The synthetic [manifest](https://github.com/OpenRAE/bigrae/blob/dev/shifter/installation/examples/onprem-release.json) uses invented pins.
It establishes no approved version combination and must not drive an installation.
The [release JSON Schema](https://github.com/OpenRAE/bigrae/blob/dev/shifter/installation/published_contract/onprem-release.schema.json) describes its structural contract.
The Python parser reports sanitized `InstallationConfigError` records.
`render_release_manifest` produces deterministic JSON for digest binding.

## Publication and limits

The current [backend artifact](https://github.com/OpenRAE/bigrae/blob/dev/shifter/installation/published_contract/backend-bundle-contract.json) includes the generated settings schema.
Frozen v1 and v2 backend snapshots remain unchanged.
JSON Schema covers nested shapes, scalar grammars, counts, and IPv4 address formats when format checking is enabled.
Canonical CIDRs, cross-record uniqueness, disk duties, segment overlap, and address membership require the canonical loader.
Custom semantic validators do not become JSON Schema rules automatically.

Application and provisioner runtime resolvers reject this bundle because it has no implemented capabilities.
Both cloud factories deny capability requests; portal secret hydration rejects the provider before any cloud SDK call.
Doctor runs local contract checks against the selected root file and has no dedicated health probe.
Its success proves local validity, not live service readiness.
The existing private-address health-probe protection remains enabled.
Shared range-egress, warm-pool, and Mission Control lease parsing grants no on-prem execution capability.

No hosts, services, networks, adapters, users, permissions, or recovery stores are created by this contract.
Customer infrastructure integration and air-gapped deployment remain outside the selected profile.
The [architecture explanation](../../architecture/on-prem-installation-contract.md) links the accepted security, identity, authorization, and recovery boundaries.
See also [On-premises messaging services](onprem-messaging.md) for the optional P06 `messaging` settings and release pins.
P12 extends the dedicated contract with typed `settings.range_hosts`, `manifest.range_hosts`, and paired `RangeHost` transit bindings; see [Dedicated Proxmox range-host bootstrap](onprem-range-hosts.md).
