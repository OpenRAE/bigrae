"""Security and composition policy for the Packer templates (#3063).

`packer validate` proves that a template is valid. It does not prove that a valid
template is safe. These rules read the templates through the python-hcl2 parser
and check parsed attributes and provisioner order. Each rule has a negative case
that a synthetic template must fail.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import hcl2
import pytest

PACKER_DIR = Path(__file__).parent.parent
PROVIDER_DIRS = {"aws": PACKER_DIR, "gcp": PACKER_DIR / "gcp"}

UBUNTU_SERVICES = "scripts/ubuntu/services.sh"
UBUNTU_PHP_FLOOR = "scripts/ubuntu/php-security-floor.sh"
SHARED_CLEANUP = "scripts/common/cleanup.sh"
GCP_IDENTITY_REARM = "gcp/scripts/gdc-cloudinit-datasource.sh"
AWS_ONLY_SCRIPTS = "scripts/aws/"
AWS_WINDOWS_DNS_RESET = "scripts/aws/windows-ec2launch-dns.ps1"
# Uploads, as "source -> guest path", that a script reads when it runs. Each
# download in these scripts is kept only when its pinned SHA-256 or key matches.
WINDOWS_HELPER = "scripts/windows/verified-download.ps1 -> C:\\Windows\\Temp\\verified-download.ps1"
# A script deletes these uploads after it reads them, so each script needs its own upload.
CONSUMED_UPLOADS = frozenset({WINDOWS_HELPER})
LINUX_HELPER = "scripts/common/verified-fetch.sh -> /tmp/shifter-verified-fetch.sh"
CALDERA_LOCKS = (
    "scripts/kali/caldera-requirements.lock -> /tmp/caldera-requirements.lock",
    "scripts/kali/caldera-build-requirements.lock -> /tmp/caldera-build-requirements.lock",
)
REQUIRED_UPLOADS = {
    "scripts/windows/services.ps1": (WINDOWS_HELPER,),
    "scripts/windows/tools.ps1": (WINDOWS_HELPER,),
    "gcp/scripts/dc-prebaked/install-virtio.ps1": (WINDOWS_HELPER,),
    "scripts/ubuntu/tools.sh": (LINUX_HELPER,),
    "scripts/kali/base.sh": (LINUX_HELPER,),
    "scripts/kali/gce-debian-to-kali.sh": (LINUX_HELPER,),
    "scripts/aws/debian-to-kali.sh": (LINUX_HELPER,),
    "scripts/kali/caldera.sh": (LINUX_HELPER, *CALDERA_LOCKS),
}


def _text(value: object) -> object:
    """Return a parsed HCL string without its quotes; keep other values."""
    if isinstance(value, str) and len(value) > 1 and value[0] == value[-1] == '"':
        return value[1:-1]
    return value


@dataclass(frozen=True)
class Source:
    builder: str
    name: str
    attributes: dict


@dataclass(frozen=True)
class Template:
    name: str
    provider: str
    sources: tuple[Source, ...]
    scripts: tuple[str, ...]
    unsupported_scripts: tuple[str, ...] = ()
    # Provisioning steps in order: ("script", path), ("upload", "source -> destination"),
    # or ("inline", commands).
    steps: tuple[tuple[str, str], ...] = ()

    @property
    def is_linux(self) -> bool:
        return any(_text(source.attributes.get("communicator")) != "winrm" for source in self.sources)


def _script_entries(provisioner: dict) -> list[object]:
    """Return the provisioner's script entries as parsed: a literal path or an expression."""
    if "scripts" in provisioner:
        return list(provisioner["scripts"])
    return [provisioner["script"]] if "script" in provisioner else []


def _literal_path(entry: object) -> str | None:
    """Return a literal script path; an expression cannot be checked and returns None."""
    path = _text(entry)
    if not isinstance(path, str) or "${" in path:
        return None
    return path


