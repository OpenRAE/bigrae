"""User profile reads below the management service facade.

The facade, temporary-account policy, password reset, and lifecycle use these
functions. This module does not import the facade, so those modules do not
import each other in a cycle.
"""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING

from shared.constants import USER_CANNOT_BE_NONE

from .models import UserProfile

if TYPE_CHECKING:
    from django.contrib.auth.models import User

# The functions moved from ``management.services`` and keep its logger name.
logger = logging.getLogger("management.services")

USER_PK_REQUIRED_MSG = "user must have a primary key"


def get_user_profile(user: User) -> UserProfile:
    """Get or create the profile for a user.

    Args:
        user: The user to get profile for

    Returns:
        UserProfile instance for the user

    Raises:
        TypeError: If user is None
        ValueError: If user has no primary key (unsaved)
    """
    if user is None:
        raise TypeError(USER_CANNOT_BE_NONE)
    if user.pk is None:
        raise ValueError(USER_PK_REQUIRED_MSG)

    try:
        profile, created = UserProfile.objects.get_or_create(user=user)
        if created:
            logger.debug("Created new profile for user id %s", user.pk)
        else:
            logger.debug("Retrieved profile for user id %s", user.pk)
        return profile
    except Exception:
        logger.exception("Failed to get/create profile for user id %s", user.pk)
        raise


def safe_user_profile(user: User) -> UserProfile | None:
    """Return the user's profile, or ``None`` when the row does not exist.

    Reads without creating (unlike :func:`get_user_profile`) and tolerates the
    reverse one-to-one being absent, so read serializers stay robust for the rare
    profile-less account.
    """
    try:
        return user.profile
    except UserProfile.DoesNotExist:
        return None
