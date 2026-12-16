"""Private host configuration derived from canonical dedicated settings."""

from __future__ import annotations

from ipaddress import IPv4Address

from installation.onprem_inventory import PlatformHost
from installation.settings_onprem import OnpremSettings

from onprem_types import JsonObject


def rke2_config(settings: OnpremSettings, host: PlatformHost, *, joining: bool) -> JsonObject:
    """Keep networking, encryption and admission explicit before first start."""
    config = {
        "profile": "cis",
        "node-name": host.name,
        "node-ip": str(host.platform_address),
        "advertise-address": str(host.platform_address),
        "tls-san": [
            str(settings.network.platform_vip),
            *[str(item.platform_address) for item in settings.inventory.platform_hosts],
        ],
        "tls-san-security": True,
        "write-kubeconfig-mode": "0600",
        "resolv-conf": "/run/systemd/resolve/resolv.conf",
        "cni": "cilium",
        "ingress-controller": "none",
        "cluster-cidr": str(settings.network.pod_cidr),
        "service-cidr": str(settings.network.service_cidr),
        "cluster-dns": str(IPv4Address(int(settings.network.service_cidr.network_address) + 10)),
        "disable-kube-proxy": False,
        "disable-cloud-controller": True,
        "disable": [
            "rke2-ingress-nginx",
            "rke2-traefik",
            "rke2-traefik-crd",
            "rke2-metrics-server",
            "rke2-snapshot-controller",
            "rke2-snapshot-controller-crd",
            "rke2-snapshot-validation-webhook",
            "rke2-runtimeclasses",
        ],
        "enable-servicelb": False,
        "secrets-encryption-provider": "aescbc",
        "pod-security-admission-config-file": "/etc/bigrae/pod-security.yaml",
        "kube-apiserver-arg": [
            "anonymous-auth=false",
            "audit-policy-file=/etc/bigrae/audit-policy.yaml",
            "audit-log-path=/var/log/bigrae-apiserver-audit.log",
            "audit-log-maxage=30",
            "audit-log-maxbackup=3",
            "audit-log-maxsize=100",
        ],
        "kubelet-arg": ["anonymous-auth=false", "read-only-port=0", "protect-kernel-defaults=true"],
    }
    if joining:
        config.update(
            server=f"https://{settings.network.platform_vip}:9345", **{"token-file": "/etc/bigrae/secure-join-token"}
        )
    return config


def pod_security_configuration() -> JsonObject:
    """Restricted defaults without username, namespace, or RuntimeClass exemptions."""
    return {
        "apiVersion": "apiserver.config.k8s.io/v1",
        "kind": "AdmissionConfiguration",
        "plugins": [
            {
                "name": "PodSecurity",
                "configuration": {
                    "apiVersion": "pod-security.admission.config.k8s.io/v1",
                    "kind": "PodSecurityConfiguration",
                    "defaults": {
                        key: value
                        for level in ("enforce", "audit", "warn")
                        for key, value in ((level, "restricted"), (level + "-version", "latest"))
                    },
                    "exemptions": {"usernames": [], "runtimeClasses": [], "namespaces": []},
                },
            }
        ],
    }


# RKE2 must not start unless the host firewall table loaded. Host checks admit this
# drop-in file only with this exact content.
RKE2_FIREWALL_DEPENDENCY = """[Unit]
Requires=bigrae-foundation-firewall.service
After=bigrae-foundation-firewall.service
"""


def firewall_configuration(settings: OnpremSettings, host: PlatformHost) -> str:
    """Own one nftables table; leave Cilium's forwarding rules intact.

    WireGuard arrives only on the declared platform interface. Cilium sends VXLAN inside
    WireGuard, so VXLAN is accepted only from the WireGuard interface. This drops
    plaintext VXLAN that claims a peer address on the platform link.
    """
    foundation = settings.foundation
    assert foundation is not None
    peers = ", ".join(str(host.platform_address) for host in settings.inventory.platform_hosts)
    operators = ", ".join(str(value) for value in foundation.operator_cidrs)
    dns = ", ".join(str(value) for value in foundation.dns_servers)
    time = ", ".join(str(value) for value in foundation.time_servers)
    return f"""add table inet bigrae_foundation
flush table inet bigrae_foundation
table inet bigrae_foundation {{
  chain input {{
    type filter hook input priority -10; policy drop;
    iifname lo accept
    ct state established,related accept
    ip saddr {{ {operators} }} tcp dport {{ 22, 6443, 9345 }} accept
    ip saddr {{ {peers} }} tcp dport {{ 2379, 2380, 4240, 6443, 9345, 10250 }} accept
    iifname "{host.platform_interface}" ip saddr {{ {peers} }} udp dport 51871 accept
    iifname "cilium_wg0" ip saddr {{ {peers} }} udp dport 8472 accept
    ip saddr {settings.network.pod_cidr} tcp dport 6443 accept
    ip saddr {{ {peers} }} icmp type {{ echo-request, destination-unreachable, time-exceeded }} accept
  }}
  chain output {{
    type filter hook output priority -10; policy drop;
    oifname lo accept
    ct state established,related accept
    ip daddr {{ {peers}, {settings.network.platform_vip} }} tcp dport {{ 2379, 2380, 4240, 6443, 9345, 10250 }} accept
    ip daddr {{ {peers} }} udp dport {{ 8472, 51871 }} accept
    ip daddr {{ {peers} }} icmp type {{ echo-request, destination-unreachable, time-exceeded }} accept
    ip daddr {{ {dns} }} udp dport 53 accept
    ip daddr {{ {dns} }} tcp dport 53 accept
    ip daddr {{ {time} }} udp dport 123 accept
    ip daddr {settings.network.pod_cidr} accept
    ip daddr {settings.network.service_cidr} accept
  }}
}}
"""
