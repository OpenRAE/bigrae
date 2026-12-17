"""File validation for agent uploads.

Thin domain-specific layer over `shared.uploads.inspection`. `ALLOWED_FORMATS`
is the agent-installer registry. The size and extension checks stay here because
they depend on Django settings.
"""

from django.conf import settings

from shared.uploads.inspection import (
    FileFormat,
    MagicSignature,
    get_file_extension,
)


class ValidationError(Exception):
    """Raised when file validation fails."""


# Allowed installer formats. ``.msi`` matches the OLE compound document
# signature; distinguishing MSI from other OLE compound files (e.g. legacy
# Office DOC/XLS) requires parsing the FAT directory to extract the root
# CLSID and is outside a bounded header-byte inspection. The agent-extension
# allowlist constrains the realistic attack surface to OLE-compound material.
ALLOWED_FORMATS: dict[str, FileFormat] = {
    "msi": FileFormat(
        extensions=[".msi"],
        signatures=(MagicSignature(0, bytes([0xD0, 0xCF, 0x11, 0xE0, 0xA1, 0xB1, 0x1A, 0xE1])),),
        os_slug="windows",
        description="Windows Installer / OLE Compound Document (.msi)",
    ),
    "zip": FileFormat(
        extensions=[".zip"],
        signatures=(MagicSignature(0, bytes([0x50, 0x4B, 0x03, 0x04])),),
        os_slug="windows",
        description="ZIP Archive (.zip)",
    ),
    "tar_gz": FileFormat(
        extensions=[".tar.gz", ".tgz"],
        signatures=(MagicSignature(0, bytes([0x1F, 0x8B])),),
        os_slug="linux-generic",
        description="Gzip Tarball (.tar.gz, .tgz)",
    ),
    "deb": FileFormat(
        extensions=[".deb"],
        signatures=(MagicSignature(0, b"!<arch>"),),
        os_slug="linux-debian",
        description="Debian Package (.deb)",
    ),
    "rpm": FileFormat(
        extensions=[".rpm"],
        signatures=(MagicSignature(0, bytes([0xED, 0xAB, 0xEE, 0xDB])),),
        os_slug="linux-rhel",
        description="RPM Package (.rpm)",
    ),
}


def get_format_for_extension(extension: str) -> FileFormat | None:
    """Find the file format definition for an extension."""
    ext_lower = extension.lower()
    for fmt in ALLOWED_FORMATS.values():
        if ext_lower in fmt.extensions:
            return fmt
    return None


def get_allowed_extensions() -> list[str]:
    """Get list of all allowed file extensions."""
    extensions = []
    for fmt in ALLOWED_FORMATS.values():
        extensions.extend(fmt.extensions)
    return extensions


def agent_max_file_size_bytes() -> int:
    """Return the configured per-file agent-upload ceiling in bytes.

    The single conversion of the code-owned ``AGENT_MAX_FILE_SIZE_MB`` setting
    into a byte count. ``MB`` here has binary semantics (2 GiB at the default
    2048). Every enforcement point and the wire contract read this helper so the
    limit cannot drift between layers.
    """
    return settings.AGENT_MAX_FILE_SIZE_MB * 1024 * 1024


def enforce_max_file_size_bytes(size: int) -> None:
    """Reject a byte count above the per-file ceiling.

    The single ``size > limit`` comparison, shared by upload initiation and
    finalization. The exact limit is allowed; one byte over is rejected.

    Raises:
        ValidationError: If ``size`` exceeds ``agent_max_file_size_bytes()``.
    """
    max_bytes = agent_max_file_size_bytes()
    if size > max_bytes:
        raise ValidationError(
            f"File size ({size / 1024 / 1024:.1f} MB) exceeds maximum allowed ({settings.AGENT_MAX_FILE_SIZE_MB} MB)"
        )


def validate_file_extension(filename: str) -> FileFormat:
    """Validate file has an allowed extension and return the matching format."""
    extension = get_file_extension(filename)
    if not extension:
        raise ValidationError("File has no extension")

    fmt = get_format_for_extension(extension)
    if not fmt:
        allowed = ", ".join(get_allowed_extensions())
        raise ValidationError(f"Extension '{extension}' not allowed. Allowed: {allowed}")

    return fmt
