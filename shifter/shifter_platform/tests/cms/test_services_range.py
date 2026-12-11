"""Behavior tests for CMS range services (list_ranges, get_range, create_range).

Drives the real services against real ``RangeInstance`` rows and the full
hydrate -> engine -> persist stack (engine ECS is unconfigured in the test
settings, so provisioning is a no-op and no cloud mock is needed), instead of
patching ``RangeInstance.objects`` / the engine call / the scenario loader.
"""

from datetime import timedelta

import pytest
from django.contrib.auth import get_user_model
from django.utils import timezone

from cms import services
from cms.exceptions import CMSError
from cms.models import RangeInstance

pytestmark = pytest.mark.django_db

User = get_user_model()


@pytest.fixture
def user(db):
    return User.objects.create_user(username="cms-range@example.com", email="cms-range@example.com")


def _range_instance(user, *, range_id=None, scenario_id="basic", status="provisioning", agent=None, range_source=None):
    from workspaces.services import resolve_personal_workspace

    kwargs = {
        "scenario_id": scenario_id,
        "user_id": user.id,
        "range_id": range_id,
        "status": status,
        "agent": agent,
        "workspace_id": resolve_personal_workspace(user).workspace_id,
    }
    if range_source is not None:
        kwargs["range_source"] = range_source
    return RangeInstance.objects.create(**kwargs)


class TestCreateRangeValidation:
    def test_raises_for_unknown_scenario(self, user, make_agent):
        agent = make_agent(user)
        with pytest.raises(CMSError, match=r"not found|scenario"):
            services.create_range(user, "nonexistent_scenario", {"windows": agent.id})

    def test_legacy_agent_shape_does_not_control_raes_topology(self, user, hydratable_scenario):
        result = services.create_range(user, hydratable_scenario.scenario_id, {"windows": 999999})
        assert result.scenario_id == hydratable_scenario.scenario_id

    def test_raises_for_non_launchable_raes_scenario(self, user, make_agent):
        from cms.models import RaesPackageSource

        agent = make_agent(user)
        RaesPackageSource.objects.create(
            scenario_id="example-pending",
            contract_kind="raes",
            contract_profile="shifter",
            package_ref="scenario-dev/example/content-packages/example",
            package_version="1.0.0",
            package_digest="sha256:" + "a" * 64,
            conformance_status="pending",
            registered_by=user,
        )
        with pytest.raises(CMSError, match="not available for launch"):
            services.create_range(user, "example-pending", {"windows": agent.id})


class TestCreateRangeBehavior:
    def test_creates_engine_range_in_provisioning(self, user, make_agent, hydratable_scenario):
        from engine.models import Range as EngineRange

        services.create_range(user, hydratable_scenario.scenario_id, {"windows": make_agent(user).id})
        # The engine side persisted a real Range for this user in PROVISIONING.
        eng = EngineRange.objects.filter(user=user).first()
        assert eng is not None
        assert eng.status == EngineRange.Status.PROVISIONING

    def test_persists_a_range_instance_record(self, user, make_agent, hydratable_scenario):
        agent = make_agent(user)
        services.create_range(user, hydratable_scenario.scenario_id, {"windows": agent.id})
        ri = RangeInstance.objects.get(user_id=user.id)
        assert ri.scenario_id == hydratable_scenario.scenario_id
        assert ri.agent_id is None

    def test_records_an_audit_row(self, user, make_agent, hydratable_scenario):
        from shared.models import AuditLog

        before = AuditLog.objects.count()
        services.create_range(user, hydratable_scenario.scenario_id, {"windows": make_agent(user).id})
        assert AuditLog.objects.count() > before

    # The old synchronous "provider dispatch failed -> owned range FAILED" path
    # no longer exists: dispatch enqueues a launch intent and the drainer owns
    # provider-dispatch failure (DLQ -> FAILED), covered by
    # tests/engine/test_provisioner_launch_outbox.py (ADR-043-R2, #1833).


