# Submission history for CTF-1305

Issue #537 covers event-wide review and configurable personal history. Issue #539 tracks coverage.
This preflight updates the June guidance against revision `ac074ac13`.
The [Account design](ctf-correct-flags-3002.md) describes the published self-history contract. ADR-028-R4 defines disclosure for the new attempt views.

## Who can see which values

| Surface | Admission and disclosure |
| --- | --- |
| Organizer attempt history | Require `event.manage_submissions` on the route event. Include correct and incorrect stored values, submission time, and the participant and challenge IDs and display names. |
| Participant challenge history | Require current participation for the exact event, personal ownership of each row, and enabled history. Show the participant's own attempts and stored values for the selected challenge. |
| Account history | Preserve `GET /api/v1/ctf/submissions/`, its operation ID, envelope, and default ordering. When enabled, only correct rows on non-deleted challenges carry values. |
| Scoreboard, team attribution, score timeline and results export | These serve ranking, progression or attribution. They do not disclose submitted values. |

Use one event boolean. Default it to true for existing and new events to preserve the current Account behavior.
After successful admission, disabling history returns no personal rows and a zero total, including on direct API requests.
The participant UI can use the event setting to distinguish disabled history from an empty history.
A disabled history still permits ordinary play feedback, attempt limits, score calculation and organizer review.

## Authority and routing

The DRF views in `ctf/api` serve data. The named Django participant and organizer page routes serve the React application.
`SubmissionListView` lives in `participant_views.py`. The organizer participant detail returns counts, and `CTFSubmissionAdmin` uses a staff manager that includes deleted rows.

- For organizer reads, use `CTF_ORGANIZER_PERMISSIONS` and `_resolve_owned_event(..., capability=EventCapability.SUBMISSIONS)`. This calls `require_event_action` with the current principal, credential ceiling, event and resource scope.
- The judge role includes submissions. The moderator role alone does not. Make the organizer UI reachable with the judge's grants. Event detail requires `event.read`. Roster and challenge administration have their own grants. Filter choices can come from authorized history.
- For bearer access, distinguish endpoint scope from the credential's permitted actions. In `shared/api_tokens/scopes.py`, `ctf:event:read` alone permits only `event.read`. For an event-read endpoint, pair that scope with a ceiling permitting `event.manage_submissions`. The existing `authorization:event.manage_submissions` scope supplies this action without broad write access.
- For personal history, reuse `CTF_PARTICIPANT_PERMISSIONS`, `ctf:play:read` and `viewing_participant_for_credential`. The Account view calls `_require_admitted_participant` for the active event. Bind a challenge-specific read to its event and the admitted participant. A supplied participant ID, teammate, or service credential's responsible human cannot select the subject.
- History uses viewing eligibility, including disqualified participants and finished events. Preserve temporary-account and password-change restrictions. The challenge page has a separate `assert_challenge_readable_for_participant` gate for content. Keep attempt values out of its general detail payload.
- Preserve the shared `_CtfApiError` and DRF `api_exception_handler` envelopes. Participant admission distinguishes missing participation (404) from unavailable authority (503). Organizer resolution distinguishes a missing event (404) from denied access (403). All denials precede counts and value projection.

## Source of records and query boundaries

`CTFSubmission` already records the adjudicated attempt. `submit_flag` owns verification, locking, receipt consumption, scoring and notifications.
Malformed, unauthorized, duplicate-solve and pacing rejections do not create attempts. The partial unique constraint protects a correct solve.

Use `is_correct` even for zero-point solves. Read the stored input verbatim, including the fixed marker for accepted or rejected receipt attempts.
Never reconstruct an answer from `CTFFlag`, call a verifier on read, or return IPs, emails, validator configuration or receipt evidence.

Keep the reusable query in `ctf.services.submission`. Start from `CTFSubmission.objects` and constrain both participant and challenge event IDs before filtering, counting or paging.
The CTF default manager excludes soft-deleted submissions. Joins do not apply related models' soft-delete managers.
Preserve retained attempts from hidden, banned or disqualified competitors for organizer review. Withhold values on deleted challenges from participants.

`get_participant_submissions(participant_id, challenge_id)` already supplies the personal filter. Apply the setting from the admitted event on every personal history query.
Internal scoring, prerequisite and attempt-count callers also use submission records.

Use a required authorized event and typed optional filters as the organizer query parameters.
Combine result, participant UUID, challenge UUID, and an inclusive time range on `submitted_at`.
Accept independent lower and upper bounds as offset-aware timestamps. Follow `shared.api.audit.AuditLogQuerySerializer` for reversed ranges.

For free text, use bounded, case-insensitive literal matching across participant display name, challenge name and stored value.
Literal punctuation matters in flags. Restrict lookups to declared fields. Foreign IDs yield no matches inside the event.