def load_template(text: str, name: str, provider: str) -> Template:
    """Parse one template into its sources and its ordered provisioner scripts."""
    parsed = hcl2.loads(text)
    sources = tuple(
        Source(_text(builder), _text(source_name), attributes)
        for block in parsed.get("source", [])
        for builder, named in block.items()
        for source_name, attributes in named.items()
    )
    template_dir = PROVIDER_DIRS[provider]

    def relative(path: str) -> str:
        return (template_dir / path).resolve().relative_to(PACKER_DIR.resolve()).as_posix()

    scripts, unsupported, steps = [], [], []
    for build in parsed.get("build", []):
        for provisioner in build.get("provisioner", []):
            for kind, settings in provisioner.items():
                if _text(kind) == "file":
                    source = _literal_path(settings.get("source"))
                    destination = str(_text(settings.get("destination"))).replace("\\\\", "\\")
                    steps.append(("upload", f"{relative(source) if source else source} -> {destination}"))
                if "inline" in settings:
                    steps.append(("inline", str(settings["inline"])))
                for entry in _script_entries(settings):
                    path = _literal_path(entry)
                    if path is None:
                        unsupported.append(str(entry))
                    else:
                        scripts.append(relative(path))
                        steps.append(("script", relative(path)))
    return Template(name, provider, sources, tuple(scripts), tuple(unsupported), tuple(steps))


def script_path_violations(template: Template) -> list[str]:
    """Each script path is a literal, so the provider and ordering rules can read it."""
    return [f"{entry}: a script path must be a literal path" for entry in template.unsupported_scripts]


def required_script_violations(template: Template) -> list[str]:
    """A Linux image is cleaned before capture; ubuntu gets its PHP floor; GCP re-arms cloud-init."""
    if not template.is_linux:
        return []
    required = [SHARED_CLEANUP]
    if template.name == "ubuntu":
        required += [UBUNTU_SERVICES, UBUNTU_PHP_FLOOR]
    if template.provider == "gcp":
        required.append(GCP_IDENTITY_REARM)
    return [
        f"{path} is required in a {template.provider} {template.name} image"
        for path in required
        if path not in template.scripts
    ]


BUILDER_IDENTITY = "${var.builder_service_account_email}"
BUILDER_SCOPES = ["https://www.googleapis.com/auth/userinfo.email"]


def builder_identity_violations(template: Template) -> list[str]:
    """A GCE builder runs as the role-less builder VM identity, with no Cloud API scope (#3063).

    The image-build firewall rules select builder VMs by this identity, so a
    builder with another identity, or with none, has no IAP access and no egress.
    """
    violations = []
    for source in template.sources:
        if source.builder != "googlecompute":
            continue
        attributes = source.attributes
        if _text(attributes.get("service_account_email")) != BUILDER_IDENTITY:
            violations.append(f"{source.name}: service_account_email must be var.builder_service_account_email")
        if [_text(scope) for scope in attributes.get("scopes") or []] != BUILDER_SCOPES:
            violations.append(f"{source.name}: scopes must be only {BUILDER_SCOPES[0]}")
    return violations


def winrm_violations(template: Template) -> list[str]:
    """WinRM carries the Administrator password: verified HTTPS only, from a set value, to the builder only.

    Packer verifies the per-build certificate against the host name it dials. GCP
    builders dial "localhost" through IAP; AWS builders dial the public DNS name.
    """
    violations = []
    for source in template.sources:
        attributes = source.attributes
        if _text(attributes.get("communicator")) != "winrm":
            continue
        if attributes.get("winrm_use_ssl") is not True:
            violations.append(f"{source.name}: winrm_use_ssl must be true")
        if attributes.get("winrm_insecure", False) is not False:
            violations.append(f"{source.name}: winrm_insecure must not skip certificate verification")
        if source.builder == "googlecompute" and attributes.get("use_iap") is not True:
            violations.append(f"{source.name}: use_iap must be true so Packer dials the certificate name")
        if source.builder == "amazon-ebs" and _text(attributes.get("ssh_interface")) != "public_dns":
            violations.append(f"{source.name}: ssh_interface must be public_dns so Packer dials the certificate name")
        if "winrm_password" not in attributes:
            violations.append(f"{source.name}: winrm_password must be set; Packer otherwise reads it from the cloud")
        if template.provider == "aws" and attributes.get("temporary_security_group_source_public_ip") is not True:
            violations.append(f"{source.name}: temporary_security_group_source_public_ip must be true")
    return violations


