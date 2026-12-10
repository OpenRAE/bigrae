"""Read-only Django admin for installation operators (ADR-066, #3040).

Only a human browser session that holds ``ADMIN_SITE_ACTION`` on the
installation reaches the site. Each registered model then applies its own
policy action. Native APIs and their owning services remain the only write path.
"""

from __future__ import annotations

import logging
from collections.abc import Sequence
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, NoReturn, cast

from django.contrib import admin
from django.core.exceptions import PermissionDenied
from django.db.models.constants import LOOKUP_SEP

from shared.api.principals import authenticated_credential
from shared.authorization import AuthorizationRequest, TargetRef, configured_authorization_provider
from shared.credentials import CredentialContext
from shared.identity_scope import ResourceScope
from shared.principal_port import PrincipalResolutionError, resolve_principal

if TYPE_CHECKING:
    from django.db.models import Model, QuerySet
    from django.forms import ModelForm
    from django.http import HttpRequest
    from django.urls import URLPattern, URLResolver
    from rest_framework.request import Request

logger = logging.getLogger(__name__)

# Only the installation administrator and operator relations hold this action;
# no custom policy can grant it (``requires_administrator`` in the catalog).
ADMIN_SITE_ACTION = "installation.inspect_operations"

# One page render repeats the same checks; each request decides each action once,
# so a revocation still takes effect on the next request.
_DECISIONS_ATTRIBUTE = "_policy_admin_decisions"

# Expected denials: no admitted session credential, an inactive principal, or a
# non-session credential (and account-scope denials, which are ValueErrors). Any
# other failure is unexpected, and the policy checks log it.
EXPECTED_ADMIN_DENIALS = (PermissionDenied, PrincipalResolutionError, ValueError)

# Stock routes that bypass read-only inspection; templates never reverse them here.
_CLOSED_ROUTE_NAMES = frozenset({"autocomplete", "view_on_site"})


def admin_session_credential(request: HttpRequest) -> CredentialContext:
    """Return the request's live human browser session credential or deny."""
    actor = authenticated_credential(cast("Request", request))
    if actor.kind != "session" or resolve_principal(actor.principal) != actor.principal:
        raise PermissionDenied
    return actor


def installation_action_allowed(request: HttpRequest, action: str, *, boundary: str) -> bool:
    """Check one installation action for the session once per request; every failure denies."""
    decisions: dict[str, bool] = request.__dict__.setdefault(_DECISIONS_ATTRIBUTE, {})
    if action not in decisions:
        decisions[action] = _check_installation_action(request, action, boundary)
    return decisions[action]


def _check_installation_action(request: HttpRequest, action: str, boundary: str) -> bool:
    """Ask the authorization provider whether the session may do one installation action."""
    try:
        actor = admin_session_credential(request)
        decision = configured_authorization_provider().check(
            AuthorizationRequest(
                actor.principal, action, TargetRef("installation"), ResourceScope("installation"), actor.ceiling
            )
        )
        return decision.allowed
    except EXPECTED_ADMIN_DENIALS:
        return False
    except Exception:
        logger.exception("policy admin %s check failed; access denied", boundary)
        return False


class PolicyReadOnlyAdmin(admin.ModelAdmin):
    """Canonical API/services own mutations; retained admin inspection uses policy."""

    policy_action = "installation.manage_principals"
    actions = None
    view_on_site = False

    def _credential(self, request: HttpRequest) -> CredentialContext:
        return admin_session_credential(request)

    def has_view_permission(self, request: HttpRequest, obj: Model | None = None) -> bool:
        """Allow a view only when the session holds this model's policy action."""
        return installation_action_allowed(request, self.policy_action, boundary="view")

    def has_module_permission(self, request: HttpRequest) -> bool:
        return self.has_view_permission(request)

    def get_queryset(self, request: HttpRequest) -> QuerySet[Model]:
        if not self.has_view_permission(request):
            raise PermissionDenied
        return super().get_queryset(request)

    def lookup_allowed(self, lookup: str, value: str, request: HttpRequest) -> bool:
        """Filter only on declared list filters; a hidden field must not shape counts."""
        filters = {item for item in self.list_filter if isinstance(item, str)}
        return lookup.split(LOOKUP_SEP, 1)[0] in filters

    def has_add_permission(self, request: HttpRequest) -> bool:
        return False

    def has_change_permission(self, request: HttpRequest, obj: Model | None = None) -> bool:
        return False

    def has_delete_permission(self, request: HttpRequest, obj: Model | None = None) -> bool:
        return False

    def save_model(self, request: HttpRequest, obj: Model, form: ModelForm[Model], change: bool) -> None:
        raise PermissionDenied

    def delete_model(self, request: HttpRequest, obj: Model) -> None:
        raise PermissionDenied

    def delete_queryset(self, request: HttpRequest, queryset: QuerySet[Model]) -> None:
        raise PermissionDenied

    def history_view(
        self, request: HttpRequest, object_id: str, extra_context: dict[str, Any] | None = None
    ) -> NoReturn:
        """Deny the per-object history view; inspection reads only current state."""
        raise PermissionDenied


@dataclass(frozen=True, slots=True)
class InspectionView:
    """One installation-wide read-only view; ``fields`` is the complete allowlist."""

    model: type[Model]
    fields: tuple[str, ...]
    list_filter: tuple[str, ...] = ()
    search_fields: tuple[str, ...] = ()


def inspection_registrations(
    views: Sequence[InspectionView],
) -> tuple[tuple[type[Model], type[PolicyReadOnlyAdmin]], ...]:
    """Build site-action read-only admins that show only each view's allowlist."""
    return tuple(
        (
            view.model,
            type(
                f"{view.model.__name__}InspectionAdmin",
                (PolicyReadOnlyAdmin,),
                {
                    "__module__": __name__,
                    "policy_action": ADMIN_SITE_ACTION,
                    "fields": view.fields,
                    "readonly_fields": view.fields,
                    "list_display": view.fields[:6],
                    "list_filter": view.list_filter,
                    "search_fields": view.search_fields,
                },
            ),
        )
        for view in views
    )


class PolicyAdminSite(admin.AdminSite):
    """Read-only inspection site; each request needs ``ADMIN_SITE_ACTION``."""

    index_template = "admin/policy_index.html"

    def has_permission(self, request: HttpRequest) -> bool:
        """Admit a request only when the session holds the admin-site action."""
        return installation_action_allowed(request, ADMIN_SITE_ACTION, boundary="site")

    def password_change(self, request: HttpRequest, extra_context: dict[str, Any] | None = None) -> NoReturn:
        """Close the stock password-change view; the provider owns credentials."""
        raise PermissionDenied

    def password_change_done(self, request: HttpRequest, extra_context: dict[str, Any] | None = None) -> NoReturn:
        """Close the stock password-change confirmation view."""
        raise PermissionDenied

    def get_urls(self) -> list[URLPattern | URLResolver]:
        """Drop stock admin routes that bypass read-only inspection."""
        return [route for route in super().get_urls() if getattr(route, "name", None) not in _CLOSED_ROUTE_NAMES]
