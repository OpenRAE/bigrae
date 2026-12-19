"""Dedicated P04 OpenBao bootstrap, Shamir custody, sealed recovery, PKI, and overlap rotation."""

from __future__ import annotations

import hashlib
import json
import os
import shlex
import tempfile
import time
from collections.abc import Callable, Mapping, Sequence
from copy import deepcopy
from dataclasses import dataclass
from pathlib import Path
from typing import NotRequired, TypedDict, Unpack

from cryptography.hazmat.primitives import serialization
from installation.loader import load_root_config
from installation.onprem_inventory import PlatformHost
from installation.onprem_release import _unique_mapping
from installation.schema import RootConfig
from installation.settings_onprem import OnpremSettings

import gcp_deploy
from bootstrap_core import get_repo_root
from gcp_inputs import DeploymentInputError, private_workdir, write_private_file
from gcp_process import ProcessRunner, isolated_env
from onprem_access import HostAccess, authenticated_access, reference_value
from onprem_artifacts import stage_openbao_artifacts, verified_manifest
from onprem_bootstrap import ansible_environment
from onprem_contract_custody import ContractCustody
from onprem_hosts import verify_openbao_hosts
from onprem_kube import ROLLOUT_TIMEOUT, apply, verify_foundation_workloads
from onprem_openbao_client import (
    FOUNDATION_OPERATOR_ROLE,
    FOUNDATION_PROBE_ROLE,
    OpenbaoClient,
    OpenbaoEndpoint,
    SshPodHttpsTransport,
)
from onprem_openbao_kube import (
    OPENBAO_AUTH_PROBE_SA,
    OPENBAO_FOUNDATION_ADMIN_SA,
    OPENBAO_GID,
    OPENBAO_NAMESPACE,
    OPENBAO_SERVICE,
    OPENBAO_STATEFULSET,
    OPENBAO_UID,
    listener_dns_names,
    listener_tls_secret,
    openbao_client_ingress_policy,
    openbao_image,
    peer_fqdn,
    public_ca_configmap,
    render_openbao_manifests,
)
from onprem_openbao_pki import (
    crl_contains_serial,
    ensure_bootstrap_listener_ca,
    issue_bootstrap_listener_bundle,
    jwks_to_pem_pubkeys,
    validate_public_ca_bundle,
    verify_signed_intermediate,
)
from onprem_state import (
    FoundationState,
    OpenbaoCustodyState,
    _private,
    foundation_state,
    read_private_bytes,
    write_private_bytes,
)
from onprem_types import JsonObject

SHARE_FILENAME = "openbao-unseal-share.json"
CSR_FILENAME = "openbao-intermediate.csr.pem"
ACTIVE_INTERMEDIATE_FILENAME = "openbao-active-intermediate.pem"
PREVIOUS_INTERMEDIATE_FILENAME = "openbao-previous-intermediate.pem"
PUBLIC_TRUST_CONFIGMAP = "bigrae-internal-ca"


def _same_or_nested(candidate: Path, ancestor: Path) -> bool:
    """Check whether ``candidate`` equals or lies beneath ``ancestor``."""
    cand = os.path.realpath(candidate)
    anc = os.path.realpath(ancestor)
    return cand == anc or cand.startswith(anc + os.sep)