def linux_builder_violations(template: Template) -> list[str]:
    """An AWS Linux builder terminates on shutdown so an orphaned builder does not keep running."""
    return [
        f"{source.name}: shutdown_behavior must be terminate"
        for source in template.sources
        if source.builder == "amazon-ebs"
        and _text(source.attributes.get("communicator")) != "winrm"
        and _text(source.attributes.get("shutdown_behavior")) != "terminate"
    ]


def provider_script_violations(template: Template) -> list[str]:
    """AWS-only guest changes stay out of GCP images and out of a domain controller's DNS."""
    violations = []
    if template.provider == "gcp":
        violations += [
            f"{path}: AWS-only script in a GCP template"
            for path in template.scripts
            if path.startswith(AWS_ONLY_SCRIPTS)
        ]
    if template.provider == "aws" and template.name.startswith("dc") and AWS_WINDOWS_DNS_RESET in template.scripts:
        violations.append(f"{AWS_WINDOWS_DNS_RESET}: a domain controller owns its DNS configuration")
    return violations


def _order_violation(template: Template, before: str, after: str) -> list[str]:
    """When `before` is provisioned, `after` must follow it."""
    if before not in template.scripts:
        return []
    if after not in template.scripts or template.scripts.index(after) < template.scripts.index(before):
        return [f"{after} must run after {before}"]
    return []


def ordering_violations(template: Template) -> list[str]:
    """A check runs after what it checks, and the identity re-arm runs after the shared cleanup."""
    violations = _order_violation(template, UBUNTU_SERVICES, UBUNTU_PHP_FLOOR)
    if template.provider == "gcp":
        violations += _order_violation(template, SHARED_CLEANUP, GCP_IDENTITY_REARM)
    return violations


def gce_build_binding_violations(template: Template) -> list[str]:
    """A GCE image carries its source revision; the cleanup job finds the build's VM, disk, and image."""
    violations = []
    for source in template.sources:
        if source.builder != "googlecompute":
            continue
        attributes = source.attributes
        labels = {key: _text(value) for key, value in (attributes.get("image_labels") or {}).items()}
        if _text(attributes.get("instance_name")) != "packer-${var.build_id}":
            violations.append(f"{source.name}: instance_name must be packer-${{var.build_id}}")
        if "disk_name" in attributes:
            violations.append(f"{source.name}: disk_name must follow the instance name")
        if labels.get("source-revision") != "${var.source_revision}":
            violations.append(f"{source.name}: image label source-revision must be var.source_revision")
        if labels.get("build-run") != "${var.build_id}":
            violations.append(f"{source.name}: image label build-run must be var.build_id")
    return violations


def required_upload_violations(template: Template) -> list[str]:
    """A script that downloads a build input runs after its download helper and hash locks are uploaded.

    A consumed upload must come after the previous script, because that script deleted it.
    """
    violations = []
    previous_script = -1
    for index, (kind, path) in enumerate(template.steps):
        if kind != "script":
            continue
        for upload in REQUIRED_UPLOADS.get(path, ()):
            start = previous_script + 1 if upload in CONSUMED_UPLOADS else 0
            if ("upload", upload) not in template.steps[start:index]:
                violations.append(f"{path}: upload {upload} before it")
        previous_script = index
    return violations


def sealing_violations(template: Template) -> list[str]:
    """The shared cleanup checks the sealed image, so only the GCP identity re-arm runs after it."""
    if ("script", SHARED_CLEANUP) not in template.steps:
        return []
    last = len(template.steps) - 1 - template.steps[::-1].index(("script", SHARED_CLEANUP))
    allowed = [("script", GCP_IDENTITY_REARM)] if template.provider == "gcp" else []
    return [
        f"{kind} {detail}: only the GCP identity re-arm may run after {SHARED_CLEANUP}"
        for kind, detail in template.steps[last + 1 :]
        if (kind, detail) not in allowed
    ]