class TestCreateRangeReturn:
    @pytest.fixture
    def created(self, user, make_agent, hydratable_scenario):
        agent = make_agent(user, name="Windows Agent")
        ctx = services.create_range(user, hydratable_scenario.scenario_id, {"windows": agent.id})
        return ctx, agent

    def test_returns_range_context(self, created):
        from shared.schemas.range import RangeContext

        ctx, _ = created
        assert isinstance(ctx, RangeContext)

    def test_range_context_has_request_id_and_no_range_id(self, created):
        ctx, _ = created
        assert ctx.request_id is not None
        assert ctx.range_id is None

    def test_range_context_scenario_and_user(self, created, user, hydratable_scenario):
        ctx, _ = created
        assert ctx.scenario_id == hydratable_scenario.scenario_id
        assert ctx.user_id == user.id

    def test_range_context_has_no_legacy_agent_projection(self, created):
        ctx, _ = created
        assert ctx.agent_name == ""

    def test_range_context_status_is_provisioning(self, created):
        from shared.enums import ResourceStatus

        ctx, _ = created
        assert ctx.status == ResourceStatus.PROVISIONING

    def test_range_context_has_no_legacy_topology_projection(self, created):
        ctx, _ = created
        assert ctx.instances == []


class TestRangeSourceAdmission:
    """Per-source admission: a user can hold one MC range and one CTF range simultaneously.

    These are the primary behavior tests for issue #450. They drive the real
    create_range / get_active_range stack against real DB rows so the admission
    filter and the persistence of range_source are both exercised.
    """

    def test_user_with_mc_range_can_create_ctf_range(self, user, make_agent, hydratable_scenario):
        """Active MC range must not block a CTF range creation (root-cause fix)."""
        from shared.enums import RangeSource

        agent = make_agent(user)
        # Create a MC range (default)
        services.create_range(user, hydratable_scenario.scenario_id, {"windows": agent.id})
        # Creating a CTF range must succeed even though an MC range is active.
        result = services.create_range(
            user,
            hydratable_scenario.scenario_id,
            {"windows": agent.id},
            range_source=RangeSource.CTF,
            remote_access_teardown_at=timezone.now() + timedelta(days=1),
        )
        assert result is not None

    def test_second_mc_range_still_blocked(self, user, make_agent, hydratable_scenario):
        """Same-source MC admission is unchanged: second MC range is rejected."""
        agent = make_agent(user)
        services.create_range(user, hydratable_scenario.scenario_id, {"windows": agent.id})
        with pytest.raises(CMSError, match="already have an active range"):
            services.create_range(user, hydratable_scenario.scenario_id, {"windows": agent.id})

    def test_second_ctf_range_still_blocked(self, user, make_agent, hydratable_scenario):
        """Same-source CTF admission is unchanged: second CTF range is rejected."""
        from shared.enums import RangeSource

        agent = make_agent(user)
        services.create_range(
            user,
            hydratable_scenario.scenario_id,
            {"windows": agent.id},
            range_source=RangeSource.CTF,
            remote_access_teardown_at=timezone.now() + timedelta(days=1),
        )
        teardown_at = timezone.now() + timedelta(days=1)
        with pytest.raises(CMSError, match="already have an active range"):
            services.create_range(
                user,
                hydratable_scenario.scenario_id,
                {"windows": agent.id},
                range_source=RangeSource.CTF,
                remote_access_teardown_at=teardown_at,
            )

    def test_get_active_range_bare_call_returns_mc_range(self, user):
        """Bare get_active_range(user) keeps MC semantics (backward-compat)."""
        _range_instance(user, range_id=1, status="ready")  # MC default
        result = services.get_active_range(user)
        assert result is not None

    def test_get_active_range_mc_does_not_return_ctf_range(self, user):
        """get_active_range(user, MISSION_CONTROL) must ignore CTF rows."""
        from shared.enums import RangeSource

        _range_instance(user, range_id=1, status="ready", range_source=RangeSource.CTF.value)
        result = services.get_active_range(user, RangeSource.MISSION_CONTROL)
        assert result is None

    def test_get_active_range_ctf_returns_ctf_range(self, user):
        """get_active_range(user, CTF) must return a CTF-sourced row."""
        from shared.enums import RangeSource

        _range_instance(user, range_id=1, status="ready", range_source=RangeSource.CTF.value)
        result = services.get_active_range(user, RangeSource.CTF)
        assert result is not None

    def test_get_active_range_separates_mc_and_ctf_rows(self, user):
        """With both sources active, each get_active_range(user, source) returns its own row."""
        from shared.enums import RangeSource

        mc_ri = _range_instance(user, range_id=1, status="ready")
        ctf_ri = _range_instance(user, range_id=2, status="ready", range_source=RangeSource.CTF.value)

        mc_result = services.get_active_range(user, RangeSource.MISSION_CONTROL)
        ctf_result = services.get_active_range(user, RangeSource.CTF)

        assert mc_result is not None
        assert ctf_result is not None
        assert mc_result.range_id == mc_ri.range_id
        assert ctf_result.range_id == ctf_ri.range_id

    def test_range_source_defaults_to_mission_control_on_model(self, user):
        """RangeInstance.range_source defaults to 'mission_control' for new rows."""
        from shared.enums import RangeSource

        ri = _range_instance(user, range_id=1)
        ri.refresh_from_db()
        assert ri.range_source == RangeSource.MISSION_CONTROL.value

    def test_create_range_persists_ctf_source(self, user, make_agent, hydratable_scenario):
        """create_range(range_source=CTF) persists 'ctf' on the RangeInstance row."""
        from shared.enums import RangeSource

        agent = make_agent(user)
        services.create_range(
            user,
            hydratable_scenario.scenario_id,
            {"windows": agent.id},
            range_source=RangeSource.CTF,
            remote_access_teardown_at=timezone.now() + timedelta(days=1),
        )
        ri = RangeInstance.objects.get(user_id=user.id)
        assert ri.range_source == RangeSource.CTF.value

    def test_create_range_default_persists_mc_source(self, user, make_agent, hydratable_scenario):
        """create_range() with no range_source persists 'mission_control' on the row."""
        from shared.enums import RangeSource

        agent = make_agent(user)
        services.create_range(user, hydratable_scenario.scenario_id, {"windows": agent.id})
        ri = RangeInstance.objects.get(user_id=user.id)
        assert ri.range_source == RangeSource.MISSION_CONTROL.value


