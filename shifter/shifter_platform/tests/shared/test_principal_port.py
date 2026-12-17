"""Principal directory registration preserves its binding and atomicity contracts."""

from uuid import uuid4

import pytest

from shared import principal_port
from shared.identity_scope import PrincipalRef
from shared.verified_identity import VerifiedIdentity


@pytest.fixture
def directory(monkeypatch, django_user_model):
    for name in (
        "_for_user",
        "_resolver",
        "_uuid_resolver",
        "_verified_resolver",
        "_identity_for_user",
        "_identity_for_uuid",
        "_human_email",
    ):
        monkeypatch.setattr(principal_port, name, None)
    user = django_user_model(username="directory-binding")
    principal = PrincipalRef(uuid4(), "human")
    identity = VerifiedIdentity("https://issuer.example.test", "subject", "recipient@example.test", True)

    def resolve(_value):
        return principal

    def email(_value):
        return identity.email

    return user, principal, identity, (resolve, resolve, resolve, resolve, resolve, resolve, email)


def test_repeated_registration_preserves_omitted_optional_callbacks(directory):
    user, principal, identity, callbacks = directory
    principal_port.bind_principal_directory(*callbacks)
    principal_port.bind_principal_directory(*callbacks[:3])

    assert principal_port.principal_for_user(user) == principal
    assert principal_port.resolve_principal(principal) == principal
    assert principal_port.resolve_principal_uuid(principal.uuid) == principal
    assert principal_port.resolve_verified_principal(identity) == principal
    assert principal_port.principal_identity_for_user(user) == principal
    assert principal_port.principal_identity_for_uuid(principal.uuid) == principal
    assert principal_port.human_principal_email(principal.uuid) == identity.email


@pytest.mark.parametrize("position", range(7))
def test_conflicting_registration_is_rejected(directory, position):
    user, principal, identity, callbacks = directory
    principal_port.bind_principal_directory(*callbacks)
    replacement = list(callbacks)
    replacement[position] = lambda _value: None

    with pytest.raises(principal_port.PrincipalResolutionError):
        principal_port.bind_principal_directory(*replacement)

    assert principal_port.principal_for_user(user) == principal
    assert principal_port.resolve_verified_principal(identity) == principal
    assert principal_port.human_principal_email(principal.uuid) == identity.email


def test_conflict_does_not_partially_bind_optional_callbacks(directory):
    user, principal, identity, callbacks = directory
    principal_port.bind_principal_directory(*callbacks[:3])

    with pytest.raises(principal_port.PrincipalResolutionError):
        principal_port.bind_principal_directory(lambda _value: principal, *callbacks[1:])

    assert principal_port.principal_for_user(user) == principal
    with pytest.raises(principal_port.PrincipalResolutionError):
        principal_port.resolve_verified_principal(identity)
    with pytest.raises(principal_port.PrincipalResolutionError):
        principal_port.human_principal_email(principal.uuid)
