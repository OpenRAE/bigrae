# S8 authorization surface inventory

This design records the test inventory for [issue #3045][issue] and its
[acceptance proof][proof]. Shifter uses current credentials, SQL resource
ancestry, and OpenFGA policy to control access to isolated cyber ranges.
[ADR-066][adr] assigns authorization to the services that own each operation.
The inventory lets maintainers review which surfaces those services protect.

The change removes the second copy of the inventory. It also changes two
runtime behaviors that the [runtime changes](#runtime-changes) section lists.
It does not change policy or any API contract.

## Inventory ownership

`shifter/shifter_platform/tests/contracts/identity_authorization_surfaces.json`
is the only file a contributor edits to classify an authorization surface.
The contract tests compare this file with production declarations and the
shared action catalog. Application code does not read the file.
Live admission stays in the views, middleware, and owning services.
An inventory test can find a missing classification. Service tests prove
admission, credential limits, and denials.

Paths in the rest of this design are relative to `shifter/shifter_platform`.

| Production source | Change |
| --- | --- |
| `cms/api/operation_policy.py` | Delete. Only tests import it. |
| `ctf/api/operation_policy.py` | Delete. Only tests import it. |
| `mission_control/api/operation_policy.py` | Delete. Only tests import it. |
| `engine/services/operation_policy.py` | Delete. Only tests import it. |
| `shared/authorization/operations.py` | Remove `OperationPolicy` and `dataclass`. Keep `scope_actions` and correct the module docstring. |

Only the CMS, CTF, and Mission Control modules use `OperationPolicy`.
`scope_actions` has live callers in `mission_control/api/_range_launch.py`,
`files.py`, `guacamole.py`, `ranges.py`, `resources.py`, and `uploads.py`.
These callers use it to enumerate actions during live authorization.
`CTF_DJANGO_ADMIN_POLICY` is already absent from the checkout.
No import-linter contract names the deleted modules.

## Decisions

The rule for each removed check is as follows. Keep a check that compares
the inventory with a live production source or the action catalog. Move map
data into the JSON only when a kept check needs it. Do not add a live
comparison that does not exist today.

| Decision | Rationale |
| --- | --- |
| D1. Put all inventory checks in `tests/contracts/test_identity_authorization_surfaces.py`. Delete `tests/ctf/test_authorization_operation_map.py` and `tests/shared/authorization/test_content_operation_coverage.py`. | One test module reads the one inventory. The live reads of the deleted modules move to it: `ctf.urls`, `ScheduledTaskType`, `TASK_HANDLERS`, and the action catalog. |
| D2. Delete `test_exact_operation_policy_values_match_the_reviewed_inventory`. | It compares the two copies. The acceptance proof requires its removal. |
| D3. Remove the 39 retired HTTP rows, `historical_baseline`, and `current_operation_count`. | Each test reader only asserts a stored literal or row shape. The live set comparison implies the count. The S8 cutover used the baseline as evidence. The [source inventory][baseline] keeps it at its revision. |
| D4. Remove the `disposition` field from HTTP rows. Change `schema` to `shifter.identity-authorization-surfaces/v2`. | `retained` and `added` refer to the removed baseline. No reader uses the field after D3. The row shape changes, so the version changes. No code reads the field. |
| D5. Keep non-HTTP `disposition` and the five retired non-HTTP rows. | The issue scope covers the retired HTTP rows only. The retired scheduler row in D8 uses the field. |
| D6. Compare HTTP rows only with `shared.api.contract.generate_openapi_document`. | The deleted tests read the stored `openapi/v1.json`. The CI quality job runs `manage.py api_contract --check`, which compares the stored and generated documents. |
| D7. Add one `browser-route` row for each named entry in `ctf.urls.urlpatterns`. | `NON_API_ROUTE_POLICY` has a live comparison with `ctf.urls`. The JSON has no browser route rows. |
| D8. Replace the aggregate `scheduler` row `ctf` with one row for each task type. | `CTF_SCHEDULED_EFFECT_POLICY` has a live comparison with `ScheduledTaskType` and `TASK_HANDLERS`. The aggregate row cannot keep it. |
| D9. Move the `CTF_COMMAND_POLICY` categories into the JSON. Each CTF command row has the decision `system_event` or `system_maintenance`. | The map is removed. The management command test compares every command file with the JSON, and the classification test checks each category. |
| D10. Retire the values of `CTF_EXTERNAL_EFFECT_POLICY`, `EXTERNAL_EFFECT_POLICY`, `DURABLE_EFFECT_POLICY`, and `CHANNEL_POLICY`. Add no JSON rows for them. Prove each authority claim with a behavior test at the owning boundary. | The maintainer decided this. Rows without a check would be a second copy in the one file. The [effect authority tests](#effect-authority-tests) section lists each claim and its test. |
| D11. Do not add resolver comparisons for CMS callbacks. Do not split the VPN callback row. | No current test compares these callbacks with the URL resolver. That check is new scope. |
| D12. Keep the scoreboard, recipient list, and scheduler value assertions. | They are existing checks of authority that has security effect. Each reads a row that stays in the JSON. |
| D13. Edit each current note that names a removed map. Bring each edited note into STE. Add one redirect sentence to the [architecture index][archindex] and the [design index][designindex]. | The maintainer decided this. The [note edits](#note-edits) section lists the notes. |
| D14. Drop the checks that read only map data. | These are the effect map key sets and value pins, the `principal` or `workload` value rule, `len(published) >= 114`, and the disjoint CMS and Mission Control keys. D10 removes their data. The live set check makes the count and the disjoint check redundant. |

## HTTP checks

Each HTTP row has exactly `path`, `method`, `operation_id`, and `authority`.
The `authority` object has exactly `decision`, `target`, and `scope`.

| Check | Rule | Replaces |
| --- | --- | --- |
| Live set | The set of `(path, method, operation_id)` triples equals the set from the generated OpenAPI document. Rows are unique. | The current baseline test and the three stored-schema set checks |
| Closed decision | The decision is `registered-action`, `authenticated-platform-contract`, or `exempt:cms_model_access`. Otherwise it is an action list. | The two placeholder bans |
| Action list | Split on `\|`. Each part is nonempty and is a code in `ACTION_CATALOG`. | The map action checks |
| Model access | A row under `/api/v1/model-access/` does not use `authenticated-platform-contract`. | The current ban, kept for new rows |
| Owned prefixes | Under `/api/v1/cms/`, `/api/v1/ctf/`, and `/api/v1/mission-control/`, the decision is an action list. The target is not `none`. The scope locator is not `none`. | The CMS and Mission Control coverage test |
| CTF exemption | Under `/api/v1/ctf/`, `exempt:cms_model_access` is also allowed. Its target and locator are `none`. | The CTF exemption check |
| CTF target | For a CTF action list, the target is `event`, `parent`, or `range`. Each action's catalog target type equals the target, unless the target is `parent`. | The CTF target check |
| CTF selector | A CTF row with more than one action has a selector from the allowed set. | The CTF selector check |
| CTF exemption pairing | A row that has actions and an exemption has the selector `publication_or_current_policy_or_participation`. Exemptions are `scoreboard_publication` or `cms_model_access`. | The CTF pairing check |
| Pinned rows | `ctf_events_scoreboard_retrieve` has `event.read\|event.participate` and exemption `scoreboard_publication`. `ctf_communications_recipients_list` has `event.manage_communications\|event.manage_participants` and selector `campaign_recipient_details`. | The two pinned assertions |

The allowed CTF selectors are `validated_parent_placement`, `file_audience`,
`campaign_recipient_details`, `publication_or_current_policy_or_participation`,
`content_image_audience`, and `organizer_alert_action`.

The scope of each row under the three prefixes has the form `sql:<locator>`.
Zero or more `;selector=<value>` or `;exemption=<value>` parts follow it.

The exempt CTF row uses `sql:none;exemption=cms_model_access`. The test
parses this form with `str.partition` and asserts each part. A missing `=`
or an unknown key causes an assertion failure, not a `ValueError`.
The current JSON rows already use this form. The deleted equality test
enforced it.

## Non-HTTP checks

Each non-HTTP row has exactly `kind`, `surface`, `disposition`, `decision`,
`target`, and `scope`. The pair of kind and surface is unique. The current
tests for these rules stay.

| Kind | Live source | Check |
| --- | --- | --- |
| `management-command` | Command files in `*/management/commands/*.py` | Keep the current test. The CTF commands use only `system_event` and `system_maintenance`, and both occur. `run_ctf_scheduler` has `system_event`. `prune_ctf_communications` has `system_maintenance`. Each other command has `deployment-command`. |
| `socket` | `mission_control.routing` and `shared.routing` | Keep the current test and its mutation test. |
| `django-admin` | `config.policy_admin_site.policy_admin_site._registry` | Keep the current test and its mutation test. |
| `browser-route` | Named entries in `ctf.urls.urlpatterns` | Surfaces equal `ctf:<name>` for each name. Each decision is in the closed set below. The mounted view of each route is the handler of its decision. |
| `scheduler` | `ctf.enums.ScheduledTaskType` and `TASK_HANDLERS` in `ctf/management/commands/run_ctf_scheduler.py` | Surfaces equal `ctf:<task>` for all rows, of all dispositions. The enum values equal the handler keys. The set of decisions equals the closed set below. The handler of each `retired` row refuses with `CTF_COMMUNICATION_RETIRED`. |
| All kinds | `ACTION_CATALOG` | If a decision contains `.`, split it on `\|`. Each part is a catalog code. |

The action check on all kinds covers the existing notification socket row.
No other current non-HTTP decision contains `.`.

### Browser route rows

Use kind `browser-route`, disposition `retained`, and the decision from
`NON_API_ROUTE_POLICY`. The closed decision set is `spa_shell`,
`public_registration`, `login`, and `temporary_login`.
The map has no target or scope. These values come from the named handlers.
No test reads them.

The test checks the handler in the Source column. The
mounted view of each route must be that handler.

| Decision | Target | Scope | Source |
| --- | --- | --- | --- |
| `spa_shell` | `none` | `none` | `shared.spa_host.platform_spa_host` serves the shell. The API rows protect the data. |
| `public_registration` | `event` | `event-publication` | `ctf/public_views.py` and `resolve_public_event` in `ctf/services/public_registration.py` |
| `login` | `principal` | `live-participation` | `ctf_login` in `ctf/views/participant_auth.py` |
| `temporary_login` | `principal` | `temporary-account` | `ctf_change_password` in `ctf/views/participant_auth.py` |

### Scheduler rows

Use kind `scheduler`, target `event`, and scope `event-account`. These values
come from the removed aggregate row. The decision comes from
`CTF_SCHEDULED_EFFECT_POLICY`. The closed decision set is
`system_event_lifecycle`, `reauthorize_initiator`, and `retired`.

`send_notification` has disposition `retired`. The other rows have
disposition `retained`. The test asserts that `release_communication` has
`reauthorize_initiator` and `send_notification` has `retired`. The test also
runs the live handler of each `retired` row. The handler must refuse with
`CTF_COMMUNICATION_RETIRED` before a database or delivery effect.

## Effect authority tests

Each row is one entry of a deleted effect map. An auditor read each test body.
The verdict is `proven`, `weak`, or `missing`. A weak test mocks the check
that it claims to prove, or it has no denial case. The implementer adds each
listed test before the map goes away. Paths are relative to
`shifter/shifter_platform`.

### CTF effects

| Entry and claim | Owner | Existing test | Verdict | Test to add |
| --- | --- | --- | --- | --- |
| `submission_receipt`: signed receipt and live participant | `ctf/services/submission.py::submit_flag`, `ctf/services/submission_receipts.py::revalidate_receipt_for_commit` | `tests/ctf/test_receipt_submission.py::test_foreign_participant_without_the_registered_range_fails_before_callback`, `::test_revoked_generation_cannot_commit_a_previously_verified_receipt`; `tests/ctf/test_receipt_validator.py::test_receipt_response_rejects_every_foreign_binding` | Weak | Call `submit_flag` with the `receipt_wire` helper. In `before_response`, disqualify the participant or move its range. Expect `CTFValidationError` and no `CTFReceiptConsumption` row. |
| `range_status_changed`: trusted CMS signal and event binding | `cms/handlers/ctf_bridge.py::notify_ctf_range_status`, `ctf/signals.py::sync_ctf_spare_range_status` | `tests/ctf/test_range_status_delivery.py::test_late_destroy_does_not_unlink_a_repointed_participant` | Weak | Send a `failed` status for a consumed `CTFSpareRange` through the outbox drain. Expect no change to the spare. |
| `webhook_delivery`: committed effect and pinned destination | `ctf/services/webhook.py::emit_webhook` | `tests/ctf/test_webhook_egress.py::test_revoked_or_changed_webhook_cancels_queued_delivery`, `::test_webhook_uses_validated_pinned_ip_and_never_follows_redirect` | Weak | Approve a public registration and roll back the outer transaction. Expect no queued delivery. See the [runtime changes](#runtime-changes). |
| `content_image_copy`: committed reference and pinned destination | `ctf/services/content_images.py::ingest_pending_content_images` | `tests/ctf/test_content_images_signals.py::test_each_content_source_syncs_on_commit`; `tests/ctf/test_content_images_service.py::test_blocked_destinations_never_connect` | Proven | None |
| `communication_delivery`: admitted intent and claim fence | `ctf/services/communication/delivery.py::process_attempt` | `tests/ctf/test_communication_delivery.py::test_worker_suppresses_delivery_when_intent_is_fenced_after_claim`, `::test_stale_worker_cannot_settle_a_reclaimed_command` | Proven | None |

### CMS callbacks

| Entry and claim | Owner | Existing test | Verdict | Test to add |
| --- | --- | --- | --- | --- |
| `preparation_worker_input`: authenticated workload and live initiator | `cms/api/preparation_workers.py::PreparationWorkerAuthentication`, `engine/services/_preparation/worker.py::read_preparation_worker_input` | `tests/cms/test_preparation_worker_api.py::test_opaque_id_and_platform_session_do_not_confer_worker_authority`; `tests/engine/services/test_preparation_worker_boundary.py::test_revoked_requester_cannot_continue_private_execution` | Weak | Through the HTTP route, delete the initiator session and expect 401. In the service, change `executing_workload` and expect `ValidationError`. |
| `preparation_worker_result`: authenticated workload and exact attempt | `PreparationWorkerView.post`, `worker.py::record_preparation_worker_result` | `tests/cms/test_preparation_worker_api.py::test_worker_credential_reads_own_input_and_records_only_receipt` | Weak | Through the HTTP route, send no token and a forged token. Supersede the attempt and send the old token. Send another attempt ID. Expect a denial and no stored result. |
| `vpn_connect`: authenticated workload and live range authority | `cms/api/vpn_control.py::VpnSessionAuthorizeView`, `engine/services/_vpn/sessions.py::authorize_vpn_session` | `tests/engine/services/test_principal_vpn.py::test_browser_issued_profile_survives_logout_but_not_principal_disable` | Weak | Set the policy provider to deny and expect `vpn.access_revoked`. Send the controller identity cases to the authorize route and expect 401 or 403. |
| `vpn_heartbeat`: authenticated workload and live range authority | `VpnSessionHeartbeatView`, `sessions.py::renew_vpn_sessions` | `tests/cms/test_vpn_control_api.py::TestControllerIdentity`; `tests/engine/services/test_vpn_sessions.py::TestRenewAndEnd::test_destroying_the_range_revokes_the_live_session` | Proven | None |
| `vpn_end`: authenticated workload and exact session | `VpnSessionEndView`, `sessions.py::end_vpn_session` | `tests/engine/services/test_vpn_sessions.py::TestRenewAndEnd::test_a_disconnect_ends_only_the_reporting_servers_session` | Weak | Through the HTTP route, send no identity, a forged identity, another server, and an unknown session. Expect the session to stay active. |

### Engine durable effects

| Entry and claim | Owner | Existing test | Verdict | Test to add |
| --- | --- | --- | --- | --- |
| `provision`: initiator and original ceiling | `engine/launch_payload_authority.py::authorize_provisioner_payload` | `tests/engine/test_native_launch_cancellation_postgres.py::test_revocation_after_preflight_prevents_job_submission` | Weak | Drain the launch outbox after a policy denial. Drain an intent whose ceiling omits its action. Expect no Job. |
| `retry`: initiator and original ceiling | `engine/management/commands/drain_provisioner_launch_outbox.py::Command._claim_next` | `tests/engine/test_provisioner_launch_outbox.py::test_drainer_retries_failure_without_leaking_error_details` | Weak | Fail the first launch, revoke the initiator, and drain again. Expect no Job and no success. |
| `cancel`: authorized caller and exact generation | `engine/services/_principal/cancellation.py::commit_range_cancellation` | `tests/cms/services/test_principal_range_lifecycle.py::test_cancel_denied_caller_cannot_mark_the_provision_generation` | Weak | Change the resource generation between prepare and commit. Expect no interrupt and no cancellation authority row. |
| `cleanup`: exact resource generation | `engine/services/_launch/cleanup_authority.py::prepare_cleanup_authority` | `tests/cms/services/test_principal_range_authority.py::test_explicit_cleanup_outlives_initiator_but_cannot_launch_or_change_resource_generation` | Proven | None |
| `result`: authenticated workload and exact attempt | `engine/services/_operation_apply/applier.py::evaluate_operation_result`, `worker.py::record_preparation_worker_result` | `tests/engine/services/test_operation_apply.py::TestEvaluateOperationResult::test_rejected_stale_when_generation_rotated` | Weak | Submit an unsigned token, a token for another attempt, and a superseded token. Expect a denial or `received-stale` and no change to the operation. |
| `plugin`: initiator and pinned worker binding | `engine/services/_runtime_plugin/authority.py::reauthorize_plugin_initiator` | `tests/cms/services/test_principal_plugins.py::test_revoked_installation_initiator_cannot_dispatch_a_probe`; `tests/cms/test_runtime_plugins.py::test_another_probes_result_cannot_enable_installation` | Proven | None |
| `preparation`: initiator and pinned worker binding | `engine/services/_preparation/authority.py::reauthorize_preparation_initiator`, `workload.py::verify_preparation_workload` | `tests/engine/services/test_preparation_worker_boundary.py::test_revoked_requester_cannot_continue_private_execution` | Weak | Change the executing workload and expect no dispatch. Revoke the initiator before a retry and expect `ValidationError`. |

### Mission Control channels

| Entry and claim | Owner | Existing test | Verdict | Test to add |
| --- | --- | --- | --- | --- |
| `ssh`: range or device access on the realized instance, continuing | `mission_control/consumers.py::SSHConsumer`, `config/socket_authority.py::_authorize_terminal_scope` | `tests/mission_control/consumers/test_ssh_consumer.py::test_native_range_rejects_a_user_without_session_proof`; `tests/cms/services/test_principal_range_authority.py::test_idle_service_terminal_revalidation_closes_transport_and_releases_capacity` | Weak | Send a device UUID to `/ws/terminal/` with a principal credential. Expect a denial. See the [runtime changes](#runtime-changes). |
| `range_status`: `range.read` on the range request, continuing | `mission_control/status_consumers.py::RangeStatusConsumer` | `tests/integration/engine/test_consumers_integration.py::test_connect_rejects_other_users_range` | Weak | Through the full ASGI stack with a browser session, revoke `range.read` after connect. Expect close code 4001. See the [runtime changes](#runtime-changes). |
| `ngfw_status`: `read_devices` on the device, continuing | `NGFWStatusConsumer` | None | Missing | Connect without `read_devices` and expect a denial. Revoke after connect and expect close code 4001. |
| `guacamole`: access on the persisted bootstrap, continuing | `mission_control/api/guacamole.py`, `mission_control/guacamole_authority.py` | `tests/mission_control/test_guacamole_control.py::test_control_payload_cannot_select_another_proof`; `tests/mission_control/test_guacamole_revocation_events.py::test_delivered_guacamole_terminates_after_browser_access_revocation` | Proven | None |
| `vpn`: `range.access` on the certificate generation | `mission_control/api/_vpn.py::MissionControlVpnProfileView` | `tests/mission_control/test_vpn_profile_api.py::test_policy_revocation_hides_profile_before_secret_resolution`; `tests/engine/services/test_principal_vpn.py::test_changed_runtime_generation_cannot_reuse_profile` | Proven | None |

### Runtime changes

The test audit and the review compared each map claim with the code. The
change includes these runtime changes.

- Webhook delivery starts after commit. `emit_webhook` in
  `ctf/services/webhook.py` queues each delivery from a robust
  `transaction.on_commit` callback. An action that rolls back sends no
  webhook. A queue failure after commit does not fail the committed action.
  The subscription lookup runs in a savepoint. A failed lookup does not abort
  the transaction of the action.
- Browser status sockets recheck live access. `binds_session_credential` in
  `config/socket_authority.py` gives the range and device status paths the
  session credential. `authorize_range_status` in `cms/services` admits a
  legacy user-owned range through its owner and workspace read check. It
  admits a principal-owned range through `range.read` for the live
  credential. The consumer connect and each recheck use this one function.
  `authorize_device_status` rechecks `read_devices` for a device stream.
  Neither check builds a range or device projection.
- The status checks read only the authority fields. The device check reads
  the custody keys of the device row. `project_range_authority` in
  `engine/services/_range/authority.py` reads only the range binding fields.
- The device status check admits a soft-deleted device. CMS soft-deletes a
  device when it records a failed or destroyed status. The stream then
  delivers that last update if `read_devices` still holds.
- The socket guard in `config/websocket_auth.py` checks its closed state again
  after each pending authority check. A check that ends after a close sends
  no frame and returns no client input.

A principal credential does not reach the device branch of `/ws/terminal/`.
A test asserts that denial. No code change is necessary.

## Organizer scenario test

`tests/ctf/test_organizer_scenario_scope.py` keeps its request and denial
tests. `test_native_scenario_options_operation_is_registered` keeps the
resolver check for `ScenarioListView`. It reads the JSON instead of the CTF
map. A row with `ctf_scenario_options_retrieve` exists, and no row has
`ctf_scenarios_retrieve`. The live set check keeps the JSON equal to the
generated schema.

## Failure cases

Each case fails with an assertion error in the contract module.

| Change | Failing check |
| --- | --- |
| Remove one live HTTP row | Live set |
| Add an endpoint without a row | Live set |
| Put an unregistered action code in a decision | Action list, or the all-kinds action check |
| Use an unknown HTTP decision without `.` | Closed decision |
| Add a command file without a row | Management command |
| Add a named CTF route or a scheduler task without a row | Browser route or scheduler |
| Add a socket route or an admin registration without a row | Socket and admin, with the current mutation tests |

## Contributor guidance

Add a short section to the [authorization reference][auth]. It names the JSON
file as the one file to update for an authorization surface change. It
states that the contract tests compare the file with live sources. It states
that an inventory row is not admission evidence.

| File | Change |
| --- | --- |
| `docs/technical/shifter_platform/ctf.md` | Replace the `ctf.api.operation_policy` paragraph with a link to the authorization reference. |
| `docs/reference/interfaces.md` | Remove `ctf/api/operation_policy.py` from the CTF row. |
| `docs/requirements/CTF-010/requirement.md` | Point the code link to the JSON file and the test link to the contract test module. |
| `docs/requirements/CTF-012/requirement.md` | Point the code link to the JSON file and the test link to the contract test module. |
| `docs/architecture/index.md` and `docs/design/README.md` | Add one sentence each. Issue #3045 removed the `operation_policy.py` modules. Where a note names one, update the JSON file. |

## Note edits

Edit each note in `docs/architecture` and `docs/design` that names a
removed map. Point the reference to the JSON inventory and the contract test
module. For a removed effect map, point it to the owning service and its
tests. Keep the recorded operation, route, and action. Bring each edited note
into STE.

Notes in `docs/_deprecated` stay unchanged. The index redirect
sentence covers them.

## Acceptance checks

- Search the candidate commit for the nine map names, `OperationPolicy`, and
  all `operation_policy` imports. Confirm that `scope_actions` keeps its
  callers. Confirm that the pairwise equality test is gone.
- Run targeted pytest for `tests/contracts/test_identity_authorization_surfaces.py`,
  `tests/ctf/test_organizer_scenario_scope.py`, and each file that gains an
  effect authority test.
- On a scratch copy, run each mutation from the failure table separately.
  Confirm an assertion failure for each.
- Run `uv run ruff check .`, `uv run ruff format --check .`, and
  `uv run lint-imports --config ../../.importlinter` from
  `shifter/shifter_platform`. Run the ADR guard at CI level.
- Read the authorization reference. Search current guidance for instructions
  to update an `operation_policy.py` map.

[issue]: https://github.com/OpenRAE/bigrae/issues/3045
[proof]: https://github.com/OpenRAE/bigrae/issues/3045#issuecomment-7571637052
[adr]: ../adr/066-account-principal-resource-scope.md
[auth]: ../technical/shifter_platform/authorization.md
[archindex]: ../architecture/index.md
[designindex]: README.md
[baseline]: https://github.com/OpenRAE/bigrae/blob/b3f58bf1e02eb92797701520aeb43099518401b7/shifter/shifter_platform/tests/contracts/identity_authorization_surfaces.json
