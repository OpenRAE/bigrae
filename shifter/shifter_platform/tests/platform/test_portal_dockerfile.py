"""Portal container image invariants."""

from __future__ import annotations

import re
import shlex
import shutil
import subprocess
from pathlib import Path

from packaging.requirements import Requirement
from packaging.utils import canonicalize_name
from packaging.version import Version

REPO_ROOT = Path(__file__).resolve().parents[4]
DOCKERFILE = REPO_ROOT / "shifter" / "shifter_platform" / "Dockerfile"


def _dockerfile_export_argv() -> list[str]:
    """Return the image's ``uv export`` command, without its output file."""
    lines = DOCKERFILE.read_text(encoding="utf-8").splitlines(keepends=True)
    logical = "".join(line for line in lines if not line.lstrip().startswith("#")).replace("\\\n", " ")
    match = re.search(r"\buv export\b[^&|>\n]*", logical)
    assert match, "The portal image must export its dependencies with uv export"
    argv = shlex.split(match.group(0))
    if "--output-file" in argv:
        index = argv.index("--output-file")
        del argv[index : index + 2]
    return argv


def _image_requirements() -> list[Requirement]:
    """Run the image's export command against the committed lock."""
    uv = shutil.which("uv")
    assert uv, "uv must be on PATH to export the image requirements"
    result = subprocess.run(  # noqa: S603 - absolute uv path, argv parsed from the Dockerfile, no shell
        [uv, *_dockerfile_export_argv()[1:], "--quiet"],
        cwd=DOCKERFILE.parent,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    lines = result.stdout.replace("\\\n", " ").splitlines()
    pins = [line for line in lines if line and not line.startswith(("#", " "))]
    unhashed = [line for line in pins if " --hash=sha256:" not in line]
    assert pins and not unhashed, f"Every exported requirement must carry a hash: {unhashed}"
    return [Requirement(line.split(" --hash=")[0]) for line in pins]


def test_image_export_is_frozen_hashed_and_selects_no_extra() -> None:
    """The image installs one hash-pinned export of uv.lock (#3060); GCP SDKs are base dependencies (#2868)."""
    argv = _dockerfile_export_argv()
    assert {"--frozen", "--no-dev", "--no-default-groups", "--no-emit-project"} <= set(argv)
    assert "--extra" not in argv
    assert "--all-extras" not in argv
    assert "--no-hashes" not in argv
    dockerfile = DOCKERFILE.read_text(encoding="utf-8")
    assert "--require-hashes" in dockerfile
    assert "requirements-gcp" not in dockerfile


def test_image_requirements_include_gcp_sdks_and_exclude_dev_tools() -> None:
    environment = {"python_version": "3.14", "python_full_version": "3.14.0", "sys_platform": "linux"}
    pins = {
        canonicalize_name(req.name): next(iter(req.specifier)).version
        for req in _image_requirements()
        if req.marker is None or req.marker.evaluate(environment)
    }
    gcp = {"google-cloud-pubsub", "google-cloud-secret-manager", "google-cloud-storage", "kubernetes", "google-auth"}
    assert gcp <= pins.keys()
    assert not {"pytest", "ruff", "mypy", "pre-commit"} & pins.keys()
    assert Version(pins["oauthlib"]) >= Version("4.0.1")


def test_portal_image_creates_owned_appuser_home() -> None:
    dockerfile = DOCKERFILE.read_text(encoding="utf-8")

    assert "--create-home --home-dir /home/appuser" in dockerfile
    assert "HOME=/home/appuser" in dockerfile
    assert "/home/appuser/.terraform.d/plugin-cache" in dockerfile
    assert "/home/appuser/.pulumi" in dockerfile
    assert "chown -R appuser:appgroup /app/staticfiles /app/media /home/appuser" in dockerfile


def test_portal_image_builds_django_artifacts_as_appuser() -> None:
    dockerfile = DOCKERFILE.read_text(encoding="utf-8")

    user_index = dockerfile.index("USER appuser")
    compile_index = dockerfile.index("python manage.py compilemessages")
    collect_index = dockerfile.index("python manage.py collectstatic --noinput")
    healthcheck_index = dockerfile.index("HEALTHCHECK")

    assert user_index < compile_index < collect_index < healthcheck_index
    assert "BUILD_DJANGO_SECRET_KEY=" in dockerfile
    assert "BUILD_FIELD_ENCRYPTION_KEY=" in dockerfile
    assert 'DJANGO_SECRET_KEY="$BUILD_DJANGO_SECRET_KEY"' in dockerfile
    assert 'FIELD_ENCRYPTION_KEY="$BUILD_FIELD_ENCRYPTION_KEY"' in dockerfile
    assert "OIDC_RP_CLIENT_ID=build-time-client" in dockerfile
    assert "DJANGO_DEBUG=True" not in dockerfile


def test_portal_image_ships_exactly_the_bootstrap_manifest_packs() -> None:
    """Explicit pack copies agree with the in-box manifest; no other pack ships (#2550)."""
    from cms.services._inbox_catalog import SHIPPED_INBOX_MANIFEST, load_inbox_manifest
    from tests._environment_packs import ENVIRONMENT_PACKS_ROOT, shipped_pack_copies

    copies = shipped_pack_copies()
    manifest_refs = {request.package_ref for request in load_inbox_manifest(SHIPPED_INBOX_MANIFEST)}
    assert set(copies) == manifest_refs
    for package_ref, source in copies.items():
        assert source.parent == ENVIRONMENT_PACKS_ROOT
        assert source.name == Path(package_ref).name
        assert (source / "pack.yaml").is_file()

    dockerfile = DOCKERFILE.read_text(encoding="utf-8")
    assert not re.search(r"^COPY\s+(?:--\S+\s+)*environment-packs/?\s", dockerfile, re.MULTILINE)
    for package_ref in copies:
        assert f"COPY --chown=appuser:appgroup environment-packs/{Path(package_ref).name} {package_ref}\n" in dockerfile
    development_packs = {path.name for path in ENVIRONMENT_PACKS_ROOT.iterdir() if path.is_dir()} - {
        source.name for source in copies.values()
    }
    assert development_packs == {"preparation-http-smoke", "shifter-raes-validation"}


def test_environment_packs_have_one_canonical_source() -> None:
    """Retired pack locations hold no maintained copies (#2550)."""
    from cms.services._inbox_catalog import SHIPPED_INBOX_MANIFEST

    retired = [REPO_ROOT / "scenario-dev", *(path for path in SHIPPED_INBOX_MANIFEST.parent.iterdir() if path.is_dir())]
    assert [str(path.relative_to(REPO_ROOT)) for path in retired if path.exists()] == []
