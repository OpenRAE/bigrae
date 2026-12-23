"""Installer tests for the dedicated Keycloak stage; every identity is synthetic."""

from __future__ import annotations

import copy
import hashlib
import json
import time
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

import pytest
import yaml
from installation.loader import load_root_config, validate_root_config_data
from installation.settings_onprem import OnpremSettings

from gcp_inputs import DeploymentInputError
from gcp_process import ProcessResult
from onprem_database import _database_settings_and_bindings
from onprem_messaging import compute_messaging_bindings
from onprem_openbao import _dedicated_openbao_settings
from onprem_state import foundation_state, write_private_bytes
from tests.test_onprem_database import _sample_onprem_settings
from tests.test_onprem_messaging import _messaging_settings, _seed_completed_prerequisites
from tests.test_onprem_openbao_kube import _complete_p02_contracts


def identity_root_config() -> dict[str, object]:
    """Build one complete synthetic installation that declares every P07 prerequisite."""
    example = Path(__file__).resolve().parents[3] / "shifter/installation/examples/onprem.yaml"
    value = yaml.safe_load(example.read_text(encoding="utf-8"))
    settings = _sample_onprem_settings().model_dump(mode="json")
    settings["openbao"]["pki"]["roles"].append(
        {
            "name": "keycloak-server",
            "allowed_dns_names": [
                "id.example.invalid",
                "keycloak.bigrae-identity.svc",
                "keycloak.bigrae-identity.svc.cluster.local",
            ],
        }
    )
    settings["openbao"]["jwt_roles"][0]["kv_read_duties"].append("identity-application")
    settings["openbao"]["jwt_roles"].append(
        {
            "name": "gateway-secrets",
            "namespace": "bigrae-gateway",
            "service_account": "gateway",
            "kv_read_duties": ["identity-service-gateway"],
        }
    )
    for duty, login, account in (
        ("keycloak_runtime", "keycloak_rt_login", "keycloak"),
        ("keycloak_migrator", "keycloak_mig_login", "keycloak-migrator"),
    ):
        settings["database"]["workload_bindings"].append(
            {
                "duty": duty,
                "login": login,
                "database": "keycloak",
                "namespace": "bigrae-identity",
                "service_account": account,
            }
        )
    settings["identity"] = {
        "realm": "bigrae",
        "public_hostname": "id.example.invalid",
        "server_pki_role": "keycloak-server",
        "realm_administrator": {"username": "realm-admin", "email": "realm-admin@example.invalid"},
        "application_administrator": {"username": "first-admin", "email": "first-admin@example.invalid"},
        "service_clients": ["gateway"],
    }
    value["settings"] = {key: item for key, item in settings.items() if item is not None}
    return value


def identity_settings() -> OnpremSettings:
    """Return the validated synthetic settings."""
    return OnpremSettings.model_validate(validate_root_config_data(identity_root_config()).settings)


def _write_inputs(root: Path, value: dict[str, object]) -> Path:
    root.mkdir(exist_ok=True)
    (root / "bigrae.yaml").write_text(yaml.safe_dump(value), encoding="utf-8")
    return root


def _ready_state(root: Path, binding: str, stage: str) -> str:
    """Create a retained journal with completed foundation contracts at one stage."""
    with foundation_state(root, binding=binding) as state:
        _complete_p02_contracts(state)
        state.checkpoint(stage)
        return state.installation_id


def test_identity_extends_only_the_exact_earlier_configuration(tmp_path):
    from onprem_keycloak import _identity_settings_and_bindings

    earlier = identity_root_config()
    del earlier["settings"]["identity"]
    before = _write_inputs(tmp_path / "before", earlier)
    after = _write_inputs(tmp_path / "after", identity_root_config())
    database_binding = _database_settings_and_bindings(before)[2]
    openbao_binding = _dedicated_openbao_settings(before)[2]
    _, _, binding, predecessors = _identity_settings_and_bindings(after)
    assert {database_binding, openbao_binding} <= predecessors
    assert binding not in predecessors

    changed = copy.deepcopy(earlier)
    changed["settings"]["database"]["max_connections"] = 201
    foreign = _database_settings_and_bindings(_write_inputs(tmp_path / "changed", changed))[2]
    assert foreign not in predecessors

    root = tmp_path / "state"
    installation = _ready_state(root, database_binding, "database-ready")
    with foundation_state(root, binding=binding, predecessor_binding=predecessors) as state:
        assert state.installation_id == installation
    other = tmp_path / "other"
    _ready_state(other, foreign, "database-ready")
    with (
        pytest.raises(DeploymentInputError, match="different inventory"),
        foundation_state(other, binding=binding, predecessor_binding=predecessors),
    ):
        pytest.fail("a foreign configuration was admitted")


