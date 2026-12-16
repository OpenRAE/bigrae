"""Verify native chart sources before deriving closed-bootstrap Pod contracts."""

from __future__ import annotations

import base64
import hashlib
import json
import time
import zlib

import yaml
from installation.onprem_release import ArtifactPin
from installation.settings_onprem import OnpremSettings

from gcp_inputs import DeploymentInputError
from onprem_access import HostAccess
from onprem_policy import DUTIES, _validate_profile
from onprem_types import JsonObject


def wait_object(access: HostAccess, kind: str, name: str) -> JsonObject:
    """Wait a bounded time for one kube-system object that a native controller creates."""
    for _ in range(120):
        result = access.kubectl("get", kind, name, "-n", "kube-system", "-o", "json", check=False)
        if result.returncode == 0:
            return json.loads(result.stdout)
        time.sleep(0.5)
    raise DeploymentInputError("the native foundation controller did not produce its declared resource")


def cilium_values(settings: OnpremSettings, configuration: JsonObject) -> JsonObject:
    """Overlay the locally owned Cilium settings on the release values."""
    return {
        **configuration["cilium_values"],
        "kubeProxyReplacement": False,
        "MTU": settings.foundation.mtu,
        # Strict ingress drops pod traffic that did not arrive through WireGuard.
        "encryption": {
            "enabled": True,
            "type": "wireguard",
            "nodeEncryption": True,
            "strictMode": {"ingress": {"enabled": True}},
        },
        "envoy": {"enabled": False},
        "hubble": {"enabled": False},
    }


def chart_source(access: HostAccess, name: str, pin: ArtifactPin, values: JsonObject) -> tuple[JsonObject, JsonObject]:
    """The chart is protected release bytes; values have one typed local owner."""
    chart = wait_object(access, "helmchart", name)
    config = wait_object(access, "helmchartconfig", name)
    spec = chart["spec"]
    if any(
        spec.get(key)
        for key in ("chart", "repo", "valuesSecrets", "authSecret", "insecureSkipTLSVerify", "valuesContent")
    ):
        raise DeploymentInputError("native foundation charts cannot add another configuration or trust source")
    if yaml.safe_load(config["spec"]["valuesContent"]) != values or config["spec"].get("valuesSecrets"):
        raise DeploymentInputError("native foundation chart values differ from admitted configuration")
    # RKE2 embeds each packaged chart archive in its HelmChart; Helm installs these bytes.
    try:
        encoded = spec["chartContent"]
        if not isinstance(encoded, str) or len(encoded) > 4 * 1024 * 1024:
            raise ValueError
        content = base64.b64decode(encoded, validate=True)
    except (KeyError, ValueError):
        raise DeploymentInputError("native chart has no bounded embedded release archive") from None
    if "sha256:" + hashlib.sha256(content).hexdigest() != pin.digest:
        raise DeploymentInputError("native chart archive does not match the admitted release")
    source = {
        "uid": chart["metadata"]["uid"],
        "chart_digest": pin.digest,
        "chart_version": pin.version,
        "values_sha256": hashlib.sha256(json.dumps(values, sort_keys=True).encode()).hexdigest(),
    }
    return chart, source


def job_profile(access: HostAccess, chart: JsonObject, component: str, images: list[str]) -> JsonObject:
    """Only the exact native Job owned by the verified HelmChart is a source."""
    name = chart["metadata"]["name"]
    job = wait_object(access, "job", "helm-install-" + name)
    owners = job["metadata"].get("ownerReferences", [])
    if not any(
        owner.get("kind") == "HelmChart" and owner.get("name") == name and owner.get("uid") == chart["metadata"]["uid"]
        for owner in owners
    ):
        raise DeploymentInputError("native chart Job has forged or missing source ownership")
    profile = {
        "component": component,
        "namespace": "kube-system",
        "controller": "job-controller",
        "spec": job["spec"]["template"]["spec"],
    }
    verify_images(profile, images)
    return profile


def verify_images(profile: JsonObject, images: list[str]) -> None:
    """Refuse a profile with a container image outside its admitted release duty."""
    _validate_profile(profile)
    containers = [*profile["spec"].get("containers", []), *profile["spec"].get("initContainers", [])]
    if any(container["image"] not in images for container in containers):
        raise DeploymentInputError("native component selects an image outside its admitted release duty")


