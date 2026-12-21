"""Tests for DC password resolution and provider scoping (#3032)."""

from __future__ import annotations

from django.test import override_settings

from engine.services._common import _resolve_dc_password


@override_settings(CLOUD_PROVIDER="aws")
def test_resolve_dc_password_returns_env_for_matching_provider(monkeypatch):
    monkeypatch.setenv("DC_DOMAIN_PASSWORD", "legacy-global-value")
    assert _resolve_dc_password({"cloud_provider": "aws"}) == "legacy-global-value"


@override_settings(CLOUD_PROVIDER="aws")
def test_resolve_dc_password_ignores_unrelated_generic_secret_ref(monkeypatch):
    monkeypatch.setenv("DC_DOMAIN_PASSWORD", "legacy-global-value")
    instance = {"cloud_provider": "aws", "secret_ref": "unrelated-vpn-secret"}
    assert _resolve_dc_password(instance) == "legacy-global-value"


@override_settings(CLOUD_PROVIDER="aws")
def test_resolve_dc_password_refuses_cross_provider_instance(monkeypatch):
    monkeypatch.setenv("DC_DOMAIN_PASSWORD", "aws-only-value")
    assert _resolve_dc_password({"cloud_provider": "gcp"}) is None