TEMPLATE_RULES = (
    script_path_violations,
    required_upload_violations,
    required_script_violations,
    winrm_violations,
    builder_identity_violations,
    linux_builder_violations,
    provider_script_violations,
    ordering_violations,
    sealing_violations,
    gce_build_binding_violations,
)


def sensitive_variable_violations(text: str) -> list[str]:
    """Packer must never print a password variable."""
    violations = []
    for block in hcl2.loads(text).get("variable", []):
        for name, attributes in block.items():
            if _text(name).endswith(("_password", "_pfx")) and attributes.get("sensitive") is not True:
                violations.append(f"{_text(name)}: a password or key variable must be sensitive")
    return violations


def _templates() -> list[Template]:
    return [
        load_template(path.read_text(), path.name.removesuffix(".pkr.hcl"), provider)
        for provider, directory in PROVIDER_DIRS.items()
        for path in sorted(directory.glob("*.pkr.hcl"))
        if path.name != "variables.pkr.hcl"
    ]


@pytest.mark.parametrize("template", _templates(), ids=lambda template: f"{template.provider}-{template.name}")
@pytest.mark.parametrize("rule", TEMPLATE_RULES, ids=lambda rule: rule.__name__)
def test_checked_in_templates_meet_the_policy(template, rule):
    assert rule(template) == []


@pytest.mark.parametrize("directory", PROVIDER_DIRS.values(), ids=PROVIDER_DIRS.keys())
def test_checked_in_password_variables_are_sensitive(directory):
    assert sensitive_variable_violations((directory / "variables.pkr.hcl").read_text()) == []


def test_policy_reads_every_template():
    names = {(template.provider, template.name) for template in _templates()}
    assert {("aws", "windows"), ("aws", "dc-prebaked"), ("gcp", "ubuntu"), ("gcp", "dc-prebaked")} <= names


WINRM_SOURCE = """
source "{builder}" "victim" {{
  communicator  = "winrm"
  {attributes}
}}
"""
AWS_WINRM = (
    "winrm_use_ssl = true\nwinrm_password = var.p\ntemporary_security_group_source_public_ip = true\n"
    'ssh_interface = "public_dns"\n'
)
GCP_WINRM = "winrm_use_ssl = true\nwinrm_password = var.p\nuse_iap = true\n"
GCP_BUILDER = 'source "googlecompute" "ubuntu" {{\n{attributes}}}\n'
GCP_IDENTITY = (
    "service_account_email = var.builder_service_account_email\n"
    'scopes = ["https://www.googleapis.com/auth/userinfo.email"]\n'
)


@pytest.mark.parametrize(
    "attributes",
    [
        GCP_IDENTITY.replace("var.builder_service_account_email", "var.service_account_email"),
        GCP_IDENTITY.replace("service_account_email = var.builder_service_account_email\n", ""),
        GCP_IDENTITY.replace(
            "service_account_email = var.builder_service_account_email\n", "disable_default_service_account = true\n"
        ),
        GCP_IDENTITY.replace("userinfo.email", "cloud-platform"),
        GCP_IDENTITY.replace('"]', '", "https://www.googleapis.com/auth/compute"]'),
        GCP_IDENTITY.replace('scopes = ["https://www.googleapis.com/auth/userinfo.email"]\n', ""),
    ],
    ids=["build-identity", "no-identity", "no-service-account", "cloud-platform", "extra-scope", "default-scopes"],
)
def test_builder_without_the_role_less_identity_fails(attributes):
    template = load_template(GCP_BUILDER.format(attributes=attributes), "ubuntu", "gcp")
    assert builder_identity_violations(template)