class TestActiveRangeConstraintBackstop:
    """The DB constraint is the race-proof backstop behind the friendly pre-check (#307).

    ``_reserve_active_range_slot`` runs the atomic Request + RangeInstance
    reservation and translates the partial-unique-constraint violation a losing
    concurrent caller hits into the authored CMSError. Driven directly against
    real rows (no first-party seam patched, per ADR-019); the
    ``test_range_create_concurrency`` module proves the real threaded race on
    PostgreSQL.
    """

    def test_reservation_translates_constraint_collision_without_orphan_request(self, user):
        from cms.models import Request
        from cms.services._range_launch_common import _reserve_active_range_slot
        from shared.enums import RangeSource
        from workspaces.services import resolve_personal_workspace

        workspace_id = resolve_personal_workspace(user).workspace_id

        def _persist(cms_request):
            return RangeInstance.objects.create(
                workspace_id=workspace_id,
                request=cms_request,
                scenario_id="basic",
                user_id=user.id,
                range_source=RangeSource.MISSION_CONTROL.value,
            )

        # First reservation takes the (user, MISSION_CONTROL) slot.
        _reserve_active_range_slot(user, RangeSource.MISSION_CONTROL, _persist, workspace_id)
        requests_before = Request.objects.filter(user=user).count()

        # A second reservation collides on the active-range constraint; the named
        # violation is translated to the authored CMSError and the whole atomic
        # rolls back, so no orphan Request is left behind.
        with pytest.raises(CMSError, match="already have an active range"):
            _reserve_active_range_slot(user, RangeSource.MISSION_CONTROL, _persist, workspace_id)

        assert Request.objects.filter(user=user).count() == requests_before
        assert RangeInstance.objects.filter(user_id=user.id).count() == 1

    def test_unrelated_integrity_error_is_not_swallowed(self):
        """Only the named/active-range collision translates; other IntegrityErrors propagate."""
        from django.db import IntegrityError

        from cms.services._range_launch_common import _is_active_range_conflict

        assert _is_active_range_conflict(IntegrityError("NOT NULL constraint failed: cms_request.user_id")) is False


