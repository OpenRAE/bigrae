"""User factory for the platform tests."""

from __future__ import annotations

import factory
from django.contrib.auth import get_user_model


class UserFactory(factory.django.DjangoModelFactory):
    """An active user with no staff status, groups, grants, or usable password."""

    class Meta:
        model = get_user_model()

    username = factory.Sequence(lambda n: f"user-{n}@example.com")
    email = factory.SelfAttribute("username")

    @classmethod
    def _create(cls, model_class, *args, **kwargs):
        """Use the manager's ``create_user`` so passwords are hashed as in production."""
        return model_class._default_manager.create_user(*args, **kwargs)
