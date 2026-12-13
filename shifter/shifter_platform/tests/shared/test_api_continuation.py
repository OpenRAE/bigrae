"""Opaque continuation tokens are confidential, authenticated, and purpose-bound."""

import pytest

from shared.api.continuation import InvalidContinuation, open_continuation, seal_continuation

_PURPOSE = "tests.synthetic-scan"
_POSITION = {"start": "2026-12-12T10:00:00+00:00", "id": "8b0e2f0c-58a7-4d3c-9d8e-0d3fb8a39c11"}


def test_round_trip_hides_the_position():
    token = seal_continuation(_PURPOSE, _POSITION)
    assert open_continuation(_PURPOSE, token) == _POSITION
    assert _POSITION["id"] not in token
    assert "2026-12-12" not in token


def test_another_purpose_cannot_open_the_token():
    token = seal_continuation(_PURPOSE, _POSITION)
    with pytest.raises(InvalidContinuation):
        open_continuation("tests.other-scan", token)


@pytest.mark.parametrize("token", ["", "not-a-token", "gAAAAA" + "A" * 80, "é"])
def test_malformed_tokens_are_rejected(token):
    with pytest.raises(InvalidContinuation):
        open_continuation(_PURPOSE, token)


def test_a_tampered_token_is_rejected():
    token = seal_continuation(_PURPOSE, _POSITION)
    index = len(token) // 2
    tampered = token[:index] + ("A" if token[index] != "A" else "B") + token[index + 1 :]
    with pytest.raises(InvalidContinuation):
        open_continuation(_PURPOSE, tampered)


def test_a_token_survives_secret_key_rotation(settings):
    token = seal_continuation(_PURPOSE, _POSITION)
    settings.SECRET_KEY_FALLBACKS = [settings.SECRET_KEY]
    settings.SECRET_KEY = "synthetic-rotated-secret-key-for-continuation-tests"
    assert open_continuation(_PURPOSE, token) == _POSITION
    settings.SECRET_KEY_FALLBACKS = []
    with pytest.raises(InvalidContinuation):
        open_continuation(_PURPOSE, token)


@pytest.mark.parametrize("payload", [{"id": 1}, {"nested": {"id": "x"}}, {}])
def test_only_flat_string_payloads_are_sealed(payload):
    with pytest.raises(ValueError, match="payload"):
        seal_continuation(_PURPOSE, payload)
