"""Kubernetes client loading for the neutral task runner (#1824)."""

from __future__ import annotations

import os
from types import ModuleType
from typing import TYPE_CHECKING

import kubernetes

from shared.cloud.exceptions import CloudTaskError

if TYPE_CHECKING:
    from kubernetes.client import BatchV1Api, CoreV1Api


def load_kubernetes_api() -> tuple[BatchV1Api, CoreV1Api, ModuleType, type[Exception]]:
    """Return ``(BatchV1Api, CoreV1Api, client module, ApiException)``.

    Loads in-cluster configuration when running inside a Pod and falls back to
    the local kubeconfig otherwise. Any failure is normalized to
    ``CloudTaskError`` without leaking provider diagnostics.
    """
    config = kubernetes.config
    config_exception = getattr(getattr(config, "config_exception", None), "ConfigException", Exception)

    try:
        if os.environ.get("KUBERNETES_SERVICE_HOST"):
            try:
                config.load_incluster_config()
            except config_exception:
                config.load_kube_config()
        else:
            config.load_kube_config()
    except Exception as e:
        raise CloudTaskError(f"Failed to load Kubernetes client configuration ({type(e).__name__})") from e

    client = kubernetes.client
    api_exception = getattr(getattr(client, "exceptions", None), "ApiException", Exception)
    return client.BatchV1Api(), client.CoreV1Api(), client, api_exception
