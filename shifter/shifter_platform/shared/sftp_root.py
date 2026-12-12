"""Compatibility re-export shim for :mod:`shared.contracts.sftp_root`."""

from shared.contracts.sftp_root import (
    DEFAULT_SFTP_ROOT_BY_OS,
    SftpRootError,
    default_sftp_root_directory,
    normalize_sftp_root_directory,
    sftp_root_output_field,
)

__all__ = [
    "DEFAULT_SFTP_ROOT_BY_OS",
    "SftpRootError",
    "default_sftp_root_directory",
    "normalize_sftp_root_directory",
    "sftp_root_output_field",
]
