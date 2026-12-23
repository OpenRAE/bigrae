"""Dedicated P07 Keycloak installation, readiness, and client rotation through deploy.py."""

from __future__ import annotations

import copy
import json
import secrets
import tempfile
import time
import uuid
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from pathlib import Path

from installation.loader import load_root_config
from installation.schema import RootConfig
from installation.settings_onprem import (
    KEYCLOAK_APPLICATION_DUTY,
    KEYCLOAK_NAMESPACE,
    KEYCLOAK_SERVICE_DUTY_PREFIX,
    OnpremSettings,
)

from bootstrap_core import get_repo_root
from gcp_inputs import DeploymentInputError, private_workdir
from gcp_process import ProcessRunner
from onprem_access import HostAccess, authenticated_access, reference_value
from onprem_artifacts import copy_verified, verified_manifest
from onprem_database import (
    DatabaseCustody,
    _check_existing_system_identifier,
    _digest_json_document,
    _import_database_images,
    _verify_database_prerequisites,
    _verify_duties_on_primary,
)
from onprem_database_tls import verify_server_tls_material
from onprem_keycloak_client import (
    BROWSER_DUTY,
    SERVICE_DUTY_PREFIX,
    STATUS_DUTY,
    TEMPORARY_CLIENT_PREFIX,
    ClientRecord,
    KeycloakAdmin,
    KeycloakEndpoint,
    KeycloakTransport,
    RealmPlan,
    credential_accepted,
    realm_document,
    realm_plan,
    verify_discovery,
)
from onprem_keycloak_kube import (
    HTTPS_PORT,
    MIGRATION_SECRET,
    OWNER_LABEL,
    SERVER_NAME,
    DeploymentLease,
    migration_job,
    migration_secret,
    network_policies,
    owned_namespace,
    pod_policy,
    server_objects,
    server_secrets,
    service_accounts,
)
from onprem_kube import apply, verify_foundation_workloads
from onprem_openbao import (
    _discover_running_openbao_endpoints,
    _existing_listener_ca,
    _mint_cluster_jwt,
    _wait_for_active_leader,
)
from onprem_openbao_client import FOUNDATION_OPERATOR_ROLE, OpenbaoClient, OpenbaoEndpoint, SshPodHttpsTransport
from onprem_openbao_kube import OPENBAO_FOUNDATION_ADMIN_SA, OPENBAO_NAMESPACE
from onprem_policy import release_image
from onprem_state import (
    FoundationState,
    canonical_binding_dump,
    canonical_document_binding,
    foundation_state,
    read_private_bytes,
    write_private_bytes,
)
from onprem_types import JsonObject

IDENTITY_IMAGES_ARCHIVE = "keycloak-images.tar.zst"
CUSTODY_FILENAME = "identity-custody.json"
BOOTSTRAP_FACTS_FILENAME = "identity-bootstrap-facts.json"
SERVICE_CLIENTS_FILENAME = "identity-service-clients.json"
_CUSTODY_SCHEMA = "bigrae.identity-custody.v1"
_CUSTODY_KEYS = frozenset(
    {
        "schema",
        "installation_id",
        "system_identifier",
        "issuer",
        "identifiers",
        "realm_created",
        "server_cert_serial",
        "image",
        "clients",
    }
)
_USERS = ("realm_administrator", "application_administrator")
# The verifier permits 10 seconds of clock difference; this margin also covers the installer's own clock.
_PROOF_MARGIN_SECONDS = 30
_CLIENT_KEYS = frozenset({"client_id", "uuid", "subject", "kv_version"})
_NEXT_KEYS = _CLIENT_KEYS | {"published_at", "baseline", "closing"}


@dataclass(frozen=True)
class IdentityRunOptions:
    """Bounded CLI inputs for the dedicated P07 identity command."""

    inputs: Path
    release: Path
    state_root: Path
    server_cert_ref: str
    server_key_ref: str
    database_credentials_ref: str
    initial_passwords_ref: str | None = None
    mode: str = "install"
    client: str = ""
    previous_release_digest: str | None = None


def _binding_forms(document: JsonObject) -> set[str]:
    """Return each retained binding form that earlier stages and releases record for one configuration."""
    return {
        _digest_json_document(document),
        _digest_json_document(canonical_binding_dump(document)),
        canonical_document_binding(document),
    }


