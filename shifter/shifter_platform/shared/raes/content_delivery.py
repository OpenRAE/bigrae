"""Compatibility re-export shim for :mod:`shared.contracts.raes.content_delivery`."""

from shared.contracts.raes.content_delivery import (
    BINDING_VERSION,
    FEATURE_BINDING_VERSION,
    SUPPORTED_DELIVERY_CONTENT_TYPES,
    ContentDeliveryError,
    DeliveryBinding,
    DeliveryProjection,
    DeliveryProjectionEntry,
    normalized_storage_key,
    parse_delivery_projection,
    sha256_hex,
)

__all__ = [
    "BINDING_VERSION",
    "FEATURE_BINDING_VERSION",
    "SUPPORTED_DELIVERY_CONTENT_TYPES",
    "ContentDeliveryError",
    "DeliveryBinding",
    "DeliveryProjection",
    "DeliveryProjectionEntry",
    "normalized_storage_key",
    "parse_delivery_projection",
    "sha256_hex",
]
