"""Durable operator custody, interruption, and contention behavior."""

import json
import os
import stat

import pytest

from gcp_inputs import DeploymentInputError


def test_state_retains_identity_and_advances_generation(tmp_path):
    from onprem_state import foundation_state

    with foundation_state(tmp_path / "state", binding="a" * 64) as state:
        installation_id = state.installation_id
        state.checkpoint("admitted")
        assert state.generation == 1
    with foundation_state(tmp_path / "state", binding="a" * 64) as state:
        assert state.installation_id == installation_id
        assert state.generation == 1
        state.checkpoint("host-1")
    payload = json.loads((tmp_path / "state/journal.json").read_text())
    assert payload["generation"] == 2
    assert payload["stage"] == "host-1"
    assert stat.S_IMODE((tmp_path / "state/journal.json").stat().st_mode) == 0o600


def test_changed_inventory_or_release_cannot_reuse_state(tmp_path):
    from onprem_state import foundation_state

    with foundation_state(tmp_path / "state", binding="a" * 64):
        pass
    with pytest.raises(DeploymentInputError), foundation_state(tmp_path / "state", binding="b" * 64):
        pass


def test_lock_contention_refuses_without_changing_journal(tmp_path):
    from onprem_state import foundation_state

    with foundation_state(tmp_path / "state", binding="a" * 64):
        before = (tmp_path / "state/journal.json").read_bytes()
        with pytest.raises(DeploymentInputError), foundation_state(tmp_path / "state", binding="a" * 64):
            pass
        assert (tmp_path / "state/journal.json").read_bytes() == before


def test_interrupted_effect_keeps_write_ahead_stage(tmp_path):
    from onprem_state import foundation_state

    with pytest.raises(RuntimeError), foundation_state(tmp_path / "state", binding="a" * 64) as state:
        state.checkpoint("starting-host-1")
        raise RuntimeError("interruption")
    with foundation_state(tmp_path / "state", binding="a" * 64) as state:
        assert state.stage == "starting-host-1"


@pytest.mark.parametrize("name", ["lock", "journal.json"])
def test_state_symlink_cannot_redirect_custody(tmp_path, name):
    from onprem_state import foundation_state

    root = tmp_path / "state"
    root.mkdir(mode=0o700)
    target = tmp_path / "target"
    target.write_text("private-custody-sentinel")
    (root / name).symlink_to(target)
    with pytest.raises(DeploymentInputError), foundation_state(root, binding="a" * 64):
        pass
    assert target.read_text() == "private-custody-sentinel"


def test_changed_generation_is_not_overwritten(tmp_path):
    from onprem_state import foundation_state

    with foundation_state(tmp_path / "state", binding="a" * 64) as state:
        path = tmp_path / "state/journal.json"
        value = json.loads(path.read_text())
        value["generation"] += 1
        path.write_text(json.dumps(value))
        with pytest.raises(DeploymentInputError):
            state.checkpoint("ready")


def test_state_directory_without_the_exact_private_mode_is_rejected(tmp_path):
    from onprem_state import foundation_state

    root = tmp_path / "state"
    # Custody accepts only mode 0700, so every other mode, including group or other access, is refused.
    root.mkdir(mode=0o500)
    os.chmod(root, 0o500)
    with pytest.raises(DeploymentInputError), foundation_state(root, binding="a" * 64):
        pass
