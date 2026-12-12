"""Contract boundary, re-export identity, and CI routing tests for shared.contracts (#2869)."""

from __future__ import annotations

import configparser
import importlib.util
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[4]
IMPORTLINTER_PATH = REPO_ROOT / ".importlinter"
QUALITY_FILTERS_PATH = REPO_ROOT / ".github" / "quality-path-filters.yaml"


def _load_quality_contract_module():
    spec = importlib.util.spec_from_file_location(
        "quality_ownership_contract",
        REPO_ROOT / "scripts" / "quality_ownership" / "contract.py",
    )
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def test_importlinter_forbids_django_and_drf_in_shared_contracts():
    parser = configparser.ConfigParser()
    parser.read(IMPORTLINTER_PATH, encoding="utf-8")
    section_name = "importlinter:contract:shared-contracts-django-free"
    assert parser.has_section(section_name), f"Missing [{section_name}] in .importlinter"
    section = parser[section_name]
    assert section.get("type", "").strip() == "forbidden"
    sources = {line.strip() for line in section.get("source_modules", "").splitlines() if line.strip()}
    forbidden = {line.strip() for line in section.get("forbidden_modules", "").splitlines() if line.strip()}
    assert "shared.contracts" in sources
    assert {"django", "rest_framework"} <= forbidden
    assert section.get("allow_indirect_imports", "false").strip().lower() != "true"


def test_shared_compatibility_reexports_preserve_object_identity():
    import importlib

    import shared.contracts.enums as c_enums
    import shared.contracts.exceptions as c_exc
    import shared.contracts.runtime_file_inputs as c_rfi
    import shared.contracts.schemas as c_schemas
    import shared.contracts.schemas.registry as c_reg
    import shared.enums as s_enums
    import shared.exceptions as s_exc
    import shared.runtime_file_inputs as s_rfi
    import shared.schemas as s_schemas
    import shared.schemas.registry as s_reg

    assert s_enums.ResourceStatus is c_enums.ResourceStatus
    assert s_exc.ValidationError is c_exc.ValidationError
    assert s_schemas.RangeSpec is c_schemas.RangeSpec
    assert s_reg.get_model_for_slug("range_spec") is c_schemas.RangeSpec
    assert c_reg.get_model_for_slug("range_spec") is c_schemas.RangeSpec
    assert s_rfi.RuntimeFileBinding is c_rfi.RuntimeFileBinding
    assert not hasattr(c_rfi, "bind_file_input_provider")
    assert not hasattr(c_rfi, "load_file_input_material")

    contracts_root = REPO_ROOT / "shifter" / "shifter_platform" / "shared" / "contracts"
    checked_modules = 0
    for py_file in sorted(contracts_root.rglob("*.py")):
        rel_parts = list(py_file.relative_to(contracts_root).with_suffix("").parts)
        if rel_parts[-1] == "__init__":
            rel_parts = rel_parts[:-1]
        if not rel_parts:
            continue
        suffix = ".".join(rel_parts)
        contract_mod = importlib.import_module(f"shared.contracts.{suffix}")
        shim_mod = importlib.import_module(f"shared.{suffix}")
        exported_names = getattr(contract_mod, "__all__", None)
        if exported_names is not None:
            for symbol in exported_names:
                assert getattr(shim_mod, symbol) is getattr(contract_mod, symbol), f"{suffix}.{symbol}"
        checked_modules += 1
    assert checked_modules >= 70


def test_quality_routing_activates_provisioner_and_consumers_for_contract_edits():
    contract_mod = _load_quality_contract_module()
    contract = contract_mod.load_contract(QUALITY_FILTERS_PATH)

    enum_outputs = contract_mod.compute_outputs(
        contract,
        ["shifter/shifter_platform/shared/contracts/enums.py"],
    )
    assert enum_outputs["shifter_platform"] == "true"
    assert enum_outputs["provisioner"] == "true"
    assert enum_outputs["packer"] == "true"

    telemetry_outputs = contract_mod.compute_outputs(
        contract,
        ["shifter/shifter_platform/shared/contracts/gcp_range_telemetry/policy.py"],
    )
    assert telemetry_outputs["shifter_platform"] == "true"
    assert telemetry_outputs["provisioner"] == "true"
    assert telemetry_outputs["installation"] == "true"
    assert telemetry_outputs["gcp_deployer"] == "true"
