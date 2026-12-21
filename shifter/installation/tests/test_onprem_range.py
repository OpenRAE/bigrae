"""Contract validation tests for dedicated P12 Proxmox range-host settings and release artifacts."""

from __future__ import annotations

import copy
import json
from pathlib import Path

import pytest
import yaml
from pydantic import ValidationError

from installation.errors import InstallationConfigError
from installation.onprem_release import parse_release_manifest, render_release_manifest
from installation.publication import check_publication
from installation.settings_onprem import OnpremSettings

EXAMPLES = Path(__file__).resolve().parents[1] / "examples"


def _sample_range_settings() -> dict[str, object]:
    return {
        "operator_user": "rangeops",
        "operator_cidrs": ["192.0.2.0/28"],
        "dns_servers": ["192.0.2.1"],
        "time_servers": ["192.0.2.2"],
        "mtu": 1500,
        "zfs_pool_name": "bigrae-range",
        "zfs_dataset_name": "guests",
        "storage_id": "bigrae-zfs",
        "template_storage_id": "bigrae-templates",
        "vm_pool_id": "bigrae-ranges",
        "runtime_user": "bigrae-runtime@pve",
        "runtime_token_id": "provisioner",
        "runtime_role_id": "BigraeRangeRuntime",
        "api_port": 8006,
        "api_ca_bundle_ref": "file:trust/pve-ca.pem",
        "zfs_unlock_key_ref": "file:recovery/zfs-unlock.key",
        "reserve_vcpu": 4,
        "reserve_memory_gib": 8,
        "reserve_storage_gib": 20,
        "min_free_storage_gib": 10,
        "zone_name": "bigrzn",
        "vnet_prefix": "rnet",
    }


def _sample_settings_with_range() -> dict[str, object]:
    raw = yaml.safe_load((EXAMPLES / "onprem.yaml").read_text(encoding="utf-8"))
    settings = copy.deepcopy(raw["settings"])
    settings["inventory"]["range_hosts"][0]["range_transit_address"] = "203.0.113.10"
    settings["inventory"]["range_hosts"][0]["range_interface"] = "ens4"
    settings["range_hosts"] = _sample_range_settings()
    return settings


def test_valid_range_host_settings_parse() -> None:
    parsed = OnpremSettings.model_validate(_sample_settings_with_range())
    assert parsed.range_hosts is not None
    assert parsed.range_hosts.runtime_user == "bigrae-runtime@pve"


def test_rejects_root_runtime_user_and_root_operator() -> None:
    data = _sample_settings_with_range()
    data["range_hosts"]["runtime_user"] = "root@pam"  # type: ignore[index]
    with pytest.raises(ValidationError):
        OnpremSettings.model_validate(data)

    data = _sample_settings_with_range()
    data["range_hosts"]["operator_user"] = "root"  # type: ignore[index]
    with pytest.raises(ValidationError):
        OnpremSettings.model_validate(data)

    data = _sample_settings_with_range()
    data["range_hosts"]["runtime_user"] = "rangeops@pam"  # type: ignore[index]
    with pytest.raises(ValidationError):
        OnpremSettings.model_validate(data)


def test_rejects_extra_data_disk_and_unpaired_transit_binding() -> None:
    data = _sample_settings_with_range()
    data["inventory"]["range_hosts"][0]["data_disk_serials"].append("range-1-data-c")  # type: ignore[index]
    with pytest.raises(ValidationError):
        OnpremSettings.model_validate(data)

    data = _sample_settings_with_range()
    data["inventory"]["range_hosts"][0]["range_interface"] = None  # type: ignore[index]
    with pytest.raises(ValidationError):
        OnpremSettings.model_validate(data)


def test_rejects_reused_secret_refs_and_oversized_slot_pool() -> None:
    data = _sample_settings_with_range()
    data["range_hosts"]["zfs_unlock_key_ref"] = data["range_hosts"]["api_ca_bundle_ref"]  # type: ignore[index]
    with pytest.raises(ValidationError):
        OnpremSettings.model_validate(data)

    data = _sample_settings_with_range()
    data["inventory"]["range_hosts"][0]["network_slot_limit"] = 500  # type: ignore[index]
    with pytest.raises(ValidationError):
        OnpremSettings.model_validate(data)

    # Transit pool has 1 address (203.0.113.10) already assigned to the host, so 1 slot cannot fit.
    data = _sample_settings_with_range()
    data["network"]["range_pool_start"] = "203.0.113.10"  # type: ignore[index]
    data["network"]["range_pool_end"] = "203.0.113.10"  # type: ignore[index]
    data["inventory"]["range_hosts"][0]["network_slot_limit"] = 1  # type: ignore[index]
    with pytest.raises(ValidationError, match="exceeds declared range transit pool"):
        OnpremSettings.model_validate(data)


def test_rejects_vnet_prefix_overflow_and_unsafe_alias() -> None:
    data = _sample_settings_with_range()
    data["network"]["range_transit_cidr"] = "203.0.113.0/24"  # type: ignore[index]
    data["network"]["range_pool_start"] = "203.0.113.1"  # type: ignore[index]
    data["network"]["range_pool_end"] = "203.0.113.200"  # type: ignore[index]
    data["range_hosts"]["vnet_prefix"] = "rnet12"  # type: ignore[index]
    data["inventory"]["range_hosts"][0]["network_slot_limit"] = 101  # type: ignore[index]
    with pytest.raises(ValidationError, match="8 characters"):
        OnpremSettings.model_validate(data)

    data = _sample_settings_with_range()
    data["inventory"]["range_hosts"][0]["name"] = "range_1"  # type: ignore[index]
    with pytest.raises(ValidationError):
        OnpremSettings.model_validate(data)


def test_release_manifest_accepts_approved_kvm_images_and_rejects_lxc() -> None:
    manifest = json.loads((EXAMPLES / "onprem-release.json").read_text(encoding="utf-8"))
    pin = {
        "version": "1.0.0",
        "origin": "https://releases.example.invalid/synthetic",
        "architecture": "amd64",
        "digest": "sha256:" + "a" * 64,
    }
    manifest["range_hosts"] = {
        "range_os_iso": pin,
        "proxmox_packages": pin,
        "host_configuration": pin,
        "approved_images": [
            {
                "image_id": "linux-base",
                "role": "linux",
                "format": "qcow2",
                "storage_content": "import",
                "artifact": pin,
                "provenance_digest": "sha256:" + "b" * 64,
            }
        ],
    }
    parsed = parse_release_manifest(json.dumps(manifest))
    assert parsed.range_hosts is not None
    assert "linux-base" in render_release_manifest(parsed)

    manifest["range_hosts"]["approved_images"][0]["storage_content"] = "vztmpl"
    with pytest.raises(InstallationConfigError):
        parse_release_manifest(json.dumps(manifest))

    manifest["range_hosts"]["approved_images"][0]["storage_content"] = "iso"
    with pytest.raises(InstallationConfigError):
        parse_release_manifest(json.dumps(manifest))


def test_published_contract_matches_code() -> None:
    assert check_publication() == []
