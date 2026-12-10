"""The one authorization surface inventory matches the live production sources.

Each test reads only ``identity_authorization_surfaces.json`` and a live
source: the generated OpenAPI document, ``ctf.urls``, the WebSocket routes,
the policy admin site, the management command files, the CTF scheduler task
types and handlers, or the shared action catalog. An inventory row records a
classification. It is not admission evidence.
"""

import json
from pathlib import Path

from shared.api.contract import generate_openapi_document
from shared.authorization import ACTION_CATALOG

INVENTORY = Path(__file__).with_name("identity_authorization_surfaces.json")
SCHEMA = "shifter.identity-authorization-surfaces/v2"
METHODS = {"get", "post", "put", "patch", "delete", "head", "options", "trace"}
CLOSED_HTTP_DECISIONS = {"registered-action", "authenticated-platform-contract", "exempt:cms_model_access"}
OWNED_PREFIXES = ("/api/v1/cms/", "/api/v1/ctf/", "/api/v1/mission-control/")
CTF_PREFIX = "/api/v1/ctf/"
CTF_TARGETS = {"event", "parent", "range"}
CTF_SELECTORS = {
    "validated_parent_placement",
    "file_audience",
    "campaign_recipient_details",
    "publication_or_current_policy_or_participation",
    "content_image_audience",
    "organizer_alert_action",
}
CTF_EXEMPTIONS = {"scoreboard_publication", "cms_model_access"}
BROWSER_ROUTE_DECISIONS = {"spa_shell", "public_registration", "login", "temporary_login"}
SCHEDULER_DECISIONS = {"system_event_lifecycle", "reauthorize_initiator", "retired"}
CATALOG = {action.code: action for action in ACTION_CATALOG}


def _inventory() -> dict:
    return json.loads(INVENTORY.read_text(encoding="utf-8"))


def _http_rows() -> list[dict]:
    return _inventory()["http"]


def _non_http_rows() -> list[dict]:
    return _inventory()["non_http"]


def _actions(decision: str) -> list[str]:
    actions = decision.split("|")
    assert all(actions), decision
    unknown = [action for action in actions if action not in CATALOG]
    assert not unknown, f"{decision}: {unknown} not in ACTION_CATALOG"
    return actions


def _parse_scope(row: dict) -> tuple[str, dict[str, str]]:
    """Parse ``sql:<locator>`` followed by ``;selector=`` or ``;exemption=`` parts."""
    operation_id = row["operation_id"]
    head, *parts = row["authority"]["scope"].split(";")
    kind, separator, locator = head.partition(":")
    assert kind == "sql" and separator and locator, operation_id
    qualifiers: dict[str, str] = {}
    for part in parts:
        key, separator, value = part.partition("=")
        assert separator and value, f"{operation_id}: malformed scope part {part!r}"
        assert key in {"selector", "exemption"}, f"{operation_id}: unknown scope key {key!r}"
        assert key not in qualifiers, f"{operation_id}: repeated scope key {key!r}"
        qualifiers[key] = value
    return locator, qualifiers


def test_inventory_has_one_schema_and_no_historical_copy() -> None:
    inventory = _inventory()
    assert set(inventory) == {"schema", "http", "non_http"}
    assert inventory["schema"] == SCHEMA


def test_http_rows_equal_the_generated_openapi_operations() -> None:
    rows = _http_rows()
    current = json.loads(generate_openapi_document())
    current_keys = {
        (path, method.upper(), operation["operationId"])
        for path, path_item in current["paths"].items()
        for method, operation in path_item.items()
        if method in METHODS
    }
    recorded = [(row["path"], row["method"], row["operation_id"]) for row in rows]
    assert len(recorded) == len(set(recorded))
    assert set(recorded) == current_keys
    assert all(set(row) == {"path", "method", "operation_id", "authority"} for row in rows)
    assert all(set(row["authority"]) == {"decision", "target", "scope"} for row in rows)


