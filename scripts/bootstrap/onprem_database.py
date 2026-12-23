"""Dedicated P05 CloudNativePG PostgreSQL installation through deploy.py."""

from __future__ import annotations

import base64
import copy
import hashlib
import hmac
import json
import shlex
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path

from installation.loader import load_root_config
from installation.onprem_release import OnpremReleaseManifest
from installation.schema import RootConfig
from installation.settings_onprem import OnpremSettings

from bootstrap_core import get_repo_root
from gcp_inputs import DeploymentInputError, private_workdir
from gcp_process import ProcessRunner
from onprem_access import HostAccess, authenticated_access, reference_value
from onprem_artifacts import verified_manifest
from onprem_contract_custody import ContractCustody
from onprem_database_artifacts import (
    CNPG_CHART_ARCHIVE,
    DATABASE_CONFIGURATION_FILE,
    DATABASE_IMAGES_ARCHIVE,
    extract_cnpg_chart,
    load_database_configuration,
    stage_database_artifacts,
)
from onprem_database_duties import (
    build_duty_reconciliation_statements,
    build_privilege_verification_sql,
    compute_scram_sha256_verifier,
)
from onprem_database_manifests import (
    build_cnpg_cluster_manifest,
    build_database_secret_manifests,
    build_scheduled_backup_manifest,
)
from onprem_database_policy import (
    RGW_CONSUMER_LABEL,
    build_database_input_policy,
    build_database_network_policies,
    build_database_pod_policy,
)
from onprem_database_tls import (
    CNPG_OPERATOR_NAMESPACE,
    DATABASE_CLUSTER_NAME,
    DATABASE_NAMESPACE,
    verify_database_tls_material,
)
from onprem_state import (
    FoundationState,
    OpenbaoCustodyState,
    canonical_config_binding,
    foundation_state,
    read_private_bytes,
    write_private_bytes,
)
from onprem_storage_custody import StorageContractCustody, StorageCustody
from onprem_storage_tls import OBJECT_STORE_NAME, STORAGE_NAMESPACE
from onprem_types import JsonObject

DATABASE_CUSTODY_FILENAME = "database-custody.json"
_CURRENT_PRIMARY_JSONPATH = "jsonpath={.status.currentPrimary}"
_CUSTODY_SCHEMA = "bigrae.database-custody.v1"
_CUSTODY_KEYS = frozenset(
    {
        "schema",
        "installation_id",
        "cluster_name",
        "system_identifier",
        "server_cert_serial",
        "client_cert_serial",
        "backup_bucket",
        "contracts_sha256",
    }
)


@dataclass(frozen=True)
class DatabaseRunOptions:
    """Bounded CLI inputs for the dedicated P05 database command."""

    inputs: Path
    release: Path
    state_root: Path
    server_cert_ref: str
    server_key_ref: str
    client_cert_ref: str
    client_key_ref: str
    backup_credentials_ref: str
    workload_credentials_ref: str | None = None
    previous_release_digest: str | None = None


@dataclass
class DatabaseCustody:
    """Value-free database custody metadata stored privately under the foundation lock."""

    state: FoundationState
    path: Path
    value: JsonObject

    @classmethod
    def load(
        cls,
        state: FoundationState,
        *,
        backup_bucket: str,
        require_existing: bool = False,
    ) -> DatabaseCustody:
        """Load or initialize safe database custody bound to ``state.installation_id``."""
        path = state.path.parent / DATABASE_CUSTODY_FILENAME
        if path.exists() or path.is_symlink():
            try:
                raw = json.loads(read_private_bytes(path, limit=65536))
                if (
                    not isinstance(raw, dict)
                    or set(raw) != _CUSTODY_KEYS
                    or raw["schema"] != _CUSTODY_SCHEMA
                    or raw["installation_id"] != state.installation_id
                    or raw["cluster_name"] != DATABASE_CLUSTER_NAME
                ):
                    raise ValueError
            except (OSError, ValueError, TypeError):
                raise DeploymentInputError("database custody is unsafe, malformed, or foreign") from None
            return cls(state=state, path=path, value=raw)
        if require_existing or state.stage == "database-ready":
            raise DeploymentInputError("database custody is missing for an already-ready database installation")
        initial: JsonObject = {
            "schema": _CUSTODY_SCHEMA,
            "installation_id": state.installation_id,
            "cluster_name": DATABASE_CLUSTER_NAME,
            "system_identifier": None,
            "server_cert_serial": None,
            "client_cert_serial": None,
            "backup_bucket": backup_bucket,
            "contracts_sha256": None,
        }
        write_private_bytes(path, json.dumps(initial, sort_keys=True).encode("utf-8"))
        return cls(state=state, path=path, value=initial)

    def record_tls(self, *, server_serial: str, client_serial: str) -> None:
        """Persist verified certificate serials without storing private keys."""
        candidate = {
            **self.value,
            "server_cert_serial": server_serial,
            "client_cert_serial": client_serial,
        }
        write_private_bytes(self.path, json.dumps(candidate, sort_keys=True).encode("utf-8"))
        self.value = candidate

    def record_contracts(self, *, contracts_sha256: str) -> None:
        """Persist the rendered database policy and manifest digest."""
        candidate = {**self.value, "contracts_sha256": contracts_sha256}
        write_private_bytes(self.path, json.dumps(candidate, sort_keys=True).encode("utf-8"))
        self.value = candidate

    def verify_or_record_system_identifier(self, observed: str) -> None:
        """Persist the initial PostgreSQL system_identifier or refuse a mismatch on rerun."""
        if not observed.isdigit():
            raise DeploymentInputError("observed PostgreSQL system_identifier is invalid")
        existing = self.value["system_identifier"]
        if existing is not None and existing != observed:
            raise DeploymentInputError("observed PostgreSQL system_identifier does not match retained custody")
        if existing is None:
            candidate = {**self.value, "system_identifier": observed}
            write_private_bytes(self.path, json.dumps(candidate, sort_keys=True).encode("utf-8"))
            self.value = candidate


