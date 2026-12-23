# Dedicated OpenBao and certificate reference

The `onprem-openbao` command installs and operates the P04 OpenBao Raft and internal PKI foundation on three dedicated RKE2 hosts.
It runs in the `restricted` `bigrae-openbao` namespace without Ceph, Keycloak, CloudNativePG, or ADR-006 privilege exemptions.
`onprem` keeps empty runtime capabilities; only P18 opens deployment support after full hardware qualification.
The [operator guide](../../how-to/install-onprem-openbao.md) gives the step-by-step procedures.
The [architecture explanation](../../architecture/on-prem-openbao-services.md) defines the data flows, threats, and controls.

## Command and modes

```shell
uv run --project scripts/bootstrap scripts/bootstrap/deploy.py onprem-openbao \
  --inputs <input-directory> --release <release-directory> --state <state-directory> \
  [--mode <mode>]
```

`deploy.py` verifies the checkout before it imports repository modules, also for `--help`.
It stops when the checkout has local changes or untracked files, or when `PYTHONPATH` is set.
`verified-deploy.sh` makes the same checks before Python starts, and compares `HEAD` with the release `source_revision`.
Both apply to `onprem-bootstrap`, `onprem-storage`, and `onprem-openbao`.

All paths must resolve inside `BIGRAE_ONPREM_ROOT` without symbolic links.
Child output, raw HTTP bodies, tokens, shares, and private keys never print to stdout or stderr.

| Mode | Behavior |
| --- | --- |
| `bootstrap` | Prepares LUKS host directories, deploys the Raft StatefulSet without client ingress, captures Shamir shares, revokes the root token, opens client ingress, and emits the CSR. |
| `unseal` | Unseals all three Raft members with two `--unseal-share` files after a cold boot or restart, then verifies rollout readiness. |
| `activate-pki` | Verifies `--signed-intermediate` against the retained CSR and `ca_bundle_ref`, configures PKI roles and CRL URLs, and publishes overlapping `bigrae-internal-ca` ConfigMaps. |
| `refresh-jwt-keys` | Reads current RKE2 `/openid/v1/jwks` public keys over authenticated SSH and reconciles `auth/jwt/config` under transient `--unseal-share` recovery root authority. |
| `renew-listener-tls` | Mints a fresh listener certificate from the retained bootstrap listener CA; requires `--unseal-share` on live clusters and supports share-free cold-sealed renewal. |
| `rotate-secret` | Writes or resumes a Check-And-Set KV version 2 secret, verifies Ready `--consumer-pod-selector` adoption annotations, and destroys retired versions. |

## Settings

`settings.openbao` requires `settings.foundation` and rejects unknown fields.

| Field | Contract |
| --- | --- |
| `data_size_gib` | Integer from 4 to 1,024 GiB reserved per platform host for `/var/lib/bigrae/openbao/data`. |
| `audit_size_gib` | Integer from 2 to 1,024 GiB reserved per platform host for `/var/lib/bigrae/openbao/audit`. |
| `jwt_audience` | Dedicated JWT audience string; Kubernetes API audiences (`api`, `kubernetes.default.svc*`) are rejected. |
| `token_ttl_seconds`, `token_max_ttl_seconds` | Workload token TTL (60–3,600 s) and renewal ceiling (120–14,400 s, at least `token_ttl_seconds`). |
| `kv_max_versions` | Retained KV version 2 limit per secret, from 2 to 16, with `cas_required: true`. |
| `pki` | `intermediate_common_name`, `intermediate_ttl_hours`, `leaf_ttl_hours`, `leaf_max_ttl_hours`, `renew_before_hours`, `overlap_hours`, and 1–32 `roles`. |
| `pki.roles[]` | `name`, 1–16 exact non-wildcard `allowed_dns_names`, optional trusted-segment `allowed_ip_sans`, `server_flag`, and `client_flag`. |
| `jwt_roles[]` | `name` (excluding `foundation-operator`), workload `namespace` (excluding system namespaces), non-`default` `service_account`, `kv_read_duties`, and `pki_issue_roles`. |

