"""Verify and extract dedicated P03 Rook/Ceph release artifacts before cluster changes."""

from __future__ import annotations

import json
import re
import tarfile
from collections.abc import Mapping
from pathlib import Path, PurePosixPath

import yaml
from installation.onprem_release import OnpremReleaseManifest, _unique_mapping

from gcp_inputs import DeploymentInputError, private_workdir
from onprem_artifacts import copy_verified
from onprem_policy import _IMAGE
from onprem_state import write_private_bytes
from onprem_storage_policy import STORAGE_DUTIES, validate_storage_profile
from onprem_types import JsonObject

ROOK_CHART_ARCHIVE = "rook-ceph.tgz"
STORAGE_IMAGES_ARCHIVE = "storage-images.tar.zst"
STORAGE_CONFIGURATION_FILE = "storage-configuration.json"
_ROOK_CHART_NAME = "rook-ceph"
_MAX_CHART_BYTES = 32 * 1024 * 1024
NON_OPERATOR_DUTIES = frozenset(set(STORAGE_DUTIES) - {"rook-operator"})
_PLACEHOLDER_RE = re.compile(r"\{\{([A-Z0-9_]+)\}\}")
_MALFORMED_SINGLE_OPEN_RE = re.compile(r"(?<!\{)\{\w+\}\}", re.ASCII)
_UUID_PATTERN = r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$"

TEMPLATE_PARAMETER_PATTERNS: dict[str, re.Pattern[str]] = {
    "HOST_NAME": re.compile(r"^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?$"),
    "DEVICE_NAME": re.compile(r"^[a-zA-Z0-9._-]+$"),
    "DEVICE_PATH": re.compile(r"^/dev/[a-zA-Z0-9._-]+$"),
    "FSID": re.compile(_UUID_PATTERN),
    "CLUSTER_UID": re.compile(_UUID_PATTERN),
    "MON_ID": re.compile(r"^[a-c]$"),
    "MON_PUBLIC_IP": re.compile(r"^\d{1,3}(?:\.\d{1,3}){3}$", re.ASCII),
    "MGR_ID": re.compile(r"^[a-b]$"),
    "OSD_ID": re.compile(r"^[0-2]$"),
    "OSD_UUID": re.compile(_UUID_PATTERN),
    "OSD_BLOCK_PATH": re.compile(
        r"^/dev/(?:ceph-[0-9a-f-]{36}/osd-block-[0-9a-f-]{36}|mapper/[A-Za-z0-9_.-]+|[a-zA-Z0-9._-]+)$"
    ),
    "OSD_DEVICE_CLASS": re.compile(r"^(?:hdd|ssd|nvme)$"),
    "CEPH_VERSION_LABEL": re.compile(r"^ceph version 19\.\d+\.\d+(?:-\d+)? squid$", re.ASCII),
}

_SAMPLE_TEMPLATE_PARAMETERS: dict[str, str] = {
    "HOST_NAME": "platform-1",
    "DEVICE_NAME": "vdb",
    "DEVICE_PATH": "/dev/vdb",
    "FSID": "11111111-2222-3333-4444-555555555555",
    "CLUSTER_UID": "22222222-3333-4444-5555-666666666666",
    "MON_ID": "a",
    "MON_PUBLIC_IP": "10.41.0.10",
    "MGR_ID": "a",
    "OSD_ID": "0",
    "OSD_UUID": "99999999-8888-7777-6666-555555555555",
    "OSD_BLOCK_PATH": "/dev/ceph-11111111-2222-3333-4444-555555555555/osd-block-99999999-8888-7777-6666-555555555555",
    "OSD_DEVICE_CLASS": "hdd",
    "CEPH_VERSION_LABEL": "ceph version 19.2.2-0 squid",
}