def test_release_change_needs_the_declared_previous_digest(tmp_path):
    from onprem_keycloak import _identity_settings_and_bindings

    old = identity_root_config()
    new = copy.deepcopy(old)
    new["settings"]["release_manifest_digest"] = "sha256:" + "b" * 64
    old_binding = _identity_settings_and_bindings(_write_inputs(tmp_path / "old", old))[2]
    inputs = _write_inputs(tmp_path / "new", new)
    assert old_binding not in _identity_settings_and_bindings(inputs)[3]
    previous = old["settings"]["release_manifest_digest"]
    assert old_binding in _identity_settings_and_bindings(inputs, previous_release_digest=previous)[3]


def test_earlier_stages_run_again_after_identity(tmp_path):
    from onprem_keycloak import _identity_settings_and_bindings

    inputs = _write_inputs(tmp_path / "inputs", identity_root_config())
    binding = _identity_settings_and_bindings(inputs)[2]
    root = tmp_path / "state"
    installation = _ready_state(root, binding, "identity-ready")
    retained = root / "identity-custody.json"
    write_private_bytes(retained, b"retained")

    _, _, openbao_binding, openbao_predecessors = _dedicated_openbao_settings(inputs)
    with foundation_state(root, binding=openbao_binding, allowed_predecessor_bindings=openbao_predecessors) as state:
        assert state.installation_id == installation
    _, _, database_binding, database_predecessors = _database_settings_and_bindings(inputs)
    with (
        pytest.raises(DeploymentInputError),
        foundation_state(root, binding=database_binding, predecessor_binding=database_predecessors),
    ):
        pytest.fail("an interrupted OpenBao transition was admitted")
    with foundation_state(root, binding=openbao_binding) as state:
        state.checkpoint("openbao-active")
    with foundation_state(root, binding=database_binding, predecessor_binding=database_predecessors) as state:
        assert state.installation_id == installation
    assert retained.read_bytes() == b"retained"


def test_identity_and_messaging_extend_one_installation_in_either_order(tmp_path):
    from onprem_keycloak import _identity_settings_and_bindings

    complete = identity_root_config()
    complete["settings"]["messaging"] = _messaging_settings().model_dump(mode="json")
    both = _write_inputs(tmp_path / "both", complete)
    hosts = complete["settings"]["inventory"]["platform_hosts"]
    _, _, binding, identity_predecessors = _identity_settings_and_bindings(both)
    _, _, messaging_binding, messaging_predecessors = compute_messaging_bindings(both)
    assert messaging_binding == binding

    without_identity = copy.deepcopy(complete)
    del without_identity["settings"]["identity"]
    messaging_first = compute_messaging_bindings(_write_inputs(tmp_path / "messaging", without_identity))[2]
    root = tmp_path / "messaging-first"
    installation = _seed_completed_prerequisites(root, messaging_first, hosts)
    with foundation_state(root, binding=messaging_first) as state:
        state.checkpoint("messaging-ready")
    with foundation_state(root, binding=binding, predecessor_binding=identity_predecessors) as state:
        assert state.installation_id == installation

    without_messaging = copy.deepcopy(complete)
    del without_messaging["settings"]["messaging"]
    identity_first = _identity_settings_and_bindings(_write_inputs(tmp_path / "identity", without_messaging))[2]
    root = tmp_path / "identity-first"
    installation = _seed_completed_prerequisites(root, identity_first, hosts)
    with foundation_state(root, binding=identity_first) as state:
        state.checkpoint("identity-ready")
    with foundation_state(root, binding=binding, messaging_predecessor_bindings=messaging_predecessors) as state:
        assert state.installation_id == installation
        state.checkpoint("messaging-ready")
    _, _, openbao_binding, openbao_predecessors = _dedicated_openbao_settings(both)
    with foundation_state(root, binding=openbao_binding, allowed_predecessor_bindings=openbao_predecessors) as state:
        assert state.installation_id == installation


def test_identity_admits_a_journal_that_predates_the_messaging_section(tmp_path):
    from onprem_keycloak import _identity_settings_and_bindings

    earlier = identity_root_config()
    del earlier["settings"]["identity"]
    document = load_root_config(_write_inputs(tmp_path / "before", earlier) / "bigrae.yaml").model_dump(mode="json")
    assert document["settings"].pop("messaging") is None
    recorded = hashlib.sha256(json.dumps(document, sort_keys=True).encode()).hexdigest()
    inputs = _write_inputs(tmp_path / "after", identity_root_config())
    assert recorded in _identity_settings_and_bindings(inputs)[3]


