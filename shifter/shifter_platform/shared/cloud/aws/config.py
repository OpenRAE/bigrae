"""Django-settings bridge for request-adjacent AWS client configuration."""

from __future__ import annotations

from botocore.config import Config
from django.conf import settings

from shared.contracts.cloud.aws.config import (
    DEFAULT_SECRETS_CONNECT_TIMEOUT_SECONDS,
    DEFAULT_SECRETS_MAX_ATTEMPTS,
    DEFAULT_SECRETS_READ_TIMEOUT_SECONDS,
)
from shared.contracts.cloud.aws.config import (
    secrets_client_config as _secrets_client_config,
)


def secrets_client_config() -> Config:
    """Return a botocore ``Config`` with Django-configured Secrets Manager timeouts."""
    connect_timeout = int(
        getattr(settings, "AWS_SECRETS_CONNECT_TIMEOUT_SECONDS", DEFAULT_SECRETS_CONNECT_TIMEOUT_SECONDS)
    )
    read_timeout = int(getattr(settings, "AWS_SECRETS_READ_TIMEOUT_SECONDS", DEFAULT_SECRETS_READ_TIMEOUT_SECONDS))
    max_attempts = int(getattr(settings, "AWS_SECRETS_MAX_ATTEMPTS", DEFAULT_SECRETS_MAX_ATTEMPTS))
    return _secrets_client_config(
        connect_timeout=connect_timeout,
        read_timeout=read_timeout,
        max_attempts=max_attempts,
    )