Lifetimes satisfy `overlap_hours <= renew_before_hours < leaf_ttl_hours <= leaf_max_ttl_hours < intermediate_ttl_hours`.
PKI `allowed_ip_sans` must belong to `management_cidr`, `platform_cidr`, or `service_cidr`.

## Release artifacts and state custody

`OnpremReleaseManifest.openbao` requires two digest-verified pins alongside `components.openbao`:

| File | Pin and contents |
| --- | --- |
| `openbao-images.tar.zst` | `openbao.image_archive`: OCI container archive imported into RKE2 containerd and checked against `components.openbao`. |
| `openbao-configuration.json` | `openbao.configuration`: JSON record requiring `schema: bigrae.openbao-configuration.v1`, the exact `image` digest, `uid: 64320`, and `gid: 64320`. |

OpenBao 2.x removes `mlock` natively, so containers run as dedicated UID `64320` and GID `64320` (`bigrae-openbao`) without `IPC_LOCK` or `disable_mlock`.
Host checks refuse installation if another host user or group claims UID or GID `64320`, and require `data_size_gib + audit_size_gib + 2` GiB free on LUKS-backed `/var/lib`.

The `--state` directory retains value-free metadata and the local bootstrap listener CA under the P02 exclusive lock:

| Path | Contents |
| --- | --- |
| `openbao-state.json` | Cluster ID, Shamir share SHA-256 digests, listener CA digest, JWKS key IDs, root-revocation flag, CSR digest, issuer serials, and rotation phases. |
| `openbao-listener-ca.key`, `openbao-listener-ca.pem` | Private `0600` bootstrap listener CA independent of OpenBao PKI. |
| `openbao-intermediate.csr.pem` | Public PKCS#10 intermediate CSR for external offline-root signing. |
| `openbao-active-intermediate.pem`, `openbao-previous-intermediate.pem` | Active and retained previous intermediate chains used to publish durable overlapping public CA bundles across retries and commands. |

Adding `settings.openbao` after P02 authorizes a narrow `journal.json` binding transition only when `ContractCustody` is complete and all P02 fields match.
Subsequent P05 database release upgrades from `database-ready` reuse the same predecessor transition check to preserve completed custody lineage.
An OpenBao run after the P05, P06 or P07 stage keeps the completed contracts and records the canonical binding of the same configuration.

## Rotation, authentication, and limits

Workload JWT verification uses pinned RKE2 JWKS public keys without Kubernetes `TokenReview` RBAC or anonymous API access.
Tokens from deleted Pods remain valid until their short JWT `exp` timestamp; emergency revocation uses signing-key refresh or accessor revocation.
OpenBao ACL policies restrict each workload role to `secret/data/<deployment>/<duty>/*` and enforce `allowed_parameters` on `pki_int/issue/<role>`.

Certificate and KV secret rotations record pre-write `Publishing` intent for KV CAS writes, record `Published`, verify consumer adoption, and retire previous material only after adoption succeeds.
An interrupted KV write reconciles the server candidate version before writing another version, and failed adoption records `Held` while keeping the previous material active.
Certificate revocation publishes updated X.509 CRLs at `/v1/pki_int/crl/pem`; consumers own reload behavior in their respective deliveries.

## Native checks

- `cd shifter/installation && uv run pytest tests/test_onprem_openbao.py`
- `cd scripts/bootstrap && uv run pytest tests/test_onprem_openbao_kube.py tests/test_onprem_openbao.py tests/test_onprem_ansible.py`
- `cd scripts/bootstrap && uv run pytest tests/test_onprem_openbao_live.py -m integration` (runs three real OpenBao `2.7.3` Raft servers)
- `cd scripts/bootstrap && ADMISSION_KUBECONFIG=<kubeconfig> uv run pytest tests/test_onprem_policy_apiserver.py -m integration`
- `python3 scripts/adr_guard/adr_guard.py --all --level ci`

See also [On-premises messaging services](onprem-messaging.md) for how P06 reuses `verified-deploy.sh` and completed P04 custody checks.
Pre-P12 foundation bindings remain accepted alongside P12 range-host bootstrap; see [Dedicated Proxmox range-host bootstrap](onprem-range-hosts.md).