def test_builder_with_the_role_less_identity_passes():
    template = load_template(GCP_BUILDER.format(attributes=GCP_IDENTITY), "ubuntu", "gcp")
    assert builder_identity_violations(template) == []


@pytest.mark.parametrize(
    ("provider", "builder", "attributes", "message"),
    [
        ("aws", "amazon-ebs", AWS_WINRM.replace("winrm_use_ssl = true\n", ""), "winrm_use_ssl"),
        ("aws", "amazon-ebs", AWS_WINRM.replace("winrm_use_ssl = true", "winrm_use_ssl = false"), "winrm_use_ssl"),
        ("gcp", "googlecompute", GCP_WINRM.replace("winrm_password = var.p\n", ""), "winrm_password"),
        (
            "aws",
            "amazon-ebs",
            AWS_WINRM.replace("temporary_security_group_source_public_ip = true\n", ""),
            "temporary_security_group",
        ),
        ("aws", "amazon-ebs", AWS_WINRM + "winrm_insecure = true\n", "winrm_insecure"),
        ("gcp", "googlecompute", GCP_WINRM + "winrm_insecure = true\n", "winrm_insecure"),
        ("gcp", "googlecompute", GCP_WINRM.replace("use_iap = true", "use_iap = var.use_internal_ip"), "use_iap"),
        ("gcp", "googlecompute", GCP_WINRM.replace("use_iap = true\n", ""), "use_iap"),
        (
            "aws",
            "amazon-ebs",
            AWS_WINRM.replace('ssh_interface = "public_dns"', 'ssh_interface = "public_ip"'),
            "ssh_interface",
        ),
        ("aws", "amazon-ebs", AWS_WINRM.replace('ssh_interface = "public_dns"\n', ""), "ssh_interface"),
    ],
)
def test_winrm_without_verified_encryption_password_or_source_restriction_fails(provider, builder, attributes, message):
    template = load_template(WINRM_SOURCE.format(builder=builder, attributes=attributes), "windows", provider)
    assert [violation for violation in winrm_violations(template) if message in violation]


@pytest.mark.parametrize(
    ("provider", "builder", "attributes"), [("aws", "amazon-ebs", "AWS"), ("gcp", "googlecompute", "GCP")]
)
def test_verified_winrm_source_passes(provider, builder, attributes):
    text = WINRM_SOURCE.format(builder=builder, attributes=AWS_WINRM if attributes == "AWS" else GCP_WINRM)
    assert winrm_violations(load_template(text, "windows", provider)) == []


def _provisioning_build(*steps: str) -> str:
    blocks = []
    for step in steps:
        if step.startswith("upload "):
            source, destination = step.removeprefix("upload ").split(" -> ")
            escaped = destination.replace("\\", "\\\\")
            blocks.append(f'  provisioner "file" {{\n    source = "{source}"\n    destination = "{escaped}"\n  }}\n')
        else:
            kind = "powershell" if step.endswith(".ps1") else "shell"
            blocks.append(f'  provisioner "{kind}" {{\n    script = "{step}"\n  }}\n')
    return "build {\n" + "".join(blocks) + "}\n"


@pytest.mark.parametrize(
    ("image_type", "steps"),
    [
        ("windows", ["scripts/windows/services.ps1"]),
        ("windows", [f"upload {WINDOWS_HELPER}", "scripts/windows/services.ps1", "scripts/windows/tools.ps1"]),
        ("windows", ["scripts/windows/tools.ps1", f"upload {WINDOWS_HELPER}"]),
        ("windows", ["upload scripts/windows/verified-download.ps1 -> C:\\Temp\\x.ps1", "scripts/windows/tools.ps1"]),
        ("ubuntu", ["scripts/ubuntu/tools.sh"]),
        ("kali", [f"upload {LINUX_HELPER}", "scripts/kali/caldera.sh"]),
        ("kali", [f"upload {LINUX_HELPER}", f"upload {CALDERA_LOCKS[0]}", "scripts/kali/caldera.sh"]),
        ("kali", ["scripts/aws/debian-to-kali.sh", f"upload {LINUX_HELPER}"]),
    ],
)
def test_download_before_its_helper_and_locks_are_uploaded_fails(image_type, steps):
    template = load_template(_provisioning_build(*steps), image_type, "aws")
    assert required_upload_violations(template)


