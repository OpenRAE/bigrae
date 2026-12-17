"""Shared object-key helpers used by multiple layers."""

import os
import re


def sanitize_s3_filename(filename: str) -> str:
    """Sanitize filename for S3 key generation (defense in depth).

    Removes path components, control characters, and limits length.
    """
    # Strip path components
    filename = os.path.basename(filename)

    # Remove null bytes and control characters
    filename = re.sub(r"[\x00-\x1f\x7f]", "", filename)

    # Replace remaining path separators
    filename = filename.replace("/", "_").replace("\\", "_")

    # Remove leading dots (hidden files / traversal)
    filename = filename.lstrip(".")

    # Limit length (preserve extension)
    if len(filename) > 200:
        name, ext = os.path.splitext(filename)
        filename = name[: 200 - len(ext)] + ext

    return filename or "unnamed"