def _storage_custody_is_ready(storage: StorageCustody) -> bool:
    """Return True when retained P03 storage custody records a confirmed, ready cluster."""
    return bool(
        storage.value.get("fsid")
        and storage.value.get("disks_confirmed") is True
        and storage.value.get("storage_contracts_sha256")
        and storage.value.get("storage_ready") is True
    )


def _verify_storage_prerequisites(
    state: FoundationState,
    *,
    expected_hosts: set[str] | None,
    accepted_bindings: set[str] | frozenset[str] | None,
) -> StorageContractCustody:
    """Refuse database installation unless P03 storage contracts and OSD readiness are retained."""
    storage_contracts = StorageContractCustody(state, accepted_bindings=accepted_bindings)
    if storage_contracts.value.get("complete") is not True:
        raise DeploymentInputError("database installation requires completed P03 storage contracts")
    storage = StorageCustody(state)
    if not _storage_custody_is_ready(storage):
        raise DeploymentInputError("database installation requires completed P03 storage readiness custody")
    if expected_hosts is not None and not expected_hosts.issubset(storage.value.get("hosts", {})):
        raise DeploymentInputError("database installation requires retained P03 OSD records for every platform host")
    return storage_contracts


def _verify_database_prerequisites(
    state: FoundationState,
    *,
    expected_hosts: set[str] | None = None,
    accepted_bindings: set[str] | frozenset[str] | None = None,
) -> None:
    """Refuse database installation unless P02 foundation, P03 storage, and P04 OpenBao are ready."""
    contracts = ContractCustody(state)
    if contracts.value.get("complete") is not True:
        raise DeploymentInputError("database installation requires completed P02 foundation contracts")
    storage_contracts = _verify_storage_prerequisites(
        state,
        expected_hosts=expected_hosts,
        accepted_bindings=accepted_bindings,
    )
    openbao = OpenbaoCustodyState.load(state)
    if openbao.value.get("root_token_revoked") is not True or not openbao.value.get("active_issuer_serial"):
        raise DeploymentInputError("database installation requires an active P04 OpenBao PKI issuer and revoked root")
    # Preserve completed storage contract lineage across successive database release upgrades (R1->R2->R3).
    if storage_contracts.value.get("binding") != state.value["binding"]:
        storage_contracts.authorize_binding_transition(str(state.value["binding"]))


def _digest_json_document(value: JsonObject) -> str:
    """Return canonical SHA-256 digest of a JSON-serializable mapping."""
    return hashlib.sha256(json.dumps(value, sort_keys=True).encode("utf-8")).hexdigest()


