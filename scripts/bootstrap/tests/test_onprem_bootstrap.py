"""The P02 command stays separate from application installation authority."""

from pathlib import Path

import pytest
import yaml

from gcp_inputs import DeploymentInputError


def test_deploy_parser_recognizes_foundation_without_cloud_flags():
    import cli

    args = cli._build_parser().parse_args(
        [
            "onprem-bootstrap",
            "--inputs",
            "/operator/inputs",
            "--release",
            "/operator/release",
            "--state",
            "/operator/state",
        ]
    )
    assert args.command == "onprem-bootstrap"
    assert args.inputs == "/operator/inputs"


def test_contract_only_inputs_fail_before_process_or_state_effects(tmp_path):
    from onprem_bootstrap import run_bootstrap

    source = Path(__file__).resolve().parents[3] / "shifter/installation/examples/onprem.yaml"
    (tmp_path / "bigrae.yaml").write_text(source.read_text())

    class NoEffects:
        def run(self, *args, **kwargs):
            pytest.fail("contract-only settings reached the process boundary")

    with pytest.raises(DeploymentInputError):
        run_bootstrap(tmp_path, tmp_path / "release", tmp_path / "state", runner=NoEffects())
    assert not (tmp_path / "state").exists()


def test_host_configuration_has_restricted_defaults_and_explicit_cni():
    from installation.settings_onprem import OnpremSettings

    from onprem_config import pod_security_configuration, rke2_config

    source = Path(__file__).resolve().parents[3] / "shifter/installation/examples/onprem.yaml"
    data = yaml.safe_load(source.read_text())["settings"]
    for index, host in enumerate(data["inventory"]["platform_hosts"]):
        host.update(platform_address=f"192.0.2.{18 + index}", platform_interface="enp2s0")
    settings = OnpremSettings.model_validate(data)
    configuration = rke2_config(settings, settings.inventory.platform_hosts[0], joining=True)
    assert configuration["cni"] == "cilium"
    assert configuration["disable-kube-proxy"] is False
    assert configuration["server"] == "https://192.0.2.17:9345"
    assert configuration["token-file"] == "/etc/bigrae/secure-join-token"
    assert configuration["secrets-encryption-provider"] == "aescbc"
    # Only reviewed system duties may run; RKE2 packages this chart outside them.
    assert "rke2-runtimeclasses" in configuration["disable"]
    psa = pod_security_configuration()["plugins"][0]["configuration"]
    assert psa["defaults"]["enforce"] == "restricted"
    assert all(not value for value in psa["exemptions"].values())


def test_release_custody_covers_systemd_and_cis_inputs(tmp_path):
    import hashlib
    import io
    import tarfile

    from onprem_bootstrap import release_files

    path = tmp_path / "rke2.tar.gz"
    values = {
        "bin/rke2": b"executable",
        "lib/systemd/system/rke2-server.service": b"service",
        "share/rke2/rke2-cis-sysctl.conf": b"sysctl",
    }
    with tarfile.open(path, "w:gz") as archive:
        for name, value in values.items():
            entry = tarfile.TarInfo(name)
            entry.size = len(value)
            archive.addfile(entry, io.BytesIO(value))
    assert release_files(path) == {
        "/usr/local/" + name: hashlib.sha256(value).hexdigest() for name, value in values.items()
    }


@pytest.mark.parametrize("name", ["../bin/rke2", "/bin/rke2", "etc/service"])
def test_release_archive_cannot_escape_installation_namespace(tmp_path, name):
    import tarfile

    from onprem_bootstrap import release_files

    path = tmp_path / "rke2.tar.gz"
    with tarfile.open(path, "w:gz") as archive:
        archive.addfile(tarfile.TarInfo(name))
    with pytest.raises(DeploymentInputError, match="unsafe"):
        release_files(path)


def _system_configuration(static_images):
    digest = "@sha256:" + "b" * 64
    return {
        "images": {
            name: ["registry.example.invalid/" + name + digest]
            for name in ("cilium", "cilium-operator", "coredns", "coredns-autoscaler", "helm-cilium", "helm-coredns")
        },
        "static_images": {name: "registry.example.invalid/" + name + digest for name in static_images},
        "cilium_values": {},
        "coredns_values": {},
    }


STATIC_KEYS = (
    "kube-apiserver-image",
    "kube-controller-manager-image",
    "kube-scheduler-image",
    "kube-proxy-image",
    "etcd-image",
    "pause-image",
    "helm-job-image",
)