Apply filters in SQL and join display relations once. Use finite pages with continuation and order by `-submitted_at, -id`.
`APIView` does not apply the global paginator automatically. The legacy `_pagination_window` permits unlimited results. Use the bounded page and page-size pattern from `EventListQuerySerializer`.

Check representative PostgreSQL query plans before adding indexes. A small response page alone does not bound substring scans or counts.
A future filter belongs in this query, under the same event restriction. Keep disclosure decisions specific to each audience.

## Transport, configuration and browser

- Submit organizer search as a read-only POST with a bounded JSON body. Search text can contain a complete flag. A URL can reach browser history, referrers, ingress logs and the portal's Gunicorn access log. Reuse `ClosedJSONParser`, `ClosedSerializer`, DRF field bounds and the same-origin `apiFetch` CSRF handling. For POST, `HasCTFEndpointScope` reads `required_write_scopes`. Bind it to `_EVENT_READ` as the range-access POST binds its read scope.
- Publish the bearer requirement with the operation. `PlatformAutoSchema` reads scope attributes on permission classes. The CTF view's plural scope attributes alone do not publish them. Compare the generated operation with runtime admission. The communications API uses the schema-aware `require_scope` permission.
- Give organizer rows an explicit projection for their extra identity and disclosure. Reuse `participant_submissions` and `SubmissionListItemSerializer` for common fields. Keep the challenge-specific read bounded independently of Account history. Preserve the Account envelope and incorrect-row nulls. Keep new v1 fields optional under ADR-040.
- Persist the boolean on `CTFEvent` with a Django migration. Reuse `ConfigurationJSONParser`, `EventWriteSerializer`, `_EVENT_MUTABLE_FIELDS`, `CTFBaseModel.save` validation and the locked `update_event` path. The existing `event.manage_config` decision and event lifecycle restrict edits. Preserve omitted values on partial updates and accept explicit false. Use `EventDetailSerializer`, the participant event projection and serializer, `eventFormState.tsx` and `EventFormPage.tsx` for the round trip.
- Apply `add_never_cache_headers` to history responses, including errors. Reuse `useCtfSubmissions`, its query-key prefix and `invalidatePlay`. Isolate organizer, event, challenge, filters and page in client state. Clear sensitive results on context changes. Withhold stale rows during pending, paused or failed reads, including after a settings change or session switch. Render values as wrapped React text and label the result in words.
- Keep raw values and search terms out of logs, metric labels, audit payloads, browser persistence and error details. Use the existing request ID, bounded status and counts. The existing event-update audit records changed field names. Keep `shared.audit` and `shared.log_sanitize` at their current boundaries. Log identifiers only when needed. Exclude search text from diagnostic query keys and SQL parameter logs.
- The data path ends at the existing portal database and authorized browser. No environment binding, argv value, secret mount, worker, external search service, chart or Terraform setting is necessary.

## Implementation evidence

Match the runtime action and event locator for each new operation in `ctf/api/operation_policy.py` and `tests/contracts/identity_authorization_surfaces.json`.
Keep `ctf/api/urls.py`, SPA hooks and generated types aligned. Match any new browser route in `ctf/urls.py`, `frontend/src/router.tsx` and `NON_API_ROUTE_POLICY`.
Generate `openapi/v1.json` and `frontend/src/api/schema.d.ts` with `npm run gen:api` in the frontend directory.
Use the API contract drift and compatibility checks, ADR guard and import-linter. CTF owns these reads under `.importlinter` and `scripts/check_layer_imports/layer_imports.yaml`.

Use the existing DB fixtures and admission cases in `test_participant_api.py`, `test_drf_api_token_access.py` and `test_event_staff_api.py`.
Cover crossed event IDs, stale grants, authority outage, multi-event users, teammates, deleted rows, zero-point solves and both receipt outcomes.
Exercise combined filters, literal punctuation, invalid inputs, timezone boundaries and equal timestamps across pages.
Check the first and last page and filtered counts with a history larger than one page.

Use `test_receipt_submission.py` and the existing `AccountPage.test.tsx` cases for redaction, escaped text and cross-session cache behavior.
Test the disabled Account and challenge API directly. Confirm that its organizer can still search the same event.
Verify a judge's browser path and configuration round trips, including existing events, an omitted field, and explicit false. Check that malformed filters produce a bounded 400 without reflected input.

Replace obsolete implementation links with delivered paths in `docs/requirements/CTF-1305/requirement.md`. Link behavior tests with `TESTS`. An issue or a directory alone cannot demonstrate coverage.

Additional ledgers, new exception hierarchies, scoring changes, team history, export, retention changes and new deployment controls are outside this issue.