def _release_predecessor_bindings(
    full_dump: JsonObject,
    digest: str,
    *,
    include_exact: bool,
) -> list[str]:
    """Compute authorized pre-database and pre-OpenBao bindings for one release manifest digest."""
    candidates: list[str] = []
    if include_exact:
        # Also authorize an upgrade transition from a completed database-ready installation.
        exact = copy.deepcopy(full_dump)
        exact["settings"]["release_manifest_digest"] = digest
        candidates.append(_digest_json_document(exact))
    for include_none in (True, False):
        candidate = copy.deepcopy(full_dump)
        candidate["settings"]["release_manifest_digest"] = digest
        if include_none:
            candidate["settings"]["database"] = None
        else:
            candidate["settings"].pop("database", None)
        candidates.append(_digest_json_document(candidate))
        # Also authorize the pre-OpenBao P03 storage contract binding across P03 -> P04 -> P05.
        for openbao_none in (True, False):
            p03_candidate = copy.deepcopy(candidate)
            if openbao_none:
                p03_candidate["settings"]["openbao"] = None
            else:
                p03_candidate["settings"].pop("openbao", None)
            candidates.append(_digest_json_document(p03_candidate))
    return candidates


def _authorized_predecessors(
    config: RootConfig, full_dump: JsonObject, previous_release_digest: str | None
) -> frozenset[str]:
    """Compute each earlier binding that this configuration can extend, for both release digests."""
    release_digests = [full_dump["settings"]["release_manifest_digest"]]
    if previous_release_digest is not None:
        release_digests.append(previous_release_digest)
    predecessors: list[str] = []
    for digest in release_digests:
        include_exact = previous_release_digest is not None and digest == previous_release_digest
        predecessors.extend(_release_predecessor_bindings(full_dump, digest, include_exact=include_exact))
    # A later OpenBao run records the canonical form of this same configuration.
    canonical = canonical_config_binding(config)
    if canonical != _digest_json_document(full_dump):
        predecessors.append(canonical)
    return frozenset(predecessors)


def _database_settings_and_bindings(
    inputs: Path,
    *,
    previous_release_digest: str | None = None,
) -> tuple[RootConfig, OnpremSettings, str, frozenset[str]]:
    """Load dedicated settings and compute current plus authorized pre-database predecessor bindings."""
    config = load_root_config(inputs / "bigrae.yaml")
    if config.backend != "onprem" or config.deployment.profile != "dedicated":
        raise DeploymentInputError("database installation requires the dedicated on-prem installation contract")
    settings = OnpremSettings.model_validate(config.settings)
    if settings.foundation is None or settings.storage is None or settings.openbao is None or settings.database is None:
        raise DeploymentInputError(
            "database installation requires explicit foundation, storage, openbao, and database settings"
        )
    full_dump = config.model_dump(mode="json")
    predecessors = _authorized_predecessors(config, full_dump, previous_release_digest)
    return config, settings, _digest_json_document(full_dump), predecessors


def _parse_backup_credentials(raw_json: str) -> tuple[str, str]:
    """Parse scoped RGW backup credentials JSON without logging values."""
    try:
        payload = json.loads(raw_json)
    except ValueError:
        raise DeploymentInputError("backup credentials reference must contain valid JSON") from None
    if (
        not isinstance(payload, dict)
        or set(payload) != {"access_key_id", "secret_access_key"}
        or not all(isinstance(payload[k], str) and len(payload[k]) >= 8 for k in payload)
    ):
        raise DeploymentInputError("backup credentials must define non-empty access_key_id and secret_access_key")
    return payload["access_key_id"], payload["secret_access_key"]


def _verified_database_release(
    release: Path,
    workdir: Path,
    settings: OnpremSettings,
) -> tuple[OnpremReleaseManifest, dict[str, Path], JsonObject, Path]:
    """Verify signed manifest, tooling revision, and all three staged database artifacts."""
    from gcp_deploy import GcpDeployError, check_tooling_revision

    manifest = verified_manifest(release, workdir, settings)
    try:
        check_tooling_revision(manifest.source_revision, repo_root=get_repo_root())
    except GcpDeployError:
        raise DeploymentInputError(
            "database installation requires unmodified tooling at the admitted release revision"
        ) from None
    if manifest.database is None:
        raise DeploymentInputError("database release requires complete database artifacts")
    staged = stage_database_artifacts(release, private_workdir(workdir / "database-release"), manifest)
    configuration = load_database_configuration(staged[DATABASE_CONFIGURATION_FILE])
    chart_dir = extract_cnpg_chart(
        staged[CNPG_CHART_ARCHIVE],
        private_workdir(workdir / "cnpg-chart"),
        manifest.database.cnpg_chart.version,
    )
    return manifest, staged, configuration, chart_dir


