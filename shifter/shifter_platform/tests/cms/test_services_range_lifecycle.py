"""Input validation for CMS range creation."""

import pytest
from django.contrib.auth import get_user_model

from cms import services

pytestmark = pytest.mark.django_db

User = get_user_model()


@pytest.fixture
def user(db):
    return User.objects.create_user(username="cms-lifecycle@example.com", email="cms-lifecycle@example.com")


class TestCreateRangeInputValidation:
    def test_raises_typeerror_for_none_user(self):
        with pytest.raises(TypeError):
            services.create_range(None, "basic", {"windows": 1})

    def test_raises_typeerror_for_invalid_user(self):
        with pytest.raises(TypeError):
            services.create_range("not-user", "basic", {"windows": 1})