def _identity_settings_and_bindings(
    inputs: Path, *, previous_release_digest: str | None = None
) -> tuple[RootConfig, OnpremSettings, str, frozenset[str]]:
    """Load the settings and admit only the same configuration without its identity section."""
    config = load_root_config(inputs / "bigrae.yaml")
    if config.backend != "onprem" or config.deployment.profile != "dedicated":
        raise DeploymentInputError("identity installation requires the dedicated on-prem installation contract")
    settings = OnpremSettings.model_validate(config.settings)
    if settings.identity is None:
        raise DeploymentInputError("identity installation requires explicit identity settings")
    current = config.model_dump(mode="json")
    binding = _digest_json_document(current)
    documents = [current]
    if previous_release_digest is not None:
        previous = copy.deepcopy(current)
        previous["settings"]["release_manifest_digest"] = previous_release_digest
        documents.append(previous)
    predecessors: set[str] = set()
    for document in documents:
        without_identity = copy.deepcopy(document)
        without_identity["settings"].pop("identity")
        predecessors |= _binding_forms(document) | _binding_forms(without_identity)
    return config, settings, binding, frozenset(predecessors - {binding})


def _new_client(duty: str, generation: int) -> JsonObject:
    """Select one client identity before its creation."""
    return {"client_id": f"bigrae-{duty}-{generation}", "uuid": str(uuid.uuid4()), "subject": None, "kv_version": None}


def _generation(value: JsonObject) -> int:
    """Return the rotation generation in one retained client name."""
    return int(value["client_id"].rsplit("-", 1)[1])


def _record(value: JsonObject) -> ClientRecord:
    """Return the client identity in one retained entry."""
    return ClientRecord(value["client_id"], value["uuid"])


def _valid_client_entry(item: JsonObject) -> bool:
    """Require the closed form of one active client and its optional successor."""
    return (
        set(item) == {"active", "next"}
        and set(item["active"]) == _CLIENT_KEYS
        and (item["next"] is None or set(item["next"]) == _NEXT_KEYS)
    )


def _valid_identifiers(identifiers: JsonObject) -> bool:
    """Require one canonical identifier for the realm and for each native user."""
    return set(identifiers) == {"realm", *_USERS} and all(str(uuid.UUID(item)) == item for item in identifiers.values())


def _valid_custody(value: object, state: FoundationState, issuer: str, duties: set[str]) -> bool:
    """Require the closed value-free document, its owner, issuer, and exact client duties."""
    if not isinstance(value, dict) or set(value) != _CUSTODY_KEYS or value["schema"] != _CUSTODY_SCHEMA:
        return False
    clients = value["clients"]
    return (
        value["installation_id"] == state.installation_id
        and value["issuer"] == issuer
        and type(value["realm_created"]) is bool
        and _valid_identifiers(value["identifiers"])
        and set(clients) == duties
        and all(_valid_client_entry(item) for item in clients.values())
    )


@dataclass
class IdentityCustody:
    """Value-free identity custody; every identifier is durable before its remote object."""

    state: FoundationState
    path: Path
    value: JsonObject

    @classmethod
    def load(cls, state: FoundationState, *, issuer: str, duties: set[str], system_identifier: str) -> IdentityCustody:
        """Load exact custody, or select identifiers for an installation that has none."""
        path = state.path.parent / CUSTODY_FILENAME
        if path.exists() or path.is_symlink():
            try:
                value = json.loads(read_private_bytes(path, limit=131072))
                if not _valid_custody(value, state, issuer, duties):
                    raise ValueError
            except (OSError, ValueError, TypeError, AttributeError, KeyError):
                raise DeploymentInputError("identity custody is unsafe, malformed, or foreign") from None
            if value["system_identifier"] != system_identifier:
                raise DeploymentInputError("identity custody belongs to another database")
            return cls(state, path, value)
        if state.stage == "identity-ready":
            raise DeploymentInputError("identity custody is missing for an installed identity service")
        custody = cls(
            state,
            path,
            {
                "schema": _CUSTODY_SCHEMA,
                "installation_id": state.installation_id,
                "system_identifier": system_identifier,
                "issuer": issuer,
                "identifiers": {name: str(uuid.uuid4()) for name in ("realm", *_USERS)},
                "realm_created": False,
                "server_cert_serial": None,
                "image": None,
                "clients": {duty: {"active": _new_client(duty, 1), "next": None} for duty in sorted(duties)},
            },
        )
        custody.save("identity-intent")
        return custody

    def save(self, stage: str) -> None:
        """Commit custody first and then advance the journal generation."""
        write_private_bytes(self.path, json.dumps(self.value, sort_keys=True).encode())
        self.state.checkpoint(stage)

    def records(self, slot: str) -> dict[str, ClientRecord]:
        """Return the client identities in one rotation slot."""
        return {duty: _record(item[slot]) for duty, item in self.value["clients"].items() if item[slot] is not None}


