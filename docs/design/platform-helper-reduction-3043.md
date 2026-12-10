# Platform helper reduction

This design covers [issue #3043](https://github.com/OpenRAE/bigrae/issues/3043)
and its [acceptance proof](https://github.com/OpenRAE/bigrae/issues/3043#issuecomment-7571601788).
The source baseline is `b3f58bf1e`.
The [repository README](../../README.md) and [architecture handbook](../technical/architecture.md)
describe the product purpose. This checkout has no `PURPOSE.md`.

BigRAE gives operators a self-service platform for authorized exercises with isolated workloads.
This reduction removes internal code that serves neither a live path nor a supported contract.
Application services continue to own cross-layer operations. Shared contracts stay under `shared`.
The import rules in `.importlinter` and the ADR guard continue to enforce those boundaries.
The reduction requires no new architecture rule, data flow, authority, or ADR.

Keep documented interfaces that provide a current capability or operator action.
Use current requirements and call paths to distinguish contracts from stale examples.
A historical reference alone does not require the old implementation.

## Keep these contracts

Paths for Python code and platform tests are relative to `shifter/shifter_platform/`.

| Candidate | Reason to keep it | Evidence to preserve |
| --- | --- | --- |
| `cms/scenarios/run_capability.py` | The [approved #1579 plan](https://github.com/OpenRAE/bigrae/issues/1579#issuecomment-4964517514) specifies `get_run_capability` as an internal catalog-model projection. Its acceptance criteria require the bounded Python representation. ADR-034-R2 allows packs without images and parameterized experiments. | Keep `tests/cms/test_image_optional_packs.py` and `tests/shared/raes/test_runs.py`. Catalog list, HTTP detail, and launch continue through their existing paths. |
| `ctf/services/communication/cutover.py::resume_migrated_schedule` | [ADR-065](../adr/065-retire-legacy-ctf-notification-writes.md) requires explicit recovery with the mapped campaign and occurrence key. The [operator reference](../technical/shifter_platform/ctf-communications.md) names this function as the recovery entry point. The legacy notification UUID is also the primary key of its mapping. | Keep the activation, email and occurrence checks in `tests/ctf/test_communication_cutover.py` and replay checks in `tests/ctf/test_communication_occurrence.py`. The recovery service passes the original actor, due time, and occurrence key to `schedule_declaration`. |
| `shared/cloud/__init__.py::get_queue_publisher` | The [cloud adapter reference](../technical/dev/cloud-adapters.md#platform-adapters) documents the factory for the provider-neutral `QueuePublisher` contract. The installation bundle declares `QUEUE_PUBLISHER` in `shifter/installation/_bundle_common.py`. This factory makes that capability available under the adapter selection rules of [PLAT-2005](../requirements/PLAT-2005/requirement.md). | Keep the AWS and GCP cases in `tests/shared/cloud/test_factory.py`. Keep provider selection and capability refusal at the factory. |

Record these exact retention reasons in the issue during delivery.
A later contract retirement needs its own decision and evidence.

## Remove these internal helpers

| Location | Candidate | Boundary to preserve |
| --- | --- | --- |
| `cms/services/_common.py` | `_validate_nonneg_int_id`, `_validate_listing_user`, `_validate_nonempty_str`, `_validate_positive_int` | Keep `_validate_caller_user` and its range and catalog callers. |
| `cms/scenario_editor/_common.py` | `validate_user`, `audit_scenario_change` | Keep `ScenarioEditorError`. Authoring admission uses `cms/services/_content_authority.py`. Scoped metadata and registration write through `shared.audit`. |
| `cms/services/_range_lease.py` | `get_range_lease_projection` | Keep `_projection` for `get_mission_control_range_lease` and `extend_mission_control_range`. |
| `cms/credential_encryption.py` | `_encrypt_value`, `_decrypt_value`, `_transform_sensitive` | Keep the field classes and their import paths. Migration 0028 defines its own transform. Migration 0065 imports the shared transform. |
| `cms/models/catalogs.py` | `OperatingSystem.get_for_extension` | Keep the `OperatingSystem` table, extension field, and default query behavior. The queryset method and its normalizer lose their sole application caller with the wrapper. |
| `cms/models/scenarios.py` | `RaesPackageSource.is_conformance_passed` | Keep stored conformance and the catalog launchability decision. |
| `cms/post_deploy_smoke/github_issue.py` | Module | Keep the workflow's `actions/github-script` issue reporting and the other smoke helpers. |
| `config/_env_manifest.py` | `manifest_is_current` | Keep `generate_env_manifest`, the committed manifest, and the drift check. |
| `ctf/exceptions.py` | `CTFNotificationError` | Keep active communication errors and their response mapping. |
| `ctf/models/_base.py` | `SoftDeleteManager.deleted_only`, `SoftDeleteManager.with_deleted` | Keep the default soft-delete filter and use `all_objects` for queries that include deleted rows. |
| `ctf/models/event.py` | `CTFEvent.is_paused`, `CTFEvent.is_upcoming` | Keep event state fields and transition rules. |
| `ctf/models/scheduled_task.py` | `CTFScheduledTask.requeue_for_resume`, `CTFScheduledTask.mark_completed` | Keep `requeue_if_claimed` for interruption and `complete_if_claimed` for completion. |
| `ctf/services/authorization.py` | `_actor_id_is_platform_admin`, `events_with_capability`, `assert_actor_owns_event` | Keep live event action admission and scoped collection checks. |
| `ctf/services/communication/campaigns.py` | `_legacy_workspace_id` | Keep campaign scope and recipient admission. |
| `ctf/services/event/staff.py` | `actor_has_event_capability` | Keep current event action admission and the resolver referenced by ADR-058-R4. |
| `ctf/services/participant/lifecycle.py` | `_set_ctf_participant_profile`, `_clear_ctf_participant_profile` | Keep event-scoped participant identity, eligibility, and account lifecycle. |
| `engine/models/_range.py` | `Range.get_instance_by_role`, `Range.standup_duration`, `Range.get_destroyable_for_user`, `Range.kali_private_ip`, `Range.victim_private_ip` | Keep persisted range fields, active queries, and lifecycle and connection services. |
| `engine/models/_request.py` | `Instantiation.is_destroyed` | Keep the stored destruction timestamp and lifecycle transitions. |
| `engine/models/_subnet.py` | `Subnet.instance_uuids` | Keep stored specifications and live spec readers. |
| `management/models.py` | `UserProfile.is_standard_user` | Keep profile persistence and active role checks. |
| `management/services.py` | `create_user_profile`, `log_activity` | Keep profile creation through live services and audit writes through `shared.audit`. Keep historical activity data. |
| `mission_control/guacamole_session.py` | `_bootstrap_actor_fingerprint` | Keep principal-bound session issuance and sanitized logging. |
| `mission_control/views/_credentials.py` | Module | Keep the credential routes in `mission_control/urls.py` and `mission_control/api/urls.py`, their mounted views, and CMS credential services. |
| `mission_control/views/_guacamole_bootstrap.py` | `_authenticated_user_id` | Keep bootstrap authority and session lifecycle. |
| `shared/authorization/policy.py` | `authorized_requests` | Keep `require_authorization` and fail-closed scoped batch checks in live paths. |
| `shared/authorization/relationships.py` | `RelationshipChange` | Keep provider tuple contracts and concrete relationship operations. |
| `shared/remote_access.py` | `openvpn_binding_available` | Keep binding parsing and live ownership and readiness checks. |
| `shared/raes/sdl_validation.py` | Module | Keep pack validation, checked package loading, and no-dispatch realizability. |
| `shared/range_lifecycle_capability.py` | `is_lossless_pausable` | Keep the capability matrix and live range-level pause admission. |
| `shared/schemas/registry.py` | `resolve_catalog_slug` | Keep live slug-to-schema lookup and the migration's separate legacy mapping. Keep NGFW code outside this reduction. |
| `shared/uploads/inspection.py` | `FileFormat.magic_bytes` | Keep signature offsets, format matching, and upload admission. |

An import, export, or constant used only by a removed helper can also leave after a reference check.
Framework hooks, test seams, and the neighboring reduction issues stay outside this scope.
A newly found runtime caller, migration reference, or supported contract stops removal of that candidate.

## Support code left without a caller

| Listed removal | Direct follow-through |
| --- | --- |
| `cms.scenario_editor._common.validate_user` | Remove `shared.auth.validate_cms_authoring_user` and its dedicated tests. Keep `can_edit_cms_authoring`, the mounted CMS permissions, and native service authorization. |
| `OperatingSystem.get_for_extension` | Remove `OperatingSystemQuerySet.for_extension` and `normalize_file_extension`. Use Django's automatic default manager after confirming equivalent queries and no migration drift. |
| CMS credential encryption wrappers | Import the shared field base directly. The encryption tests use the shared prefix constant. |
| Range model projections | Remove unused role, IP, and status projections and their private Engine re-exports. Keep the instance UUID lookup used by the model and terminal service. Keep the status fields on the separate API `RangeContext` contract. |
| `UserProfile.is_standard_user` | Remove the deprecated `UserProfile.is_ctf_organizer` and `UserProfile.is_ctf_participant` properties. Keep the active predicates in `shared.auth`, event authority in `ctf/bridges.py`, and the corresponding public response fields. |
| `management.services.log_activity` | Remove `ActivityLog.log`. Keep the `ActivityLog` model, table, historical records, and read behavior. Keep the profile and principal reconciliation signal in `management/apps.py`. |
| `_authenticated_user_id` | Remove its private exception `_BootstrapViewError`. Keep credential resolution and error responses through the mounted bootstrap views. |
| `resolve_catalog_slug` | Remove the unused runtime `LEGACY_DOTTED_PATH_TO_SLUG` map. Preserve the independent mapping used by CMS migration 0030 in both directions. |
| CTF scheduled task helpers | The scheduler selects due work by status and time. Remove the unused `is_due` property and keep the API test on the stored status and due time. |
| Participant lifecycle | Remove the retired resend facade and service. Keep the mounted route's 410 response and the live password issuance service. |
| Shared authoring and lifecycle guards | Remove the unused HTML decorators. Keep `can_edit_cms_authoring`, the participant predicate, and the lifecycle verb policy used by the API. |

## Test and reference boundaries

Remove only cases or assertions specific to a deleted helper.
In `tests/ctf/test_event_lifecycle_api.py`, use a completed task fixture for the run-now rejection.
Remove the obsolete transition from the model parametrization.
Keep scheduler completion and stale-claim tests on the claim-fenced path.

In `tests/config/test_env_manifest.py`, compare `MANIFEST_PATH` contents with
`render_manifest_json(collect_env_bindings())`. Keep the hint for stale or missing output.
In the upload and smoke test modules, keep cases and assertions that exercise the surviving behavior.
Keep encryption round trips, idempotency, legacy plaintext reads, and malformed ciphertext rejection through the field or shared encryption code.

Remove the comparison to the deleted `events_with_capability` helper.
Keep live event authority coverage, including revoked staff and provider failure.
Use mounted target discovery tests for admission before pagination.

Keep the live schema lookup assertion in `tests/shared/test_transplanted_helpers.py`.
Keep catalog and persisted slug lookup tests. Exercise migration 0030 through database setup.

Remove extension lookup and legacy activity writer cases in the CMS and Mission Control model tests.
Keep the activity log data and string representation assertions with direct model fixtures.
Keep the UUID tests in `tests/engine/services/test_range_projection.py`.
Keep asset-key normalization and upload signature offset tests.

Keep the governing requirement statements.
Update scheduler traceability in [CTF-1001](../requirements/CTF-1001/requirement.md)
to cite the claim-fenced path.
Update [CTF-604](../requirements/CTF-604/requirement.md) traceability to cite the
live event role change in `ctf/services/participant/moderation.py::set_participant_role`.
Trace links must name present code that implements the stated requirement.

Remove the old audit helper from the [Management reference](../technical/shifter_platform/management.md).
Point the audit obligation in `.specify/memory/constitution.md` to `shared.audit`.
Keep its existing oversight and audit requirements.

Update current communications references to point to
`ctf/services/communication/targets.py` for target discovery and
`ctf/services/communication/read_admission.py` for campaign read admission.

Clear stale `sdl_validation` references in semantic admission text and docstrings.
The current paths are `cms/scenarios/pack_validation.py`, `shared/raes/json_ingress.py`,
`shared/raes/package_loader.py`, and `shared/raes/realizability.py`.
Use the reference search to check other maintained text.
Keep dated preflights, ADR-019 reduction summaries, and changelog entries that describe past work.

## Acceptance checks

Check every listed name and each removed module's import path against the candidate tree.
Include string dispatch, model metadata, migrations, settings, templates, workflows, charts, and maintained prose.
Inspect imports and exports, and check private names within each module.
A name match in another module can belong to a different object.

Run targeted suites for each affected app.
Collect and run every edited test module that still contains tests.
The checks below cover live behavior close to the reduction.

| Boundary | Representative evidence |
| --- | --- |
| CMS registration, catalog and admission | `tests/cms/test_image_optional_packs.py`, `test_catalog_api.py`, `test_pack_validation.py`, `test_scenario_realizability.py` and `tests/shared/raes/test_runtime_target.py`. A pack without images registers and appears in the catalog. Missing required supply can still fail assessment. Assessment cannot dispatch. |
| CMS authorization and launchability | Use `tests/cms/test_content_ingestion.py` for authorized registration and an unavailable object-backed entry. Use `tests/cms/test_catalog_presentation.py` for a launchable entry. Use `tests/cms/test_raes_range_create.py` for refusal to launch a pending scenario. |
| CMS service, models and persisted credentials | `tests/cms/test_range_lease.py`, `test_models_operating_system.py`, and `test_credential_encryption.py`. In PostgreSQL, run `tests/cms/services/test_principal_devices.py::test_nested_secret_migration_encrypts_retained_and_retired_cms_specs` for migration 0065 and encrypted readback. |
| Config and smoke | `tests/config/test_env_manifest.py` and the surviving cases in `tests/mission_control/test_post_deploy_smoke_modules.py`. The committed manifest matches the renderer. The workflow retains issue reporting. |
| CTF authorization, lifecycle and recovery | `tests/ctf/test_event_lifecycle_api.py`, `test_models.py`, `test_communication_rest.py`, `test_communication_cutover.py`, `test_services/test_participant.py`, and `test_services/test_scheduler_claim_fence.py`. In `test_communication_native_console.py`, check live policy ceilings, evaluator failure, and denial before pagination. |
| Engine and Mission Control | `tests/cms/test_services_range_lifecycle.py`, `tests/engine/test_range_pause_resume_capability.py`, `tests/mission_control/test_engine_models.py`, `test_models.py`, `test_guacamole_bootstrap_lifecycle.py`, and `test_views_guacamole.py`. Check mounted access, lifecycle and connection behavior. |
| Management and shared contracts | `tests/management/test_services.py`, `test_apps.py`, `test_credential_api.py`, `tests/shared/test_remote_access.py`, `tests/shared/test_transplanted_helpers.py`, `tests/shared/schemas/test_registry.py`, `tests/shared/uploads/test_inspection.py`, and `tests/shared/cloud/test_factory.py`. Keep identity, scope, schema lookup, signature behavior, and provider selection. |

For a negative control, temporarily change the generated manifest.
Verify that the unchanged drift test fails. Restore the manifest and rerun the test.
In a focused scheduler mutation, omit the claim-token check.
Verify that the stale-claim test fails, then restore the candidate.

Use the platform quality commands in `.github/workflows/_quality.yml`.
Run Ruff lint and format checks, mypy with the CI test settings, and both import checks.
Run Django migration drift and API contract checks.
Compare mounted routes and the public contract against the base.
Run `python3 scripts/adr_guard/adr_guard.py --all --level ci` from the repository root.
The full platform suite runs in CI.

## Open decisions

None for this design. The delivery records the contract-backed exceptions in #3043.
