"""Contract recognition for P01; no runtime or qualified-support claim."""

from ._bundle_common import CONTRACT_VERSION, ROOT_CONFIG_CHECK
from .contract import BackendBundle, BackendMaturity, OwnedFiles, RequiredSecret, RequiredTool
from .settings_onprem import ONPREM_REFERENCE_PATTERN, OnpremSettings

ONPREM_BUNDLE = BackendBundle(
    contract_version=CONTRACT_VERSION,
    name="onprem",
    title="Dedicated on-premises contract",
    maturity=BackendMaturity.EXPERIMENTAL,
    description=(
        "Installation contract only. Runtime capabilities and deployment support remain unavailable "
        "until qualification."
    ),
    supported_profiles=frozenset({"dedicated"}),
    settings_model=OnpremSettings,
    required_tools=(RequiredTool(name="uv", purpose="Validate the installation contract locally."),),
    required_secrets=tuple(
        RequiredSecret(
            logical_name=name,
            purpose=purpose,
            reference_grammar="env:NAME, file:relative/path, or prompt; independent of installation services",
            reference_pattern=ONPREM_REFERENCE_PATTERN,
        )
        for name, purpose in (
            ("operator_ssh_key", "Private operator host access, resolved only by a future installer."),
            ("recovery_material", "Operator-held recovery custody, independent of runtime services."),
        )
    ),
    validation_checks=(ROOT_CONFIG_CHECK,),
    owned_files=OwnedFiles(
        examples=("shifter/installation/examples/onprem.yaml",),
        docs=("docs/technical/dev/onprem-installation-contract.md",),
    ),
    docs=("docs/architecture/on-prem-installation-contract.md",),
)