class _FakeLeaseApi:
    """Apply the API server's create conflict and resource version rules."""

    def __init__(self) -> None:
        self.lease = None
        self.version = 0

    def kubectl(self, *argv, input_text=None, check=True):
        if argv[0] == "get":
            return ProcessResult(0, json.dumps(self.lease) if self.lease else "")
        value = json.loads(input_text)
        conflict = (
            self.lease is not None
            if argv[0] == "create"
            else (
                self.lease is None
                or value["metadata"].get("resourceVersion") != self.lease["metadata"]["resourceVersion"]
            )
        )
        if conflict:
            return ProcessResult(1)
        self.version += 1
        value["metadata"]["resourceVersion"] = str(self.version)
        self.lease = value
        return ProcessResult(0, json.dumps(value))


def _lease(api, holder, **options):
    from onprem_keycloak_kube import DeploymentLease

    return DeploymentLease(api, holder, **options)


def test_lease_loss_stops_the_next_change():
    api = _FakeLeaseApi()
    first = _lease(api, "installation/first")
    first.acquire()
    first.renew()
    api.version += 1
    api.lease["metadata"]["resourceVersion"] = str(api.version)
    with pytest.raises(DeploymentInputError, match="another operation"):
        first.renew()


@pytest.mark.parametrize("released", [False, True])
def test_takeover_never_replaces_a_lease_that_changed_after_its_last_check(released):
    now, api = [0.0], _FakeLeaseApi()
    owner = _lease(api, "installation/owner", duration_seconds=60)
    owner.acquire()

    def idle(seconds):
        now[0] += seconds
        if released and now[0] == 10:
            owner.release()

    contender = _lease(api, "installation/contender", clock=lambda: now[0], sleep=idle)
    write = contender._write

    def competing(*arguments):
        # Another operator writes after the last check and before the takeover.
        rival = _lease(api, "installation/rival")
        if released:
            rival.acquire()
        else:
            owner.renew()
        write(*arguments)

    contender._write = competing
    read, reads = contender._read, []

    def racing():
        value = read()
        reads.append(value)
        return value

    contender._read = racing
    with pytest.raises(DeploymentInputError, match="another operation is active"):
        contender.acquire()
    assert api.lease["spec"]["holderIdentity"] == ("installation/rival" if released else "installation/owner")
    # A read after the last check would adopt an unchecked version, so the last read is the check itself.
    assert reads[-1]["spec"]["holderIdentity"] == ("" if released else "installation/owner")
    assert len(reads) == (2 if released else 7)


def test_live_lease_is_refused_and_only_an_unchanged_lease_expires():
    now = [0.0]
    api = _FakeLeaseApi()
    owner = _lease(api, "installation/owner", duration_seconds=60)
    owner.acquire()

    def renewing(seconds):
        now[0] += seconds
        owner.renew()

    other = _lease(api, "installation/other", clock=lambda: now[0], sleep=renewing)
    with pytest.raises(DeploymentInputError, match="holds the deployment lease"):
        other.acquire()

    def idle(seconds):
        now[0] += seconds

    start = now[0]
    successor = _lease(api, "installation/successor", clock=lambda: now[0], sleep=idle)
    successor.acquire()
    assert now[0] - start >= 60
    with pytest.raises(DeploymentInputError):
        owner.renew()
    successor.release()
    waited = now[0]
    _lease(api, "installation/next", clock=lambda: now[0], sleep=idle).acquire()
    assert now[0] == waited


def test_namespace_of_another_installation_is_not_changed():
    from onprem_keycloak_kube import owned_namespace

    calls = []

    class Access:
        def __init__(self, owner):
            self.owner = owner

        def kubectl(self, *argv, input_text=None, check=True):
            calls.append(argv[0])
            value = {"metadata": {"labels": {"bigrae.io/installation-id": self.owner}}}
            return ProcessResult(0, json.dumps(value) if argv[0] == "get" else "")

    owned_namespace(Access("mine"), "mine")
    assert calls == ["get", "apply"]
    calls.clear()
    with pytest.raises(DeploymentInputError, match="another installation"):
        owned_namespace(Access("foreign"), "mine")
    assert calls == ["get"]


