"""Check the Python distributions installed in a built image (#2868, #2877).

Every installed distribution must be in the production uv export at the
exported version. The export has no dev groups, so no development tool or
unlocked package can ship. The portal image runs on GCP and AWS, so the cloud
SDKs are its runtime dependencies. The stack smoke runs this file in the portal
image, and the deployer image job runs it in the deployer image.

Run: python runtime_dependencies.py --requirements <uv export> --profile portal|deployer
"""

from __future__ import annotations

import argparse
import re
import sys
from importlib import metadata
from pathlib import Path

# The distributions that each image must carry.
PROFILES = {
    "portal": (
        "google-auth",
        "google-cloud-pubsub",
        "google-cloud-secret-manager",
        "google-cloud-storage",
        "kubernetes",
    ),
    "deployer": (),
}
REQUIREMENT = re.compile(r"([A-Za-z0-9][A-Za-z0-9._-]*)==([^\s;\\]+)")


def _normalize(name: str) -> str:
    """Return the PEP 503 normalized form of a distribution name."""
    return re.sub(r"[-_.]+", "-", name).lower()


def exported_versions(export: Path) -> dict[str, set[str]]:
    """Return each pinned distribution in a uv export with its versions.

    A universal export can pin one name at several versions, each under its own
    environment marker. The hashed install applies the markers, so each version
    that the export pins for a name is a valid installed version.
    """
    versions: dict[str, set[str]] = {}
    for line in export.read_text(encoding="utf-8").splitlines():
        match = REQUIREMENT.match(line)
        if match:
            versions.setdefault(_normalize(match.group(1)), set()).add(match.group(2))
    return versions


def failures(installed: dict[str, str], exported: dict[str, set[str]], required: tuple[str, ...]) -> list[str]:
    """Return one message for each missing required or unexported distribution."""
    names = {_normalize(name): version for name, version in installed.items()}
    export = {_normalize(name): versions for name, versions in exported.items()}
    missing = [f"missing runtime dependency {name}" for name in required if name not in names]
    unexported = [
        f"{name} {version} is not in the production export"
        for name, version in sorted(names.items())
        if version not in export.get(name, set())
    ]
    return missing + unexported


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--requirements", required=True, type=Path, help="the production uv export of the image")
    parser.add_argument("--profile", required=True, choices=sorted(PROFILES), help="the image under test")
    args = parser.parse_args(argv)
    installed = {dist.metadata["Name"]: dist.version for dist in metadata.distributions()}
    problems = failures(installed, exported_versions(args.requirements), PROFILES[args.profile])
    for problem in problems:
        print(f"runtime-dependencies: {problem}", file=sys.stderr)
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