def test_http_decisions_are_closed_or_registered_action_lists() -> None:
    for row in _http_rows():
        decision = row["authority"]["decision"]
        if decision not in CLOSED_HTTP_DECISIONS:
            _actions(decision)
        if row["path"].startswith("/api/v1/model-access/"):
            assert decision != "authenticated-platform-contract", row["operation_id"]


def test_owned_service_operations_have_exact_action_target_and_locator() -> None:
    for row in _http_rows():
        if not row["path"].startswith(OWNED_PREFIXES):
            continue
        authority = row["authority"]
        operation_id = row["operation_id"]
        locator, qualifiers = _parse_scope(row)
        if row["path"].startswith(CTF_PREFIX) and authority["decision"] == "exempt:cms_model_access":
            assert authority["target"] == "none", operation_id
            assert locator == "none", operation_id
            assert qualifiers == {"exemption": "cms_model_access"}, operation_id
            continue
        assert authority["decision"] not in CLOSED_HTTP_DECISIONS, operation_id
        _actions(authority["decision"])
        assert authority["target"] != "none", operation_id
        assert locator != "none", operation_id


def test_ctf_operations_have_valid_target_selector_and_exemption() -> None:
    for row in _http_rows():
        if not row["path"].startswith(CTF_PREFIX):
            continue
        authority = row["authority"]
        operation_id = row["operation_id"]
        _locator, qualifiers = _parse_scope(row)
        exemption = qualifiers.get("exemption")
        if exemption is not None:
            assert exemption in CTF_EXEMPTIONS, operation_id
        if authority["decision"] == "exempt:cms_model_access":
            continue
        actions = _actions(authority["decision"])
        assert authority["target"] in CTF_TARGETS, operation_id
        for action in actions:
            assert authority["target"] == "parent" or CATALOG[action].target_type == authority["target"], (
                operation_id,
                action,
            )
        if len(actions) > 1:
            assert qualifiers.get("selector") in CTF_SELECTORS, operation_id
        if exemption is not None:
            assert qualifiers.get("selector") == "publication_or_current_policy_or_participation", operation_id


def test_reviewed_ctf_scoreboard_and_recipient_authority_is_pinned() -> None:
    rows = {row["operation_id"]: row for row in _http_rows()}
    scoreboard = rows["ctf_events_scoreboard_retrieve"]
    assert scoreboard["authority"]["decision"] == "event.read|event.participate"
    assert _parse_scope(scoreboard)[1]["exemption"] == "scoreboard_publication"
    recipients = rows["ctf_communications_recipients_list"]
    assert recipients["authority"]["decision"] == "event.manage_communications|event.manage_participants"
    assert _parse_scope(recipients)[1]["selector"] == "campaign_recipient_details"


def test_non_http_effect_categories_have_explicit_decision_target_scope_and_disposition() -> None:
    rows = _non_http_rows()
    assert len(rows) >= 60
    assert len(rows) == len({(row["kind"], row["surface"]) for row in rows})
    assert all(set(row) == {"kind", "surface", "disposition", "decision", "target", "scope"} for row in rows)
    assert all(row["disposition"] in {"retained", "retired"} for row in rows)


def test_non_http_action_decisions_are_registered_actions() -> None:
    for row in _non_http_rows():
        if "." in row["decision"]:
            _actions(row["decision"])


def test_every_repository_management_command_is_an_exact_inventory_surface() -> None:
    platform = Path(__file__).resolve().parents[2]
    expected = {
        f"{path.relative_to(platform).parts[0]}:{path.stem}"
        for path in platform.glob("*/management/commands/*.py")
        if path.name != "__init__.py"
    }
    recorded = {row["surface"] for row in _non_http_rows() if row["kind"] == "management-command"}
    assert recorded == expected