def _import_database_images(
    access: dict[str, HostAccess],
    settings: OnpremSettings,
    image_archive: Path,
    expected_digest: str,
    *,
    stage: str = "database",
) -> None:
    """Upload, digest-verify without symlinks, and import one stage's images on every platform host."""
    remote_archive = f"/var/lib/rancher/rke2/agent/images/{stage}-release.tar.zst"
    expected_hex = expected_digest.removeprefix("sha256:")
    verify_py = (
        "import hashlib, os, stat, sys; "
        "src, dst, exp = sys.argv[1], sys.argv[2], sys.argv[3]; "
        "fd = os.open(src, os.O_RDONLY | os.O_NOFOLLOW); "
        "st = os.fstat(fd); assert stat.S_ISREG(st.st_mode); "
        "f = os.fdopen(fd, 'rb'); data = f.read(); f.close(); "
        "assert hashlib.sha256(data).hexdigest() == exp; "
        "out = os.open(dst, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW, 0o600); "
        "of = os.fdopen(out, 'wb'); of.write(data); of.flush(); os.fsync(of.fileno()); of.close()"
    )
    for host in sorted(settings.inventory.platform_hosts, key=lambda item: item.name):
        target = access[host.name]
        stage_dir = target.runner.run(
            ["ssh", "-F", str(target.config), target.host, "umask 077 && mktemp -d"],
            sensitive=True,
            timeout=30,
        ).stdout.strip()
        staged_file = f"{stage_dir}/{stage}-images.tar.zst"
        try:
            target.runner.run(
                ["scp", "-F", str(target.config), str(image_archive), f"{target.host}:{staged_file}"],
                sensitive=True,
                timeout=900,
            )
            target.run(["python3", "-c", verify_py, staged_file, remote_archive, expected_hex])
        finally:
            target.run(["rm", "-rf", "--", stage_dir], check=False)
        target.run(
            [
                "sh",
                "-c",
                f"zstd -dc {shlex.quote(remote_archive)} | /var/lib/rancher/rke2/bin/ctr "
                "--address /run/k3s/containerd/containerd.sock -n k8s.io images import -",
            ]
        )


def render_database_bundle(
    settings: OnpremSettings,
    *,
    operator_image: str,
    postgres_image: str,
) -> list[JsonObject]:
    """Render ordered namespaces (with RGW consumer label), policies, Cluster, and ScheduledBackup."""
    if settings.database is None or settings.storage is None:
        raise DeploymentInputError("database and storage settings are required to render the database bundle")
    rgw_endpoint = "https://rook-ceph-rgw-dedicated-store.rook-ceph.svc.cluster.local:8443"
    namespaces: list[JsonObject] = [
        {
            "apiVersion": "v1",
            "kind": "Namespace",
            "metadata": {
                "name": CNPG_OPERATOR_NAMESPACE,
                "labels": {
                    "pod-security.kubernetes.io/enforce": "restricted",
                    "pod-security.kubernetes.io/audit": "restricted",
                    "pod-security.kubernetes.io/warn": "restricted",
                },
            },
        },
        {
            "apiVersion": "v1",
            "kind": "Namespace",
            "metadata": {
                "name": DATABASE_NAMESPACE,
                "labels": {
                    "pod-security.kubernetes.io/enforce": "restricted",
                    "pod-security.kubernetes.io/audit": "restricted",
                    "pod-security.kubernetes.io/warn": "restricted",
                    RGW_CONSUMER_LABEL: "true",
                },
            },
        },
    ]
    return [
        *namespaces,
        *build_database_input_policy(settings.database, postgres_image=postgres_image),
        *build_database_pod_policy(allowed_images=(operator_image, postgres_image), operator_image=operator_image),
        *build_database_network_policies(),
        build_cnpg_cluster_manifest(
            settings,
            postgres_image=postgres_image,
            rgw_endpoint_url=rgw_endpoint,
        ),
        build_scheduled_backup_manifest(settings),
    ]


def _apply_json_manifests(primary: HostAccess, objects: list[JsonObject]) -> str:
    """Apply ordered JSON manifests via HostAccess.kubectl server-side stdin without secrets in argv."""
    payload = json.dumps({"apiVersion": "v1", "kind": "List", "items": objects}, sort_keys=True)
    digest = hashlib.sha256(payload.encode("utf-8")).hexdigest()
    primary.kubectl("apply", "--server-side", "-f", "-", input_text=payload)
    return digest