def identity_duties(settings: OnpremSettings) -> set[str]:
    """Return the browser, status, and declared service client duties."""
    if settings.identity is None:
        raise DeploymentInputError("identity installation requires explicit identity settings")
    return {BROWSER_DUTY, STATUS_DUTY, *(SERVICE_DUTY_PREFIX + name for name in settings.identity.service_clients)}


def secret_location(duty: str) -> tuple[str, str]:
    """Return the OpenBao duty and name whose only reader is this client's consumer."""
    if duty in (BROWSER_DUTY, STATUS_DUTY):
        return KEYCLOAK_APPLICATION_DUTY, duty
    return KEYCLOAK_SERVICE_DUTY_PREFIX + duty.removeprefix(SERVICE_DUTY_PREFIX), "client"


@dataclass(frozen=True)
class SecretStore:
    """Bounded KV access with the short-lived foundation operator role."""

    client: OpenbaoClient
    endpoint: OpenbaoEndpoint
    token: str
    deployment_name: str

    def _target(self, duty: str) -> dict[str, str]:
        kv_duty, name = secret_location(duty)
        return {"deployment_name": self.deployment_name, "duty": kv_duty, "name": name}

    def publish(self, duty: str, data: Mapping[str, str], *, expected_version: int) -> int:
        """Write once above the expected version, and resume only an identical lost write."""
        target = self._target(duty)
        current = self.client.current_kv_version(self.endpoint, self.token, **target)
        if current > expected_version:
            existing, version = self.client.read_kv(self.endpoint, self.token, **target)
            if existing != dict(data):
                raise DeploymentInputError("OpenBao holds a foreign identity credential version")
            return version
        return self.client.write_kv_cas(self.endpoint, self.token, **target, secret_data=data, cas=current)

    def read(self, duty: str, version: int) -> dict[str, str]:
        """Return the complete retained credential of one exact version."""
        data, observed = self.client.read_kv(self.endpoint, self.token, **self._target(duty), version=version)
        if observed != version:
            raise DeploymentInputError("a retained identity credential version is missing or changed")
        return dict(data)

    def destroy(self, duty: str, version: int) -> None:
        """Destroy one retired version."""
        self.client.destroy_kv_versions(self.endpoint, self.token, **self._target(duty), versions=[version])


