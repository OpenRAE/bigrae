# Dedicated platform foundation reference

The `onprem-bootstrap` command installs the P02 platform foundation on three dedicated hosts.
It installs RKE2, Cilium, CoreDNS, kube-vip, host firewall rules, and foundation admission.
It installs no application, stateful service, or Ceph storage.
[P05 database](onprem-database.md) installs CloudNativePG in separate restricted namespaces without changing foundation contracts.
[P07 identity](onprem-keycloak.md) installs Keycloak in its own restricted namespace.

The backend keeps empty runtime capabilities.
Only P18 can open the dedicated support profile after measured qualification.
The [operator guide](../../how-to/bootstrap-onprem-foundation.md) gives the procedure.
The [architecture explanation](../../architecture/on-prem-platform-foundation.md) gives the threats and controls.

## Command

```shell
uv run --project scripts/bootstrap scripts/bootstrap/deploy.py onprem-bootstrap \
  --inputs <input-directory> --release <release-directory> --state <state-directory>
```

| Argument | Contents |
| --- | --- |
| `--inputs` | `bigrae.yaml` and the files that its `file:` references name. |
| `--release` | The approved foundation release files. |
| `--state` | Private operator custody. Keep it for every later run. |

`BIGRAE_ONPREM_ROOT` must name an existing absolute directory that is not a symbolic link.
Each argument must resolve inside that directory, and no argument can be a symbolic link.
The command refuses other paths before it reads a file.

The command exits `0` only when all readiness checks pass.
When a check fails, it exits `1` and prints a reason.
A foundation refusal or installation contract error prints its own message.
Other failures print a fixed category, such as `a host or cluster command failed`.
The command also prints the last stage in the state journal, if the journal exists.
Child process output and rejected values do not go to the terminal.

## Inputs

`bigrae.yaml` must use `backend: onprem` and `deployment.profile: dedicated`.
It must contain the `foundation` record and a platform binding for each platform host.
The [contract reference](onprem-installation-contract.md) defines these fields.
`secrets.operator_ssh_key` must be an `env:` or `file:` reference.
A `file:` reference resolves inside the input directory without symbolic links.
The file must be a regular file with no group or other permissions.

## Release files

| File | Contents |
| --- | --- |
| `onprem-release.json` | The release manifest. Its SHA-256 digest must equal `release_manifest_digest`. |
| `onprem-release.sigstore.json` | A Sigstore bundle with SLSA v1 provenance for the manifest digest. |
| `rke2.tar.gz` | The RKE2 installation archive, pinned by `components.rke2`. |
| `rke2-images.tar.zst` | All container images that the foundation runs, pinned by `foundation.rke2_images`. |
| `system-configuration.json` | Reviewed system workload data, pinned by `foundation.system_configuration`. |

The Sigstore identity must be a GitHub Actions run from `release_trust` at the manifest `source_revision`.
The source checkout must be clean at that revision.
The local `ansible-playbook` version must equal `components.ansible.version`.
The RKE2 archive can contain only regular files and directories under `bin`, `lib`, and `share`.

`system-configuration.json` has exactly these keys:

| Key | Contents |
| --- | --- |
| `images` | Permitted image references for each reviewed system duty. |
| `static_images` | Exact images for the RKE2 static Pods, the Helm Job, and pause. |
| `cilium_values` | Cilium chart values. The command adds MTU, WireGuard encryption with strict ingress, and disabled Envoy and Hubble. |
| `coredns_values` | CoreDNS chart values. |

Every image reference must include a `sha256` digest.

The runtime image has no override.
RKE2 finds a local runtime image only by tag, not by digest.
RKE2 loads it from the verified image archive by the tag in the verified `rke2` binary.

`rke2-images.tar.zst` is a zstd-compressed OCI image archive.
Its `index.json` names each image by its digest reference in the `io.containerd.image.name` annotation.
Each digest is the registry digest of the `linux/amd64` image manifest, so that containerd keeps the same digest at import.
Its Docker `manifest.json` names only the runtime image, by its tag.
If `manifest.json` names any image by digest, RKE2 cannot find the runtime image.

## Host prerequisites

| Area | Requirement |
| --- | --- |
| Operating system | Ubuntu 24.04 on `x86_64`, with kernel 6.8 or later. |
| Encryption | LUKS backing for `/`, `/var/lib`, `/var/log`, `/etc`, `/usr/local`, `/root`, `/home`, `/tmp`, `/var/tmp`, nested mounts, and swap. `tmpfs` is also accepted. |
| Identity | DMI product UUID equals `hardware_id`. The boot disk serial equals `boot_disk_serial`. `/etc/machine-id` is unique. |
| Data disk | One disk with serial `data_disk_serial`. Before P03 it has no file system, partition, mount, or signature. After [P03 storage](onprem-storage.md) it matches the retained LUKS UUID in `storage-custody.json`. |
| Network | `platform_interface` has `platform_address` and the declared MTU. Peers and the virtual IP use that interface without a gateway. |
| Access | The SSH host key matches `ssh_host_key_sha256`. `operator_user` has passwordless `sudo`. |
| Tools | `nft`, `iptables`, `conntrack`, `cryptsetup`, `zstd`, `tar`, `ip`, `arping`, and `python3`. |
| Time | `timedatectl` reports synchronized time. |
| Existing state | No RKE2 state from another owner, and no RKE2 environment, registry, or unit overrides. The only permitted `rke2-server` drop-in file is `bigrae.conf` with the exact content that the command writes. |

## Sequence