def test_workload_separates_credentials_and_keeps_restricted_settings():
    from onprem_keycloak_kube import migration_job, network_policies, server_objects

    image = "registry.example.invalid/keycloak@sha256:" + "a" * 64
    settings = identity_settings()
    deployment = server_objects(settings, "mine", image)[-1]
    job = migration_job(settings, "mine", image, "bigrae-install-x")

    def secrets_of(document):
        pod = document["spec"]["template"]["spec"]
        container = pod["containers"][0]
        assert pod["automountServiceAccountToken"] is False
        assert container["image"] == image
        assert container["securityContext"]["readOnlyRootFilesystem"] is True
        assert container["securityContext"]["capabilities"] == {"drop": ["ALL"]}
        return {item["valueFrom"]["secretKeyRef"]["name"] for item in container["env"] if "valueFrom" in item}, pod[
            "serviceAccountName"
        ]

    assert secrets_of(deployment) == ({"keycloak-runtime-database"}, "keycloak")
    assert secrets_of(job) == ({"keycloak-migration"}, "keycloak-migrator")
    assert deployment["spec"]["replicas"] == 2
    environment = {
        item["name"]: item.get("value") for item in deployment["spec"]["template"]["spec"]["containers"][0]["env"]
    }
    assert environment["KC_HOSTNAME"] == "https://id.example.invalid"
    assert "sslmode=verify-full" in environment["KC_DB_URL"]
    assert network_policies()[0]["spec"]["ingress"] == []


class _FakeKeycloak:
    """Model only the client lifecycle, credentials, and event times that rotation uses."""

    def __init__(self) -> None:
        self.transport = self
        self.clients = {}
        self.uses = {}
        self.lost_create = False
        self.realm = None
        self.subjects = {}

    def accepts(self, client_id, secret):
        found = next((item for item in self.clients.values() if item["client_id"] == client_id), None)
        return found is not None and found["enabled"] and found["secret"] == secret

    def ensure_realm(self, plan, document):
        if self.realm is None:
            if document is None:
                raise DeploymentInputError("the retained Keycloak realm is missing")
            self.realm = plan.realm_id
            for item in document["clients"]:
                if "secret" in item:
                    self.clients[item["id"]] = {
                        "client_id": item["clientId"],
                        "secret": item["secret"],
                        "enabled": True,
                    }
        if self.realm != plan.realm_id:
            raise DeploymentInputError("the live Keycloak realm belongs to another installation")

    def client(self, record):
        return self.clients.get(record.uuid)

    def client_secret(self, record):
        return self.clients[record.uuid]["secret"]

    def service_subject(self, record):
        return self.subjects.get(record.uuid, "subject-" + record.uuid)

    def create_client(self, plan, duty, secret):
        record = plan.clients[duty]
        self.clients.setdefault(record.uuid, {"client_id": record.client_id, "secret": secret, "enabled": True})
        # Only the status client needs role writes after its creation.
        self.clients[record.uuid]["incomplete"] = self.lost_create and duty == "status"
        if self.lost_create:
            self.lost_create = False
            raise DeploymentInputError("lost response")

    def disable_client(self, record):
        self.clients[record.uuid]["enabled"] = False

    def delete_client(self, record):
        del self.clients[record.uuid]

    def latest_use(self, record, duty):
        return self.uses.get(record.client_id, 0)

    def verify_realm(self, plan, retiring=()):
        owned = {item.uuid for item in (*plan.clients.values(), *retiring)}
        if set(self.clients) != owned:
            raise DeploymentInputError("missing or foreign client")
        if not all(self.clients[item.uuid]["enabled"] for item in plan.clients.values()):
            raise DeploymentInputError("the live client differs from the installation")
        if any(self.clients[item.uuid].get("incomplete") for item in plan.clients.values()):
            raise DeploymentInputError("the client has unexpected realm rights")


class _FakeStore:
    """Keep every version so that a destroyed or foreign version is visible."""

    def __init__(self) -> None:
        self.versions = {}
        self.outage = ""
        self.clock = lambda: 0
        self.opened = 0

    def open(self):
        self.opened = self.clock()
        return self

    def _authenticated(self):
        # The foundation operator role issues a token for 600 seconds.
        if self.clock() - self.opened >= 600:
            raise DeploymentInputError("the operator token expired")

    def publish(self, duty, data, *, expected_version):
        held = self.versions.setdefault(duty, [])
        if len(held) > expected_version:
            if held[-1] != data:
                raise DeploymentInputError("foreign version")
            return len(held)
        held.append(dict(data))
        return len(held)

    def read(self, duty, version):
        self._authenticated()
        value = self.versions[duty][version - 1]
        if value is None:
            raise DeploymentInputError("a retained identity credential version is missing or changed")
        return dict(value)

    def destroy(self, duty, version):
        self._authenticated()
        if self.outage == "before":
            raise DeploymentInputError("synthetic outage")
        self.versions[duty][version - 1] = None
        if self.outage == "after":
            raise DeploymentInputError("synthetic outage")


