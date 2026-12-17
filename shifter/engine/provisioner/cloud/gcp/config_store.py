"""Google Secret Manager-backed config store implementing ConfigStore."""

from __future__ import annotations

import logging
import os

from google.cloud import secretmanager

from cloud.exceptions import CloudConfigStoreError
from cloud.gcp.base import build_secret_version_name, normalize_parameter_name

logger = logging.getLogger(__name__)


class GCPConfigStore:
    """Secret Manager implementation of ConfigStore.

    AWS Parameter Store paths are normalized into Secret Manager IDs by replacing
    `/` with `--`. An environment variable override always wins so local or CI
    runs can inject values without creating matching secrets.
    """

    @staticmethod
    def get_parameter(name: str) -> str:
        logger.debug("get_parameter: name=%s", name)
        env_key = f"CLOUD_CONFIG__{name.strip('/').replace('/', '__').upper()}"
        env_value = os.environ.get(env_key)
        if env_value:
            return env_value

        try:
            client = secretmanager.SecretManagerServiceClient()
            secret_id = normalize_parameter_name(name)
            response = client.access_secret_version(request={"name": build_secret_version_name(secret_id)})
            return response.payload.data.decode("utf-8")
        except Exception as e:
            logger.exception("get_parameter: failed name=%s", name)
            raise CloudConfigStoreError(f"Failed to get GCP config parameter: {e}") from e