def test_every_named_ctf_browser_route_is_an_inventory_surface() -> None:
    from ctf.urls import urlpatterns

    rows = [row for row in _non_http_rows() if row["kind"] == "browser-route"]
    assert {row["surface"] for row in rows} == {f"ctf:{route.name}" for route in urlpatterns if route.name}
    assert all(row["decision"] in BROWSER_ROUTE_DECISIONS for row in rows)


def test_every_ctf_scheduled_task_is_classified_at_the_dispatch_boundary() -> None:
    from ctf.enums import ScheduledTaskType
    from ctf.management.commands.run_ctf_scheduler import TASK_HANDLERS

    task_types = {item.value for item in ScheduledTaskType}
    rows = {row["surface"]: row for row in _non_http_rows() if row["kind"] == "scheduler"}
    assert task_types == set(TASK_HANDLERS)
    assert set(rows) == {f"ctf:{task}" for task in task_types}
    assert {row["decision"] for row in rows.values()} == SCHEDULER_DECISIONS
    assert rows["ctf:release_communication"]["decision"] == "reauthorize_initiator"
    assert rows["ctf:send_notification"]["decision"] == "retired"


def _assert_production_non_http_inventory(rows) -> None:
    import ast

    from django.apps import apps
    from django.contrib.auth import get_user_model

    from config.policy_admin_site import policy_admin_site
    from mission_control import routing as mc_routing
    from shared import routing as shared_routing

    admin = {row["surface"] for row in rows if row["kind"] == "django-admin" and row["disposition"] == "retained"}
    modules = {"mission_control/routing.py": mc_routing, "shared/routing.py": shared_routing}
    sockets = set()
    for row in rows:
        if row["kind"] != "socket":
            continue
        path, expression = row["surface"].split(":", 1)
        module = modules[path]
        node = ast.parse(expression, mode="eval").body
        if isinstance(node, ast.Constant):
            regex = ast.literal_eval(node)
        else:
            assert isinstance(node, ast.JoinedStr)
            parts = []
            for part in node.values:
                if isinstance(part, ast.Constant):
                    parts.append(part.value)
                else:
                    assert isinstance(part, ast.FormattedValue) and isinstance(part.value, ast.Name)
                    parts.append(getattr(module, part.value.id))
            assert all(isinstance(part, str) for part in parts)
            regex = "".join(parts)
        sockets.add((path, regex))
    recorded_models = set()
    for expression in admin:
        matches = (
            [get_user_model()]
            if expression == "get_user_model()"
            else [model for model in apps.get_models() if model.__name__ == expression]
        )
        assert len(matches) == 1, expression
        recorded_models.add(matches[0])
    assert recorded_models == set(policy_admin_site._registry)
    expected_sockets = {
        (path, str(route.pattern))
        for path, module in (("mission_control/routing.py", mc_routing), ("shared/routing.py", shared_routing))
        for route in module.websocket_urlpatterns
    }
    assert sockets == expected_sockets


def test_policy_admin_and_websocket_inventory_is_resolver_source_derived() -> None:
    _assert_production_non_http_inventory(_non_http_rows())


def test_unclassified_admin_registration_fails_inventory(monkeypatch):
    import pytest

    from config.policy_admin_site import policy_admin_site
    from workspaces.models import Account

    monkeypatch.setattr(policy_admin_site, "_registry", {**policy_admin_site._registry, Account: object()})
    with pytest.raises(AssertionError):
        test_policy_admin_and_websocket_inventory_is_resolver_source_derived()


def test_unclassified_socket_fails_inventory(monkeypatch):
    import pytest
    from django.urls import re_path

    from mission_control import routing

    monkeypatch.setattr(
        routing,
        "websocket_urlpatterns",
        [*routing.websocket_urlpatterns, re_path(r"^ws/synthetic-unclassified/$", lambda: None)],
    )
    with pytest.raises(AssertionError):
        test_policy_admin_and_websocket_inventory_is_resolver_source_derived()
