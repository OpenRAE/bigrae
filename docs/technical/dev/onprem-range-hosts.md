# Dedicated Proxmox range-host technical reference

This reference documents the P12 (`#3104`) installation contract, release manifest extensions, custody metadata, and bootstrap CLI behavior.

## Installation contract

- `shifter/installation/onprem_inventory.py`: `RangeHost` accepts optional paired `range_transit_address` and `range_interface`.
- `shifter/installation/settings_onprem.py`: `RangeSettings` defines `operator_user`, `operator_cidrs`, `dns_servers`, `time_servers`, `mtu`, `zfs_pool_name`, `zfs_dataset_name`, `storage_id`, `template_storage_id`, `vm_pool_id`, `runtime_user`, `runtime_token_id`, `runtime_role_id`, `api_port`, `api_ca_bundle_ref`, optional paired `api_tls_cert_ref`/`api_tls_key_ref`, `zfs_unlock_key_ref`, capacity reserves, `zone_name`, and `vnet_prefix`.
- `OnpremSettings._range_bindings` enforces exact two-disk mirrors, SSH/Ansible alias safety, usable transit addresses, non-overlapping operator CIDRs, trusted DNS/NTP endpoints, aggregate slot pool capacity, and Proxmox 8-character VNet names.

## Release manifest and staging

- `shifter/installation/onprem_release.py`: `RangeHostArtifacts` pins `range_os_iso`, `proxmox_packages`, `host_configuration`, and `approved_images`.
- `ApprovedGuestImage` allows `storage_content` of `import` (for `qcow2`/`raw`) or `iso` (for `iso`) and rejects LXC `vztmpl`.
- `scripts/bootstrap/onprem_artifacts.py`: `stage_range_artifacts` verifies SHA-256 digests on copied regular files before host effects.

## Runtime API confinement

- `scripts/bootstrap/onprem_range_client.py` enforces TLS 1.2+, CA and hostname checks, bounded 2 MiB responses, zero redirects, and token-header authorization.
- `RUNTIME_ROLE_PRIVILEGES` contains only minimal VM, datastore, pool audit, and `SDN.Use` grants.
- `FORBIDDEN_RUNTIME_PRIVILEGES` rejects `Sys.Console`, `Sys.Modify`, `Sys.PowerMgmt`, `Sys.Audit`, `Permissions.Modify`, `Realm.*`, `User.Modify`, `Group.Allocate`, `SDN.Allocate`, and `Mapping.Modify`.
- `verify_runtime_token_confinement` runs positive pool/storage reads and negative user/SDN/termproxy denial probes (HTTP 403).

## Custody state

`range-hosts-state.json` (mode `0600`, schema `bigrae.range-hosts-state.v1`) stores value-free metadata under the exclusive `foundation_state` lock: `hardware_id`, `machine_id`, `pool_guid`, `dataset`, `encryption_root`, `mirror_serials`, `storage_id`, `template_storage_id`, `vm_pool_id`, `runtime_token_id`, `api_ca_sha256`, `api_cert_not_after`, `approved_images`, and `network_slots`.
Secret values (`token_value`, `password`, `private_key`, `unlock_key`, `secret`) are rejected by schema validation.

## Native checks

Run these checks before claiming changes pass:

```bash
cd shifter/installation && PYTHONPATH=..:../shifter_platform .venv/bin/pytest tests/test_onprem_range.py
PYTHONPATH=shifter:shifter/shifter_platform:scripts/bootstrap shifter/installation/.venv/bin/pytest scripts/bootstrap/tests/test_onprem_range.py
python3 scripts/adr_guard/adr_guard.py --all --level ci
```

Unit tests and Ansible syntax checks do not establish live host encryption, API confinement, or guest containment.