@pytest.fixture
def identity_run(tmp_path, monkeypatch):
    """Yield a factory that reloads durable custody as a new installer run does."""
    import onprem_keycloak
    from onprem_keycloak import IdentityCustody, IdentityRun, identity_duties
    from onprem_keycloak_client import realm_plan

    settings, slept = identity_settings(), []
    keycloak, store, lease = _FakeKeycloak(), _FakeStore(), _lease(_FakeLeaseApi(), "installation/run")
    lease.acquire()
    monkeypatch.setattr(onprem_keycloak, "verify_discovery", lambda *_: None)
    monkeypatch.setattr(
        onprem_keycloak,
        "credential_accepted",
        lambda _t, _p, _d, client_id, secret: keycloak.accepts(client_id, secret),
    )
    root = tmp_path / "state"
    installation = _ready_state(root, "1" * 64, "database-ready")
    with foundation_state(root, binding="1" * 64) as state:

        def build(system_identifier="7412345678901234567"):
            custody = IdentityCustody.load(
                state,
                issuer="https://id.example.invalid/realms/bigrae",
                duties=identity_duties(settings),
                system_identifier=system_identifier,
            )
            plan = realm_plan(
                settings, "portal.example.invalid", custody.value["identifiers"], custody.records("active")
            )
            return IdentityRun(keycloak, plan, custody, store.open, lease, overlap_seconds=600, sleep=slept.append)

        build.keycloak, build.store, build.root, build.installation = keycloak, store, root, installation
        build.slept = slept
        yield build


PASSWORDS = {"realm_administrator": "synthetic-initial-1", "application_administrator": "synthetic-initial-2"}


def _install(build):
    run = build()
    run.install_realm(PASSWORDS)
    run.verify()
    run.publish_active()
    return run


def test_first_installation_needs_initial_passwords_and_custody_is_value_free(identity_run):
    with pytest.raises(DeploymentInputError, match="initial-passwords-ref"):
        identity_run().install_realm(None)
    run = _install(identity_run)
    run.write_facts(identity_run.root)
    retained = "".join(path.read_text() for path in identity_run.root.glob("identity-*.json"))
    for value in (*PASSWORDS.values(), *(item["secret"] for item in identity_run.keycloak.clients.values())):
        assert value not in retained
    facts = json.loads((identity_run.root / "identity-bootstrap-facts.json").read_text())
    assert facts["subject"] == run.custody.value["identifiers"]["application_administrator"]


def test_lost_realm_response_reuses_the_retained_identifiers(identity_run):
    first = identity_run()
    # The server created the realm, but the run stopped before custody recorded success.
    save, first.custody.save = first.custody.save, lambda _stage: (_ for _ in ()).throw(KeyboardInterrupt)
    with pytest.raises(KeyboardInterrupt):
        first.install_realm(PASSWORDS)
    assert save is not None
    created = dict(identity_run.keycloak.clients)
    second = _install(identity_run)
    assert identity_run.keycloak.clients == created
    assert second.custody.value["realm_created"] is True


def test_missing_realm_foreign_realm_and_foreign_database_are_refused(identity_run):
    _install(identity_run)
    with pytest.raises(DeploymentInputError, match="another database"):
        identity_run("7400000000000000000")
    identity_run.keycloak.realm = "foreign"
    with pytest.raises(DeploymentInputError, match="another installation"):
        identity_run().install_realm(None)
    identity_run.keycloak.realm = None
    with pytest.raises(DeploymentInputError, match="missing"):
        identity_run().install_realm(PASSWORDS)


def test_custody_loss_after_readiness_is_refused(identity_run):
    run = _install(identity_run)
    run.custody.state.checkpoint("identity-ready")
    (identity_run.root / "identity-custody.json").unlink()
    with pytest.raises(DeploymentInputError, match="custody is missing"):
        identity_run()