def _verify_backup_credentials_match_p03(
    primary: HostAccess,
    *,
    access_key: str,
    secret_key: str,
) -> None:
    """Confirm supplied backup credentials match the P03 protected database-backups RGW user Secret."""
    secret_name = f"rook-ceph-object-user-{OBJECT_STORE_NAME}-dedicated-bucket-database-backups"
    result = primary.kubectl("get", "secret", secret_name, "-n", STORAGE_NAMESPACE, "-o", "json")
    try:
        payload = json.loads(result.stdout)
        data = payload["data"]
        expected_ak = base64.b64decode(data["AccessKey"]).decode("utf-8")
        expected_sk = base64.b64decode(data["SecretKey"]).decode("utf-8")
    except (ValueError, KeyError, TypeError):
        raise DeploymentInputError("P03 protected database-backups RGW credential Secret is unavailable") from None
    if not (hmac.compare_digest(access_key, expected_ak) and hmac.compare_digest(secret_key, expected_sk)):
        raise DeploymentInputError("backup credentials do not match the protected P03 database-backups principal")


def _verify_provisioned_secrets(primary: HostAccess, expected_secrets: list[JsonObject]) -> None:
    """Confirm every named Secret exists with the expected type, keys, and provisioned content."""
    for expected in expected_secrets:
        metadata = expected["metadata"]
        name = str(metadata["name"])
        result = primary.kubectl("get", "secret", name, "-n", DATABASE_NAMESPACE, "-o", "json")
        try:
            actual = json.loads(result.stdout)
        except ValueError:
            raise DeploymentInputError("required database Secret readback was not valid JSON") from None
        if (
            not isinstance(actual, dict)
            or actual.get("metadata", {}).get("name") != name
            or actual.get("metadata", {}).get("namespace") != DATABASE_NAMESPACE
            or actual.get("type") != expected["type"]
            or actual.get("data") != expected["data"]
        ):
            raise DeploymentInputError("required database Secret content did not match provisioned material")


def _validate_rendered_cnpg_deployment(rendered_yaml: str, *, operator_image: str) -> None:
    """Validate that the rendered CloudNativePG chart contains the expected Deployment contract."""
    import yaml

    docs = [doc for doc in yaml.safe_load_all(rendered_yaml) if isinstance(doc, dict)]
    deployments = [
        doc
        for doc in docs
        if doc.get("kind") == "Deployment"
        and doc.get("metadata", {}).get("name") == "cloudnative-pg-controller-manager"
        and doc.get("metadata", {}).get("namespace") == CNPG_OPERATOR_NAMESPACE
    ]
    if len(deployments) != 1:
        raise DeploymentInputError("rendered CloudNativePG chart must contain one controller Deployment")
    pod_spec = deployments[0].get("spec", {}).get("template", {}).get("spec", {})
    if pod_spec.get("serviceAccountName") != "cnpg-manager":
        raise DeploymentInputError("rendered CloudNativePG controller must use serviceAccountName cnpg-manager")
    containers = pod_spec.get("containers", [])
    if not containers or any(c.get("image") != operator_image for c in containers):
        raise DeploymentInputError("rendered CloudNativePG controller image does not match the verified release pin")


def _is_cnpg_controller_deployment(doc: JsonObject) -> bool:
    """Return True when ``doc`` is the CloudNativePG controller Deployment."""
    metadata = doc.get("metadata")
    return (
        doc.get("kind") == "Deployment"
        and isinstance(metadata, dict)
        and metadata.get("name") == "cloudnative-pg-controller-manager"
        and metadata.get("namespace") == CNPG_OPERATOR_NAMESPACE
    )


def _pin_container_operator_image(container: object, operator_image: str) -> None:
    """Rewrite a controller container image and OPERATOR_IMAGE_NAME env var to the pinned digest."""
    if not isinstance(container, dict):
        return
    container["image"] = operator_image
    for env in container.get("env", []):
        if isinstance(env, dict) and env.get("name") == "OPERATOR_IMAGE_NAME":
            env["value"] = operator_image


def _pin_rendered_cnpg_operator_images(rendered_yaml: str, *, operator_image: str) -> str:
    """Rewrite rendered CNPG Deployment image and OPERATOR_IMAGE_NAME to the exact digest reference."""
    import yaml

    docs = [doc for doc in yaml.safe_load_all(rendered_yaml) if isinstance(doc, dict)]
    for doc in docs:
        if not _is_cnpg_controller_deployment(doc):
            continue
        pod_spec = doc.get("spec", {}).get("template", {}).get("spec", {})
        for container in pod_spec.get("containers", []):
            _pin_container_operator_image(container, operator_image)
    return yaml.safe_dump_all(docs, sort_keys=False)


