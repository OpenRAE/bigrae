"""Password authentication must not bypass authenticated database transport."""

import base64
import sys
from unittest.mock import patch

import pytest

from db.connection import get_db_connection

_CA = b"-----BEGIN CERTIFICATE-----\nSYNTHETIC\n-----END CERTIFICATE-----\n"


@pytest.fixture
def password_env(monkeypatch):
    for key in ("DB_AUTH_MODE", "DB_IAM_AUTH", "DB_SSLMODE", "DB_SSL_ROOT_CERT", "DB_SSL_ROOT_CERT_PEM_B64"):
        monkeypatch.delenv(key, raising=False)
    for key, value in {
        "CLOUD_PROVIDER": "aws",
        "DB_HOST": "db.example.internal",
        "DB_PORT": "5432",
        "DB_NAME": "synthetic",
        "DB_USER": "synthetic",
        "DB_PASSWORD": "synthetic-password",
    }.items():
        monkeypatch.setenv(key, value)


def test_aws_password_uses_verified_tls_without_minting_an_iam_token(password_env, monkeypatch):
    monkeypatch.setenv("DB_SSLMODE", "verify-full")
    monkeypatch.setenv("DB_SSL_ROOT_CERT_PEM_B64", base64.b64encode(_CA).decode())
    with patch("psycopg.connect") as connect, patch("boto3.client") as client:
        get_db_connection()
    assert connect.call_args.kwargs["sslmode"] == "verify-full"
    assert connect.call_args.kwargs["sslrootcert"]
    assert connect.call_args.kwargs["password"] == "synthetic-password"
    client.assert_not_called()


@pytest.mark.parametrize("mode", ["", "prefer", "require", "disable"])
def test_remote_password_refuses_unauthenticated_tls(password_env, monkeypatch, mode):
    monkeypatch.setenv("DB_SSLMODE", mode)
    with patch("psycopg.connect") as connect, pytest.raises(RuntimeError, match="RDS"):
        get_db_connection()
    connect.assert_not_called()


def test_gcp_password_requires_the_existing_native_connector(password_env, monkeypatch):
    monkeypatch.setenv("CLOUD_PROVIDER", "gcp")
    with patch("psycopg.connect") as connect, pytest.raises(RuntimeError, match="cloud-sql-proxy"):
        get_db_connection()
    connect.assert_not_called()


@pytest.mark.parametrize("host", ["127.0.0.1", "::1"])
def test_explicit_development_loopback_can_use_a_local_password(password_env, monkeypatch, host):
    monkeypatch.setenv("DB_HOST", host)
    monkeypatch.setenv("DJANGO_DEBUG", "true")
    with patch("psycopg.connect") as connect:
        get_db_connection()
    assert connect.call_args.kwargs["sslmode"] == "disable"


@pytest.mark.parametrize("host", ["127.0.0.1", "::1", "localhost", "db.example.internal"])
def test_deployed_password_never_acquires_a_plaintext_exception(password_env, monkeypatch, host):
    monkeypatch.setenv("DB_HOST", host)
    monkeypatch.setenv("ENVIRONMENT", "development")
    monkeypatch.delenv("TESTING", raising=False)
    monkeypatch.delenv("DJANGO_DEBUG", raising=False)
    monkeypatch.setattr(sys, "argv", ["provisioner"])
    with patch("psycopg.connect") as connect, pytest.raises(RuntimeError, match="RDS"):
        get_db_connection()
    connect.assert_not_called()