@pytest.mark.parametrize("duty", ["browser", "status", "service-gateway"])
def test_rotation_keeps_both_clients_until_the_consumer_uses_the_new_one(identity_run, duty):
    run = _install(identity_run)
    old = run.plan.clients[duty]
    old_secret = identity_run.keycloak.client_secret(old)
    identity_run.keycloak.lost_create = True
    with pytest.raises(DeploymentInputError, match="lost response"):
        run.rotate(duty)
    resumed = identity_run()
    resumed.resume_creation()
    resumed.verify()
    resumed.rotate(duty)
    assert len(identity_run.keycloak.clients) == 4
    assert [bool(item) for item in identity_run.store.versions[duty]] == [True, True]
    new = resumed.custody.records("next")[duty]
    assert identity_run.keycloak.accepts(old.client_id, old_secret)

    with pytest.raises(DeploymentInputError, match="has not used"):
        identity_run().retire(duty)
    assert identity_run.keycloak.accepts(old.client_id, old_secret)

    identity_run.keycloak.uses[new.client_id] = 5
    final = identity_run()
    final.retire(duty)
    final.verify()
    assert not identity_run.keycloak.accepts(old.client_id, old_secret)
    assert [bool(item) for item in identity_run.store.versions[duty]] == [False, True]
    assert identity_run().custody.records("active")[duty] == new


def _outage(*_):
    raise DeploymentInputError("synthetic outage")


@pytest.mark.parametrize("outage", ["before", "after", "delete", "custody"])
def test_interrupted_retirement_resumes(identity_run, monkeypatch, outage):
    duty = "service-gateway"
    run = _install(identity_run)
    run.rotate(duty)
    new = run.custody.records("next")[duty]
    identity_run.keycloak.uses[new.client_id] = 5
    with monkeypatch.context() as patch:
        if outage == "delete":
            patch.setattr(identity_run.keycloak, "delete_client", _outage)
        elif outage == "custody":
            save = run.custody.save
            patch.setattr(run.custody, "save", lambda stage: _outage() if stage.endswith("retired") else save(stage))
        else:
            patch.setattr(identity_run.store, "outage", outage)
        with pytest.raises(DeploymentInputError, match="outage"):
            run.retire(duty)
    # The command always verifies the realm and the retained credentials before it continues.
    resumed = identity_run()
    resumed.verify()
    resumed.publish_active()
    resumed.retire(duty)
    resumed.verify()
    assert identity_run().custody.records("active")[duty] == new
    assert [bool(item) for item in identity_run.store.versions[duty]] == [False, True]
    assert len(identity_run.keycloak.clients) == 3


def test_completed_retirement_can_repeat_but_an_unrotated_client_is_refused(identity_run, monkeypatch):
    from onprem_keycloak import _operate

    duty, root = "service-gateway", identity_run.root
    run = _install(identity_run)
    monkeypatch.setattr(identity_run.keycloak, "remove_temporary_clients", lambda **_: None, raising=False)
    options = _options(root, "retire-client", "gateway")
    with pytest.raises(DeploymentInputError, match="no published rotation"):
        _operate(run, options, duty, None)
    run.rotate(duty)
    new = run.custody.records("next")[duty]
    identity_run.keycloak.uses[new.client_id] = 5
    interrupted = identity_run()
    with monkeypatch.context() as patch:
        patch.setattr(interrupted, "write_facts", _outage)
        with pytest.raises(DeploymentInputError, match="outage"):
            _operate(interrupted, options, duty, None)
    # The retirement is durable, but the facts file still names no result of this run.
    _operate(identity_run(), options, duty, None)
    services = json.loads((root / "identity-service-clients.json").read_text())
    assert [item["client_id"] for item in services["gateway"]["clients"]] == [new.client_id]
    assert identity_run().custody.records("active")[duty] == new


@pytest.mark.parametrize("damage", ["client", "secret", "version", "subject"])
def test_changed_replacement_never_retires_the_working_client(identity_run, damage):
    duty, keycloak = "service-gateway", identity_run.keycloak
    run = _install(identity_run)
    old = run.plan.clients[duty]
    old_secret = keycloak.client_secret(old)
    run.rotate(duty)
    new = run.custody.records("next")[duty]
    keycloak.uses[new.client_id] = 5
    if damage == "client":
        del keycloak.clients[new.uuid]
    elif damage == "secret":
        keycloak.clients[new.uuid]["secret"] = "changed-outside-the-installer"
    elif damage == "version":
        identity_run.store.versions[duty][1] = None
    else:
        keycloak.subjects[new.uuid] = "another-subject"
    with pytest.raises(DeploymentInputError, match=r"missing|differs"):
        identity_run().publish_active()
    with pytest.raises(DeploymentInputError, match=r"missing|differs"):
        identity_run().retire(duty)
    assert keycloak.accepts(old.client_id, old_secret)
    assert identity_run.store.versions[duty][0] is not None
    if damage == "client":
        with pytest.raises(DeploymentInputError, match="missing"):
            identity_run().verify()


