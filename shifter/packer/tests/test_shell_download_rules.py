"""Negative and positive cases for the shell download rules in lint/shell_downloads.py.

The packer-lint CI job runs the rules on the checked-in scripts. These tests give
each rule synthetic scripts that it must reject or accept.
"""

from __future__ import annotations

import pytest

from lint.shell_downloads import check_script

GUEST_SCRIPT = "scripts/kali/example.sh"
HELPER = "scripts/common/verified-fetch.sh"
SHA = "a" * 64
FINGERPRINT = "827C8569F2518CC677FECA1AED65462EC8D5E4C5"
COMMIT = "628cffe249d4ef04b6ce0f4ebed2ab3bad8f6e3c"
PINNED_CLONE = f"""\
CALDERA_COMMIT="{COMMIT}"
git clone https://github.com/mitre/caldera.git /opt/caldera
git -C /opt/caldera checkout --detach "${{CALDERA_COMMIT}}"
if [[ "$(git -C /opt/caldera rev-parse HEAD)" != "${{CALDERA_COMMIT}}" ]]; then exit 1; fi
git -C /opt/caldera submodule update --init --recursive
"""


def _rules(text: str, path: str = GUEST_SCRIPT) -> list[str]:
    return sorted({finding.rule for finding in check_script(text, path)})


@pytest.mark.parametrize(
    "text",
    [
        "curl -fsSL https://example.com/install.sh | bash\n",
        "wget -qO- https://example.com/install.sh | sudo sh\n",
        'sudo sh -c "$(curl -fsSL https://example.com/install.sh)"\n',
        "bash <(curl -fsSL https://example.com/install.sh)\n",
        "/usr/bin/curl -fsSL https://example.com/install.sh | /bin/bash -s -- --yes\n",
    ],
)
def test_a_shell_that_runs_a_download_fails(text):
    assert "no-pipe-to-shell" in _rules(text, HELPER)


@pytest.mark.parametrize(
    "text",
    [
        "curl -fsS -o /tmp/tool.deb https://example.com/tool.deb\n",
        "wget -q https://example.com/tool.deb\n",
        "sudo /usr/bin/curl -o /tmp/a https://example.com/a\n",
        'out="$(curl -fsS https://example.com/version)"\n',
    ],
)
def test_a_download_outside_the_verified_helper_fails(text):
    assert _rules(text) == ["download-outside-helper"]


def test_the_verified_helper_may_download():
    assert _rules('curl -fsSL --proto "=https" -o "${out}" "${url}"\n', HELPER) == []


@pytest.mark.parametrize(
    "text",
    [
        "fetch_verified https://example.com/a abc123 /tmp/a\n",
        'fetch_verified https://example.com/a "${SHA}" /tmp/a\n',
        f'SHA="{SHA}"\nSHA="{SHA}"\nfetch_verified https://example.com/a "${{SHA}}" /tmp/a\n',
        'SHA="$(cat /tmp/digest)"\nfetch_verified https://example.com/a "${SHA}" /tmp/a\n',
        f"fetch_verified https://example.com/a {SHA}\n",
        "install_apt_key https://example.com/key.gpg /usr/share/keyrings/a.gpg\n",
        "install_apt_key https://example.com/key.gpg /usr/share/keyrings/a.gpg 827C8569\n",
        'install_apt_key https://example.com/key.gpg /usr/share/keyrings/a.gpg "${FPR}"\n',
    ],
)
def test_a_helper_call_without_a_pinned_digest_or_key_fails(text):
    assert _rules(text) == ["unpinned-verified-download"]


@pytest.mark.parametrize(
    "text",
    [
        f"fetch_verified https://example.com/a {SHA} /tmp/a\n",
        f'SHA="{SHA}"\nfetch_verified https://example.com/a "${{SHA}}" /tmp/a\n',
        f"SHA={SHA}\nfetch_verified https://example.com/a $SHA /tmp/a\n",
        f"install_apt_key https://example.com/key.gpg /usr/share/keyrings/a.gpg {FINGERPRINT}\n",
    ],
)
def test_a_helper_call_with_a_pinned_digest_or_key_passes(text):
    assert _rules(text) == []


@pytest.mark.parametrize(
    "text",
    [
        PINNED_CLONE.replace("caldera.git /opt/caldera", "caldera.git --recursive /opt/caldera"),
        "git clone https://github.com/mitre/caldera.git /opt/caldera\n",
        PINNED_CLONE.replace(f'"{COMMIT}"', '"master"'),
        PINNED_CLONE.replace("rev-parse HEAD", "rev-parse --short HEAD~1").replace("HEAD~1", "main"),
        PINNED_CLONE.replace("--detach ", ""),
        PINNED_CLONE.replace("-C /opt/caldera checkout", "-C /opt/other checkout"),
        PINNED_CLONE.replace("-C /opt/caldera rev-parse", "-C /opt/other rev-parse"),
        PINNED_CLONE.replace("git clone https://github.com/mitre/caldera.git /opt/caldera\n", "")
        + "git clone https://github.com/mitre/caldera.git /opt/caldera\n",
        PINNED_CLONE.replace("git -C /opt/caldera submodule update --init --recursive\n", "").replace(
            "if [[", "git -C /opt/caldera submodule update --init --recursive\nif [["
        ),
    ],
)
def test_a_git_clone_without_a_checked_pinned_commit_fails(text):
    assert _rules(text) == ["unpinned-git-clone"]


def test_a_git_clone_at_a_checked_pinned_commit_passes():
    assert _rules(PINNED_CLONE) == []


@pytest.mark.parametrize(
    "text",
    [
        "apt-get install -y ca-certificates curl gnupg wget\n",
        "# curl -fsSL https://example.com/install.sh | bash\n",
        'echo "curl -fsSL https://example.com/install.sh | bash"\n',
        "cat > /tmp/note << 'EOF'\ncurl https://example.com | sh\nEOF\n",
    ],
)
def test_text_that_only_names_a_downloader_passes(text):
    assert _rules(text) == []


def test_a_script_that_does_not_parse_fails():
    assert _rules("if [[ -f /tmp/a ]]; then\n") == ["parse-error"]