@dataclass
class IdentityRun:
    """The live realm, custody, and secret store of one exclusive installer run."""

    admin: KeycloakAdmin
    plan: RealmPlan
    custody: IdentityCustody
    open_store: Callable[[], SecretStore]
    lease: DeploymentLease
    overlap_seconds: int
    sleep: Callable[[float], None] = time.sleep
    store: SecretStore = field(init=False)

    def __post_init__(self) -> None:
        """Open the first secret store session."""
        self.store = self.open_store()

    @property
    def transport(self) -> KeycloakTransport:
        """Return the verified private transport."""
        return self.admin.transport

    def _live_credential(self, record: ClientRecord, duty: str) -> tuple[dict[str, str], str | None]:
        """Read the complete credential of one live client without a login."""
        plan = self.plan
        if self.admin.client(record) is None:
            raise DeploymentInputError("a published Keycloak client is missing")
        data = {
            "issuer": plan.issuer,
            "client_id": record.client_id,
            "client_secret": self.admin.client_secret(record),
        }
        subject = None if duty == BROWSER_DUTY else self.admin.service_subject(record)
        if subject is not None:
            data["subject"] = subject
        if duty.startswith(SERVICE_DUTY_PREFIX):
            data["audience"] = plan.service_audience
        return data, subject

    def _credential(self, record: ClientRecord, duty: str) -> tuple[dict[str, str], str | None]:
        """Read one live credential and prove that Keycloak accepts it."""
        data, subject = self._live_credential(record, duty)
        if not credential_accepted(self.transport, self.plan, duty, record.client_id, data["client_secret"]):
            raise DeploymentInputError("Keycloak refused a published client credential")
        return data, subject

    def _verify_published(self, duty: str, entry: JsonObject) -> None:
        """Require one published generation to be equal in custody, Keycloak, and OpenBao.

        A login by this command would count as consumer use, so this check compares values only.
        """
        data, subject = self._live_credential(_record(entry), duty)
        if subject != entry["subject"] or self.store.read(duty, entry["kv_version"]) != data:
            raise DeploymentInputError("a retained client credential differs from Keycloak")

    def install_realm(self, passwords: Mapping[str, str] | None) -> None:
        """Create the realm once from retained identifiers and refuse a missing retained realm."""
        document = None
        if not self.custody.value["realm_created"]:
            if passwords is None:
                raise DeploymentInputError("initial identity installation requires --initial-passwords-ref")
            generated = {duty: secrets.token_urlsafe(48) for duty in self.plan.clients}
            document = realm_document(self.plan, generated, passwords)
        self.lease.renew()
        self.admin.ensure_realm(self.plan, document)
        if document is not None:
            self.custody.value["realm_created"] = True
            self.custody.save("identity-realm-created")

    def resume_creation(self) -> None:
        """Complete each recorded client creation that stopped before its publication."""
        for duty, item in self.custody.records("next").items():
            unpublished = self.custody.value["clients"][duty]["next"]["published_at"] is None
            if unpublished and self.admin.client(item) is not None:
                self.lease.renew()
                self.admin.create_client(self.plan.with_client(duty, item), duty, secrets.token_urlsafe(48))

    def verify(self) -> None:
        """Compare the complete realm with custody, including both clients of an open overlap."""
        verify_discovery(self.transport, self.plan)
        clients = self.custody.value["clients"]
        plan, others = self.plan, {}
        for duty, item in self.custody.records("next").items():
            if self.admin.client(item) is None:
                if clients[duty]["next"]["published_at"] is not None:
                    raise DeploymentInputError("a published Keycloak client is missing")
                continue
            if clients[duty]["next"]["closing"]:
                # An interrupted retirement can leave the old client enabled, disabled, or deleted.
                old, plan = plan.clients[duty], plan.with_client(duty, item)
                if self.admin.client(old) is not None:
                    others[duty] = old
            else:
                others[duty] = item
        self.admin.verify_realm(plan, list(others.values()))
        for duty, item in others.items():
            if not clients[duty]["next"]["closing"]:
                remaining = [other for name, other in others.items() if name != duty]
                self.admin.verify_realm(plan.with_client(duty, item), [plan.clients[duty], *remaining])

    def publish_active(self) -> None:
        """Publish each first credential, and compare each published generation."""
        for duty, item in self.custody.value["clients"].items():
            active, pending = item["active"], item["next"]
            if pending is not None and pending["published_at"] is not None:
                self._verify_published(duty, pending)
                if pending["closing"]:
                    continue
            if active["kv_version"] is not None:
                self._verify_published(duty, active)
            data, subject = self._credential(_record(active), duty)
            if active["kv_version"] is not None:
                continue
            self.lease.renew()
            active["kv_version"] = self.store.publish(duty, data, expected_version=0)
            active["subject"] = subject
            self.custody.save("identity-credential-published")

    def rotate(self, duty: str) -> None:
        """Create and publish the next client while the active client continues to work."""
        entry = self.custody.value["clients"][duty]
        if entry["next"] is None:
            entry["next"] = {
                **_new_client(duty, _generation(entry["active"]) + 1),
                "published_at": None,
                "baseline": None,
                "closing": False,
            }
            self.custody.save("identity-rotation-intent")
        pending = entry["next"]
        if pending["published_at"] is not None:
            return
        plan = self.plan.with_client(duty, _record(pending))
        self.lease.renew()
        self.admin.create_client(plan, duty, secrets.token_urlsafe(48))
        self.verify()
        data, subject = self._credential(_record(pending), duty)
        # The installer's own check is the last use that cannot count as adoption.
        baseline = self.admin.latest_use(_record(pending), duty)
        version = self.store.publish(duty, data, expected_version=entry["active"]["kv_version"])
        pending |= {"kv_version": version, "subject": subject, "baseline": baseline, "published_at": int(time.time())}
        self.custody.save("identity-rotation-published")

    def _destroy_retired(self, duty: str, entry: JsonObject, old: ClientRecord) -> None:
        """Destroy one disabled client and its secret after Keycloak refuses it and its proofs expire."""
        if credential_accepted(self.transport, self.plan, duty, old.client_id, self.admin.client_secret(old)):
            raise DeploymentInputError("Keycloak still accepts the retired identity credential")
        if duty.startswith(SERVICE_DUTY_PREFIX):
            self._expire_proofs()
            self._verify_published(duty, entry["next"])
        self.store.destroy(duty, entry["active"]["kv_version"])
        self.admin.delete_client(old)

    def retire(self, duty: str) -> None:
        """Retire the old client only after its consumer used the new one."""
        entry = self.custody.value["clients"][duty]
        pending = entry["next"]
        if pending is None and _generation(entry["active"]) > 1:
            # Only a completed retirement advances the active generation, so this run repeats one.
            return
        if pending is None or pending["published_at"] is None:
            raise DeploymentInputError("this identity client has no published rotation")
        old = _record(entry["active"])
        self.lease.renew()
        used = self.admin.latest_use(_record(pending), duty) > pending["baseline"]
        if not used and time.time() <= pending["published_at"] + self.overlap_seconds:
            raise DeploymentInputError("the consumer has not used the new identity credential")
        self._verify_published(duty, pending)
        # This intent is durable before the first change, so an interrupted retirement can resume.
        pending["closing"] = True
        self.custody.save("identity-rotation-closing")
        live = self.admin.client(old) is not None
        if live:
            self.admin.disable_client(old)
        if not used:
            raise DeploymentInputError("the rotation overlap ended without consumer use; the old client is closed")
        if live:
            self._destroy_retired(duty, entry, old)
        self.custody.value["clients"][duty] = {"active": {key: pending[key] for key in _CLIENT_KEYS}, "next": None}
        self.plan = self.plan.with_client(duty, _record(pending))
        self.custody.save("identity-rotation-retired")

    def _expire_proofs(self) -> None:
        """Wait until the application can no longer accept a proof that the closed client received."""
        remaining = self.plan.access_token_seconds + _PROOF_MARGIN_SECONDS
        while remaining > 0:
            self.lease.renew()
            step = min(remaining, 60)
            self.sleep(step)
            remaining -= step
        self.lease.renew()
        # The wait can be longer than the lifetime of the operator token.
        self.store = self.open_store()

    def write_facts(self, root: Path) -> None:
        """Write the exact provider facts that trusted application commands consume."""
        facts = {
            "schema": "shifter.identity-bootstrap-facts/v1",
            "issuer": self.plan.issuer,
            "subject": self.plan.application_administrator.uuid,
        }
        write_private_bytes(root / BOOTSTRAP_FACTS_FILENAME, json.dumps(facts, sort_keys=True).encode())
        services = {
            duty.removeprefix(SERVICE_DUTY_PREFIX): {
                "issuer": self.plan.issuer,
                "audience": self.plan.service_audience,
                "clients": [
                    {"client_id": value["client_id"], "subject": value["subject"]}
                    for value in (item["active"], item["next"])
                    if value is not None and value["subject"] is not None
                ],
            }
            for duty, item in self.custody.value["clients"].items()
            if duty.startswith(SERVICE_DUTY_PREFIX)
        }
        write_private_bytes(root / SERVICE_CLIENTS_FILENAME, json.dumps(services, sort_keys=True).encode())


