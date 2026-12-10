"""Unit tests for the pure ``provisioned_instances`` projection helpers.

The Engine model and services use these helpers to select instance records.
The tests use plain instance dictionaries and check that an empty UUID raises ``ValueError``.
"""

from __future__ import annotations

import pytest

from engine._range_state import (
    find_instance_by_uuid,
)

ATTACKER = {"uuid": "a-1", "role": "attacker", "private_ip": "10.1.0.10"}
VICTIM_1 = {"uuid": "v-1", "role": "victim", "private_ip": "10.1.0.20"}
VICTIM_2 = {"uuid": "v-2", "role": "victim", "private_ip": "10.1.0.21"}
INSTANCES = [ATTACKER, VICTIM_1, VICTIM_2]


class TestFindInstanceByUuid:
    def test_returns_matching_instance(self):
        assert find_instance_by_uuid(INSTANCES, "v-2") is VICTIM_2

    def test_returns_none_when_absent(self):
        assert find_instance_by_uuid(INSTANCES, "missing") is None

    def test_returns_none_for_empty(self):
        assert find_instance_by_uuid(None, "a-1") is None
        assert find_instance_by_uuid([], "a-1") is None

    def test_raises_on_empty_uuid(self):
        with pytest.raises(ValueError, match="uuid is required"):
            find_instance_by_uuid(INSTANCES, "")

    def test_raises_on_none_uuid(self):
        with pytest.raises(ValueError, match="uuid is required"):
            find_instance_by_uuid(INSTANCES, None)
