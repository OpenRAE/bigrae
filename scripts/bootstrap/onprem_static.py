"""Host-file and CRI evidence for static Pods outside API admission."""

from __future__ import annotations

import copy
import hashlib
import json
import time

import yaml
from installation.settings_onprem import OnpremSettings

from gcp_inputs import DeploymentInputError
from onprem_access import HostAccess
from onprem_contract_custody import ContractCustody
from onprem_state import FoundationState
from onprem_types import JsonObject

STATIC_COMPONENTS = ("etcd", "kube-apiserver", "kube-controller-manager", "kube-scheduler", "kube-proxy")
CRI = ["/var/lib/rancher/rke2/bin/crictl", "--runtime-endpoint", "unix:///run/k3s/containerd/containerd.sock"]

# The kubelet restart backoff reaches its 300-second maximum; at boot a component can wait there.
RUNNING_ATTEMPTS = 66
RUNNING_DELAY = 5


def running_container(access: HostAccess, name: str) -> JsonObject:
    """Wait, within a bound, for exactly one running container of a static Pod component."""
    for attempt in range(RUNNING_ATTEMPTS):
        result = access.run([*CRI, "ps", "--state", "Running", "--name", name, "-o", "json"])
        running = [item for item in json.loads(result.stdout)["containers"] if item["metadata"]["name"] == name]
        if len(running) == 1:
            return running[0]
        if attempt + 1 < RUNNING_ATTEMPTS:
            time.sleep(RUNNING_DELAY)
    raise DeploymentInputError("running static Pod image identity was not established")


def static_spec_digest(manifest: JsonObject) -> str:
    """Digest a static Pod spec without the rotating credential digest.

    RKE2 sets FILE_HASH to the SHA-256 of the files that the Pod mounts. The agent reissues
    client certificates at each start, so this value changes without a change to the spec.
    """
    spec = copy.deepcopy(manifest["spec"])
    for container in spec.get("containers", []):
        for item in container.get("env", []):
            if item.get("name") == "FILE_HASH":
                item["value"] = ""
    return hashlib.sha256(json.dumps(spec, sort_keys=True).encode()).hexdigest()


def node_restriction_enabled(manifest: JsonObject) -> bool:
    """The system Pod policy leaves node mirror records to NodeRestriction."""
    args = [*manifest["spec"]["containers"][0].get("command", []), *manifest["spec"]["containers"][0].get("args", [])]

    def plugins(flag: str) -> set[str]:
        """Collect the admission plugin names that one flag lists."""
        return {name for arg in args if arg.startswith(flag + "=") for name in arg.split("=", 1)[1].split(",")}

    return "NodeRestriction" in plugins("--enable-admission-plugins") - plugins("--disable-admission-plugins")


def _verify_static_manifest(name: str, manifest: JsonObject, image: str) -> None:
    """Require one container with the admitted image, no init containers, and NodeRestriction on the API server."""
    containers = manifest["spec"].get("containers", [])
    if len(containers) != 1 or containers[0].get("image") != image or manifest["spec"].get("initContainers"):
        raise DeploymentInputError("static Pod executable contract differs from the admitted release")
    if name == "kube-apiserver" and not node_restriction_enabled(manifest):
        raise DeploymentInputError("the API server does not enforce NodeRestriction")


def _verify_running_image(access: HostAccess, name: str, image: str) -> None:
    """Require that the running container uses the local image with the admitted digest."""
    running = running_container(access, name)
    status = json.loads(access.run([*CRI, "inspecti", image]).stdout)["status"]
    digests = status.get("repoDigests", [])
    pinned = any(value.endswith("@" + image.split("@", 1)[1]) for value in digests)
    if not pinned or running["imageRef"] not in {status["id"], image, *digests}:
        raise DeploymentInputError("running static Pod image identity was not established")


def verify_static_pods(
    access: HostAccess, configuration: JsonObject, state: FoundationState, host_name: str, *, retain: bool = False
) -> None:
    """Require host-owned static Pod manifests that run the admitted release images."""
    custody = ContractCustody(state)
    directory = "/var/lib/rancher/rke2/agent/pod-manifests/"
    names = set(access.run(["ls", "-1", directory]).stdout.splitlines())
    if names != {name + ".yaml" for name in STATIC_COMPONENTS}:
        raise DeploymentInputError("host has unexpected or missing static Pod manifests")
    for name in STATIC_COMPONENTS:
        path = directory + name + ".yaml"
        details = access.run(["stat", "--format=%u:%a:%F", path]).stdout.strip().split(":")
        if details[0] != "0" or int(details[1], 8) & 0o022 or details[2] != "regular file":
            raise DeploymentInputError("static Pod manifest is not protected by host ownership")
        manifest = yaml.safe_load(access.run(["cat", path]).stdout)
        image = configuration["static_images"][name + "-image"]
        _verify_static_manifest(name, manifest, image)
        source_name = "static/" + host_name + "/" + name
        if retain or source_name in custody.value["sources"]:
            custody.source(
                source_name,
                {"spec_sha256": static_spec_digest(manifest)},
            )
        _verify_running_image(access, name, image)
    custody.source("node/" + host_name, {"initialized": True})


def verify_etcd_members(access: HostAccess, settings: OnpremSettings) -> None:
    """Require exactly the three admitted servers as voting datastore members."""
    containers = json.loads(access.run([*CRI, "ps", "--state", "Running", "--name", "etcd", "-o", "json"]).stdout)[
        "containers"
    ]
    if len(containers) != 1:
        raise DeploymentInputError("there is no unambiguous running native datastore")
    result = access.run(
        [
            *CRI,
            "exec",
            containers[0]["id"],
            "etcdctl",
            "--endpoints=https://127.0.0.1:2379",
            "--cacert=/var/lib/rancher/rke2/server/tls/etcd/server-ca.crt",
            "--cert=/var/lib/rancher/rke2/server/tls/etcd/server-client.crt",
            "--key=/var/lib/rancher/rke2/server/tls/etcd/server-client.key",
            "member",
            "list",
            "--write-out=json",
        ]
    )
    members = json.loads(result.stdout)["members"]
    urls = {"https://" + str(host.platform_address) + ":2379" for host in settings.inventory.platform_hosts}
    if (
        len(members) != 3
        or any(item.get("isLearner") for item in members)
        or {url for item in members for url in item.get("clientURLs", [])} != urls
    ):
        raise DeploymentInputError("native datastore membership does not match the three admitted servers")
