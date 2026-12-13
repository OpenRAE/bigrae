"""Google Secret Manager adapter implementing SecretsStore protocol (Django-free)."""

from __future__ import annotations

import logging
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, Protocol

from shared.contracts.cloud.exceptions import CloudSecretsError
from shared.contracts.cloud.gcp.base import build_secret_version_name, import_google_module
from shared.contracts.log_sanitize import safe_log_fingerprint

logger = logging.getLogger(__name__)

CLIENT_MODULE = "google.cloud.secretmanager"


class GCPSecretsStore:
    """Secret Manager implementation of SecretsStore protocol."""

    def __init__(
        self,
        client: SecretManagerClient | None = None,
        exceptions: GoogleSecretExceptions | None = None,
        *,
        project_id: str = "",
        timeout: float | None = None,
    ) -> None:
        self._client = client
        self._exceptions = exceptions
        self._project_id = project_id
        self._timeout = timeout

    def _get_client(self) -> SecretManagerClient:
        if self._client is None:
            self._client = import_google_module(CLIENT_MODULE).SecretManagerServiceClient()
        return self._client

    def _get_exceptions(self) -> GoogleSecretExceptions:
        if self._exceptions is None:
            self._exceptions = import_google_module("google.api_core.exceptions")
        return self._exceptions

    def _access_secret_version(self, client: SecretManagerClient, version_name: str) -> _SecretVersion:
        kwargs: dict[str, Any] = {"request": {"name": version_name}}
        if self._timeout is not None:
            kwargs["timeout"] = self._timeout
        return client.access_secret_version(**kwargs)

    def read_secret(self, secret_id: str) -> str:
        """Read an exact version; preserve lifecycle failure classifications."""
        version_name = build_secret_version_name(secret_id, project_id=self._project_id)
        response = self._access_secret_version(self._get_client(), version_name)
        return response.payload.data.decode("utf-8")

    def read_or_create(self, locations: SecretLocations, factory: Callable[[], str]) -> tuple[str, str]:
        """Reuse the existing GCP migration and concurrent-publication algorithm."""
        return read_or_create(self._get_client(), self._get_exceptions(), locations, factory)

    def read_existing(self, names: tuple[str, ...]) -> tuple[str, str] | None:
        """Read migration locations, with the existing bounded publication wait."""
        return read_published_or_wait(self._get_client(), self._get_exceptions(), names)

    def secret_present(self, names: tuple[str, ...]) -> bool:
        """Check published values without waiting for an empty container."""
        exceptions = self._get_exceptions()
        for name in names:
            try:
                self.read_secret(name)
                return True
            except exceptions.NotFound:
                continue
        return False

    def delete_secret(self, secret_id: str) -> None:
        """Delete an exact container; ignore only provider absence."""
        exceptions = self._get_exceptions()
        try:
            self._get_client().delete_secret(request={"name": secret_id})
        except exceptions.NotFound:
            return

    def delete_all(self, locations: SecretLocations) -> None:
        """Delete the exact legacy and canonical locations."""
        delete_all(self._get_client(), self._get_exceptions(), locations)

    def get_secret(self, secret_id: str) -> str:
        """Retrieve one secret value without reflecting provider diagnostics."""
        resource_name = secret_id
        resource_fingerprint = safe_log_fingerprint(resource_name)
        logger.debug("get_secret: resource_fp=%s", resource_fingerprint)
        try:
            client = self._get_client()
            version_name = build_secret_version_name(secret_id, project_id=self._project_id)
            response = self._access_secret_version(client, version_name)
            return response.payload.data.decode("utf-8")
        except ImportError as e:
            raise CloudSecretsError("GCP secrets support requires google-cloud-secret-manager") from e
        except Exception as exc:  # noqa: BLE001  # provider text can carry the secret path; log the class only
            logger.error(
                "get_secret: failed secret_id_fp=%s exc_type=%s",
                resource_fingerprint,
                type(exc).__name__,
                exc_info=False,
            )
            raise CloudSecretsError("Failed to retrieve GCP secret") from None


class DynamicSecretPublicationPending(RuntimeError):
    """An existing Secret container has no version published yet."""


@dataclass(frozen=True)
class SecretLocations:
    """Exact read/create/delete locations across the rollout boundary."""

    read_refs: tuple[str, ...]
    create_ref: str
    delete_refs: tuple[str, ...]


@dataclass(frozen=True)
class SecretRetrySettings:
    """Bounded waits used while creating and publishing a dynamic secret."""

    concurrent_read_attempts: int = 5
    concurrent_read_delay_seconds: float = 0.1
    version_add_attempts: int = 3
    version_add_delay_seconds: float = 0.1


_DEFAULT_RETRY_SETTINGS = SecretRetrySettings()


class _SecretPayload(Protocol):
    """Secret Manager payload subset used by this module."""

    data: bytes