def test_longest_proof_wait_outlives_no_secret_store_session(identity_run):
    duty, store = "service-gateway", identity_run.store
    store.clock = lambda: sum(identity_run.slept)
    run = _install(identity_run)
    run.rotate(duty)
    identity_run.keycloak.uses[run.custody.records("next")[duty].client_id] = 5
    for outage in ("after", ""):
        store.outage = outage
        run = identity_run()
        run.plan = replace(run.plan, access_token_seconds=600)
        if outage:
            with pytest.raises(DeploymentInputError, match="outage"):
                run.retire(duty)
        else:
            run.retire(duty)
    assert sum(identity_run.slept) == 2 * 630
    assert len(identity_run.keycloak.clients) == 3


def _options(root, mode, client):
    from onprem_keycloak import IdentityRunOptions

    return IdentityRunOptions(root, root, root, "", "", "", mode=mode, client=client)


def test_interrupted_status_creation_resumes_through_the_command(identity_run, monkeypatch):
    from onprem_keycloak import _operate

    monkeypatch.setattr(identity_run.keycloak, "remove_temporary_clients", lambda **_: None, raising=False)
    run, options = _install(identity_run), _options(identity_run.root, "rotate-client", "status")
    identity_run.keycloak.lost_create = True
    with pytest.raises(DeploymentInputError, match="lost response"):
        _operate(run, options, "status", None)
    _operate(identity_run(), options, "status", None)
    assert identity_run().custody.value["clients"]["status"]["next"]["published_at"] is not None


def test_uncertain_refusal_stops_retirement_and_can_resume(identity_run, monkeypatch):
    duty = "service-gateway"
    run = _install(identity_run)
    run.rotate(duty)
    new = run.custody.records("next")[duty]
    identity_run.keycloak.uses[new.client_id] = 5
    with monkeypatch.context() as patch:
        patch.setattr("onprem_keycloak.credential_accepted", _outage)
        with pytest.raises(DeploymentInputError, match="outage"):
            run.retire(duty)
    assert [bool(item) for item in identity_run.store.versions[duty]] == [True, True]
    assert len(identity_run.keycloak.clients) == 4
    identity_run().retire(duty)
    assert len(identity_run.keycloak.clients) == 3


@pytest.mark.parametrize("duty", ["browser", "service-gateway"])
@pytest.mark.parametrize(
    ("status", "error", "expected"),
    [
        (200, None, None),
        (200, "invalid_client", None),
        (401, "invalid_client", False),
        (401, "unauthorized_client", False),
        (400, "invalid_client", False),
        (500, "invalid_client", None),
        (503, None, None),
        (429, None, None),
        (401, None, None),
        (400, "invalid_request", None),
        (302, None, None),
    ],
)
def test_only_an_explicit_rejection_is_a_refused_credential(duty, status, error, expected):
    from onprem_keycloak_client import ClientRecord, KeycloakResponse, credential_accepted, realm_plan

    identifiers = dict.fromkeys(("realm", "realm_administrator", "application_administrator"), "synthetic")
    records = {name: ClientRecord(name, name) for name in ("browser", "status", "service-gateway")}
    plan = realm_plan(identity_settings(), "portal.example.invalid", identifiers, records)

    class Transport:
        def request(self, *_, **__):
            return KeycloakResponse(status, {"error": error} if error else None)

    if expected is None:
        with pytest.raises(DeploymentInputError, match="no clear answer"):
            credential_accepted(Transport(), plan, duty, duty, "synthetic")
    else:
        assert credential_accepted(Transport(), plan, duty, duty, "synthetic") is expected


@pytest.mark.parametrize(
    ("data", "accepted"),
    [({"access_token": "synthetic"}, True), ({"access_token": ""}, False), ({"access_token": 1}, False), ([], False)],
)
def test_service_acceptance_needs_an_issued_token(data, accepted):
    from onprem_keycloak_client import KeycloakResponse, credential_accepted

    transport = SimpleNamespace(request=lambda *_, **__: KeycloakResponse(200, data))
    plan = SimpleNamespace(realm="synthetic")
    if accepted:
        assert credential_accepted(transport, plan, "service-gateway", "client", "synthetic")
    else:
        with pytest.raises(DeploymentInputError, match="no clear answer"):
            credential_accepted(transport, plan, "service-gateway", "client", "synthetic")


