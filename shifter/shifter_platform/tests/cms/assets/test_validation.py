"""Unit tests for file validation service."""

import pytest

from cms.assets.validation import (
    ValidationError,
    agent_max_file_size_bytes,
    enforce_max_file_size_bytes,
    get_allowed_extensions,
    get_format_for_extension,
    validate_file_extension,
)


class TestGetFormatForExtension:
    def test_msi(self):
        fmt = get_format_for_extension(".msi")
        assert fmt is not None
        assert fmt.os_slug == "windows"

    def test_zip(self):
        fmt = get_format_for_extension(".zip")
        assert fmt is not None
        assert fmt.os_slug == "windows"

    def test_tar_gz(self):
        fmt = get_format_for_extension(".tar.gz")
        assert fmt is not None
        assert fmt.os_slug == "linux-generic"

    def test_tgz(self):
        fmt = get_format_for_extension(".tgz")
        assert fmt is not None
        assert fmt.os_slug == "linux-generic"

    def test_deb(self):
        fmt = get_format_for_extension(".deb")
        assert fmt is not None
        assert fmt.os_slug == "linux-debian"

    def test_rpm(self):
        fmt = get_format_for_extension(".rpm")
        assert fmt is not None
        assert fmt.os_slug == "linux-rhel"

    def test_unknown(self):
        assert get_format_for_extension(".exe") is None

    def test_case_insensitive(self):
        fmt = get_format_for_extension(".MSI")
        assert fmt is not None


class TestGetAllowedExtensions:
    def test_returns_all_extensions(self):
        extensions = get_allowed_extensions()
        assert ".msi" in extensions
        assert ".zip" in extensions
        assert ".tar.gz" in extensions
        assert ".tgz" in extensions
        assert ".deb" in extensions
        assert ".rpm" in extensions


class TestEnforceMaxFileSizeBytes:
    def test_agent_max_file_size_bytes_is_binary_mib(self, settings):
        settings.AGENT_MAX_FILE_SIZE_MB = 2048
        assert agent_max_file_size_bytes() == 2048 * 1024 * 1024

    def test_accepts_exact_limit(self, settings):
        settings.AGENT_MAX_FILE_SIZE_MB = 1
        enforce_max_file_size_bytes(1 * 1024 * 1024)  # Should not raise

    def test_rejects_one_byte_over(self, settings):
        settings.AGENT_MAX_FILE_SIZE_MB = 1
        with pytest.raises(ValidationError, match="exceeds maximum"):
            enforce_max_file_size_bytes(1 * 1024 * 1024 + 1)


class TestValidateFileExtension:
    def test_valid_extension(self):
        fmt = validate_file_extension("agent.msi")
        assert fmt.os_slug == "windows"

    def test_invalid_extension(self):
        with pytest.raises(ValidationError) as exc:
            validate_file_extension("agent.exe")
        assert "not allowed" in str(exc.value)

    def test_no_extension(self):
        with pytest.raises(ValidationError) as exc:
            validate_file_extension("agent")
        assert "no extension" in str(exc.value)