@dataclass(frozen=True)
class _IdentityInputs:
    """Verified private inputs that exist only in memory."""

    ca_pem: str
    certificate_pem: str
    key_pem: str
    serial: str
    database_passwords: dict[str, str]
    initial_passwords: dict[str, str] | None


def _password_map(reference: str, root: Path, expected: set[str], minimum: int) -> dict[str, str]:
    """Read one exact private password map without repeating a value in an error."""
    try:
        value = json.loads(reference_value(reference, root))
    except ValueError:
        raise DeploymentInputError("identity password reference must contain valid JSON") from None
    if (
        not isinstance(value, dict)
        or set(value) != expected
        or not all(isinstance(item, str) and len(item) >= minimum for item in value.values())
        or len(set(value.values())) != len(value)
    ):
        raise DeploymentInputError("identity password reference must hold one distinct value for each declared name")
    return value


def _load_inputs(options: IdentityRunOptions, settings: OnpremSettings) -> _IdentityInputs:
    """Resolve and verify every private input before a lock or a remote effect."""
    identity, database = settings.identity, settings.database
    if identity is None or database is None:
        raise DeploymentInputError("identity installation requires identity and database settings")
    ca_pem = reference_value(settings.ca_bundle_ref, options.inputs)
    certificate = reference_value(options.server_cert_ref, options.inputs)
    key = reference_value(options.server_key_ref, options.inputs)
    service = f"{SERVER_NAME}.{KEYCLOAK_NAMESPACE}.svc"
    names = frozenset({identity.public_hostname, service, f"{service}.cluster.local"})
    serial = verify_server_tls_material(ca_pem=ca_pem, cert_pem=certificate, key_pem=key, names=names)
    logins = {
        item.login for item in database.workload_bindings if item.duty in ("keycloak_runtime", "keycloak_migrator")
    }
    return _IdentityInputs(
        ca_pem=ca_pem,
        certificate_pem=certificate,
        key_pem=key,
        serial=serial,
        database_passwords=_password_map(options.database_credentials_ref, options.inputs, logins, 16),
        initial_passwords=(
            _password_map(options.initial_passwords_ref, options.inputs, set(_USERS), 14)
            if options.initial_passwords_ref
            else None
        ),
    )