def decode_helm_release(secret: JsonObject) -> JsonObject:
    """Decode Helm's native stored release with strict byte and expansion bounds."""
    try:
        encoded = secret["data"]["release"]
        if not isinstance(encoded, str) or len(encoded) > 4 * 1024 * 1024:
            raise ValueError
        data = base64.b64decode(base64.b64decode(encoded, validate=True), validate=True)
        decoder = zlib.decompressobj(16 + zlib.MAX_WBITS)
        payload = decoder.decompress(data, 4 * 1024 * 1024 + 1)
        if not decoder.eof or decoder.unused_data or len(payload) > 4 * 1024 * 1024:
            raise ValueError
        value = json.loads(payload)
        if not isinstance(value, dict):
            raise ValueError
        return value
    except (ValueError, KeyError, TypeError, zlib.error):
        raise DeploymentInputError("native Helm release is malformed or exceeds its bound") from None


def _contains_values(actual: JsonObject, expected: JsonObject) -> bool:
    """Require every expected value, with its exact type, in the deployed release values."""
    return isinstance(actual, dict) and all(
        key in actual
        and (
            _contains_values(actual[key], value)
            if isinstance(value, dict)
            else type(actual[key]) is type(value) and actual[key] == value
        )
        for key, value in expected.items()
    )


def _matches_release(release: JsonObject, chart_name: str, pin: ArtifactPin) -> bool:
    """Require the deployed release of the named chart, at the pinned version, in kube-system."""
    return (
        release.get("name") == chart_name
        and release.get("namespace") == "kube-system"
        and release.get("info", {}).get("status") == "deployed"
        and release.get("chart", {}).get("metadata", {}).get("version") == pin.version
    )


def release_workloads(
    access: HostAccess, chart_name: str, pin: ArtifactPin, expected_values: JsonObject
) -> list[JsonObject]:
    """Read only the deployed release of the previously verified native chart."""
    secrets = json.loads(
        access.kubectl(
            "get", "secrets", "-n", "kube-system", "-l", "owner=helm,name=" + chart_name, "-o", "json"
        ).stdout
    )["items"]
    deployed = [
        item
        for item in secrets
        if item.get("type") == "helm.sh/release.v1" and item["metadata"].get("labels", {}).get("status") == "deployed"
    ]
    if len(deployed) != 1:
        raise DeploymentInputError("native chart has no unambiguous deployed release")
    release = decode_helm_release(deployed[0])
    if not _matches_release(release, chart_name, pin) or not _contains_values(
        release.get("config", {}), expected_values
    ):
        raise DeploymentInputError("native Helm release identity, version, or values do not match")
    try:
        objects = list(yaml.safe_load_all(release["manifest"]))
    except (KeyError, yaml.YAMLError):
        raise DeploymentInputError("native Helm manifest is malformed") from None
    return [item for item in objects if isinstance(item, dict) and item.get("kind") in {"DaemonSet", "Deployment"}]


def _component_profiles(
    item: JsonObject, component: str, settings: OnpremSettings, configuration: JsonObject
) -> list[JsonObject]:
    """Build one profile per host for a DaemonSet, or one for a Deployment, with admitted images only."""
    from onprem_kube import daemonset_spec

    controller = DUTIES[component][2]
    expected_kind = "DaemonSet" if controller == "daemon-set-controller" else "Deployment"
    if item["kind"] != expected_kind:
        raise DeploymentInputError("native component changes its reviewed controller duty")
    spec = item["spec"]["template"]["spec"]
    specs = (
        [daemonset_spec(spec, host.name) for host in settings.inventory.platform_hosts]
        if expected_kind == "DaemonSet"
        else [spec]
    )
    profiles = []
    for value in specs:
        profile = {"component": component, "namespace": "kube-system", "controller": controller, "spec": value}
        verify_images(profile, configuration["images"][component])
        profiles.append(profile)
    return profiles


def workload_profiles(
    objects: list[JsonObject], components: set[str], settings: OnpremSettings, configuration: JsonObject
) -> dict[str, list[JsonObject]]:
    """Native release names map to a fixed reviewed component set."""
    result = {}
    for item in objects:
        spec = item["spec"]["template"]["spec"]
        matches = [component for component in components if DUTIES[component][1] == spec.get("serviceAccountName")]
        if len(matches) != 1 or item["metadata"].get("namespace", "kube-system") != "kube-system":
            raise DeploymentInputError("native release introduces an unreviewed system workload")
        component = matches[0]
        if component in result:
            raise DeploymentInputError("native release duplicates a reviewed component duty")
        result[component] = _component_profiles(item, component, settings, configuration)
    if set(result) != components:
        raise DeploymentInputError("native Helm release is missing a reviewed foundation workload")
    return result