class TestCreateRangeLiveFireGate:
    """Issue #1348 / ADR-030: normal live-fire ranges may only use the approved
    GCE VM range-cell backend. GDC VM Runtime is denied before reservation."""

    def test_denies_gdc_backend_before_reservation(self, user, make_agent, hydratable_scenario, settings, monkeypatch):
        from engine.models import Range as EngineRange
        from shared.range_instantiation_policy import POLICY_DENIAL_CODE

        settings.CLOUD_PROVIDER = "gcp"
        monkeypatch.setenv("GCP_RANGE_BACKEND", "gdc")
        agent = make_agent(user)

        with pytest.raises(CMSError, match=r"not an approved live-fire|GCE VM range-cell") as exc:
            services.create_range(user, hydratable_scenario.scenario_id, {"windows": agent.id})

        # The stable ADR-039 permanent-denial code rides on CMSError.details (#1348).
        assert exc.value.details.get("code") == POLICY_DENIAL_CODE
        # Fail-closed BEFORE reservation: no RangeInstance row, no engine Range.
        assert not RangeInstance.all_objects.filter(user_id=user.id).exists()
        assert not EngineRange.objects.filter(user=user).exists()

    def test_denies_unknown_backend_with_prerequisite_code(
        self, user, make_agent, hydratable_scenario, settings, monkeypatch
    ):
        # A malformed selector fails closed with the distinct prerequisite code, not
        # the permanent policy code -- a config error is not permission to try GDC (#1348).
        from shared.range_instantiation_policy import PREREQUISITE_DENIAL_CODE

        settings.CLOUD_PROVIDER = "gcp"
        monkeypatch.setenv("GCP_RANGE_BACKEND", "bogus")
        agent = make_agent(user)

        with pytest.raises(CMSError) as exc:
            services.create_range(user, hydratable_scenario.scenario_id, {"windows": agent.id})

        assert exc.value.details.get("code") == PREREQUISITE_DENIAL_CODE
        assert not RangeInstance.all_objects.filter(user_id=user.id).exists()

    def test_denies_gdc_via_plane_alias(self, user, make_agent, hydratable_scenario, settings, monkeypatch):
        settings.CLOUD_PROVIDER = "gcp"
        monkeypatch.delenv("GCP_RANGE_BACKEND", raising=False)
        monkeypatch.setenv("GCP_RANGE_PLANE", "gdc")
        agent = make_agent(user)

        with pytest.raises(CMSError, match=r"not an approved live-fire|GCE VM range-cell"):
            services.create_range(user, hydratable_scenario.scenario_id, {"windows": agent.id})

        assert not RangeInstance.all_objects.filter(user_id=user.id).exists()

    def test_admits_gce_backend(self, user, make_agent, hydratable_scenario, settings, monkeypatch):
        # gce is the approved live-fire backend; the gate admits and the create
        # proceeds. Engine dispatch is a no-op in the test posture (no ENGINE_TASK_*
        # config), so no first-party seam is mocked (ADR-019-R1).
        settings.CLOUD_PROVIDER = "gcp"
        monkeypatch.setenv("GCP_RANGE_BACKEND", "gce")
        agent = make_agent(user)

        services.create_range(user, hydratable_scenario.scenario_id, {"windows": agent.id})

        assert RangeInstance.objects.filter(user_id=user.id).exists()

    def test_admits_gce_by_default_when_selector_unset(
        self, user, make_agent, hydratable_scenario, settings, monkeypatch
    ):
        settings.CLOUD_PROVIDER = "gcp"
        monkeypatch.delenv("GCP_RANGE_BACKEND", raising=False)
        monkeypatch.delenv("GCP_RANGE_PLANE", raising=False)
        agent = make_agent(user)

        services.create_range(user, hydratable_scenario.scenario_id, {"windows": agent.id})

        assert RangeInstance.objects.filter(user_id=user.id).exists()

    def test_no_op_for_non_gcp_provider(self, user, make_agent, hydratable_scenario, settings, monkeypatch):
        # On AWS the GDC gate is a no-op even if a stale GCP selector lingers.
        settings.CLOUD_PROVIDER = "aws"
        monkeypatch.setenv("GCP_RANGE_BACKEND", "gdc")
        agent = make_agent(user)

        services.create_range(user, hydratable_scenario.scenario_id, {"windows": agent.id})

        assert RangeInstance.objects.filter(user_id=user.id).exists()