def _install_cnpg_operator(
    primary: HostAccess,
    chart_dir: Path,
    *,
    operator_image: str,
    operator_values: JsonObject,
    workdir: Path,
    runner: ProcessRunner,
) -> None:
    """Render, pin digest, validate, and apply the verified CloudNativePG operator chart."""
    values_file = workdir / "cnpg-values.json"
    write_private_bytes(values_file, json.dumps(operator_values, sort_keys=True).encode("utf-8"))
    rendered = runner.run(
        [
            "helm",
            "template",
            "cloudnative-pg",
            str(chart_dir),
            "--namespace",
            CNPG_OPERATOR_NAMESPACE,
            "-f",
            str(values_file),
        ],
        timeout=120,
    ).stdout
    pinned = _pin_rendered_cnpg_operator_images(rendered, operator_image=operator_image)
    _validate_rendered_cnpg_deployment(pinned, operator_image=operator_image)
    primary.kubectl("apply", "--server-side", "-f", "-", input_text=pinned)
    primary.kubectl(
        "rollout",
        "status",
        "deployment/cloudnative-pg-controller-manager",
        "-n",
        CNPG_OPERATOR_NAMESPACE,
        "--timeout=300s",
    )


def _read_cluster_system_identifier(primary: HostAccess, primary_pod: str) -> str:
    """Read PostgreSQL system_identifier from the specified primary pod."""
    return primary.kubectl(
        "exec",
        "-n",
        DATABASE_NAMESPACE,
        primary_pod,
        "--",
        "psql",
        "-U",
        "postgres",
        "-tAc",
        "SELECT system_identifier FROM pg_control_system();",
    ).stdout.strip()


def _read_current_primary_pod(primary: HostAccess) -> str:
    """Query the CloudNativePG cluster status for its current primary pod name."""
    return primary.kubectl(
        "get",
        "cluster",
        DATABASE_CLUSTER_NAME,
        "-n",
        DATABASE_NAMESPACE,
        "-o",
        _CURRENT_PRIMARY_JSONPATH,
    ).stdout.strip()


def _cluster_status_ready_primary(raw_json: str) -> str | None:
    """Return the current primary pod name when status reports 3/3 Ready and backup health."""
    cluster = json.loads(raw_json)
    status = cluster.get("status") if isinstance(cluster, dict) else None
    if not isinstance(status, dict) or status.get("readyInstances") != 3:
        return None
    conditions = {c.get("type"): c.get("status") for c in status.get("conditions", []) if isinstance(c, dict)}
    ready = all(
        (
            conditions.get("Ready") == "True",
            conditions.get("ContinuousArchiving") == "True",
            bool(status.get("lastSuccessfulBackup")),
        )
    )
    if not ready:
        return None
    primary_pod = str(status.get("currentPrimary", ""))
    if not primary_pod:
        raise DeploymentInputError("CloudNativePG cluster reported Ready without currentPrimary")
    return primary_pod


def _wait_for_cluster_and_read_identity(primary: HostAccess, *, timeout_seconds: int = 600) -> str:
    """Wait for 3/3 ready instances, backup readiness, and return PostgreSQL system_identifier."""
    deadline = time.monotonic() + timeout_seconds
    while True:
        raw = primary.kubectl("get", "cluster", DATABASE_CLUSTER_NAME, "-n", DATABASE_NAMESPACE, "-o", "json").stdout
        primary_pod = _cluster_status_ready_primary(raw)
        if primary_pod is not None:
            return _read_cluster_system_identifier(primary, primary_pod)
        if time.monotonic() >= deadline:
            raise DeploymentInputError("CloudNativePG cluster did not reach 3/3 Ready with completed base backup")
        time.sleep(10)


def _parse_workload_credentials(raw_json: str, settings: OnpremSettings) -> dict[str, str]:
    """Parse scoped workload database passwords JSON and derive SCRAM-SHA-256 verifiers."""
    if settings.database is None:
        raise DeploymentInputError("database settings are required for workload credentials")
    try:
        payload = json.loads(raw_json)
    except ValueError:
        raise DeploymentInputError("workload credentials reference must contain valid JSON") from None
    expected_logins = {binding.login for binding in settings.database.workload_bindings}
    if not isinstance(payload, dict) or set(payload) != expected_logins:
        raise DeploymentInputError("workload credentials must provide exactly one entry per declared login")
    verifiers: dict[str, str] = {}
    for login, password in payload.items():
        if not isinstance(password, str) or len(password) < 16:
            raise DeploymentInputError("workload database passwords must be strings of at least 16 characters")
        verifiers[login] = compute_scram_sha256_verifier(password)
    return verifiers


