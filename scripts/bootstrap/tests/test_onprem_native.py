"""Native bootstrap source identity, expansion bounds, and image authority."""

import base64
import gzip
import json
from pathlib import Path

import pytest

from gcp_inputs import DeploymentInputError
from gcp_process import ProcessResult
from onprem_access import HostAccess
from onprem_native import decode_helm_release, job_profile, verify_images


def test_native_helm_release_roundtrip_uses_standard_encoding():
    release = {"name": "rke2-cilium", "manifest": "apiVersion: v1\nkind: ServiceAccount\n"}
    encoded = base64.b64encode(base64.b64encode(gzip.compress(json.dumps(release).encode()))).decode()
    assert decode_helm_release({"data": {"release": encoded}}) == release


@pytest.mark.parametrize("data", ["not-base64", "", base64.b64encode(b"not-an-archive").decode()])
def test_invalid_native_release_never_reaches_a_yaml_parser(data):
    with pytest.raises(DeploymentInputError):
        decode_helm_release({"data": {"release": data}})


def test_native_release_expansion_is_bounded():
    encoded = base64.b64encode(base64.b64encode(gzip.compress(b"x" * (4 * 1024 * 1024 + 1)))).decode()
    with pytest.raises(DeploymentInputError):
        decode_helm_release({"data": {"release": encoded}})


def test_native_job_cannot_forge_chart_ownership():
    image = "registry.example.invalid/helm@sha256:" + "a" * 64
    chart = {"metadata": {"name": "rke2-cilium", "uid": "verified-chart"}}
    job = {
        "metadata": {"ownerReferences": [{"kind": "HelmChart", "name": "rke2-cilium", "uid": "forged-chart"}]},
        "spec": {
            "template": {
                "spec": {"serviceAccountName": "helm-rke2-cilium", "containers": [{"name": "helm", "image": image}]}
            }
        },
    }

    class Transcript:
        def run(self, argv, **kwargs):
            assert argv[:2] == ["ssh", "-F"]
            assert " get job helm-install-rke2-cilium " in argv[-1]
            return ProcessResult(0, json.dumps(job))

    access = HostAccess(Transcript(), Path("/private/ssh-config"), "platform-1")
    with pytest.raises(DeploymentInputError):
        job_profile(access, chart, "helm-cilium", [image])
    job["metadata"]["ownerReferences"][0]["uid"] = "verified-chart"
    assert job_profile(access, chart, "helm-cilium", [image])["spec"]["containers"][0]["image"] == image
    with pytest.raises(DeploymentInputError):
        job_profile(access, chart, "helm-cilium", ["registry.example.invalid/helm@sha256:" + "b" * 64])


def test_image_digest_cannot_cross_component_duties():
    profile = {
        "component": "cilium",
        "namespace": "kube-system",
        "controller": "daemon-set-controller",
        "spec": {
            "serviceAccountName": "cilium",
            "containers": [{"name": "agent", "image": "registry.example.invalid/cilium@sha256:" + "a" * 64}],
        },
    }
    with pytest.raises(DeploymentInputError):
        verify_images(profile, ["registry.example.invalid/dns@sha256:" + "a" * 64])


def test_bundled_coredns_chart_accounts_map_to_reviewed_duties():
    """The RKE2 CoreDNS chart sets serviceAccount.name to coredns for the server."""
    from onprem_native import workload_profiles

    images = {
        "coredns": "registry.example.invalid/coredns@sha256:" + "c" * 64,
        "coredns-autoscaler": "registry.example.invalid/autoscaler@sha256:" + "d" * 64,
    }
    accounts = {"coredns": "coredns", "coredns-autoscaler": "rke2-coredns-rke2-coredns-autoscaler"}
    objects = [
        {
            "kind": "Deployment",
            "metadata": {"name": name, "namespace": "kube-system"},
            "spec": {
                "template": {
                    "spec": {
                        "serviceAccountName": accounts[name],
                        "containers": [{"name": name, "image": images[name]}],
                    }
                }
            },
        }
        for name in images
    ]
    configuration = {"images": {name: [image] for name, image in images.items()}}
    profiles = workload_profiles(objects, set(images), None, configuration)
    assert {name: value[0]["spec"]["serviceAccountName"] for name, value in profiles.items()} == accounts


def _chart_access(chart, values):
    import yaml

    config = {"spec": {"valuesContent": yaml.safe_dump(values)}}

    class Transcript:
        def run(self, argv, **kwargs):
            assert argv[:2] == ["ssh", "-F"]
            if " get helmchart rke2-cilium " in argv[-1]:
                return ProcessResult(0, json.dumps(chart))
            if " get helmchartconfig rke2-cilium " in argv[-1]:
                return ProcessResult(0, json.dumps(config))
            raise AssertionError(argv)

    return HostAccess(Transcript(), Path("/private/ssh-config"), "platform-1")


def _embedded_chart(content: bytes) -> dict:
    """RKE2 embeds each bundled chart archive in the HelmChart object."""
    return {
        "metadata": {"name": "rke2-cilium", "uid": "native-chart"},
        "spec": {"chartContent": base64.b64encode(content).decode(), "set": {"global.clusterDNS": "10.43.0.10"}},
    }


def test_native_chart_binds_the_embedded_archive_digest():
    import hashlib
    from types import SimpleNamespace

    from onprem_native import chart_source

    content = b"reviewed chart archive"
    pin = SimpleNamespace(digest="sha256:" + hashlib.sha256(content).hexdigest(), version="1.20.503")
    values = {"MTU": 1500}
    chart, source = chart_source(_chart_access(_embedded_chart(content), values), "rke2-cilium", pin, values)
    assert chart["metadata"]["uid"] == source["uid"] == "native-chart"
    assert source["chart_digest"] == pin.digest
    with pytest.raises(DeploymentInputError, match="does not match"):
        chart_source(_chart_access(_embedded_chart(b"changed chart"), values), "rke2-cilium", pin, values)


@pytest.mark.parametrize(
    "extra",
    [
        {"chart": "https://charts.example.invalid/rke2-cilium.tgz"},
        {"repo": "https://charts.example.invalid"},
        {"valuesSecrets": [{"name": "extra"}]},
        {"chartContent": "not base64!"},
    ],
)
def test_native_chart_refuses_another_source(extra):
    import hashlib
    from types import SimpleNamespace

    from onprem_native import chart_source

    content = b"reviewed chart archive"
    pin = SimpleNamespace(digest="sha256:" + hashlib.sha256(content).hexdigest(), version="1.20.503")
    chart = _embedded_chart(content)
    chart["spec"].update(extra)
    with pytest.raises(DeploymentInputError):
        chart_source(_chart_access(chart, {}), "rke2-cilium", pin, {})