def test_system_configuration_pins_every_static_image(tmp_path):
    import json

    from onprem_bootstrap import load_system_configuration

    path = tmp_path / "system-configuration.json"
    path.write_text(json.dumps(_system_configuration(STATIC_KEYS)))
    assert set(load_system_configuration(path)["static_images"]) == set(STATIC_KEYS)


def test_system_configuration_refuses_a_runtime_image_override(tmp_path):
    """RKE2 finds its runtime image in the verified archive only by its built-in tag."""
    import json

    from onprem_bootstrap import load_system_configuration

    path = tmp_path / "system-configuration.json"
    path.write_text(json.dumps(_system_configuration((*STATIC_KEYS, "runtime-image"))))
    with pytest.raises(DeploymentInputError, match="incomplete or malformed"):
        load_system_configuration(path)


def _foundation_settings():
    from installation.settings_onprem import OnpremSettings

    source = Path(__file__).resolve().parents[3] / "shifter/installation/examples/onprem.yaml"
    data = yaml.safe_load(source.read_text())["settings"]
    for index, host in enumerate(data["inventory"]["platform_hosts"]):
        host.update(platform_address=f"192.0.2.{18 + index}", platform_interface=f"enp{2 + index}s0")
    data["foundation"] = {
        "operator_user": "installer",
        "operator_cidrs": ["192.0.2.0/28"],
        "dns_servers": ["192.0.2.6"],
        "time_servers": ["192.0.2.7"],
        "mtu": 1500,
    }
    return OnpremSettings.model_validate(data)


def test_service_drop_ins_are_readable_only_by_their_unprivileged_daemon_groups(tmp_path):
    """systemd-timesyncd and systemd-resolved run as their own users and must read these files."""
    from onprem_bootstrap import _host_files

    settings = _foundation_settings()
    templates = _system_configuration(STATIC_KEYS)
    files = _host_files(tmp_path, settings, settings.inventory.platform_hosts[0], templates, "token", True)
    access = {item["dest"]: (item["mode"], item["group"]) for item in files}
    services = {
        "/etc/systemd/timesyncd.conf.d/bigrae.conf": ("0640", "systemd-timesync"),
        "/etc/systemd/resolved.conf.d/bigrae.conf": ("0640", "systemd-resolve"),
    }
    assert {dest: value for dest, value in access.items() if dest in services} == services
    assert all(value == ("0600", "root") for dest, value in access.items() if dest not in services)


def test_overlay_ingress_is_accepted_only_through_the_encrypted_path():
    """Cilium carries VXLAN inside WireGuard; plaintext VXLAN on the platform link is dropped."""
    from onprem_config import firewall_configuration

    settings = _foundation_settings()
    host = settings.inventory.platform_hosts[1]
    peers = "{ 192.0.2.18, 192.0.2.19, 192.0.2.20 }"
    rules = [line.strip() for line in firewall_configuration(settings, host).splitlines()]
    input_rules = rules[rules.index("chain input {") : rules.index("chain output {")]
    overlay = [rule for rule in input_rules if "8472" in rule or "51871" in rule]
    assert overlay == [
        f'iifname "enp3s0" ip saddr {peers} udp dport 51871 accept',
        f'iifname "cilium_wg0" ip saddr {peers} udp dport 8472 accept',
    ]


def test_cilium_drops_unencrypted_pod_ingress():
    from onprem_native import cilium_values

    values = cilium_values(_foundation_settings(), {"cilium_values": {"encryption": {"enabled": False}}})
    assert values["encryption"] == {
        "enabled": True,
        "type": "wireguard",
        "nodeEncryption": True,
        "strictMode": {"ingress": {"enabled": True}},
    }


def test_rke2_requires_an_active_host_firewall(tmp_path):
    from onprem_bootstrap import _host_files

    settings = _foundation_settings()
    templates = _system_configuration(STATIC_KEYS)
    files = _host_files(tmp_path, settings, settings.inventory.platform_hosts[0], templates, "token", False)
    drop_in = next(item for item in files if item["dest"] == "/etc/systemd/system/rke2-server.service.d/bigrae.conf")
    lines = Path(drop_in["src"]).read_text().splitlines()
    assert lines[0] == "[Unit]"
    assert "Requires=bigrae-foundation-firewall.service" in lines
    assert "After=bigrae-foundation-firewall.service" in lines