def _check_private_directory(path: Path) -> Path:
    """Require an existing non-symlink 0700 directory owned by the operator."""
    if os.path.islink(path) or not path.is_dir():
        raise DeploymentInputError("Shamir share custody path must be an existing private directory")
    resolved = Path(os.path.realpath(path))
    descriptor = os.open(resolved, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        _private(descriptor, 0o700)
    finally:
        os.close(descriptor)
    return resolved


_REVOKE_SELF_PATH = "/v1/auth/token/revoke-self"
_CA_CERT_KEY = "ca.crt"


def _write_and_verify_shamir_share(share: str, directory: Path, index: int, installation_id: str) -> str:
    """Write one Shamir share file to its isolated custody directory, verify readback, and return its SHA-256."""
    if not share:
        raise DeploymentInputError("OpenBao returned an empty Shamir share")
    target = directory / SHARE_FILENAME
    if target.exists() or target.is_symlink():
        raise DeploymentInputError("refusing to overwrite an existing Shamir share custody file")
    record = {
        "schema": "bigrae.openbao-unseal-share.v1",
        "installation_id": installation_id,
        "share_index": index,
        "share": share,
    }
    write_private_bytes(target, (json.dumps(record, sort_keys=True) + "\n").encode("utf-8"))
    readback = json.loads(read_private_bytes(target, limit=16384))
    if readback.get("share") != share or readback.get("installation_id") != installation_id:
        raise DeploymentInputError("Shamir share custody readback verification failed")
    return hashlib.sha256(share.encode("utf-8")).hexdigest()


def _directory_overlaps_forbidden(directory: Path, forbidden: Sequence[Path]) -> bool:
    """Return True when `directory` coincides with or nests inside/around any forbidden path."""
    return any(_same_or_nested(directory, blocked) or _same_or_nested(blocked, directory) for blocked in forbidden)


def capture_shamir_shares(
    shares: Sequence[str],
    custody_dirs: Sequence[Path],
    *,
    forbidden: Sequence[Path],
    installation_id: str,
) -> list[str]:
    """Write three Shamir shares to three distinct private directories and verify digest readback."""
    if len(shares) != 3 or len(custody_dirs) != 3:
        raise DeploymentInputError("OpenBao initialization requires three Shamir shares and three custody directories")
    resolved_dirs = [_check_private_directory(directory) for directory in custody_dirs]
    if len(set(resolved_dirs)) != 3:
        raise DeploymentInputError("OpenBao Shamir share custody directories must be distinct")
    if any(_directory_overlaps_forbidden(directory, forbidden) for directory in resolved_dirs):
        raise DeploymentInputError(
            "OpenBao Shamir share custody must stay outside inputs, release, and state directories"
        )
    digests = [
        _write_and_verify_shamir_share(share, directory, index, installation_id)
        for index, (share, directory) in enumerate(zip(shares, resolved_dirs, strict=True), start=1)
    ]
    if len(set(digests)) != 3:
        raise DeploymentInputError("OpenBao Shamir share digests were not distinct")
    return digests


def _resolve_distinct_share_paths(share_files: Sequence[Path]) -> list[Path]:
    """Reject symbolic links and duplicate resolved Shamir share file paths."""
    if len(share_files) < 2:
        raise DeploymentInputError("OpenBao unseal requires at least two private Shamir share files")
    resolved_paths: list[Path] = []
    for path in share_files:
        if os.path.islink(path):
            raise DeploymentInputError("Shamir share file must not be a symbolic link")
        resolved_paths.append(Path(os.path.realpath(path)))
    if len(set(resolved_paths)) != len(resolved_paths):
        raise DeploymentInputError("supplied Shamir share files must be distinct")
    return resolved_paths


def _read_and_validate_share_file(path: Path, installation_id: str) -> str:
    """Read one private Shamir share record and verify its schema and installation binding."""
    try:
        parsed = json.loads(read_private_bytes(path, limit=16384))
    except (OSError, ValueError):
        raise DeploymentInputError("Shamir share file is unavailable, unsafe, or malformed") from None
    share = parsed.get("share") if isinstance(parsed, dict) else None
    valid = (
        isinstance(parsed, dict)
        and parsed.get("schema") == "bigrae.openbao-unseal-share.v1"
        and parsed.get("installation_id") == installation_id
        and isinstance(share, str)
        and bool(share)
    )
    if not valid or not isinstance(share, str):
        raise DeploymentInputError("Shamir share file does not belong to this OpenBao installation")
    return share


def load_unseal_shares(
    share_files: Sequence[Path],
    *,
    expected_share_sha256s: Sequence[str],
    installation_id: str,
) -> list[str]:
    """Read at least two distinct private Shamir share files matching this installation."""
    resolved_paths = _resolve_distinct_share_paths(share_files)
    shares: list[str] = []
    seen_digests: set[str] = set()
    allowed = set(expected_share_sha256s)
    for path in resolved_paths:
        share = _read_and_validate_share_file(path, installation_id)
        digest = hashlib.sha256(share.encode("utf-8")).hexdigest()
        if (allowed and digest not in allowed) or digest in seen_digests:
            raise DeploymentInputError("Shamir share digest does not match retained installation custody")
        seen_digests.add(digest)
        shares.append(share)
    return shares


def load_openbao_release_configuration(path: Path, expected_image: str) -> JsonObject:
    """Validate the digest-verified OpenBao release configuration file."""
    try:
        if path.stat().st_size > 262144:
            raise ValueError
        data = json.loads(path.read_text(encoding="utf-8"), object_pairs_hook=_unique_mapping)
        if (
            not isinstance(data, dict)
            or set(data) != {"schema", "image", "uid", "gid"}
            or data["schema"] != "bigrae.openbao-configuration.v1"
            or data["image"] != expected_image
            or data["uid"] != OPENBAO_UID
            or data["gid"] != OPENBAO_GID
        ):
            raise ValueError
        return data
    except (OSError, ValueError, TypeError):
        raise DeploymentInputError("OpenBao release configuration is incomplete, unsafe, or mismatched") from None


def _assert_wrong_role_and_audience_denied(
    client: OpenbaoClient,
    endpoint: OpenbaoEndpoint,
    *,
    primary_role_name: str,
    mint_jwt: Callable[[str, str, str], str],
    probe_jwt: str,
) -> None:
    """Confirm valid ServiceAccount JWTs are denied wrong roles and Kubernetes API audiences."""
    for denied_role in (FOUNDATION_OPERATOR_ROLE, primary_role_name):
        wrong_role_resp = client.transport.request(
            endpoint,
            "POST",
            "/v1/auth/jwt/login",
            payload={"role": denied_role, "jwt": probe_jwt},
        )
        if wrong_role_resp.status < 400:
            raise DeploymentInputError("OpenBao admitted a ServiceAccount JWT into an unauthorized JWT role")

    wrong_aud_jwt = mint_jwt(OPENBAO_NAMESPACE, OPENBAO_AUTH_PROBE_SA, "https://kubernetes.default.svc")
    wrong_aud_resp = client.transport.request(
        endpoint,
        "POST",
        "/v1/auth/jwt/login",
        payload={"role": FOUNDATION_PROBE_ROLE, "jwt": wrong_aud_jwt},
    )
    if wrong_aud_resp.status < 400:
        raise DeploymentInputError("OpenBao admitted a Kubernetes API audience JWT")


def _verify_workload_denials_and_renewal(
    client: OpenbaoClient,
    endpoint: OpenbaoEndpoint,
    *,
    deployment_name: str,
    settings: OnpremSettings,
    mint_jwt: Callable[[str, str, str], str],
) -> None:
    """Verify bounded JWT login, renewal ceiling, wrong-role denial, and ACL/KV denial using P04's probe account."""
    assert settings.openbao is not None
    primary_role = settings.openbao.jwt_roles[0]
    probe_jwt = mint_jwt(OPENBAO_NAMESPACE, OPENBAO_AUTH_PROBE_SA, settings.openbao.jwt_audience)
    _assert_wrong_role_and_audience_denied(
        client,
        endpoint,
        primary_role_name=primary_role.name,
        mint_jwt=mint_jwt,
        probe_jwt=probe_jwt,
    )

    probe_token, lease_duration, renewable = client.login_jwt(endpoint, role=FOUNDATION_PROBE_ROLE, jwt=probe_jwt)
    try:
        if not renewable or lease_duration <= 0:
            raise DeploymentInputError("OpenBao workload token lacked renewable bounded lease metadata")
        renewed = client.renew_self(endpoint, probe_token)
        if renewed <= 0 or renewed > settings.openbao.token_max_ttl_seconds:
            raise DeploymentInputError("OpenBao workload token renewal exceeded configured token_max_ttl_seconds")

        policy_attempt = client.transport.request(
            endpoint,
            "PUT",
            "/v1/sys/policies/acl/escape",
            token=probe_token,
            payload={"policy": 'path "*" { capabilities = ["sudo"] }'},
        )
        if policy_attempt.status != 403:
            raise DeploymentInputError("OpenBao workload token was not denied policy mutation")

        sample_duty = primary_role.kv_read_duties[0] if primary_role.kv_read_duties else "undeclared-sibling-duty"
        sibling_attempt = client.transport.request(
            endpoint,
            "GET",
            f"/v1/secret/data/{deployment_name}/{sample_duty}/probe",
            token=probe_token,
        )
        if sibling_attempt.status != 403:
            raise DeploymentInputError("OpenBao workload token was not denied undeclared sibling secret access")
    finally:
        client.transport.request(endpoint, "POST", _REVOKE_SELF_PATH, token=probe_token, payload={})


def _initialize_fresh_leader(
    leader: OpenbaoEndpoint,
    client: OpenbaoClient,
    bao_state: OpenbaoCustodyState,
    state_root: Path,
    share_custody_dirs: Sequence[Path],
    forbidden_share_dirs: Sequence[Path],
) -> tuple[str, list[str]]:
    """Initialize a brand-new Raft leader, capture Shamir shares, and unseal the leader."""
    if bao_state.value["share_sha256s"]:
        raise DeploymentInputError("retained OpenBao state expects an initialized cluster; recovery is required")
    shares, root_token = client.initialize(leader, secret_shares=3, secret_threshold=2)
    digests = capture_shamir_shares(
        shares,
        share_custody_dirs,
        forbidden=(*forbidden_share_dirs, state_root),
        installation_id=bao_state.state.installation_id,
    )
    active_shares = shares[:2]
    unsealed_health = client.unseal_member(leader, active_shares)
    bao_state.record_initialized(
        share_sha256s=digests,
        cluster_id=str(unsealed_health.get("cluster_id") or ""),
    )
    return root_token, active_shares


def _verify_retained_cluster_id(bao_state: OpenbaoCustodyState, leader_health: Mapping[str, object]) -> None:
    """Refuse an existing OpenBao cluster whose reported `cluster_id` differs from retained custody."""
    expected_cluster = bao_state.value["cluster_id"]
    observed_cluster = leader_health.get("cluster_id")
    if expected_cluster and observed_cluster and observed_cluster != expected_cluster:
        raise DeploymentInputError("observed OpenBao cluster identity does not match retained state")


def _initialize_or_resume_leader(
    *,
    endpoints: Sequence[OpenbaoEndpoint],
    client: OpenbaoClient,
    bao_state: OpenbaoCustodyState,
    state_root: Path,
    share_custody_dirs: Sequence[Path],
    unseal_share_files: Sequence[Path],
    forbidden_share_dirs: Sequence[Path],
) -> tuple[str | None, list[str]]:
    """Initialize a fresh Raft leader or unseal an existing leader against retained share custody."""
    leader = endpoints[0]
    leader_health = client.health(leader)
    if not leader_health["initialized"]:
        return _initialize_fresh_leader(
            leader,
            client,
            bao_state,
            state_root,
            share_custody_dirs,
            forbidden_share_dirs,
        )

    if not bao_state.value["share_sha256s"]:
        raise DeploymentInputError(
            "OpenBao server is initialized without verified Shamir share custody; recovery is required"
        )
    peer_needs_shares = any(
        client.health(peer)["sealed"] or not client.health(peer)["initialized"] for peer in endpoints[1:]
    )
    active_shares = (
        load_unseal_shares(
            unseal_share_files,
            expected_share_sha256s=bao_state.value["share_sha256s"],
            installation_id=bao_state.state.installation_id,
        )
        if (leader_health["sealed"] or peer_needs_shares)
        else []
    )
    if leader_health["sealed"]:
        leader_health = client.unseal_member(leader, active_shares)
    _verify_retained_cluster_id(bao_state, leader_health)
    return None, active_shares


def _ensure_shares_loaded(
    shares: list[str],
    unseal_share_files: Sequence[Path],
    bao_state: OpenbaoCustodyState,
) -> list[str]:
    """Load Shamir unseal shares on demand when none are cached in memory."""
    if shares:
        return shares
    return load_unseal_shares(
        unseal_share_files,
        expected_share_sha256s=bao_state.value["share_sha256s"],
        installation_id=bao_state.state.installation_id,
    )


def _await_follower_initialized(client: OpenbaoClient, follower: OpenbaoEndpoint) -> JsonObject:
    """Poll a Raft follower until it reflects initialized status after `raft/join`."""
    for _ in range(40):
        health = client.health(follower)
        if health["initialized"]:
            return health
        time.sleep(0.25)
    raise DeploymentInputError("OpenBao Raft follower did not initialize after join")


def _join_and_unseal_followers(
    *,
    endpoints: Sequence[OpenbaoEndpoint],
    client: OpenbaoClient,
    bao_state: OpenbaoCustodyState,
    active_shares: list[str],
    unseal_share_files: Sequence[Path],
) -> list[str]:
    """Join and unseal the second and third Raft members sequentially."""
    leader = endpoints[0]
    shares = list(active_shares)
    for follower in endpoints[1:]:
        follower_health = client.health(follower)
        if not follower_health["initialized"]:
            shares = _ensure_shares_loaded(shares, unseal_share_files, bao_state)
            client.join_raft(follower, leader_api_addr=leader.url, leader_ca_pem=leader.ca_pem)
            follower_health = _await_follower_initialized(client, follower)
        if follower_health["sealed"]:
            shares = _ensure_shares_loaded(shares, unseal_share_files, bao_state)
            client.unseal_member(follower, shares)
    return shares


@dataclass(frozen=True)
class _JwtAuthContext:
    """Shared connection, policy, and JWKS parameters for OpenBao bootstrap or recovery."""

    active_endpoint: OpenbaoEndpoint
    client: OpenbaoClient
    bao_state: OpenbaoCustodyState
    settings: OnpremSettings
    deployment_name: str
    issuer: str
    pem_pubkeys: Sequence[str]
    kids: Sequence[str]
    supported_algs: Sequence[str]
    mint_jwt: Callable[[str, str, str], str]
    unseal_share_files: Sequence[Path]


class BootstrapOpenbaoKwargs(TypedDict):
    """Keyword contract for `bootstrap_openbao_service`."""

    endpoints: Sequence[OpenbaoEndpoint]
    client: OpenbaoClient
    bao_state: OpenbaoCustodyState
    state_root: Path
    settings: OnpremSettings
    deployment_name: str
    issuer: str
    jwks_payload: Mapping[str, object]
    mint_jwt: Callable[[str, str, str], str]
    share_custody_dirs: NotRequired[Sequence[Path]]
    unseal_share_files: NotRequired[Sequence[Path]]
    forbidden_share_dirs: NotRequired[Sequence[Path]]
    root_ca_pem: str
    signed_intermediate_pem: NotRequired[str | None]
    reconcile_jwt: NotRequired[bool]
    audit_file_path: NotRequired[str]
    service_url: NotRequired[str]


def _provision_with_bootstrap_root(
    ctx: _JwtAuthContext,
    *,
    in_memory_root_token: str | None,
    active_shares: Sequence[str],
) -> str:
    """Configure mounts, policies, and JWT roles with the root token, then revoke all root tokens."""
    assert ctx.settings.openbao is not None
    root_token = in_memory_root_token
    if root_token is None:
        shares = list(active_shares) or load_unseal_shares(
            ctx.unseal_share_files,
            expected_share_sha256s=ctx.bao_state.value["share_sha256s"],
            installation_id=ctx.bao_state.state.installation_id,
        )
        root_token = ctx.client.generate_emergency_root_token(ctx.active_endpoint, shares)
    try:
        ctx.client.verify_file_audit_active(ctx.active_endpoint, root_token)
        _wait_for_three_voters(ctx.client, ctx.active_endpoint, root_token)
        ctx.client.ensure_mounts_and_kv_config(
            ctx.active_endpoint,
            root_token,
            kv_max_versions=ctx.settings.openbao.kv_max_versions,
            intermediate_ttl_hours=ctx.settings.openbao.pki.intermediate_ttl_hours,
        )
        ctx.client.install_acl_policies(
            ctx.active_endpoint,
            root_token,
            deployment_name=ctx.deployment_name,
            settings=ctx.settings.openbao,
        )
        ctx.client.configure_jwt_auth_and_roles(
            ctx.active_endpoint,
            root_token,
            settings=ctx.settings.openbao,
            issuer=ctx.issuer,
            pem_pubkeys=ctx.pem_pubkeys,
            supported_algs=ctx.supported_algs,
        )
        operator_jwt = ctx.mint_jwt(OPENBAO_NAMESPACE, OPENBAO_FOUNDATION_ADMIN_SA, ctx.settings.openbao.jwt_audience)
        operator_token, _, _ = ctx.client.login_jwt(
            ctx.active_endpoint,
            role=FOUNDATION_OPERATOR_ROLE,
            jwt=operator_jwt,
        )
        _verify_operator_cannot_escalate(ctx.client, ctx.active_endpoint, operator_token)
        _verify_workload_denials_and_renewal(
            ctx.client,
            ctx.active_endpoint,
            deployment_name=ctx.deployment_name,
            settings=ctx.settings,
            mint_jwt=ctx.mint_jwt,
        )
        ctx.client.revoke_all_root_tokens(ctx.active_endpoint, root_token)
        root_token = None
        ctx.client.lookup_self(ctx.active_endpoint, operator_token)
        _verify_workload_denials_and_renewal(
            ctx.client,
            ctx.active_endpoint,
            deployment_name=ctx.deployment_name,
            settings=ctx.settings,
            mint_jwt=ctx.mint_jwt,
        )
        ctx.bao_state.update("openbao-root-revoked", root_token_revoked=True, jwks_kids=list(ctx.kids))
        return operator_token
    finally:
        if root_token is not None:
            ctx.client.transport.request(ctx.active_endpoint, "POST", _REVOKE_SELF_PATH, token=root_token, payload={})


def _reconcile_jwt_with_recovery_root(ctx: _JwtAuthContext) -> None:
    """Reconcile ACL policies and JWT verifier/roles under transient Shamir-share root authority."""
    assert ctx.settings.openbao is not None
    if not ctx.unseal_share_files:
        raise DeploymentInputError("OpenBao JWT key or role reconciliation requires threshold Shamir unseal shares")
    recovery_shares = load_unseal_shares(
        ctx.unseal_share_files,
        expected_share_sha256s=ctx.bao_state.value["share_sha256s"],
        installation_id=ctx.bao_state.state.installation_id,
    )
    temp_root: str | None = ctx.client.generate_emergency_root_token(ctx.active_endpoint, recovery_shares)
    try:
        ctx.client.install_acl_policies(
            ctx.active_endpoint,
            temp_root,
            deployment_name=ctx.deployment_name,
            settings=ctx.settings.openbao,
        )
        ctx.client.configure_jwt_auth_and_roles(
            ctx.active_endpoint,
            temp_root,
            settings=ctx.settings.openbao,
            issuer=ctx.issuer,
            pem_pubkeys=ctx.pem_pubkeys,
            supported_algs=ctx.supported_algs,
        )
        ctx.client.revoke_all_root_tokens(ctx.active_endpoint, temp_root)
        temp_root = None
    finally:
        if temp_root is not None:
            ctx.client.transport.request(ctx.active_endpoint, "POST", _REVOKE_SELF_PATH, token=temp_root, payload={})


def _refresh_with_operator_token(ctx: _JwtAuthContext, *, reconcile_jwt: bool) -> str:
    """Authenticate as non-root foundation-operator; require Shamir recovery authority only for JWT trust changes."""
    assert ctx.settings.openbao is not None
    kids_changed = ctx.bao_state.value["jwks_kids"] != list(ctx.kids)
    if reconcile_jwt or kids_changed:
        _reconcile_jwt_with_recovery_root(ctx)
    operator_jwt = ctx.mint_jwt(OPENBAO_NAMESPACE, OPENBAO_FOUNDATION_ADMIN_SA, ctx.settings.openbao.jwt_audience)
    try:
        operator_token, _, _ = ctx.client.login_jwt(
            ctx.active_endpoint, role=FOUNDATION_OPERATOR_ROLE, jwt=operator_jwt
        )
    except DeploymentInputError:
        if not ctx.unseal_share_files or reconcile_jwt or kids_changed:
            raise
        _reconcile_jwt_with_recovery_root(ctx)
        operator_jwt = ctx.mint_jwt(OPENBAO_NAMESPACE, OPENBAO_FOUNDATION_ADMIN_SA, ctx.settings.openbao.jwt_audience)
        operator_token, _, _ = ctx.client.login_jwt(
            ctx.active_endpoint, role=FOUNDATION_OPERATOR_ROLE, jwt=operator_jwt
        )
    _wait_for_three_voters(ctx.client, ctx.active_endpoint, operator_token)
    _verify_operator_cannot_escalate(ctx.client, ctx.active_endpoint, operator_token)
    _verify_workload_denials_and_renewal(
        ctx.client,
        ctx.active_endpoint,
        deployment_name=ctx.deployment_name,
        settings=ctx.settings,
        mint_jwt=ctx.mint_jwt,
    )
    if kids_changed or reconcile_jwt:
        ctx.bao_state.update("openbao-jwks-refreshed", jwks_kids=list(ctx.kids))
    return operator_token


def bootstrap_openbao_service(**kwargs: Unpack[BootstrapOpenbaoKwargs]) -> dict[str, object]:
    """Converge a three-member OpenBao Raft cluster, revoke the root token, and configure JWT/KV/PKI."""
    endpoints = kwargs["endpoints"]
    client = kwargs["client"]
    bao_state = kwargs["bao_state"]
    state_root = kwargs["state_root"]
    settings = kwargs["settings"]
    deployment_name = kwargs["deployment_name"]
    issuer = kwargs["issuer"]
    jwks_payload = kwargs["jwks_payload"]
    mint_jwt = kwargs["mint_jwt"]
    share_custody_dirs = kwargs.get("share_custody_dirs", ())
    unseal_share_files = kwargs.get("unseal_share_files", ())
    forbidden_share_dirs = kwargs.get("forbidden_share_dirs", ())
    root_ca_pem = kwargs["root_ca_pem"]
    signed_intermediate_pem = kwargs.get("signed_intermediate_pem")
    reconcile_jwt = kwargs.get("reconcile_jwt", False)
    service_url = kwargs.get("service_url", f"https://{OPENBAO_SERVICE}.{OPENBAO_NAMESPACE}.svc.cluster.local:8200")
    if len(endpoints) != 3 or settings.openbao is None:
        raise DeploymentInputError("OpenBao service bootstrap requires three member endpoints and OpenBao settings")
    validate_public_ca_bundle(root_ca_pem)
    pem_pubkeys, kids, supported_algs = jwks_to_pem_pubkeys(jwks_payload)

    in_memory_root_token, active_shares = _initialize_or_resume_leader(
        endpoints=endpoints,
        client=client,
        bao_state=bao_state,
        state_root=state_root,
        share_custody_dirs=share_custody_dirs,
        unseal_share_files=unseal_share_files,
        forbidden_share_dirs=forbidden_share_dirs,
    )
    active_shares = _join_and_unseal_followers(
        endpoints=endpoints,
        client=client,
        bao_state=bao_state,
        active_shares=active_shares,
        unseal_share_files=unseal_share_files,
    )
    active_endpoint = _wait_for_active_leader(client, endpoints)
    auth_ctx = _JwtAuthContext(
        active_endpoint=active_endpoint,
        client=client,
        bao_state=bao_state,
        settings=settings,
        deployment_name=deployment_name,
        issuer=issuer,
        pem_pubkeys=pem_pubkeys,
        kids=kids,
        supported_algs=supported_algs,
        mint_jwt=mint_jwt,
        unseal_share_files=unseal_share_files,
    )

    if not bao_state.value["root_token_revoked"]:
        operator_token = _provision_with_bootstrap_root(
            auth_ctx,
            in_memory_root_token=in_memory_root_token,
            active_shares=active_shares,
        )
    else:
        operator_token = _refresh_with_operator_token(auth_ctx, reconcile_jwt=reconcile_jwt)

    csr_path = state_root / CSR_FILENAME
    if not csr_path.exists() or bao_state.value["csr_sha256"] is None:
        csr_pem = client.generate_intermediate_csr(
            active_endpoint,
            operator_token,
            common_name=settings.openbao.pki.intermediate_common_name,
            ttl_hours=settings.openbao.pki.intermediate_ttl_hours,
        )
        write_private_bytes(csr_path, csr_pem.encode("utf-8"))
        csr_sha = hashlib.sha256(csr_pem.encode("utf-8")).hexdigest()
        bao_state.update("openbao-csr-ready", csr_sha256=csr_sha)
    else:
        csr_pem = read_private_bytes(csr_path, limit=32768).decode("utf-8")

    public_trust_pem = _current_public_trust_bundle(state_root, bao_state, root_ca_pem)
    if signed_intermediate_pem is not None:
        public_trust_pem = activate_signed_intermediate(
            endpoint=active_endpoint,
            client=client,
            operator_token=operator_token,
            bao_state=bao_state,
            state_root=state_root,
            settings=settings,
            csr_pem=csr_pem,
            signed_intermediate_pem=signed_intermediate_pem,
            root_ca_pem=root_ca_pem,
            service_url=service_url,
        )

    return {
        "active_endpoint": active_endpoint.url,
        "csr_path": str(csr_path),
        "pki_active": bao_state.value["active_issuer_serial"] is not None,
        "public_trust_pem": public_trust_pem,
    }


def _wait_for_active_leader(client: OpenbaoClient, endpoints: Sequence[OpenbaoEndpoint]) -> OpenbaoEndpoint:
    """Locate the elected active Raft leader within a bounded election window."""
    for _ in range(180):
        for ep in endpoints:
            health = client.health(ep)
            if health["initialized"] and not health["sealed"] and health.get("standby") is False:
                return ep
        time.sleep(0.25)
    raise DeploymentInputError("OpenBao cluster did not elect an active unsealed Raft leader")


def _wait_for_three_voters(client: OpenbaoClient, endpoint: OpenbaoEndpoint, token: str) -> None:
    """Require all three OpenBao Raft members to promote from Nonvoter to committed Voter."""
    for _ in range(80):
        voters = client.raft_voters(endpoint, token)
        if len(voters) == 3:
            return
        time.sleep(0.25)
    raise DeploymentInputError("OpenBao Raft cluster did not converge to three voters")


def _verify_operator_cannot_escalate(client: OpenbaoClient, endpoint: OpenbaoEndpoint, operator_token: str) -> None:
    """Confirm foundation-operator lacks ACL policy, audit, JWT verifier, and JWT role-policy privileges."""
    probes: tuple[tuple[str, str, dict[str, object]], ...] = (
        ("PUT", "/v1/sys/policies/acl/escalate", {"policy": 'path "*" { capabilities = ["sudo"] }'}),
        ("DELETE", "/v1/sys/audit/file", {}),
        ("POST", "/v1/auth/jwt/config", {"bound_issuer": "https://attacker.example.invalid"}),
        (
            "POST",
            f"/v1/auth/jwt/role/{FOUNDATION_OPERATOR_ROLE}",
            {
                "role_type": "jwt",
                "user_claim": "sub",
                "bound_audiences": ["https://openbao.bigrae.internal"],
                "token_policies": ["root"],
            },
        ),
    )
    for method, path, payload in probes:
        resp = client.transport.request(endpoint, method, path, token=operator_token, payload=payload)
        if resp.status != 403:
            raise DeploymentInputError("foundation-operator token held forbidden policy, audit, or JWT privileges")


def _current_public_trust_bundle(state_root: Path, bao_state: OpenbaoCustodyState, root_ca_pem: str) -> str:
    """Assemble the durable public CA bundle from active intermediate, overlapping intermediate, and root CA."""
    segments: list[str] = []
    active_path = state_root / ACTIVE_INTERMEDIATE_FILENAME
    previous_path = state_root / PREVIOUS_INTERMEDIATE_FILENAME
    if bao_state.value["active_issuer_serial"] and active_path.exists():
        segments.append(read_private_bytes(active_path, limit=65536).decode("utf-8"))
    if bao_state.value["previous_issuer_serial"] and previous_path.exists():
        segments.append(read_private_bytes(previous_path, limit=65536).decode("utf-8"))
    segments.append(root_ca_pem)
    return _deduplicate_pem_bundle("\n".join(segments))


class ActivateIntermediateKwargs(TypedDict):
    """Keyword contract for `activate_signed_intermediate`."""

    endpoint: OpenbaoEndpoint
    client: OpenbaoClient
    operator_token: str
    bao_state: OpenbaoCustodyState
    state_root: Path
    settings: OnpremSettings
    csr_pem: str
    signed_intermediate_pem: str
    root_ca_pem: str
    service_url: str


def activate_signed_intermediate(**kwargs: Unpack[ActivateIntermediateKwargs]) -> str:
    """Verify and import an offline-root-signed intermediate CA, preserving overlap trust across retries."""
    endpoint = kwargs["endpoint"]
    client = kwargs["client"]
    operator_token = kwargs["operator_token"]
    bao_state = kwargs["bao_state"]
    state_root = kwargs["state_root"]
    settings = kwargs["settings"]
    csr_pem = kwargs["csr_pem"]
    signed_intermediate_pem = kwargs["signed_intermediate_pem"]
    root_ca_pem = kwargs["root_ca_pem"]
    service_url = kwargs["service_url"]
    assert settings.openbao is not None
    normalized_chain, serial = verify_signed_intermediate(
        signed_intermediate_pem,
        csr_pem,
        root_ca_pem,
        min_remaining_hours=settings.openbao.pki.leaf_max_ttl_hours,
    )
    active_pem_path = state_root / ACTIVE_INTERMEDIATE_FILENAME
    previous_pem_path = state_root / PREVIOUS_INTERMEDIATE_FILENAME
    prior_active_serial = bao_state.value["active_issuer_serial"]
    retained_previous_serial = bao_state.value["previous_issuer_serial"]

    issuer_ref = client.install_signed_intermediate_and_roles(
        endpoint,
        operator_token,
        signed_chain_pem=normalized_chain,
        service_url=service_url,
        pki=settings.openbao.pki,
    )
    if prior_active_serial and prior_active_serial != serial and active_pem_path.exists():
        prior_active_bytes = read_private_bytes(active_pem_path, limit=65536)
        write_private_bytes(previous_pem_path, prior_active_bytes)
        retained_previous_serial = prior_active_serial

    write_private_bytes(active_pem_path, normalized_chain.encode("utf-8"))
    bao_state.update(
        "openbao-pki-active",
        active_issuer_serial=serial,
        previous_issuer_serial=retained_previous_serial,
    )
    _ = issuer_ref
    return _current_public_trust_bundle(state_root, bao_state, root_ca_pem)


def _deduplicate_pem_bundle(pem_text: str) -> str:
    """Combine public CA certificates in deterministic order without duplicate blocks."""
    certs = validate_public_ca_bundle(pem_text)
    seen: set[bytes] = set()
    blocks: list[str] = []
    for cert in certs:
        der = cert.public_bytes(serialization.Encoding.DER)
        if der not in seen:
            seen.add(der)
            blocks.append(cert.public_bytes(serialization.Encoding.PEM).decode("utf-8").strip())
    return "\n".join(blocks) + "\n"


@dataclass(frozen=True)
class CertificateRotationOutcome:
    """Result of a three-phase overlap certificate rotation step."""

    phase: str
    previous_serial: str | None
    active_serial: str
    overlapping_ca_pem: str
    certificate_pem: str
    private_key_pem: str
    crl_pem: str | None


@dataclass(frozen=True)
class _CertCandidateSpec:
    """Certificate candidate parameters for `_resolve_certificate_candidate`."""

    endpoint: OpenbaoEndpoint
    client: OpenbaoClient
    operator_token: str
    role: object
    common_name: str
    alt_names: Sequence[str]
    ip_sans: Sequence[str]


class RotateCertificateKwargs(TypedDict):
    """Keyword contract for `rotate_certificate_with_overlap`."""

    endpoint: OpenbaoEndpoint
    client: OpenbaoClient
    operator_token: str
    bao_state: OpenbaoCustodyState
    settings: OnpremSettings
    role_name: str
    common_name: str
    alt_names: NotRequired[Sequence[str]]
    ip_sans: NotRequired[Sequence[str]]
    root_ca_pem: str
    previous_serial: str | None
    previous_issuing_ca_pem: NotRequired[str]
    previous_issuer_ref: NotRequired[str]
    state_root: NotRequired[Path | None]
    deliver_candidate: Callable[[str, str, str], None]
    verify_consumer_adoption: Callable[[str, str], str]


def _load_cached_cert_candidate(pending_path: Path | None, expected_serial: object) -> dict[str, str] | None:
    """Return a cached uncommitted leaf certificate bundle when its serial matches `expected_serial`."""
    if pending_path is None or not pending_path.exists():
        return None
    cached = json.loads(read_private_bytes(pending_path, limit=131072).decode("utf-8"))
    if isinstance(cached, dict) and cached.get("serial_number") == expected_serial:
        return {str(k): str(v) for k, v in cached.items()}
    return None


def _extract_in_progress_cert_state(
    existing: object,
    previous_serial: str | None,
) -> tuple[bool, str | None, list[str], str | None]:
    """Read in-progress certificate rotation metadata (`effective_previous`, `superseded`, `prior_candidate`)."""
    if not isinstance(existing, dict) or existing.get("phase") not in ("Published", "Held"):
        return False, previous_serial, [], None
    prior_prev = existing.get("previous_id")
    effective_previous = str(prior_prev) if isinstance(prior_prev, str) and prior_prev else previous_serial
    raw_superseded = existing.get("superseded_ids")
    superseded = [str(item) for item in raw_superseded] if isinstance(raw_superseded, list) else []
    raw_cand = existing.get("candidate_id")
    prior_cand = str(raw_cand) if isinstance(raw_cand, str) and raw_cand else None
    return True, effective_previous, superseded, prior_cand


def _resolve_certificate_candidate(
    spec: _CertCandidateSpec,
    *,
    existing: object,
    previous_serial: str | None,
    pending_path: Path | None,
) -> tuple[dict[str, str], str | None, list[str]]:
    """Resume a pending Published/Held certificate candidate or issue a fresh leaf while preserving previous_id."""
    in_progress, effective_previous, superseded, prior_cand = _extract_in_progress_cert_state(existing, previous_serial)
    if in_progress:
        cached = _load_cached_cert_candidate(pending_path, prior_cand)
        if cached is not None:
            return cached, effective_previous, superseded
    issued = spec.client.issue_leaf_certificate(
        spec.endpoint,
        spec.operator_token,
        role=spec.role,  # type: ignore[arg-type]
        common_name=spec.common_name,
        alt_names=spec.alt_names,
        ip_sans=spec.ip_sans,
    )
    if prior_cand and prior_cand != issued["serial_number"] and prior_cand not in superseded:
        superseded.append(prior_cand)
    if pending_path is not None:
        write_private_bytes(pending_path, json.dumps(issued, sort_keys=True).encode("utf-8"))
    return issued, effective_previous, superseded


def _retire_superseded_certificates(
    spec: _CertCandidateSpec,
    *,
    candidate_serial: str,
    effective_previous: str | None,
    previous_issuer_ref: str,
    verification_ca_pem: str,
    superseded: Sequence[str],
    pending_path: Path | None,
) -> str | None:
    """Revoke previous and superseded leaf serials, verify CRL publication, and clean up pending cache."""
    crl_pem = None
    if effective_previous and effective_previous != candidate_serial:
        crl_pem = spec.client.revoke_certificate_and_read_crl(
            spec.endpoint,
            spec.operator_token,
            serial_number=effective_previous,
            issuer_ref=previous_issuer_ref,
        )
        if not crl_contains_serial(crl_pem, effective_previous, verification_ca_pem):
            raise DeploymentInputError("revoked certificate serial was absent from the rotated CRL")
    for stale_serial in superseded:
        if stale_serial not in (candidate_serial, effective_previous):
            spec.client.revoke_certificate_and_read_crl(spec.endpoint, spec.operator_token, serial_number=stale_serial)
    if pending_path is not None and pending_path.exists():
        pending_path.unlink()
    return crl_pem


def rotate_certificate_with_overlap(**kwargs: Unpack[RotateCertificateKwargs]) -> CertificateRotationOutcome:
    """Publish replacement cert with overlapping CA trust, verify real TLS adoption, then revoke previous serial."""
    endpoint = kwargs["endpoint"]
    client = kwargs["client"]
    operator_token = kwargs["operator_token"]
    bao_state = kwargs["bao_state"]
    settings = kwargs["settings"]
    role_name = kwargs["role_name"]
    common_name = kwargs["common_name"]
    alt_names = kwargs.get("alt_names", ())
    ip_sans = kwargs.get("ip_sans", ())
    root_ca_pem = kwargs["root_ca_pem"]
    previous_serial = kwargs["previous_serial"]
    previous_issuing_ca_pem = kwargs.get("previous_issuing_ca_pem", "")
    previous_issuer_ref = kwargs.get("previous_issuer_ref", "default")
    state_root = kwargs.get("state_root")
    deliver_candidate = kwargs["deliver_candidate"]
    verify_consumer_adoption = kwargs["verify_consumer_adoption"]
    assert settings.openbao is not None
    role = next((item for item in settings.openbao.pki.roles if item.name == role_name), None)
    if role is None:
        raise DeploymentInputError("requested PKI rotation role is not declared in settings.openbao.pki.roles")
    rotation_key = f"cert:{role_name}:{common_name}"
    rotations = deepcopy(bao_state.value["rotations"])
    cache_digest = hashlib.sha256(rotation_key.encode("utf-8")).hexdigest()[:24]
    pending_path = state_root / f"openbao-pending-cert-{cache_digest}.json" if state_root is not None else None
    spec = _CertCandidateSpec(
        endpoint=endpoint,
        client=client,
        operator_token=operator_token,
        role=role,
        common_name=common_name,
        alt_names=alt_names,
        ip_sans=ip_sans,
    )
    issued, effective_previous, superseded = _resolve_certificate_candidate(
        spec,
        existing=rotations.get(rotation_key),
        previous_serial=previous_serial,
        pending_path=pending_path,
    )
    candidate_serial = issued["serial_number"]
    overlapping_trust = _deduplicate_pem_bundle(
        issued["issuing_ca"] + "\n" + previous_issuing_ca_pem + "\n" + root_ca_pem
    )
    new_only_trust = _deduplicate_pem_bundle(issued["issuing_ca"] + "\n" + root_ca_pem)

    rotations[rotation_key] = {
        "kind": "certificate",
        "previous_id": effective_previous,
        "candidate_id": candidate_serial,
        "superseded_ids": superseded,
        "phase": "Published",
    }
    bao_state.update("openbao-cert-published", rotations=rotations)
    deliver_candidate(issued["certificate"], issued["private_key"], overlapping_trust)

    try:
        observed_overlap_serial = verify_consumer_adoption(overlapping_trust, common_name)
        observed_new_serial = verify_consumer_adoption(new_only_trust, common_name)
        if observed_overlap_serial != candidate_serial or observed_new_serial != candidate_serial:
            raise DeploymentInputError("consumer TLS endpoint is still serving an older certificate serial")
    except DeploymentInputError:
        rotations[rotation_key]["phase"] = "Held"
        bao_state.update("openbao-cert-held", rotations=rotations)
        raise

    crl_pem = _retire_superseded_certificates(
        spec,
        candidate_serial=candidate_serial,
        effective_previous=effective_previous,
        previous_issuer_ref=previous_issuer_ref,
        verification_ca_pem=previous_issuing_ca_pem or issued["issuing_ca"],
        superseded=superseded,
        pending_path=pending_path,
    )

    rotations[rotation_key] = {
        "kind": "certificate",
        "previous_id": effective_previous,
        "candidate_id": candidate_serial,
        "superseded_ids": [],
        "phase": "Active",
    }
    bao_state.update("openbao-cert-active", rotations=rotations)
    return CertificateRotationOutcome(
        phase="Active",
        previous_serial=effective_previous,
        active_serial=candidate_serial,
        overlapping_ca_pem=overlapping_trust,
        certificate_pem=issued["certificate"],
        private_key_pem=issued["private_key"],
        crl_pem=crl_pem,
    )


@dataclass(frozen=True)
class _KvTarget:
    """Connection and secret path coordinates for one KV v2 overlap rotation."""

    endpoint: OpenbaoEndpoint
    client: OpenbaoClient
    operator_token: str
    deployment_name: str
    duty: str
    name: str


class RotateKvKwargs(TypedDict):
    """Keyword contract for `rotate_kv_secret_with_overlap`."""

    endpoint: OpenbaoEndpoint
    client: OpenbaoClient
    operator_token: str
    bao_state: OpenbaoCustodyState
    deployment_name: str
    duty: str
    name: str
    new_secret_data: Mapping[str, str]
    verify_consumer_adoption: Callable[[int], bool]


def _reconcile_committed_kv_candidate(
    target: _KvTarget,
    *,
    effective_previous: int,
    candidate_version: int,
    current_version: int,
    new_secret_data: Mapping[str, str],
) -> tuple[int, int, list[int]]:
    """Verify a server-committed candidate matches `new_secret_data` or refuse divergent writes."""
    if candidate_version == current_version and current_version > 0:
        existing_data, _ = target.client.read_kv(
            target.endpoint,
            target.operator_token,
            deployment_name=target.deployment_name,
            duty=target.duty,
            name=target.name,
            version=candidate_version,
        )
        if existing_data == dict(new_secret_data):
            return effective_previous, candidate_version, []
    raise DeploymentInputError(
        "pending KV v2 rotation must be adopted or reconciled before writing a different replacement value"
    )


def _resolve_kv_candidate(
    target: _KvTarget,
    *,
    bao_state: OpenbaoCustodyState,
    rotations: dict[str, object],
    rotation_key: str,
    new_secret_data: Mapping[str, str],
) -> tuple[int, int, list[int]]:
    """Persist pre-write Publishing intent and reconcile ambiguous or Held KV v2 candidates before CAS writes."""
    current_version = target.client.current_kv_version(
        target.endpoint,
        target.operator_token,
        deployment_name=target.deployment_name,
        duty=target.duty,
        name=target.name,
    )
    existing = rotations.get(rotation_key)
    phase = existing.get("phase") if isinstance(existing, dict) else None
    if isinstance(existing, dict) and phase in ("Publishing", "Published", "Held"):
        effective_previous = int(existing.get("previous_id") or 0)
        expected_candidate = int(existing.get("candidate_id") or 0)
        if phase == "Publishing" and current_version == effective_previous:
            candidate = target.client.write_kv_cas(
                target.endpoint,
                target.operator_token,
                deployment_name=target.deployment_name,
                duty=target.duty,
                name=target.name,
                secret_data=new_secret_data,
                cas=effective_previous,
            )
            return effective_previous, candidate, []
        return _reconcile_committed_kv_candidate(
            target,
            effective_previous=effective_previous,
            candidate_version=expected_candidate,
            current_version=current_version,
            new_secret_data=new_secret_data,
        )

    rotations[rotation_key] = {
        "kind": "kv",
        "previous_id": current_version,
        "candidate_id": current_version + 1,
        "superseded_ids": [],
        "phase": "Publishing",
    }
    bao_state.update("openbao-kv-publishing", rotations=rotations)
    candidate = target.client.write_kv_cas(
        target.endpoint,
        target.operator_token,
        deployment_name=target.deployment_name,
        duty=target.duty,
        name=target.name,
        secret_data=new_secret_data,
        cas=current_version,
    )
    return current_version, candidate, []


def _destroy_and_verify_retired_kv_versions(target: _KvTarget, retire_versions: Sequence[int]) -> None:
    """Destroy retired KV v2 secret versions and verify OpenBao no longer returns their payloads."""
    if not retire_versions:
        return
    target.client.destroy_kv_versions(
        target.endpoint,
        target.operator_token,
        deployment_name=target.deployment_name,
        duty=target.duty,
        name=target.name,
        versions=retire_versions,
    )
    for retired_ver in retire_versions:
        destroyed_check = target.client.transport.request(
            target.endpoint,
            "GET",
            f"/v1/secret/data/{target.deployment_name}/{target.duty}/{target.name}?version={retired_ver}",
            token=target.operator_token,
        )
        if destroyed_check.status == 200 and isinstance(destroyed_check.data.get("data", {}).get("data"), dict):
            raise DeploymentInputError("retired KV v2 secret version remained readable after destruction")


def rotate_kv_secret_with_overlap(**kwargs: Unpack[RotateKvKwargs]) -> int:
    """Write or resume a CAS-protected KV v2 version, verify consumer adoption, then destroy retired versions."""
    endpoint = kwargs["endpoint"]
    client = kwargs["client"]
    operator_token = kwargs["operator_token"]
    bao_state = kwargs["bao_state"]
    deployment_name = kwargs["deployment_name"]
    duty = kwargs["duty"]
    name = kwargs["name"]
    new_secret_data = kwargs["new_secret_data"]
    verify_consumer_adoption = kwargs["verify_consumer_adoption"]
    if not new_secret_data or any(not k or not isinstance(v, str) or not v for k, v in new_secret_data.items()):
        raise DeploymentInputError("KV v2 secret rotation requires non-empty key-value entries")
    rotation_key = f"kv:{duty}:{name}"
    rotations = deepcopy(bao_state.value["rotations"])
    target = _KvTarget(
        endpoint=endpoint,
        client=client,
        operator_token=operator_token,
        deployment_name=deployment_name,
        duty=duty,
        name=name,
    )
    effective_previous, candidate_version, superseded = _resolve_kv_candidate(
        target,
        bao_state=bao_state,
        rotations=rotations,
        rotation_key=rotation_key,
        new_secret_data=new_secret_data,
    )
    rotations[rotation_key] = {
        "kind": "kv",
        "previous_id": effective_previous,
        "candidate_id": candidate_version,
        "superseded_ids": superseded,
        "phase": "Published",
    }
    bao_state.update("openbao-kv-published", rotations=rotations)

    try:
        if not verify_consumer_adoption(candidate_version):
            raise DeploymentInputError("consumer did not adopt the new KV v2 secret version")
    except DeploymentInputError:
        rotations[rotation_key]["phase"] = "Held"
        bao_state.update("openbao-kv-held", rotations=rotations)
        raise

    retire_versions = sorted({ver for ver in (effective_previous, *superseded) if 0 < ver < candidate_version})
    _destroy_and_verify_retired_kv_versions(target, retire_versions)
    rotations[rotation_key] = {
        "kind": "kv",
        "previous_id": effective_previous,
        "candidate_id": candidate_version,
        "superseded_ids": [],
        "phase": "Active",
    }
    bao_state.update("openbao-kv-active", rotations=rotations)
    return candidate_version


def _openbao_binding_roots(dumped: JsonObject) -> list[JsonObject]:
    """Return unstripped and P06/P12-normalized roots when optional extensions are unset."""
    roots = [dumped]
    stripped = deepcopy(dumped)
    changed = False
    if stripped.get("settings", {}).get("messaging") is None and "messaging" in stripped.get("settings", {}):
        stripped["settings"].pop("messaging", None)
        changed = True
    if stripped.get("settings", {}).get("range_hosts") is None:
        if "range_hosts" in stripped.get("settings", {}):
            stripped["settings"].pop("range_hosts", None)
            changed = True
        for host in stripped["settings"].get("inventory", {}).get("range_hosts", []):
            if host.get("range_transit_address") is None:
                host.pop("range_transit_address", None)
                changed = True
            if host.get("range_interface") is None:
                host.pop("range_interface", None)
                changed = True
    if changed:
        roots.append(stripped)
    return roots


def _openbao_predecessors(roots: Sequence[JsonObject], previous_release_digest: str | None) -> list[str]:
    """Compute omitted and null OpenBao predecessor hashes across every root shape."""
    hashes: list[str] = []
    for root in roots:
        omitted = deepcopy(root)
        omitted["settings"].pop("openbao", None)
        null_form = deepcopy(omitted)
        null_form["settings"]["openbao"] = None
        for base_candidate in (omitted, null_form):
            hashes.append(hashlib.sha256(json.dumps(base_candidate, sort_keys=True).encode()).hexdigest())
            if previous_release_digest:
                prev = deepcopy(base_candidate)
                prev["settings"]["release_manifest_digest"] = previous_release_digest
                hashes.append(hashlib.sha256(json.dumps(prev, sort_keys=True).encode()).hexdigest())
    return hashes


def _dedicated_openbao_settings(
    inputs: Path,
    *,
    previous_release_digest: str | None = None,
) -> tuple[RootConfig, OnpremSettings, str, tuple[str, ...]]:
    """Load the dedicated OpenBao settings and derive exact authorized predecessor bindings."""
    config = load_root_config(inputs / "bigrae.yaml")
    if config.backend != "onprem" or config.deployment.profile != "dedicated":
        raise DeploymentInputError("OpenBao bootstrap requires the dedicated on-prem installation contract")
    settings = OnpremSettings.model_validate(config.settings)
    if settings.foundation is None or settings.openbao is None:
        raise DeploymentInputError("OpenBao bootstrap requires explicit foundation and OpenBao settings")
    from onprem_state import canonical_config_binding

    dumped = config.model_dump(mode="json")
    full_binding = hashlib.sha256(json.dumps(dumped, sort_keys=True).encode()).hexdigest()
    binding = canonical_config_binding(config)
    predecessors = ([full_binding] if full_binding != binding else []) + _openbao_predecessors(
        _openbao_binding_roots(dumped), previous_release_digest
    )
    return config, settings, binding, tuple(predecessors)


@dataclass(frozen=True)
class _HostPrepEnv:
    """Shared Ansible staging context for `_configure_openbao_host`."""

    settings: OnpremSettings
    state: FoundationState
    workdir: Path
    image_archive: Path
    expected_image: str
    runner: ProcessRunner


def _configure_openbao_host(
    prep: _HostPrepEnv,
    *,
    host: PlatformHost,
    ordinal: int,
    access: HostAccess,
) -> None:
    """Prepare one LUKS-backed platform host with non-root OpenBao directories and containerd image."""
    assert prep.settings.foundation is not None
    directory = private_workdir(prep.workdir / f"openbao-{host.name}")
    foundation_owner = {"installation_id": prep.state.installation_id, "hardware_id": host.hardware_id}
    storage_owner = {**foundation_owner, "node_id": f"openbao-{ordinal}"}
    owner_file = write_private_file(directory / "openbao-owner.json", json.dumps(storage_owner))
    variables = {
        "ansible_host": str(host.management_address),
        "ansible_user": prep.settings.foundation.operator_user,
        "ansible_ssh_common_args": shlex.join(["-F", str(access.config)]),
        "foundation_hardware_id": host.hardware_id,
        "foundation_owner": foundation_owner,
        "openbao_storage_owner": storage_owner,
        "openbao_owner_file": str(owner_file),
        "openbao_images_archive": str(prep.image_archive),
        "openbao_expected_image": prep.expected_image,
    }
    inventory = write_private_file(
        directory / "inventory.json",
        json.dumps({"platform": {"hosts": {host.name: variables}}}),
    )
    source = get_repo_root() / "scripts/bootstrap/onprem"
    env = ansible_environment(prep.workdir, prep.runner)
    prep.state.checkpoint(f"openbao-host-starting-{host.name}")
    prep.runner.run(
        ["ansible-playbook", "-i", str(inventory), str(source / "openbao.yaml")],
        env=isolated_env(prep.runner.base_env, env),
        sensitive=True,
        timeout=1200,
    )
    prep.state.checkpoint(f"openbao-host-configured-{host.name}")


def _cluster_jwks_and_issuer(primary: HostAccess) -> tuple[str, JsonObject]:
    """Fetch RKE2 OIDC issuer and JWKS over authenticated local administrator access."""
    discovery = json.loads(primary.kubectl("get", "--raw", "/.well-known/openid-configuration").stdout)
    jwks = json.loads(primary.kubectl("get", "--raw", "/openid/v1/jwks").stdout)
    issuer = discovery.get("issuer") if isinstance(discovery, dict) else None
    if not isinstance(issuer, str) or not issuer or not isinstance(jwks, dict):
        raise DeploymentInputError("RKE2 did not return a valid service-account issuer and JWKS")
    return issuer, jwks


def _mint_cluster_jwt(primary: HostAccess, ns: str, service_account: str, audience: str) -> str:
    """Mint a short-lived, audience-bound projected service-account token via TokenRequest."""
    token = primary.kubectl(
        "create",
        "token",
        service_account,
        "-n",
        ns,
        f"--audience={audience}",
        "--duration=600s",
    ).stdout.strip()
    if not token:
        raise DeploymentInputError("Kubernetes TokenRequest returned an empty token")
    return token


def _endpoint_for_running_pod(
    pod: object,
    ordinal: int,
    default_host: str,
    ca_pem: str,
) -> OpenbaoEndpoint | None:
    """Build one host-routed `OpenbaoEndpoint` when a StatefulSet Pod is Running with an IPv4 Pod IP."""
    if not isinstance(pod, dict):
        return None
    status = pod.get("status")
    spec = pod.get("spec")
    pod_ip = status.get("podIP") if isinstance(status, dict) else None
    phase = status.get("phase") if isinstance(status, dict) else None
    if phase != "Running" or not isinstance(pod_ip, str) or not pod_ip:
        return None
    node_name = spec.get("nodeName") if isinstance(spec, dict) else None
    resolved_host = str(node_name) if isinstance(node_name, str) and node_name else default_host
    return OpenbaoEndpoint(
        url=f"https://{peer_fqdn(ordinal)}:8200",
        ca_pem=ca_pem,
        connect_address=pod_ip,
        host_name=resolved_host,
    )


def _pods_by_name(payload: object) -> dict[str, dict[str, object]]:
    """Index Kubernetes Pod JSON list items by `metadata.name`."""
    items = payload.get("items", []) if isinstance(payload, dict) else []
    return {
        str(item["metadata"]["name"]): item
        for item in items
        if isinstance(item, dict) and isinstance(item.get("metadata"), dict) and "name" in item["metadata"]
    }


def _discover_running_openbao_endpoints(
    primary: HostAccess,
    hosts: Sequence[PlatformHost],
    ca_pem: str,
) -> list[OpenbaoEndpoint]:
    """Wait for all three OpenBao Pods to be Running with Pod IPs, binding each endpoint to its local host."""
    for _ in range(120):
        payload = json.loads(primary.kubectl("get", "pods", "-n", OPENBAO_NAMESPACE, "-o", "json").stdout)
        by_name = _pods_by_name(payload)
        endpoints = [
            ep
            for ordinal in range(3)
            if (
                ep := _endpoint_for_running_pod(
                    by_name.get(f"{OPENBAO_STATEFULSET}-{ordinal}"), ordinal, hosts[ordinal].name, ca_pem
                )
            )
            is not None
        ]
        if len(endpoints) == 3:
            return endpoints
        time.sleep(2)
    raise DeploymentInputError("OpenBao StatefulSet Pods did not reach the Running phase with Pod IPs")


@dataclass(frozen=True)
class OpenbaoRunOptions:
    """CLI options for one dedicated OpenBao foundation operation."""

    inputs: Path
    release: Path
    state_root: Path
    mode: str = "bootstrap"
    share_custody_dirs: tuple[Path, ...] = ()
    unseal_share_files: tuple[Path, ...] = ()
    signed_intermediate: Path | None = None
    previous_release_digest: str | None = None
    secret_duty: str = ""
    secret_name: str = ""
    secret_value_file: Path | None = None
    consumer_namespace: str = ""
    consumer_pod_selector: str = ""


def _verify_and_stage_openbao_release(
    release: Path,
    workdir: Path,
    settings: OnpremSettings,
    runner: ProcessRunner,
) -> tuple[object, dict[str, Path], str]:
    """Verify release manifest provenance, tooling revision, OpenBao payload digests, and Ansible version."""
    manifest = verified_manifest(release, workdir, settings)
    try:
        gcp_deploy.check_tooling_revision(manifest.source_revision, repo_root=get_repo_root())
    except gcp_deploy.GcpDeployError:
        raise DeploymentInputError(
            "OpenBao bootstrap requires unmodified tooling at the admitted release revision"
        ) from None
    staged = stage_openbao_artifacts(release, private_workdir(workdir / "release"), manifest)
    image = openbao_image(manifest)
    load_openbao_release_configuration(staged["openbao-configuration.json"], image)
    version = runner.run(
        ["ansible-playbook", "--version"],
        env=isolated_env(runner.base_env, ansible_environment(workdir, runner)),
        sensitive=True,
        timeout=30,
    ).stdout
    if not version.startswith(f"ansible-playbook [core {manifest.components.ansible.version}]"):
        raise DeploymentInputError("Ansible does not match the admitted release version")
    return manifest, staged, image


def _unseal_all_cluster_members(
    primary: HostAccess,
    client: OpenbaoClient,
    endpoints: Sequence[OpenbaoEndpoint],
    bao_state: OpenbaoCustodyState,
    share_files: Sequence[Path],
) -> None:
    """Unseal all three OpenBao Pods, await leader election and StatefulSet readiness, and record stage."""
    shares = load_unseal_shares(
        share_files,
        expected_share_sha256s=bao_state.value["share_sha256s"],
        installation_id=bao_state.state.installation_id,
    )
    for ep in endpoints:
        client.unseal_member(ep, shares)
    _wait_for_active_leader(client, endpoints)
    primary.kubectl(
        "rollout",
        "status",
        f"statefulset/{OPENBAO_STATEFULSET}",
        "-n",
        OPENBAO_NAMESPACE,
        ROLLOUT_TIMEOUT,
    )
    bao_state.update("openbao-unsealed")


def _prepare_hosts_and_listener_ca(
    prep: _HostPrepEnv,
    *,
    mode: str,
    state_root: Path,
    hosts: Sequence[PlatformHost],
    access: Mapping[str, HostAccess],
    manifest: object,
    bao_state: OpenbaoCustodyState,
) -> str:
    """Configure hosts and apply OpenBao manifests in bootstrap mode, or load the retained listener CA."""
    primary = access[hosts[0].name]
    if mode != "bootstrap":
        _, _, listener_ca_pem, _ = _existing_listener_ca(state_root)
        return listener_ca_pem
    for ordinal, host in enumerate(hosts):
        _configure_openbao_host(prep, host=host, ordinal=ordinal, access=access[host.name])
    tls_bundle, ca_sha, not_after = issue_bootstrap_listener_bundle(state_root, dns_names=listener_dns_names())
    bao_state.update("openbao-listener-issued", listener_ca_sha256=ca_sha, listener_cert_not_after=not_after)
    apply(
        primary,
        render_openbao_manifests(
            prep.settings,
            manifest,  # type: ignore[arg-type]
            tls_bundle=tls_bundle,
            include_client_ingress=bool(bao_state.value["root_token_revoked"]),
        ),
    )
    return tls_bundle[_CA_CERT_KEY]


def _publish_post_bootstrap_ingress_and_trust(
    primary: HostAccess,
    settings: OnpremSettings,
    public_trust_pem: str,
) -> None:
    """Await StatefulSet readiness, open declared workload ingress, and publish public CA ConfigMaps."""
    assert settings.openbao is not None
    primary.kubectl(
        "rollout",
        "status",
        f"statefulset/{OPENBAO_STATEFULSET}",
        "-n",
        OPENBAO_NAMESPACE,
        ROLLOUT_TIMEOUT,
    )
    trust_targets = sorted({OPENBAO_NAMESPACE, *(role.namespace for role in settings.openbao.jwt_roles)})
    apply(
        primary,
        [
            openbao_client_ingress_policy(settings),
            *(public_ca_configmap(PUBLIC_TRUST_CONFIGMAP, ns, public_trust_pem) for ns in trust_targets),
        ],
    )


def run_openbao(options: OpenbaoRunOptions, *, runner: ProcessRunner | None = None) -> None:
    """Execute one dedicated OpenBao lifecycle command under the exclusive foundation lock."""
    runner = runner or ProcessRunner()
    config, settings, binding, predecessors = _dedicated_openbao_settings(
        options.inputs,
        previous_release_digest=options.previous_release_digest,
    )
    assert settings.openbao is not None
    root_ca_pem = reference_value(settings.ca_bundle_ref, options.inputs)
    validate_public_ca_bundle(root_ca_pem)
    signed_intermediate_pem = (
        read_private_bytes(options.signed_intermediate, limit=65536).decode("utf-8")
        if options.signed_intermediate is not None
        else None
    )

    with (
        foundation_state(options.state_root, binding=binding, allowed_predecessor_bindings=predecessors) as state,
        tempfile.TemporaryDirectory(dir=options.state_root) as temporary,
    ):
        if not ContractCustody(state).value["complete"]:
            raise DeploymentInputError("P02 platform foundation contracts must be complete before OpenBao installation")
        bao_state = OpenbaoCustodyState.load(state)
        workdir = private_workdir(Path(temporary))
        manifest, staged, image = _verify_and_stage_openbao_release(options.release, workdir, settings, runner)

        access = authenticated_access(settings, options.inputs, workdir, config.secrets["operator_ssh_key"], runner)
        observer = (get_repo_root() / "scripts/bootstrap/onprem/observe_host.py").read_text(encoding="utf-8")
        observations = {
            name: json.loads(host_access.run(["python3", "-"], input_text=observer).stdout)
            for name, host_access in access.items()
        }
        verify_openbao_hosts(settings, observations, installation_id=state.installation_id)
        hosts = sorted(settings.inventory.platform_hosts, key=lambda item: item.name)
        primary = access[hosts[0].name]
        verify_foundation_workloads(primary, settings)

        if options.mode == "renew-listener-tls":
            _renew_cluster_listener_tls(primary, access, hosts, options, bao_state, root_ca_pem)
            return

        prep = _HostPrepEnv(
            settings=settings,
            state=state,
            workdir=workdir,
            image_archive=staged["openbao-images.tar.zst"],
            expected_image=image,
            runner=runner,
        )
        listener_ca_pem = _prepare_hosts_and_listener_ca(
            prep,
            mode=options.mode,
            state_root=options.state_root,
            hosts=hosts,
            access=access,
            manifest=manifest,
            bao_state=bao_state,
        )
        endpoints = _discover_running_openbao_endpoints(primary, hosts, listener_ca_pem)
        client = OpenbaoClient(SshPodHttpsTransport(primary, host_access=access))

        if options.mode == "unseal":
            _unseal_all_cluster_members(primary, client, endpoints, bao_state, options.unseal_share_files)
            return

        issuer, jwks = _cluster_jwks_and_issuer(primary)
        outcome = bootstrap_openbao_service(
            endpoints=endpoints,
            client=client,
            bao_state=bao_state,
            state_root=options.state_root,
            settings=settings,
            deployment_name=config.deployment.name,
            issuer=issuer,
            jwks_payload=jwks,
            mint_jwt=lambda ns, sa, aud: _mint_cluster_jwt(primary, ns, sa, aud),
            share_custody_dirs=options.share_custody_dirs,
            unseal_share_files=options.unseal_share_files,
            forbidden_share_dirs=(options.inputs, options.release, options.state_root),
            root_ca_pem=root_ca_pem,
            signed_intermediate_pem=signed_intermediate_pem,
            reconcile_jwt=(options.mode == "refresh-jwt-keys"),
        )
        _publish_post_bootstrap_ingress_and_trust(primary, settings, str(outcome["public_trust_pem"]))
        if options.mode == "rotate-secret":
            _run_cli_kv_rotation(primary, client, endpoints, bao_state, config, settings, options)


def _existing_listener_ca(state_root: Path) -> tuple[object, object, str, str]:
    """Require an already-created listener CA in private operator state."""
    if not (state_root / "openbao-listener-ca.pem").exists():
        raise DeploymentInputError("OpenBao bootstrap listener CA is missing from operator state")
    return ensure_bootstrap_listener_ca(state_root)


def _any_openbao_pod_ready(primary: HostAccess) -> bool:
    """Inspect Kubernetes Pod Ready conditions without shaking hands against an expired listener certificate."""
    payload = json.loads(primary.kubectl("get", "pods", "-n", OPENBAO_NAMESPACE, "-o", "json").stdout)
    for pod in payload.get("items", []):
        if not isinstance(pod, dict):
            continue
        for cond in pod.get("status", {}).get("conditions") or []:
            if isinstance(cond, dict) and cond.get("type") == "Ready" and cond.get("status") == "True":
                return True
    return False


def _probe_current_listener_seal_state(
    primary: HostAccess,
    client: OpenbaoClient,
    endpoints: Sequence[OpenbaoEndpoint],
) -> tuple[bool, bool, list[JsonObject]]:
    """Determine whether any OpenBao member is unsealed and whether pre-renewal TLS is still valid."""
    try:
        healths = [client.health(ep) for ep in endpoints]
    except DeploymentInputError:
        return False, _any_openbao_pod_ready(primary), []
    return True, any(not item["sealed"] for item in healths), healths


def _prepare_shares_for_listener_renewal(
    client: OpenbaoClient,
    current_endpoints: Sequence[OpenbaoEndpoint],
    initial_healths: Sequence[JsonObject],
    *,
    old_tls_valid: bool,
    any_unsealed: bool,
    share_files: Sequence[Path],
    bao_state: OpenbaoCustodyState,
) -> list[str]:
    """Load Shamir shares and pre-unseal live peers before rolling listener TLS Pods."""
    if not any_unsealed and not share_files:
        return []
    if not share_files:
        raise DeploymentInputError("live OpenBao listener TLS renewal requires threshold Shamir unseal shares")
    shares = load_unseal_shares(
        share_files,
        expected_share_sha256s=bao_state.value["share_sha256s"],
        installation_id=bao_state.state.installation_id,
    )
    if old_tls_valid:
        for ep, health in zip(current_endpoints, initial_healths, strict=True):
            if health["sealed"]:
                client.unseal_member(ep, shares)
        _wait_for_active_leader(client, current_endpoints)
    return shares


def _roll_and_unseal_listener_members(
    primary: HostAccess,
    hosts: Sequence[PlatformHost],
    client: OpenbaoClient,
    current_endpoints: Sequence[OpenbaoEndpoint],
    *,
    new_ca_pem: str,
    shares: Sequence[str],
    old_tls_valid: bool,
) -> None:
    """Restart StatefulSet Pods in reverse ordinal order and unseal each member when live."""
    rolling_endpoints = list(current_endpoints)
    renewed_count = 0
    for ordinal in (2, 1, 0):
        pod_name = f"{OPENBAO_STATEFULSET}-{ordinal}"
        primary.kubectl("delete", "pod", pod_name, "-n", OPENBAO_NAMESPACE, "--wait=true", "--timeout=120s")
        refreshed = _discover_running_openbao_endpoints(primary, hosts, new_ca_pem)
        rolling_endpoints[ordinal] = refreshed[ordinal]
        renewed_count += 1
        client.health(rolling_endpoints[ordinal])
        if not shares:
            continue
        unsealed = client.unseal_member(rolling_endpoints[ordinal], shares)
        if unsealed["sealed"]:
            raise DeploymentInputError("restarted OpenBao member remained sealed during live listener renewal")
        if old_tls_valid or renewed_count == 3:
            _wait_for_active_leader(client, rolling_endpoints)


def _renew_cluster_listener_tls(
    primary: HostAccess,
    access: Mapping[str, HostAccess],
    hosts: Sequence[PlatformHost],
    options: OpenbaoRunOptions,
    bao_state: OpenbaoCustodyState,
    root_ca_pem: str,
) -> None:
    """Renew OpenBao's listener TLS Secret, even when the active listener certificate has already expired."""
    validate_public_ca_bundle(root_ca_pem)
    _, _, current_ca_pem, _ = _existing_listener_ca(options.state_root)
    client = OpenbaoClient(SshPodHttpsTransport(primary, host_access=access))
    current_endpoints = _discover_running_openbao_endpoints(primary, hosts, current_ca_pem)
    old_tls_valid, any_unsealed, initial_healths = _probe_current_listener_seal_state(
        primary,
        client,
        current_endpoints,
    )
    shares = _prepare_shares_for_listener_renewal(
        client,
        current_endpoints,
        initial_healths,
        old_tls_valid=old_tls_valid,
        any_unsealed=any_unsealed,
        share_files=options.unseal_share_files,
        bao_state=bao_state,
    )
    tls_bundle, ca_sha, not_after = issue_bootstrap_listener_bundle(
        options.state_root,
        dns_names=listener_dns_names(),
    )
    apply(primary, [listener_tls_secret(tls_bundle)])
    _roll_and_unseal_listener_members(
        primary,
        hosts,
        client,
        current_endpoints,
        new_ca_pem=tls_bundle[_CA_CERT_KEY],
        shares=shares,
        old_tls_valid=old_tls_valid,
    )
    bao_state.update("openbao-listener-renewed", listener_ca_sha256=ca_sha, listener_cert_not_after=not_after)


def _pod_has_ready_condition(status: Mapping[str, object]) -> bool:
    """Return True when a Pod status mapping reports `phase == Running` and `Ready == True`."""
    if status.get("phase") != "Running":
        return False
    conditions = status.get("conditions")
    if not isinstance(conditions, list):
        return False
    return any(isinstance(c, dict) and c.get("type") == "Ready" and c.get("status") == "True" for c in conditions)


def _pod_reports_kv_version(pod: object, annotation_key: str, expected_version: int) -> bool:
    """Return True when one Pod dict is Running, Ready, and annotated with `expected_version`."""
    if not isinstance(pod, dict):
        return False
    status = pod.get("status")
    metadata = pod.get("metadata")
    annotations = metadata.get("annotations") if isinstance(metadata, dict) else None
    return (
        isinstance(status, dict)
        and _pod_has_ready_condition(status)
        and isinstance(annotations, dict)
        and annotations.get(annotation_key) == str(expected_version)
    )


def _pods_adopted_kv_version(
    primary: HostAccess,
    *,
    namespace: str,
    pod_selector: str,
    duty: str,
    name: str,
    expected_version: int,
) -> bool:
    """Verify running, Ready consumer Pods explicitly report adoption of ``expected_version``."""
    if not pod_selector:
        return False
    payload = json.loads(primary.kubectl("get", "pods", "-n", namespace, "-l", pod_selector, "-o", "json").stdout)
    items = payload.get("items", [])
    annotation_key = f"bigrae.io/adopted-kv-{duty}-{name}"
    return bool(
        isinstance(items, list)
        and items
        and all(_pod_reports_kv_version(pod, annotation_key, expected_version) for pod in items)
    )


def _run_cli_kv_rotation(
    primary: HostAccess,
    client: OpenbaoClient,
    endpoints: Sequence[OpenbaoEndpoint],
    bao_state: OpenbaoCustodyState,
    config: RootConfig,
    settings: OnpremSettings,
    options: OpenbaoRunOptions,
) -> None:
    """Rotate a declared KV v2 secret and require verified consumer Pod adoption before retirement."""
    assert settings.openbao is not None
    if not options.secret_duty or not options.secret_name or options.secret_value_file is None:
        raise DeploymentInputError("rotate-secret requires --secret-duty, --secret-name, and --secret-value-file")
    declared_duties = {duty for role in settings.openbao.jwt_roles for duty in role.kv_read_duties}
    if options.secret_duty not in declared_duties:
        raise DeploymentInputError("rotate-secret duty is not declared by any workload JWT role")
    try:
        secret_payload = json.loads(
            read_private_bytes(options.secret_value_file, limit=32768).decode("utf-8"),
            object_pairs_hook=_unique_mapping,
        )
        if not isinstance(secret_payload, dict):
            raise ValueError
    except (OSError, ValueError):
        raise DeploymentInputError("rotate-secret value file must be a private JSON object") from None

    active = _wait_for_active_leader(client, endpoints)
    op_jwt = _mint_cluster_jwt(primary, OPENBAO_NAMESPACE, OPENBAO_FOUNDATION_ADMIN_SA, settings.openbao.jwt_audience)
    op_token, _, _ = client.login_jwt(active, role=FOUNDATION_OPERATOR_ROLE, jwt=op_jwt)
    reader_role = next(role for role in settings.openbao.jwt_roles if options.secret_duty in role.kv_read_duties)
    consumer_ns = options.consumer_namespace or reader_role.namespace

    def _verify_access_and_consumer_adoption(expected_version: int) -> bool:
        """Confirm the reader workload role can fetch `expected_version` and all consumer Pods report it."""
        wl_jwt = _mint_cluster_jwt(
            primary, reader_role.namespace, reader_role.service_account, settings.openbao.jwt_audience
        )
        wl_token, _, _ = client.login_jwt(active, role=reader_role.name, jwt=wl_jwt)
        _, observed_version = client.read_kv(
            active,
            wl_token,
            deployment_name=config.deployment.name,
            duty=options.secret_duty,
            name=options.secret_name,
        )
        if observed_version != expected_version:
            return False
        return _pods_adopted_kv_version(
            primary,
            namespace=consumer_ns,
            pod_selector=options.consumer_pod_selector,
            duty=options.secret_duty,
            name=options.secret_name,
            expected_version=expected_version,
        )

    rotate_kv_secret_with_overlap(
        endpoint=active,
        client=client,
        operator_token=op_token,
        bao_state=bao_state,
        deployment_name=config.deployment.name,
        duty=options.secret_duty,
        name=options.secret_name,
        new_secret_data={str(k): str(v) for k, v in secret_payload.items()},
        verify_consumer_adoption=_verify_access_and_consumer_adoption,
    )