def stage_storage_artifacts(source: Path, destination: Path, manifest: OnpremReleaseManifest) -> dict[str, Path]:
    """Copy and digest-verify every consumed P03 storage artifact into private workdir custody."""
    if manifest.storage is None:
        raise DeploymentInputError("dedicated storage installation requires a complete storage release")
    private_workdir(destination)
    pins = {
        ROOK_CHART_ARCHIVE: manifest.storage.rook_chart,
        STORAGE_IMAGES_ARCHIVE: manifest.storage.storage_images,
        STORAGE_CONFIGURATION_FILE: manifest.storage.storage_configuration,
    }
    return {name: copy_verified(source / name, destination / name, pin.digest) for name, pin in pins.items()}


def _valid_storage_images(images: object) -> bool:
    """Verify that every storage duty maps to a bounded list of digest-pinned container images."""
    return (
        isinstance(images, dict)
        and set(images) == set(STORAGE_DUTIES)
        and all(isinstance(values, list) and 1 <= len(values) <= 16 for values in images.values())
        and all(
            isinstance(item, str) and _IMAGE.fullmatch(item) is not None
            for values in images.values()
            for item in values
        )
    )


def _substitute_template_str(text: str, parameters: Mapping[str, str]) -> str:
    """Substitute {{KEY}} placeholders in one string while rejecting malformed braces."""
    if _MALFORMED_SINGLE_OPEN_RE.search(text) is not None:
        raise DeploymentInputError("storage workload template contains malformed placeholder syntax")

    def _replace(match: re.Match[str]) -> str:
        """Resolve one placeholder key against the validated parameter mapping."""
        key = match.group(1)
        if key not in parameters:
            raise DeploymentInputError("storage workload template references an unbound parameter")
        return parameters[key]

    rendered = _PLACEHOLDER_RE.sub(_replace, text)
    if "{{" in rendered:
        raise DeploymentInputError("storage workload template contains malformed placeholder syntax")
    return rendered


def _substitute_template_node(node: object, parameters: Mapping[str, str]) -> object:
    """Recursively substitute validated template parameters across strings, lists, and dicts."""
    result: object = node
    if isinstance(node, str):
        result = _substitute_template_str(node, parameters)
    elif isinstance(node, list):
        result = [_substitute_template_node(item, parameters) for item in node]
    elif isinstance(node, dict):
        result = {str(key): _substitute_template_node(val, parameters) for key, val in node.items()}
    return result


def render_template_spec(template: JsonObject, parameters: Mapping[str, str]) -> JsonObject:
    """Substitute strictly regex-validated scalar parameters into a release-pinned PodSpec template."""
    for key, value in parameters.items():
        pattern = TEMPLATE_PARAMETER_PATTERNS.get(key)
        if pattern is None or not isinstance(value, str) or pattern.fullmatch(value) is None:
            raise DeploymentInputError("storage workload template parameter failed validation")
    rendered = _substitute_template_node(template, parameters)
    if not isinstance(rendered, dict):
        raise DeploymentInputError("storage workload template did not render a Pod specification")
    return rendered


def _valid_duty_template_list(duty: str, items: object, allowed_images: set[str]) -> bool:
    """Verify sample rendering, ServiceAccount, pinned images, and profile bounds for one duty."""
    if not isinstance(items, list) or not 1 <= len(items) <= 8 or not all(isinstance(t, dict) for t in items):
        return False
    ns_name, expected_sa, controller = STORAGE_DUTIES[duty]
    for item in items:
        spec = render_template_spec(item, _SAMPLE_TEMPLATE_PARAMETERS)
        spec.setdefault("serviceAccountName", "default")
        containers = [*spec.get("containers", []), *spec.get("initContainers", [])]
        if (
            spec["serviceAccountName"] != expected_sa
            or not containers
            or any(c.get("image") not in allowed_images for c in containers)
        ):
            return False
        validate_storage_profile({"component": duty, "namespace": ns_name, "controller": controller, "spec": spec})
    return True


def _valid_workload_templates(templates: object, images: Mapping[str, list[str]]) -> bool:
    """Verify that workload templates cover all non-operator storage duties cleanly."""
    if not isinstance(templates, dict) or set(templates) != NON_OPERATOR_DUTIES:
        return False
    return all(_valid_duty_template_list(duty, items, set(images[duty])) for duty, items in templates.items())