def _verified_identity_release(release: Path, workdir: Path, settings: OnpremSettings) -> tuple[str, Path, str]:
    """Verify the signature, tooling revision, and image archive, and return the pinned image."""
    from gcp_deploy import GcpDeployError, check_tooling_revision

    manifest = verified_manifest(release, workdir, settings)
    try:
        check_tooling_revision(manifest.source_revision, repo_root=get_repo_root())
    except GcpDeployError:
        raise DeploymentInputError(
            "identity installation requires unmodified tooling at the admitted release revision"
        ) from None
    if manifest.identity is None:
        raise DeploymentInputError("identity release requires the verified Keycloak image archive")
    pin = manifest.components.keycloak
    digest = manifest.identity.keycloak_images.digest
    archive = copy_verified(release / IDENTITY_IMAGES_ARCHIVE, workdir / IDENTITY_IMAGES_ARCHIVE, digest)
    return release_image(pin.origin, pin.digest), archive, digest


@dataclass(frozen=True)
class _Cluster:
    """Exclusive cluster access with the identity lease."""

    primary: HostAccess
    access: Mapping[str, HostAccess]
    lease: DeploymentLease
    settings: OnpremSettings
    installation_id: str
    image: str

    def _pods(self) -> list[JsonObject]:
        selector = f"app.kubernetes.io/name={SERVER_NAME},{OWNER_LABEL}={self.installation_id}"
        result = self.primary.kubectl("get", "pods", "-n", KEYCLOAK_NAMESPACE, "-l", selector, "-o", "json")
        items: list[JsonObject] = json.loads(result.stdout).get("items", [])
        return items

    def _until(self, ready: Callable[[], bool], seconds: int) -> bool:
        """Poll one condition and renew the lease, so that a long wait keeps ownership."""
        deadline = time.monotonic() + seconds
        while not ready():
            if time.monotonic() >= deadline:
                return False
            time.sleep(5)
            self.lease.renew()
        return True

    def stop_servers(self) -> None:
        """Stop every server, because the native recovery command requires stopped nodes."""
        self.lease.renew()
        found = self.primary.kubectl(
            "get", "deployment", SERVER_NAME, "-n", KEYCLOAK_NAMESPACE, "--ignore-not-found", "-o", "name"
        ).stdout.strip()
        if found:
            self.primary.kubectl("scale", found, "-n", KEYCLOAK_NAMESPACE, "--replicas=0")
        if not self._until(lambda: not self._pods(), 180):
            raise DeploymentInputError("the earlier Keycloak servers did not stop")

    def migrate(self, client_id: str, client_secret: str, password: str) -> None:
        """Run the schema and temporary administrator duty, then remove its credentials."""
        self.lease.renew()
        kubectl = self.primary.kubectl
        owned = f"{OWNER_LABEL}={self.installation_id}"
        kubectl("delete", "job", "-n", KEYCLOAK_NAMESPACE, "-l", owned, "--cascade=foreground", "--timeout=120s")
        try:
            apply(
                self.primary,
                [migration_secret(self.installation_id, password=password, client_secret=client_secret)],
            )
            apply(self.primary, [migration_job(self.settings, self.installation_id, self.image, client_id)])

            def finished() -> bool:
                """Return whether the migration succeeded, and stop after its last failure."""
                raw = kubectl("get", "job", client_id, "-n", KEYCLOAK_NAMESPACE, "-o", "json").stdout
                status = json.loads(raw).get("status", {})
                if status.get("failed", 0) > 1:
                    raise DeploymentInputError("the Keycloak schema migration failed")
                return bool(status.get("succeeded"))

            if not self._until(finished, 660):
                raise DeploymentInputError("the Keycloak schema migration did not finish")
        finally:
            kubectl("delete", "secret", MIGRATION_SECRET, "-n", KEYCLOAK_NAMESPACE, "--ignore-not-found")
            kubectl("delete", "job", client_id, "-n", KEYCLOAK_NAMESPACE, "--ignore-not-found")

    def start_servers(self) -> None:
        """Start the declared replicas and require the exact running image."""
        self.lease.renew()
        apply(self.primary, server_objects(self.settings, self.installation_id, self.image))
        assert self.settings.identity is not None
        replicas = self.settings.identity.replicas
        if not self._until(lambda: self._ready_pods() == replicas, 600):
            raise DeploymentInputError("the Keycloak servers did not become ready")

    def _ready_pods(self) -> int:
        """Count ready Pods that run the exact release digest."""
        digest = self.image.rsplit("@", 1)[1]
        ready = 0
        for pod in self._pods():
            for status in pod.get("status", {}).get("containerStatuses", []):
                if status.get("ready") is True:
                    if not str(status.get("imageID", "")).endswith(digest):
                        raise DeploymentInputError("a running Keycloak image differs from the verified release")
                    ready += 1
        return ready

    def transport(self, ca_pem: str) -> KeycloakTransport:
        """Reach one ready server from its own host through the private Pod address."""
        assert self.settings.identity is not None
        for pod in self._pods():
            node, address = pod["spec"].get("nodeName"), pod.get("status", {}).get("podIP")
            if node in self.access and address:
                url = f"https://{self.settings.identity.public_hostname}"
                return KeycloakTransport(self.access[node].run, KeycloakEndpoint(url, address, HTTPS_PORT, ca_pem))
        raise DeploymentInputError("no Keycloak server runs on a declared platform host")