@pytest.mark.parametrize(
    ("image_type", "steps"),
    [
        ("windows", [f"upload {WINDOWS_HELPER}", "scripts/windows/services.ps1"]),
        (
            "windows",
            [
                f"upload {WINDOWS_HELPER}",
                "scripts/windows/services.ps1",
                f"upload {WINDOWS_HELPER}",
                "scripts/windows/tools.ps1",
            ],
        ),
        ("kali", [f"upload {LINUX_HELPER}", "scripts/aws/debian-to-kali.sh", "scripts/kali/base.sh"]),
        ("kali", [f"upload {LINUX_HELPER}", *(f"upload {lock}" for lock in CALDERA_LOCKS), "scripts/kali/caldera.sh"]),
    ],
)
def test_download_after_its_uploads_passes(image_type, steps):
    template = load_template(_provisioning_build(*steps), image_type, "aws")
    assert required_upload_violations(template) == []


@pytest.mark.parametrize("attributes", ['shutdown_behavior = "stop"', ""])
def test_aws_linux_builder_that_does_not_terminate_fails(attributes):
    template = load_template(f'source "amazon-ebs" "kali" {{\n{attributes}\n}}\n', "kali", "aws")
    assert linux_builder_violations(template) == ["kali: shutdown_behavior must be terminate"]


def _build(*scripts: str) -> str:
    listed = ", ".join(f'"{script}"' for script in scripts)
    return f'build {{\n  provisioner "shell" {{\n    scripts = [{listed}]\n  }}\n}}\n'


def test_aws_script_in_gcp_template_fails():
    template = load_template(_build("../scripts/aws/linux-resolved-dns.sh"), "kali", "gcp")
    assert provider_script_violations(template) == [
        "scripts/aws/linux-resolved-dns.sh: AWS-only script in a GCP template"
    ]


def test_dns_reset_in_aws_domain_controller_fails():
    text = 'build {\n  provisioner "powershell" {\n    script = "scripts/aws/windows-ec2launch-dns.ps1"\n  }\n}\n'
    assert provider_script_violations(load_template(text, "dc-prebaked", "aws"))
    assert provider_script_violations(load_template(text, "windows", "aws")) == []


@pytest.mark.parametrize(
    ("provider", "scripts", "message"),
    [
        ("aws", ["scripts/ubuntu/php-security-floor.sh", "scripts/ubuntu/services.sh"], UBUNTU_PHP_FLOOR),
        ("aws", ["scripts/ubuntu/services.sh"], UBUNTU_PHP_FLOOR),
        ("gcp", ["scripts/gdc-cloudinit-datasource.sh", "../scripts/common/cleanup.sh"], GCP_IDENTITY_REARM),
        ("gcp", ["../scripts/common/cleanup.sh"], GCP_IDENTITY_REARM),
    ],
)
def test_check_before_its_subject_or_missing_check_fails(provider, scripts, message):
    template = load_template(_build(*scripts), "ubuntu", provider)
    assert [violation for violation in ordering_violations(template) if violation.startswith(message)]


GCE_SOURCE = """
source "googlecompute" "ubuntu" {{
  {attributes}
}}
"""
GCE_BINDING = {
    "instance_name": 'instance_name = "packer-${var.build_id}"',
    "labels": "image_labels = {\n  source-revision = var.source_revision\n  build-run = var.build_id\n}",
}


