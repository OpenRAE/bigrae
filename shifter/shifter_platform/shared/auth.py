"""Access control utilities for Shifter views and CMS authoring services."""

from __future__ import annotations

import contextlib
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from django.contrib.auth.base_user import AbstractBaseUser
    from django.contrib.auth.models import AnonymousUser, User

THREAT_RESEARCH_GROUP = "Threat Research"
CTF_ORGANIZER_GROUP = "CTF Organizer"
CTF_PARTICIPANT_GROUP = "CTF Participant"

# Attribute used to memoize a user's group names for the duration of a single
# request. Django builds a fresh ``request.user`` per request, so caching here
# is strictly request-scoped — see ``get_user_group_names``.
_GROUP_NAMES_CACHE_ATTR = "_shifter_request_group_names"


def get_user_group_names(user: AbstractBaseUser | AnonymousUser) -> frozenset[str]:
    """Return the user's group names, memoized on the user instance.

    The portal context processors evaluate group membership up to five times per
    authenticated HTML render (``is_ctf_participant_only`` twice,
    ``can_edit_cms_authoring`` once, and the two ``get_user_role`` checks).
    Each of those previously issued its own ``auth_user_groups`` query. Caching
    the resolved group-name set on the per-request user instance collapses them
    to a single query without a stale cross-request cache (#898).

    The ``isinstance`` guard keeps the memoization correct for test doubles and
    Django ``SimpleLazyObject`` proxies: a non-frozenset cached value (e.g. a
    ``MagicMock`` auto-attribute) is treated as "not cached" and recomputed.
    """
    cached = getattr(user, _GROUP_NAMES_CACHE_ATTR, None)
    if isinstance(cached, frozenset):
        return cached
    # ``groups`` lives on PermissionsMixin/AnonymousUser, not the AbstractBaseUser
    # branch of the annotation; resolve it defensively without narrowing.
    groups = getattr(user, "groups", None)
    names = frozenset(groups.values_list("name", flat=True)) if groups is not None else frozenset()
    # Some user-like objects reject attribute writes; recompute next time if so.
    with contextlib.suppress(AttributeError, TypeError):
        setattr(user, _GROUP_NAMES_CACHE_ATTR, names)
    return names


def is_ctf_organizer(user: User) -> bool:
    """Return True if the user is in the CTF Organizer group."""
    if not user.is_active:
        return False
    return CTF_ORGANIZER_GROUP in get_user_group_names(user)


def is_ctf_participant(user: User) -> bool:
    """Return True if the user is in the CTF Participant group."""
    if not user.is_active:
        return False
    return CTF_PARTICIPANT_GROUP in get_user_group_names(user)


def is_ctf_participant_only(user: AbstractBaseUser | AnonymousUser) -> bool:
    """Return True if the user has no platform role that grants Launch Range.

    CTF roles (Participant, Organizer) do NOT grant Launch Range access.
    Only staff, superuser, or Threat Research group grants it.

    A user is "CTF only" when they:
    - ARE in a CTF group (Participant or Organizer)
    - Are NOT staff or superuser
    - Are NOT in Threat Research group
    """
    # The immutable account-origin marker is deny-authoritative: privilege
    # drift must never make a temporary account appear to be a platform user.
    if is_temporary_ctf_account(user):
        return True
    if not user.is_active or getattr(user, "is_staff", False) or getattr(user, "is_superuser", False):
        return False
    user_groups = get_user_group_names(user)
    has_ctf_role = bool(user_groups & {CTF_PARTICIPANT_GROUP, CTF_ORGANIZER_GROUP})
    return has_ctf_role and THREAT_RESEARCH_GROUP not in user_groups


def is_temporary_ctf_account(user: AbstractBaseUser | AnonymousUser) -> bool:
    """Return whether the immutable account-origin marker denotes a temporary CTF account."""
    return getattr(getattr(user, "profile", None), "is_ctf_account", False) is True


def can_edit_cms_authoring(user: User) -> bool:
    """Return True if the user may use the CMS authoring surfaces.

    Canonical policy for the experiment and scenario editor: an active user
    who is either staff or a member of the ``Threat Research`` group. This
    predicate is the single source of truth for view decorators, service-layer
    gates, and template context — service-layer authorization MUST consume
    this rather than re-implementing the group check locally.
    """
    if not user.is_active:
        return False
    if user.is_staff:
        return True
    return THREAT_RESEARCH_GROUP in get_user_group_names(user)


# Range lifecycle verbs a CTF participant-only account MAY invoke directly on
# its own event range. Empty by design (#944): organizers provision and tear
# down participant ranges through ctf.services -> CMS, so a participant-only
# account gets no direct lifecycle verb. Mission Control API permissions use
# this set for temporary credentials.
PARTICIPANT_ALLOWED_LIFECYCLE_VERBS: frozenset[str] = frozenset()
