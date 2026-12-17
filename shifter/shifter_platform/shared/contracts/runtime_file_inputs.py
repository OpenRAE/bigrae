"""Byte-free runtime file binding contract shared across portal and provisioner."""

from __future__ import annotations

from typing import Annotated
from uuid import UUID

from pydantic import Field
from shifter_adapter_sdk.runtime import FileInput


class RuntimeFileBinding(FileInput):
    """Exact CMS-owned version admitted beside one immutable operation."""

    asset_uuid: UUID
    version_id: Annotated[int, Field(strict=True, gt=0)]


__all__ = ["RuntimeFileBinding"]