@pytest.mark.parametrize(
    ("attributes", "message"),
    [
        (GCE_BINDING["labels"], "instance_name"),
        (GCE_BINDING["instance_name"] + "\n" + GCE_BINDING["labels"] + '\ndisk_name = "other"', "disk_name"),
        (GCE_BINDING["instance_name"] + "\nimage_labels = {\n  build-run = var.build_id\n}", "source-revision"),
        (GCE_BINDING["instance_name"] + "\nimage_labels = {\n  source-revision = var.source_revision\n}", "build-run"),
    ],
)
def test_gce_source_without_build_binding_fails(attributes, message):
    template = load_template(GCE_SOURCE.format(attributes=attributes), "ubuntu", "gcp")
    assert any(message in violation for violation in gce_build_binding_violations(template))


@pytest.mark.parametrize("sensitive", ["sensitive = false", ""])
def test_password_variable_that_is_not_sensitive_fails(sensitive):
    text = f'variable "dc_dsrm_password" {{\n  type = string\n  {sensitive}\n}}\n'
    assert sensitive_variable_violations(text) == ["dc_dsrm_password: a password or key variable must be sensitive"]


def test_key_variable_that_is_not_sensitive_fails():
    text = 'variable "winrm_tls_pfx" {\n  type = string\n}\n'
    assert sensitive_variable_violations(text) == ["winrm_tls_pfx: a password or key variable must be sensitive"]


def test_interpolated_script_path_fails():
    text = 'build {\n  provisioner "shell" {\n    scripts = [var.extra, "scripts/common/cleanup.sh"]\n  }\n}\n'
    template = load_template(text, "kali", "aws")
    assert script_path_violations(template) == ["${var.extra}: a script path must be a literal path"]


LINUX_SOURCE = 'source "googlecompute" "ubuntu" {\n  communicator = "ssh"\n}\n'


@pytest.mark.parametrize(
    ("name", "provider", "scripts", "missing"),
    [
        ("kali", "aws", [], [SHARED_CLEANUP]),
        ("ubuntu", "aws", ["scripts/common/cleanup.sh"], [UBUNTU_SERVICES, UBUNTU_PHP_FLOOR]),
        ("kali", "gcp", [], [SHARED_CLEANUP, GCP_IDENTITY_REARM]),
        ("kali", "gcp", ["../scripts/common/cleanup.sh"], [GCP_IDENTITY_REARM]),
    ],
)
def test_linux_image_without_a_required_script_fails(name, provider, scripts, missing):
    text = LINUX_SOURCE + (_build(*scripts) if scripts else "")
    template = load_template(text, name, provider)
    assert [violation.split(" is required")[0] for violation in required_script_violations(template)] == missing


def test_windows_image_needs_no_linux_script():
    text = 'source "googlecompute" "windows" {\n  communicator = "winrm"\n}\n'
    assert required_script_violations(load_template(text, "windows", "gcp")) == []


INLINE_AFTER_CLEANUP = (
    'build {\n  provisioner "shell" {\n    scripts = ["scripts/common/cleanup.sh"]\n  }\n'
    '  provisioner "shell" {\n    inline = ["echo kali:kali | chpasswd"]\n  }\n}\n'
)


@pytest.mark.parametrize(
    ("provider", "text"),
    [
        ("aws", _build("scripts/common/cleanup.sh", "scripts/kali/base.sh")),
        ("aws", INLINE_AFTER_CLEANUP),
        (
            "gcp",
            _build("../scripts/common/cleanup.sh", "scripts/gdc-cloudinit-datasource.sh", "../scripts/kali/base.sh"),
        ),
    ],
)
def test_step_after_the_sealing_cleanup_fails(provider, text):
    template = load_template(LINUX_SOURCE + text, "kali", provider)
    assert len(sealing_violations(template)) == 1


@pytest.mark.parametrize(
    ("provider", "scripts"),
    [
        ("aws", ["scripts/kali/base.sh", "scripts/common/cleanup.sh"]),
        ("gcp", ["../scripts/kali/base.sh", "../scripts/common/cleanup.sh", "scripts/gdc-cloudinit-datasource.sh"]),
    ],
)
def test_cleanup_last_or_before_the_gcp_re_arm_passes(provider, scripts):
    assert sealing_violations(load_template(LINUX_SOURCE + _build(*scripts), "kali", provider)) == []