def _reconcile_duties_on_primary(
    primary: HostAccess,
    settings: OnpremSettings,
    *,
    scram_verifiers: dict[str, str] | None = None,
) -> None:
    """Execute idempotent six-category duty reconciliation over stdin on the converged primary pod."""
    if settings.database is None:
        raise DeploymentInputError("database settings are required for duty reconciliation")
    statements = build_duty_reconciliation_statements(settings.database, scram_verifiers=scram_verifiers)
    script = "\n".join(statements) + "\n"
    raw = _read_current_primary_pod(primary)
    if not raw:
        raise DeploymentInputError("cannot reconcile database duties without a currentPrimary pod")
    primary.kubectl(
        "exec",
        "-i",
        "-n",
        DATABASE_NAMESPACE,
        raw,
        "--",
        "psql",
        "-v",
        "ON_ERROR_STOP=1",
        "-U",
        "postgres",
        input_text=script,
    )


def _verify_duties_on_primary(primary: HostAccess, settings: OnpremSettings) -> None:
    """Verify effective PostgreSQL privileges across all workload logins and sibling databases."""
    if settings.database is None:
        raise DeploymentInputError("database settings are required for privilege verification")
    script = build_privilege_verification_sql(settings.database)
    raw = _read_current_primary_pod(primary)
    if not raw:
        raise DeploymentInputError("cannot verify database privileges without a currentPrimary pod")
    output = primary.kubectl(
        "exec",
        "-i",
        "-n",
        DATABASE_NAMESPACE,
        raw,
        "--",
        "psql",
        "-q",
        "-v",
        "ON_ERROR_STOP=1",
        "-U",
        "postgres",
        "-tA",
        input_text=script,
    ).stdout.strip()
    if output:
        raise DeploymentInputError("database privilege verification reported effective-authority violations")


@dataclass(frozen=True)
class _DatabaseInputs:
    """Verified TLS material and scoped credentials loaded before state locking."""

    ca_pem: str
    server_cert_pem: str
    server_key_pem: str
    client_cert_pem: str
    client_key_pem: str
    backup_access_key: str
    backup_secret_key: str
    scram_verifiers: dict[str, str] | None
    server_serial: str
    client_serial: str


def _load_database_inputs(options: DatabaseRunOptions, settings: OnpremSettings) -> _DatabaseInputs:
    """Load, parse, and cryptographically verify TLS material and credential references."""
    ca_pem = reference_value(settings.ca_bundle_ref, options.inputs)
    server_cert_pem = reference_value(options.server_cert_ref, options.inputs)
    server_key_pem = reference_value(options.server_key_ref, options.inputs)
    client_cert_pem = reference_value(options.client_cert_ref, options.inputs)
    client_key_pem = reference_value(options.client_key_ref, options.inputs)
    backup_access_key, backup_secret_key = _parse_backup_credentials(
        reference_value(options.backup_credentials_ref, options.inputs)
    )
    scram_verifiers: dict[str, str] | None = None
    if options.workload_credentials_ref is not None:
        scram_verifiers = _parse_workload_credentials(
            reference_value(options.workload_credentials_ref, options.inputs),
            settings,
        )
    server_serial, client_serial = verify_database_tls_material(
        ca_pem=ca_pem,
        server_cert_pem=server_cert_pem,
        server_key_pem=server_key_pem,
        client_cert_pem=client_cert_pem,
        client_key_pem=client_key_pem,
    )
    return _DatabaseInputs(
        ca_pem=ca_pem,
        server_cert_pem=server_cert_pem,
        server_key_pem=server_key_pem,
        client_cert_pem=client_cert_pem,
        client_key_pem=client_key_pem,
        backup_access_key=backup_access_key,
        backup_secret_key=backup_secret_key,
        scram_verifiers=scram_verifiers,
        server_serial=server_serial,
        client_serial=client_serial,
    )


def _check_existing_system_identifier(primary: HostAccess, custody: DatabaseCustody) -> None:
    """On reruns, verify retained PostgreSQL system_identifier before any remote mutation."""
    if custody.value["system_identifier"] is None:
        return
    current_primary = _read_current_primary_pod(primary)
    if not current_primary:
        raise DeploymentInputError("retained database cluster has no currentPrimary pod for identity check")
    observed_id = _read_cluster_system_identifier(primary, current_primary)
    custody.verify_or_record_system_identifier(observed_id)


@dataclass(frozen=True)
class _DatabaseReleaseBundle:
    """Verified signed release manifest, staged artifacts, config, and extracted CNPG chart."""

    manifest: OnpremReleaseManifest
    staged: dict[str, Path]
    configuration: JsonObject
    chart_dir: Path


@dataclass(frozen=True)
class _DatabaseDeployTarget:
    """Remote access handles and runtime settings for a database deployment."""

    primary: HostAccess
    access: dict[str, HostAccess]
    settings: OnpremSettings
    workdir: Path
    runner: ProcessRunner