1. Lock the state directory and open the journal.
2. Verify the manifest digest, signature, source revision, and payload digests.
3. Authenticate each host against its declared SSH fingerprint.
4. Read host identity, encryption, disks, interfaces, routes, and ownership. Refuse a mismatch before changes.
5. Configure the first server, then keep its secure join token.
6. Verify the static Pod manifests, their running images, and API server NodeRestriction.
7. Derive and keep the system Pod contracts, then activate the admission policy.
8. Create the restricted application namespaces with default-deny network policies.
9. Join the other two servers, one at a time.
10. Verify Ready nodes, the RKE2 version, and the restricted application namespaces.
11. Wait for the Cilium, Cilium operator, CoreDNS, DNS autoscaler, and each kube-vip workload to become available.
12. Read back the Cilium setting that drops pod traffic that did not arrive through WireGuard.
13. Verify three etcd members, admission, and network policy.

The network test runs clients and servers on each node.
It requires success with an allow policy and failure without it.
It tests same-node and cross-node traffic, and ingress and egress separately.

## Host changes

The Ansible role writes these files as `root` with mode `0600`:

- `/etc/rancher/rke2/config.yaml`
- `/etc/bigrae/foundation-owner.json`, `pod-security.yaml`, `audit-policy.yaml`, and `foundation.nft`
- `/etc/bigrae/secure-join-token` on the second and third servers
- The `rke2-cilium` and `rke2-coredns` `HelmChartConfig` manifests
- The firewall unit, and an `rke2-server` drop-in file that requires it
- The RKE2 CIS kernel settings and the image archive

The `systemd-resolved` and `systemd-timesyncd` services run as their own users and must read their drop-in files.
The role sets each drop-in directory to mode `0750` and each drop-in file to mode `0640`.
The owner is `root`, and the group is the service group: `systemd-resolve` or `systemd-timesync`.
Other users cannot read the files.
The files hold only the declared DNS and time server addresses.

The role also installs the RKE2 archive under `/usr/local` and creates the `etcd` system account.
It does not partition, format, or wipe a disk.

## Network ports

The `bigrae_foundation` nftables table drops other input and output.

| Direction | Peer | Ports |
| --- | --- | --- |
| Input | `operator_cidrs` | TCP 22, 6443, 9345 |
| Input | Platform hosts | TCP 2379, 2380, 4240, 6443, 9345, 10250; ICMP |
| Input | Platform hosts, on the host's `platform_interface` | UDP 51871 (WireGuard) |
| Input | Platform hosts, on `cilium_wg0` | UDP 8472 (VXLAN inside WireGuard) |
| Input | Pod network | TCP 6443 |
| Output | Platform hosts and the virtual IP | TCP 2379, 2380, 4240, 6443, 9345, 10250 |
| Output | Platform hosts | UDP 8472, 51871; ICMP |
| Output | `dns_servers` | UDP and TCP 53 |
| Output | `time_servers` | UDP 123 |
| Output | Pod and Service networks | All |

Cilium sends VXLAN inside WireGuard.
The firewall drops plaintext VXLAN that arrives on the platform interface.
Cilium strict ingress drops pod traffic that did not arrive through WireGuard.
RKE2 does not start unless the firewall table loads.

Kube-proxy stays enabled.
Cilium does not replace it.
Kube-vip announces only `platform_vip` with ARP on each `platform_interface`.

## State directory

| Path | Contents |
| --- | --- |
| `lock` | The exclusive operation lock. |
| `journal.json` | Installation identity, input binding, generation, stage, and contract digest. |
| `contracts/` | Content-addressed system Pod contracts. |
| `secure-join-token` | The RKE2 secure join token. |

The directory and its files must belong to the operator, with modes `0700` and `0600`.
A different `bigrae.yaml` or release changes the input binding, and the command refuses the state.
Adding `settings.openbao` after `ready` authorizes one narrow binding transition through [`onprem-openbao`](onprem-openbao-services.md) when all P02 fields and completed contracts match.
Adding `settings.identity` after `database-ready` authorizes one equivalent transition through [`onprem-keycloak`](onprem-keycloak.md).
The P06 messaging and P07 identity transitions can occur in either order.

The host observer also reports `/var/lib` free space and OpenBao member storage ownership without changing disks.
The command never relearns a contract from a running workload.
Keep the secure join token with the etcd recovery material.

## Reruns and failures

A rerun uses the same inputs and state directory.
It compares hosts, files, contracts, and admission objects against the retained state.
It refuses drift, foreign ownership, lost datastore state, and a different cluster token.
It never recreates the cluster, formats a disk, or adopts a foreign cluster.

After kube-vip is retained, one host can hold the VIP as a `/32` address on its declared platform interface.
A VIP on another interface, or on more than one host, stops the rerun.
After a host restart, a static Pod container can wait in the kubelet restart backoff.
The command waits up to 330 seconds for one running container of each static Pod.

The retained static Pod contract does not include the RKE2 `FILE_HASH` value.
RKE2 sets this value from the credential files that the Pod mounts, and it issues new client certificates at each start.
An incompatible existing cluster needs a separate recovery decision.

## Limits

The profile uses IPv4 and ARP without BGP.
A cold start can need manual LUKS unlock.
No command in this repository builds the foundation release; P16 owns release packaging.
The admission policy holds at most 64 system Pod contracts.
Each contract must fit in one Kubernetes CEL expression of 100,000 code points.
Unit tests, rendered files, and API-server tests do not establish host qualification.
See also [On-premises messaging services](onprem-messaging.md) for the P06 `onprem-messaging` journal transition and prerequisite checks.

P12 reuses the foundation lock (with an authorized range-binding transition that preserves existing Ceph custody), SSH transport, and isolated Ansible helpers for standalone Proxmox range hosts; see [Dedicated Proxmox range-host bootstrap](onprem-range-hosts.md).
