"""Tests for shared.auth access control utilities."""

from unittest.mock import MagicMock

import pytest
from django.contrib.auth.models import AnonymousUser

from shared.auth import (
    THREAT_RESEARCH_GROUP,
    can_edit_cms_authoring,
)


def _make_user(is_staff=False, is_active=True, groups=None):
    """Create a mock user with the given properties.

    The group predicates now resolve membership through
    ``shared.auth.get_user_group_names``, which reads
    ``user.groups.values_list("name", flat=True)`` once per request, so the mock
    exposes the group-name list rather than ``filter(...).exists()``.
    """
    user = MagicMock()
    user.is_staff = is_staff
    user.is_active = is_active
    user.is_authenticated = True
    user.is_anonymous = False
    user.pk = 1
    user.groups.values_list.return_value = list(groups or [])
    return user


class TestCanEditCmsAuthoring:
    """Unit tests for can_edit_cms_authoring helper."""

    def test_active_staff_returns_true(self):
        user = _make_user(is_staff=True)
        assert can_edit_cms_authoring(user) is True

    def test_active_threat_research_member_returns_true(self):
        user = _make_user(is_staff=False, groups=[THREAT_RESEARCH_GROUP])
        assert can_edit_cms_authoring(user) is True

    def test_inactive_staff_returns_false(self):
        user = _make_user(is_staff=True, is_active=False)
        assert can_edit_cms_authoring(user) is False

    def test_inactive_threat_research_member_returns_false(self):
        user = _make_user(is_staff=False, is_active=False, groups=[THREAT_RESEARCH_GROUP])
        assert can_edit_cms_authoring(user) is False

    def test_regular_user_returns_false(self):
        user = _make_user(is_staff=False)
        assert can_edit_cms_authoring(user) is False

    def test_anonymous_user_returns_false(self):
        assert can_edit_cms_authoring(AnonymousUser()) is False


@pytest.mark.django_db
class TestGetUserGroupNames:
    """Request-scoped group-name memoization that collapses the portal context
    processors' repeated ``user.groups`` lookups to one query per render (#898).
    """

    def _user_with_groups(self, *names):
        from django.contrib.auth import get_user_model
        from django.contrib.auth.models import Group

        user = get_user_model().objects.create_user(username="ggn@example.com", email="ggn@example.com")
        for name in names:
            group, _ = Group.objects.get_or_create(name=name)
            user.groups.add(group)
        return user

    def test_returns_group_names_as_frozenset(self):
        from shared.auth import CTF_PARTICIPANT_GROUP, get_user_group_names

        user = self._user_with_groups(CTF_PARTICIPANT_GROUP, THREAT_RESEARCH_GROUP)
        names = get_user_group_names(user)

        assert isinstance(names, frozenset)
        assert names == frozenset({CTF_PARTICIPANT_GROUP, THREAT_RESEARCH_GROUP})

    def test_empty_when_user_has_no_groups(self):
        from shared.auth import get_user_group_names

        user = self._user_with_groups()
        assert get_user_group_names(user) == frozenset()

    def test_memoizes_on_user_instance(self):
        """Repeated calls on the same user instance issue exactly one DB query."""
        from django.db import connection
        from django.test.utils import CaptureQueriesContext

        from shared.auth import CTF_PARTICIPANT_GROUP, get_user_group_names

        user = self._user_with_groups(CTF_PARTICIPANT_GROUP)
        with CaptureQueriesContext(connection) as ctx:
            get_user_group_names(user)
            get_user_group_names(user)
            get_user_group_names(user)

        assert len(ctx.captured_queries) == 1

    def test_predicates_share_one_query_per_user(self):
        """The four shared.auth group predicates resolve from a single cached
        lookup when called against the same request-scoped user instance."""
        from django.db import connection
        from django.test.utils import CaptureQueriesContext

        from shared.auth import (
            CTF_PARTICIPANT_GROUP,
            can_edit_cms_authoring,
            is_ctf_organizer,
            is_ctf_participant,
            is_ctf_participant_only,
        )

        user = self._user_with_groups(CTF_PARTICIPANT_GROUP)
        with CaptureQueriesContext(connection) as ctx:
            is_ctf_organizer(user)
            is_ctf_participant(user)
            is_ctf_participant_only(user)
            can_edit_cms_authoring(user)

        assert len(ctx.captured_queries) == 1