def _deploy_and_verify_database(
    target: _DatabaseDeployTarget,
    release: _DatabaseReleaseBundle,
    inputs: _DatabaseInputs,
    custody: DatabaseCustody,
) -> None:
    """Import images, apply policies/operator/secrets/cluster, and verify duties on the primary."""
    images = release.configuration["images"]
    operator_image = str(images["cnpg_operator"])
    postgres_image = str(images["postgres"])
    operator_values = release.configuration["operator_values"]

    _verify_backup_credentials_match_p03(
        target.primary,
        access_key=inputs.backup_access_key,
        secret_key=inputs.backup_secret_key,
    )
    custody.record_tls(server_serial=inputs.server_serial, client_serial=inputs.client_serial)
    if release.manifest.database is None:
        raise DeploymentInputError("database release requires complete database artifacts")
    _import_database_images(
        target.access,
        target.settings,
        release.staged[DATABASE_IMAGES_ARCHIVE],
        release.manifest.database.database_images.digest,
    )

    bundle = render_database_bundle(target.settings, operator_image=operator_image, postgres_image=postgres_image)
    # Apply namespaces, admission policies, and default-deny network policies BEFORE starting the operator.
    _apply_json_manifests(target.primary, bundle[:-2])
    _install_cnpg_operator(
        target.primary,
        release.chart_dir,
        operator_image=operator_image,
        operator_values=operator_values,
        workdir=target.workdir,
        runner=target.runner,
    )
    secrets = build_database_secret_manifests(
        ca_pem=inputs.ca_pem,
        server_cert_pem=inputs.server_cert_pem,
        server_key_pem=inputs.server_key_pem,
        client_cert_pem=inputs.client_cert_pem,
        client_key_pem=inputs.client_key_pem,
        backup_access_key=inputs.backup_access_key,
        backup_secret_key=inputs.backup_secret_key,
    )
    _apply_json_manifests(target.primary, secrets)
    _verify_provisioned_secrets(target.primary, secrets)
    contracts_sha = _apply_json_manifests(target.primary, bundle)
    custody.record_contracts(contracts_sha256=contracts_sha)

    system_id = _wait_for_cluster_and_read_identity(target.primary)
    custody.verify_or_record_system_identifier(system_id)
    _reconcile_duties_on_primary(target.primary, target.settings, scram_verifiers=inputs.scram_verifiers)
    _verify_duties_on_primary(target.primary, target.settings)


def run_database(options: DatabaseRunOptions, *, runner: ProcessRunner | None = None) -> None:
    """Install, reconcile, and verify CloudNativePG PostgreSQL services on an admitted cluster."""
    runner = runner or ProcessRunner()
    config, settings, binding, predecessor_binding = _database_settings_and_bindings(
        options.inputs, previous_release_digest=options.previous_release_digest
    )
    if settings.database is None:
        raise DeploymentInputError("database installation requires settings.database")
    loaded = _load_database_inputs(options, settings)

    with (
        foundation_state(options.state_root, binding=binding, predecessor_binding=predecessor_binding) as state,
        tempfile.TemporaryDirectory(dir=options.state_root) as temporary,
    ):
        _verify_database_prerequisites(
            state,
            expected_hosts={h.name for h in settings.inventory.platform_hosts},
            accepted_bindings={binding, *predecessor_binding},
        )
        workdir = private_workdir(Path(temporary))
        manifest, staged, configuration, chart_dir = _verified_database_release(options.release, workdir, settings)
        custody = DatabaseCustody.load(
            state,
            backup_bucket=settings.database.backup_bucket,
            require_existing=(options.previous_release_digest is not None),
        )
        if custody.value["system_identifier"] is None and loaded.scram_verifiers is None:
            raise DeploymentInputError(
                "initial database installation requires --workload-credentials-ref for SCRAM-SHA-256 logins"
            )

        access = authenticated_access(settings, options.inputs, workdir, config.secrets["operator_ssh_key"], runner)
        primary = access[min(settings.inventory.platform_hosts, key=lambda h: h.name).name]
        _check_existing_system_identifier(primary, custody)
        target = _DatabaseDeployTarget(
            primary=primary,
            access=access,
            settings=settings,
            workdir=workdir,
            runner=runner,
        )
        release = _DatabaseReleaseBundle(
            manifest=manifest,
            staged=staged,
            configuration=configuration,
            chart_dir=chart_dir,
        )
        _deploy_and_verify_database(target, release, loaded, custody)
        state.checkpoint("database-ready")
