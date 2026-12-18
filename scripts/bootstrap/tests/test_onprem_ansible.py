"""The shipped role must pass Ansible's native parser in the normal test lane."""

import json
import os
import subprocess
from pathlib import Path


def test_native_ansible_syntax_with_only_owned_configuration(tmp_path):
    source = Path(__file__).resolve().parents[1] / "onprem"
    inventory = tmp_path / "inventory.json"
    inventory.write_text(json.dumps({"platform": {"hosts": {"platform-1": {"ansible_connection": "local"}}}}))
    result = subprocess.run(
        ["ansible-playbook", "--syntax-check", "-i", str(inventory), str(source / "platform.yaml")],
        env={
            "PATH": os.environ["PATH"],
            "HOME": str(tmp_path),
            "ANSIBLE_CONFIG": str(source / "ansible.cfg"),
            "ANSIBLE_ROLES_PATH": str(source / "roles"),
            "ANSIBLE_COLLECTIONS_PATH": str(tmp_path / "collections"),
            "ANSIBLE_LOCAL_TEMP": str(tmp_path / "ansible-tmp"),
        },
        cwd=tmp_path,
        check=False,
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert result.returncode == 0, result.stderr


def test_converging_readbacks_retry_within_a_bound():
    """A joining server reports encryption status only after it converges with its peers."""
    import yaml

    tasks = yaml.safe_load(
        (Path(__file__).resolve().parents[1] / "onprem/roles/platform_host/tasks/main.yaml").read_text()
    )
    for name in ("Require synchronized host time", "Require active and consistent Kubernetes Secret encryption"):
        task = next(item for item in tasks if item["name"] == name)
        assert task.get("until") and 1 <= task["retries"] <= 120 and 1 <= task["delay"] <= 10, name


def test_service_drop_in_directories_admit_only_their_service_group_and_files_take_listed_access():
    import yaml

    tasks = yaml.safe_load(
        (Path(__file__).resolve().parents[1] / "onprem/roles/platform_host/tasks/main.yaml").read_text()
    )
    service = next(item for item in tasks if item["name"] == "Create service configuration directories")
    assert service["ansible.builtin.file"]["mode"] == "0750"
    assert service["ansible.builtin.file"]["group"] == "{{ item.group }}"
    assert {(item["path"], item["group"]) for item in service["loop"]} == {
        ("/etc/systemd/timesyncd.conf.d", "systemd-timesync"),
        ("/etc/systemd/resolved.conf.d", "systemd-resolve"),
    }
    private = next(item for item in tasks if item["name"] == "Create private foundation configuration directories")
    assert not set(private["loop"]) & {item["path"] for item in service["loop"]}
    install = next(item for item in tasks if item["name"] == "Install private host and RKE2 configuration")
    assert install["ansible.builtin.copy"]["mode"] == "{{ item.mode }}"
    assert install["ansible.builtin.copy"]["group"] == "{{ item.group }}"


def test_rke2_unit_drop_in_directory_exists_before_files_are_installed():
    import yaml

    tasks = yaml.safe_load(
        (Path(__file__).resolve().parents[1] / "onprem/roles/platform_host/tasks/main.yaml").read_text()
    )
    names = [item["name"] for item in tasks]
    private = tasks[names.index("Create private foundation configuration directories")]
    assert "/etc/systemd/system/rke2-server.service.d" in private["loop"]
    assert names.index("Create private foundation configuration directories") < names.index(
        "Install private host and RKE2 configuration"
    )


def test_openbao_ansible_playbook_syntax_and_nonroot_directory_custody(tmp_path):
    import yaml

    source = Path(__file__).resolve().parents[1] / "onprem"
    inventory = tmp_path / "inventory.json"
    inventory.write_text(json.dumps({"platform": {"hosts": {"platform-1": {"ansible_connection": "local"}}}}))
    result = subprocess.run(
        ["ansible-playbook", "--syntax-check", "-i", str(inventory), str(source / "openbao.yaml")],
        env={
            "PATH": os.environ["PATH"],
            "HOME": str(tmp_path),
            "ANSIBLE_CONFIG": str(source / "ansible.cfg"),
            "ANSIBLE_ROLES_PATH": str(source / "roles"),
            "ANSIBLE_COLLECTIONS_PATH": str(tmp_path / "collections"),
            "ANSIBLE_LOCAL_TEMP": str(tmp_path / "ansible-tmp"),
        },
        cwd=tmp_path,
        check=False,
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert result.returncode == 0, result.stderr
    tasks = yaml.safe_load((source / "roles/openbao_host/tasks/main.yaml").read_text())
    names = [item["name"] for item in tasks]
    assert names.index("Refuse foreign host UID 64320 assignment") < names.index(
        "Reserve dedicated locked host UID 64320 for OpenBao storage"
    )
    assert names.index("Refuse foreign host GID 64320 assignment") < names.index(
        "Reserve dedicated host GID 64320 for OpenBao storage"
    )
    dirs = next(item for item in tasks if item["name"] == "Create private non-root OpenBao Raft and audit directories")
    assert dirs["ansible.builtin.file"]["owner"] == "64320"
    assert dirs["ansible.builtin.file"]["group"] == "64320"
    assert dirs["ansible.builtin.file"]["mode"] == "0700"
    assert dirs["ansible.builtin.file"]["follow"] is False