class _SecretVersion(Protocol):
    """Secret Manager version subset used by this module."""

    payload: _SecretPayload


class SecretDeletionClient(Protocol):
    """Minimal client required to remove an existing secret."""

    def delete_secret(self, *, request: dict[str, object]) -> object:
        """Delete one secret container."""


class SecretManagerClient(SecretDeletionClient, Protocol):
    """Secret Manager client operations required by the lifecycle helpers."""

    def access_secret_version(self, *, request: dict[str, object], timeout: float | None = None) -> _SecretVersion:
        """Read one secret version."""

    def get_secret(self, *, request: dict[str, object]) -> object:
        """Read one secret container."""

    def create_secret(self, *, request: dict[str, object]) -> object:
        """Create one secret container."""

    def add_secret_version(self, *, request: dict[str, object]) -> object:
        """Publish one secret value."""


class GoogleSecretExceptions(Protocol):
    """Google exception classes required by the lifecycle helpers."""

    NotFound: type[Exception]
    AlreadyExists: type[Exception]


def read_or_create(
    client: SecretManagerClient,
    exceptions: GoogleSecretExceptions,
    locations: SecretLocations,
    payload_factory: Callable[[], str],
    *,
    retry_settings: SecretRetrySettings = _DEFAULT_RETRY_SETTINGS,
) -> tuple[str, str]:
    """Resolve legacy/canonical state without racing an in-flight creator."""
    existing = read_published_or_wait(
        client,
        exceptions,
        locations.read_refs,
        attempts=retry_settings.concurrent_read_attempts,
        delay_seconds=retry_settings.concurrent_read_delay_seconds,
    )
    if existing is not None:
        return existing

    name = locations.create_ref
    parent, created_secret_id = name.rsplit("/secrets/", 1)
    try:
        client.create_secret(
            request={
                "parent": parent,
                "secret_id": created_secret_id,
                "secret": {"replication": {"automatic": {}}},
            }
        )
    except exceptions.AlreadyExists:
        return name, wait_for_published_value(
            client,
            exceptions,
            name,
            attempts=retry_settings.concurrent_read_attempts,
            delay_seconds=retry_settings.concurrent_read_delay_seconds,
        )
    value = payload_factory()
    retryable_type_list: list[type[BaseException]] = []
    for exception_name in ("DeadlineExceeded", "InternalServerError", "ServiceUnavailable", "TooManyRequests"):
        exception_type = getattr(exceptions, exception_name, None)
        if isinstance(exception_type, type) and issubclass(exception_type, BaseException):
            retryable_type_list.append(exception_type)
    retryable_types = tuple(retryable_type_list)
    for attempt in range(retry_settings.version_add_attempts):
        try:
            client.add_secret_version(request={"parent": name, "payload": {"data": value.encode("utf-8")}})
            break
        except retryable_types:
            if attempt == retry_settings.version_add_attempts - 1:
                raise
            time.sleep(retry_settings.version_add_delay_seconds)
    return name, value


def read_published_or_wait(
    client: SecretManagerClient,
    exceptions: GoogleSecretExceptions,
    names: tuple[str, ...],
    *,
    attempts: int = 5,
    delay_seconds: float = 0.1,
) -> tuple[str, str] | None:
    """Read the first published value, waiting if any exact container is empty."""
    for name in names:
        try:
            response = client.access_secret_version(request={"name": f"{name}/versions/latest"})
            return name, response.payload.data.decode("utf-8")
        except exceptions.NotFound:
            try:
                client.get_secret(request={"name": name})
            except exceptions.NotFound:
                continue
            return name, wait_for_published_value(
                client,
                exceptions,
                name,
                attempts=attempts,
                delay_seconds=delay_seconds,
            )
    return None


def wait_for_published_value(
    client: SecretManagerClient,
    exceptions: GoogleSecretExceptions,
    name: str,
    *,
    attempts: int = 5,
    delay_seconds: float = 0.1,
) -> str:
    """Wait for the creator of an existing container without publishing a rival value."""
    for attempt in range(attempts):
        try:
            response = client.access_secret_version(request={"name": f"{name}/versions/latest"})
            return response.payload.data.decode("utf-8")
        except exceptions.NotFound:
            if attempt < attempts - 1:
                time.sleep(delay_seconds)
    raise DynamicSecretPublicationPending(
        "dynamic secret creation is still pending; retry after the original creator "
        "publishes or the empty container is removed"
    ) from None


def delete_all(client: SecretDeletionClient, exceptions: GoogleSecretExceptions, locations: SecretLocations) -> None:
    """Delete every exact migration location, ignoring already-absent secrets."""
    for name in locations.delete_refs:
        try:
            client.delete_secret(request={"name": name})
        except exceptions.NotFound:
            continue