def _secret_store(
    access: Mapping[str, HostAccess], primary: HostAccess, settings: OnpremSettings, root: Path, name: str
) -> SecretStore:
    """Authenticate the operator duty to the active OpenBao member."""
    if settings.openbao is None:
        raise DeploymentInputError("identity installation requires OpenBao settings")
    hosts = sorted(settings.inventory.platform_hosts, key=lambda item: item.name)
    endpoints = _discover_running_openbao_endpoints(primary, hosts, _existing_listener_ca(root)[2])
    client = OpenbaoClient(SshPodHttpsTransport(primary, host_access=access))
    active = _wait_for_active_leader(client, endpoints)
    jwt = _mint_cluster_jwt(primary, OPENBAO_NAMESPACE, OPENBAO_FOUNDATION_ADMIN_SA, settings.openbao.jwt_audience)
    return SecretStore(client, active, client.login_jwt(active, role=FOUNDATION_OPERATOR_ROLE, jwt=jwt)[0], name)


def _selected_duty(options: IdentityRunOptions, settings: OnpremSettings) -> str:
    """Resolve the one rotation target from the declared clients."""
    if options.mode == "install":
        if options.client:
            raise DeploymentInputError("--client applies only to a rotation")
        return ""
    if options.mode not in ("rotate-client", "retire-client"):
        raise DeploymentInputError("identity mode is not supported")
    duty = options.client if options.client in (BROWSER_DUTY, STATUS_DUTY) else SERVICE_DUTY_PREFIX + options.client
    if duty not in identity_duties(settings):
        raise DeploymentInputError("a rotation requires one declared identity client")
    return duty


def _operate(run: IdentityRun, options: IdentityRunOptions, duty: str, passwords: Mapping[str, str] | None) -> None:
    """Install or verify the realm, then complete the selected rotation step."""
    try:
        run.install_realm(passwords)
        run.resume_creation()
        run.verify()
        run.publish_active()
        if options.mode == "rotate-client":
            run.rotate(duty)
        elif options.mode == "retire-client":
            run.retire(duty)
        run.verify()
        run.write_facts(options.state_root)
    finally:
        run.lease.renew()
        run.admin.remove_temporary_clients(keep=None)


