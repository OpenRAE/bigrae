"""API majors: per-major generation and the later-major migration note (ADR-040-R2, #3076)."""

from __future__ import annotations

import json

import pytest

from shared.api import contract


def _migration_estate(tmp_path, monkeypatch, note) -> None:
    """Write synthetic v1 and v2 artifacts and a v2 migration note."""
    monkeypatch.setattr(contract, "ARTIFACT_DIR", tmp_path)
    old = {"paths": {"/api/v1/items/": {"get": {"operationId": "items_list"}}}}
    new = {"paths": {"/api/v2/items/": {"get": {"operationId": "items_scan"}}}}
    (tmp_path / "v1.json").write_text(json.dumps(old), encoding="utf-8")
    (tmp_path / "v2.json").write_text(json.dumps(new), encoding="utf-8")
    if note is not None:
        (tmp_path / "v2.migration.json").write_text(json.dumps(note), encoding="utf-8")


_COMPLETE_NOTE = {
    "api_major": "v2",
    "replaces": "v1",
    "operations": [{"operation_id": "items_scan", "replaces": "items_list", "change": "Cursor pagination."}],
}


def test_migration_note_accepts_a_complete_note(tmp_path, monkeypatch):
    _migration_estate(tmp_path, monkeypatch, _COMPLETE_NOTE)
    assert contract.check_migration_note("v2") == (True, "")


@pytest.mark.parametrize(
    "note",
    [
        None,
        [],
        {**_COMPLETE_NOTE, "replaces": "v0"},
        {**_COMPLETE_NOTE, "operations": []},
        {**_COMPLETE_NOTE, "operations": [{"operation_id": "items_scan", "replaces": "items_list", "change": " "}]},
        {**_COMPLETE_NOTE, "operations": [{"operation_id": "items_scan", "replaces": "gone_list", "change": "x"}]},
        {**_COMPLETE_NOTE, "operations": [*_COMPLETE_NOTE["operations"], *_COMPLETE_NOTE["operations"]]},
    ],
    ids=["missing", "not-an-object", "wrong-predecessor", "uncovered", "no-change", "unknown-v1", "duplicate"],
)
def test_migration_note_rejects_an_incomplete_note(tmp_path, monkeypatch, note):
    _migration_estate(tmp_path, monkeypatch, note)
    ok, message = contract.check_migration_note("v2")
    assert not ok
    assert message


def test_each_major_generates_only_its_own_operations():
    v1 = json.loads(contract.generate_openapi_document("v1"))
    v2 = json.loads(contract.generate_openapi_document("v2"))
    assert v1["info"]["version"] == "v1" and v2["info"]["version"] == "v2"
    assert all(path.startswith("/api/v1/") for path in v1["paths"])
    assert set(v2["paths"]) == {
        "/api/v2/cms/organizations/{organization_uuid}/packs/",
        "/api/v2/ctf/challenges/{challenge_id}/files/",
        "/api/v2/ctf/communications/target-options/",
        "/api/v2/ctf/communications/targets/",
    }