def _run_cli(monkeypatch, capsys, tmp_path, failure=None, *, root=None, inputs=None):
    import sys

    import cli
    import onprem_bootstrap

    if failure is not None:
        monkeypatch.setattr(onprem_bootstrap, "run_bootstrap", failure)
    if root is None:
        monkeypatch.delenv("BIGRAE_ONPREM_ROOT", raising=False)
    else:
        monkeypatch.setenv("BIGRAE_ONPREM_ROOT", str(root))
    inputs = tmp_path if inputs is None else inputs
    argv = ["cli", "onprem-bootstrap", "--inputs", str(inputs), "--release", str(tmp_path / "release")]
    monkeypatch.setattr(sys, "argv", [*argv, "--state", str(tmp_path / "state")])
    with pytest.raises(SystemExit) as exit_info:
        cli.main()
    assert exit_info.value.code == 1
    return capsys.readouterr().err


def _unreachable(inputs, release, state_root):
    raise AssertionError("bootstrap must not start")


def test_cli_requires_an_operator_root(monkeypatch, capsys, tmp_path):
    message = _run_cli(monkeypatch, capsys, tmp_path, _unreachable)
    assert "Reason: BIGRAE_ONPREM_ROOT must name an existing absolute operator directory" in message


def test_cli_refuses_a_path_outside_the_operator_root(monkeypatch, capsys, tmp_path):
    root = tmp_path / "root"
    root.mkdir()
    message = _run_cli(monkeypatch, capsys, tmp_path, _unreachable, root=root, inputs=root)
    assert "Reason: bootstrap paths must stay inside BIGRAE_ONPREM_ROOT" in message
    assert str(tmp_path) not in message


def test_cli_refuses_a_linked_path_inside_the_operator_root(monkeypatch, capsys, tmp_path):
    link = tmp_path / "linked-inputs"
    link.symlink_to(tmp_path / "release", target_is_directory=True)
    message = _run_cli(monkeypatch, capsys, tmp_path, _unreachable, root=tmp_path, inputs=link)
    assert "Reason: bootstrap paths must not be symbolic links" in message


def test_cli_passes_resolved_paths_inside_the_operator_root(monkeypatch, capsys, tmp_path):
    seen = []

    def failure(inputs, release, state_root):
        seen.extend((inputs, release, state_root))
        raise OSError("stop")

    _run_cli(monkeypatch, capsys, tmp_path, failure, root=tmp_path, inputs=tmp_path / "inputs" / ".." / "inputs")
    assert seen == [tmp_path / "inputs", tmp_path / "release", tmp_path / "state"]


def test_cli_reports_a_preflight_refusal_reason(monkeypatch, capsys, tmp_path):
    source = Path(__file__).resolve().parents[3] / "shifter/installation/examples/onprem.yaml"
    (tmp_path / "bigrae.yaml").write_text(source.read_text())
    message = _run_cli(monkeypatch, capsys, tmp_path, root=tmp_path)
    assert "readiness remains closed" in message
    assert "Reason: " in message
    assert "stage" not in message


def test_cli_reports_the_stage_without_child_output(monkeypatch, capsys, tmp_path):
    from gcp_process import GcpCommandError
    from onprem_state import foundation_state

    def failure(inputs, release, state_root):
        with foundation_state(state_root, binding="a" * 64) as state:
            state.checkpoint("configured-platform-1")
        raise GcpCommandError("ansible-playbook -i failed with exit status 2: secret child output")

    message = _run_cli(monkeypatch, capsys, tmp_path, failure, root=tmp_path)
    assert "Reason: a host or cluster command failed" in message
    assert "Last recorded stage: configured-platform-1" in message
    assert "secret" not in message


def test_cli_never_prints_rejected_input_values(monkeypatch, capsys, tmp_path):
    from pydantic import BaseModel

    class Model(BaseModel):
        port: int

    def failure(inputs, release, state_root):
        Model(port="private-value")

    message = _run_cli(monkeypatch, capsys, tmp_path, failure, root=tmp_path)
    assert "Reason: an input does not match its schema" in message
    assert "private-value" not in message


def test_foundation_refusals_are_literal_value_free_messages():
    """The CLI prints these reasons, so they must never interpolate runtime values."""
    import ast

    root = Path(__file__).resolve().parents[1]
    for path in [*root.glob("onprem_*.py"), *root.glob("onprem/*.py")]:
        for node in ast.walk(ast.parse(path.read_text())):
            if isinstance(node, ast.Call) and getattr(node.func, "id", None) == "DeploymentInputError":
                assert len(node.args) == 1 and isinstance(node.args[0], ast.Constant), f"{path.name}:{node.lineno}"