def load_storage_configuration(path: Path) -> JsonObject:
    """Load digest-verified storage image pins, operator values, and release-pinned workload templates."""
    try:
        if path.stat().st_size > 1024 * 1024:
            raise ValueError
        data = json.loads(path.read_text(encoding="utf-8"), object_pairs_hook=_unique_mapping)
        if (
            not isinstance(data, dict)
            or set(data) != {"images", "operator_values", "workload_templates"}
            or not isinstance(data["operator_values"], dict)
            or not _valid_storage_images(data["images"])
            or not _valid_workload_templates(data["workload_templates"], data["images"])
        ):
            raise ValueError
        return data
    except (OSError, ValueError, TypeError, KeyError):
        raise DeploymentInputError("storage release configuration is incomplete or malformed") from None


def _safe_chart_member(member: tarfile.TarInfo, seen: set[str]) -> bool:
    """Admit only unique regular files or directories confined under rook-ceph/ without setuid/setgid."""
    path = PurePosixPath(member.name)
    return (
        not path.is_absolute()
        and ".." not in path.parts
        and len(path.parts) >= 1
        and path.parts[0] == _ROOK_CHART_NAME
        and (member.isfile() or member.isdir())
        and not (member.mode & 0o6000)
        and str(path) not in seen
    )


def _extract_chart_member(payload: tarfile.TarFile, member: tarfile.TarInfo, destination: Path) -> None:
    """Write one validated chart directory or regular file into private workdir custody."""
    rel = PurePosixPath(member.name)
    target = destination.joinpath(*rel.parts)
    if member.isdir():
        target.mkdir(mode=0o700, parents=True, exist_ok=True)
        return
    target.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    handle = payload.extractfile(member)
    if handle is None:
        raise DeploymentInputError("Rook chart archive member could not be read")
    with handle:
        write_private_bytes(target, handle.read())


def _verify_chart_metadata(chart_root: Path, expected_version: str) -> None:
    """Verify Chart.yaml name and exact chart version against the release manifest."""
    chart_yaml = chart_root / "Chart.yaml"
    if not chart_yaml.is_file():
        raise DeploymentInputError("Rook chart archive has no Chart.yaml")
    try:
        metadata = yaml.safe_load(chart_yaml.read_text(encoding="utf-8"))
    except yaml.YAMLError:
        raise DeploymentInputError("Rook Chart.yaml is malformed") from None
    if (
        not isinstance(metadata, dict)
        or metadata.get("name") != _ROOK_CHART_NAME
        or not isinstance(metadata.get("version"), str)
        or metadata["version"].removeprefix("v") != expected_version.removeprefix("v")
    ):
        raise DeploymentInputError("Rook chart identity or version does not match the admitted release")


def extract_rook_chart(archive: Path, destination: Path, expected_version: str) -> Path:
    """Safely extract the verified rook-ceph Helm chart archive and check its exact version."""
    private_workdir(destination)
    chart_root = destination / _ROOK_CHART_NAME
    total_bytes = 0
    seen: set[str] = set()
    try:
        with tarfile.open(archive, "r:gz") as payload:
            members = payload.getmembers()
            for member in members:
                if not _safe_chart_member(member, seen):
                    raise DeploymentInputError("Rook chart archive contains an unsafe entry")
                seen.add(str(PurePosixPath(member.name)))
                total_bytes += member.size if member.isfile() else 0
                if total_bytes > _MAX_CHART_BYTES:
                    raise DeploymentInputError("Rook chart archive exceeds its unpacked size bound")
            for member in members:
                _extract_chart_member(payload, member, destination)
    except (OSError, tarfile.TarError):
        raise DeploymentInputError("Rook chart archive is unreadable or malformed") from None
    _verify_chart_metadata(chart_root, expected_version)
    return chart_root