def run_identity(options: IdentityRunOptions, *, runner: ProcessRunner | None = None) -> None:
    """Install, verify, or rotate the dedicated identity service under both exclusive locks."""
    runner = runner or ProcessRunner()
    config, settings, binding, predecessors = _identity_settings_and_bindings(
        options.inputs, previous_release_digest=options.previous_release_digest
    )
    duty = _selected_duty(options, settings)
    loaded = _load_inputs(options, settings)
    assert settings.identity is not None and settings.database is not None
    issuer = f"https://{settings.identity.public_hostname}/realms/{settings.identity.realm}"

    with (
        foundation_state(options.state_root, binding=binding, predecessor_binding=predecessors) as state,
        tempfile.TemporaryDirectory(dir=options.state_root) as temporary,
    ):
        _verify_database_prerequisites(
            state,
            expected_hosts={item.name for item in settings.inventory.platform_hosts},
            accepted_bindings={binding, *predecessors},
        )
        workdir = private_workdir(Path(temporary))
        image, archive, digest = _verified_identity_release(options.release, workdir, settings)
        database = DatabaseCustody.load(state, backup_bucket=settings.database.backup_bucket, require_existing=True)
        if database.value["system_identifier"] is None:
            raise DeploymentInputError("identity installation requires a verified P05 database identity")
        access = authenticated_access(settings, options.inputs, workdir, config.secrets["operator_ssh_key"], runner)
        primary = access[min(item.name for item in settings.inventory.platform_hosts)]
        verify_foundation_workloads(primary, settings)
        _check_existing_system_identifier(primary, database)
        _verify_duties_on_primary(primary, settings)
        custody = IdentityCustody.load(
            state,
            issuer=issuer,
            duties=identity_duties(settings),
            system_identifier=database.value["system_identifier"],
        )
        if options.mode != "install" and not custody.value["realm_created"]:
            raise DeploymentInputError("a rotation requires an installed identity service")
        _import_database_images(access, settings, archive, digest, stage="identity")

        owned_namespace(primary, state.installation_id)
        lease = DeploymentLease(primary, holder=f"{state.installation_id}/{uuid.uuid4().hex}")
        lease.acquire()
        try:
            cluster = _Cluster(primary, access, lease, settings, state.installation_id, image)
            _run_exclusive(cluster, custody, loaded, options, duty, config.deployment)
            state.checkpoint("identity-ready")
        finally:
            lease.release()


def _run_exclusive(
    cluster: _Cluster,
    custody: IdentityCustody,
    loaded: _IdentityInputs,
    options: IdentityRunOptions,
    duty: str,
    deployment: object,
) -> None:
    """Apply controls, migrate, start, and operate while this run holds the lease."""
    settings, primary = cluster.settings, cluster.primary
    assert settings.identity is not None and settings.database is not None
    logins = {item.duty: item.login for item in settings.database.workload_bindings}
    cluster.lease.renew()
    apply(primary, [*network_policies(), *pod_policy(settings, cluster.image), *service_accounts(settings)])
    apply(
        primary,
        server_secrets(
            cluster.installation_id,
            ca_pem=loaded.ca_pem,
            certificate_pem=loaded.certificate_pem,
            key_pem=loaded.key_pem,
            runtime_password=loaded.database_passwords[logins["keycloak_runtime"]],
        ),
    )
    custody.value |= {"image": cluster.image, "server_cert_serial": loaded.serial}
    custody.save("identity-migrating")
    client_id, client_secret = TEMPORARY_CLIENT_PREFIX + uuid.uuid4().hex, secrets.token_urlsafe(48)
    cluster.stop_servers()
    cluster.migrate(client_id, client_secret, loaded.database_passwords[logins["keycloak_migrator"]])
    cluster.start_servers()
    domain, name = str(deployment.domain), str(deployment.name)  # type: ignore[attr-defined]
    admin = KeycloakAdmin(cluster.transport(loaded.ca_pem), settings.identity.realm, client_id, client_secret)
    run = IdentityRun(
        admin=admin,
        plan=realm_plan(settings, domain, custody.value["identifiers"], custody.records("active")),
        custody=custody,
        open_store=lambda: _secret_store(cluster.access, primary, settings, options.state_root, name),
        lease=cluster.lease,
        overlap_seconds=settings.identity.rotation_overlap_seconds,
    )
    _operate(run, options, duty, loaded.initial_passwords)