@pytest.mark.parametrize("duty", ["browser", "service-gateway"])
def test_service_retirement_waits_until_every_old_proof_expired(identity_run, monkeypatch, duty):
    run = _install(identity_run)
    old = run.plan.clients[duty]
    run.rotate(duty)
    identity_run.keycloak.uses[run.custody.records("next")[duty].client_id] = 5
    waited = []
    destroy = identity_run.store.destroy

    def destroying(*arguments):
        assert not identity_run.keycloak.clients[old.uuid]["enabled"]
        waited.append(sum(identity_run.slept))
        destroy(*arguments)

    monkeypatch.setattr(identity_run.store, "destroy", destroying)
    run.retire(duty)
    # The verifier accepts a proof for its maximum lifetime and a clock tolerance of 10 seconds.
    assert waited[0] >= 300 + 2 * 10 if duty.startswith("service-") else waited == [0]
    assert max(identity_run.slept, default=0) <= 60


def test_retained_credential_that_keycloak_refuses_is_not_ready(identity_run):
    run = _install(identity_run)
    identity_run.keycloak.clients[run.plan.clients["status"].uuid]["secret"] = "changed-outside-the-installer"
    with pytest.raises(DeploymentInputError, match="retained client credential differs"):
        identity_run().publish_active()


def test_migration_removes_only_jobs_of_this_installation():
    from onprem_keycloak import _Cluster
    from onprem_keycloak_kube import OWNER_LABEL

    jobs = {"earlier": "installation", "foreign": "another-installation"}

    class Access:
        def kubectl(self, *args, **_):
            if args[:2] == ("delete", "job"):
                selector = args[args.index("-l") + 1] if "-l" in args else None
                for name, owner in list(jobs.items()):
                    if "--all" in args or selector == f"{OWNER_LABEL}={owner}" or name in args:
                        del jobs[name]
            elif args[0] == "apply":
                raise DeploymentInputError("stop after the cleanup")

    lease = SimpleNamespace(renew=lambda: None)
    cluster = _Cluster(Access(), {}, lease, identity_settings(), "installation", "image")
    with pytest.raises(DeploymentInputError, match="stop after"):
        cluster.migrate("bigrae-install-new", "synthetic", "synthetic")
    assert jobs == {"foreign": "another-installation"}


def test_installer_login_does_not_count_as_consumer_use(identity_run):
    run = _install(identity_run)
    identity_run.keycloak.uses["bigrae-status-2"] = 9
    run.rotate("status")
    with pytest.raises(DeploymentInputError, match="has not used"):
        run.retire("status")


def test_unused_rotation_closes_the_old_client_after_its_deadline(identity_run, monkeypatch):
    run = _install(identity_run)
    old = run.plan.clients["service-gateway"]
    secret = identity_run.keycloak.client_secret(old)
    run.rotate("service-gateway")
    late = time.time() + 601
    monkeypatch.setattr("onprem_keycloak.time.time", lambda: late)
    with pytest.raises(DeploymentInputError, match="overlap ended"):
        run.retire("service-gateway")
    assert not identity_run.keycloak.accepts(old.client_id, secret)
    identity_run().verify()


def test_changed_secret_store_is_refused(identity_run):
    run = _install(identity_run)
    identity_run.store.versions["status"].append({"client_id": "foreign"})
    with pytest.raises(DeploymentInputError, match="foreign version"):
        run.rotate("status")
    identity_run.store.versions["browser"][0] = None
    with pytest.raises(DeploymentInputError, match="missing or changed"):
        identity_run().publish_active()


@pytest.mark.parametrize(
    ("mode", "client"),
    [("install", "browser"), ("rotate-client", ""), ("rotate-client", "undeclared"), ("other", "browser")],
)
def test_only_declared_operations_are_accepted(tmp_path, mode, client):
    from onprem_keycloak import IdentityRunOptions, _selected_duty

    options = IdentityRunOptions(tmp_path, tmp_path, tmp_path, "", "", "", mode=mode, client=client)
    with pytest.raises(DeploymentInputError):
        _selected_duty(options, identity_settings())


def test_private_password_maps_are_exact_and_not_repeated(tmp_path):
    from onprem_keycloak import _password_map

    source = tmp_path / "values.json"

    def read(value):
        source.write_text(json.dumps(value))
        source.chmod(0o600)
        return _password_map("file:values.json", tmp_path, {"first", "second"}, 16)

    good = {"first": "synthetic-value-one", "second": "synthetic-value-two"}
    assert read(good) == good
    for bad in (
        {"first": good["first"]},
        {**good, "third": "synthetic-value-three"},
        {"first": "short", "second": good["second"]},
        {"first": good["first"], "second": good["first"]},
    ):
        with pytest.raises(DeploymentInputError) as error:
            read(bad)
        assert "synthetic" not in str(error.value)
