# CTF submission history (#537)

Status: accepted design, 2026-11-26. Requirement: CTF-1305.
This note applies ADR-028 and ADR-040.
[The preflight note](ctf-submission-history-preflight-539.md) gives the boundaries and invariants.

## Decision

Organizers and event staff get an event submission log.
The log shows every submission of one event with its result, submitted value, time, participant, and challenge.
The organizer can filter the log by result, participant, challenge, and time, and can search it.

Participants get a list of their own attempts on each challenge page.
A new event setting, **Participants can see their own submission history**, controls this list and the **Account** history.
The setting is on by default, so existing events keep their current behavior.

## Existing coverage

| Surface | State before this change |
| --- | --- |
| `CTFSubmission` | Records each attempt with its correctness, submitted value, time, participant, and challenge |
| `GET /api/v1/ctf/submissions/` | Returns the participant's own history. No event setting controls it. |
| **Account** page | Shows the participant's correct flags from that API |
| Challenge page | Shows the result of the last submission only |
| Organizer participant detail | Shows solve and attempt counts only |
| Django admin `CTFSubmissionAdmin` | Staff maintenance surface. It does not use organizer event scope. |

No organizer API or page lists the submissions of an event.

## Architecture

| Component | Change |
| --- | --- |
| `ctf/models/event.py` | New `submission_history_visible` boolean field, default `True`, with a migration |
| `ctf/services/event/_crud.py` | `_EVENT_MUTABLE_FIELDS` accepts the field |
| `ctf/api/serializers/organizer.py` | The event write and detail serializers carry the field |
| `ctf/api/serializers/organizer_submissions.py` | New query, row, and page serializers for the log |
| `ctf/api/projections.py`, `ctf/api/serializers/participant.py` | The current-event payload carries the field as an optional value. New challenge attempt projection. |
| `ctf/services/submission.py` | New `filter_event_submissions` query function |
| `ctf/api/participant_views.py` | `SubmissionListView` follows the setting. New `ChallengeSubmissionListView`. |
| `ctf/api/organizer/submissions.py` | New `EventSubmissionSearchView` |
| `tests/contracts/identity_authorization_surfaces.json`, `ctf/urls.py` | Two new operations; SPA route `admin_event_submissions` |
| `openapi/v1.json`, `frontend/src/api/schema.d.ts` | Generated again with `npm run gen:api` |
| `frontend/src/features/ctf/admin/SubmissionsTab.tsx` | The log table and filters, on the Monitoring page and on the event submissions page |
| `frontend/src/features/ctf/admin/EventSubmissionsPage.tsx` | New page at `/ctf/admin/events/<event_id>/submissions/` for organizers and event staff |
| `ctf/api/_base.py`, `shared/api/schema.py` | The CTF scope permission publishes its scopes in OpenAPI |
| `platform/terraform/modules/portal/rds/` | The AWS database logs no SQL text |
| `frontend/src/features/ctf/ChallengeAttempts.tsx` | New **Your attempts** section on the challenge page |
| `frontend/src/features/ctf/admin/EventFormPage.tsx` | New check box for the setting |
| `frontend/src/features/ctf/AccountPage.tsx` | Reads the setting from the current event before it reads the history. An omitted value means on. |

### Organizer log API

`POST /api/v1/ctf/events/<event_id>/submissions/search/` is a read-only search.
It uses POST because the search text can hold a complete flag.
A URL can go into browser history, referrers, and access logs. A request body does not.

`EventSubmissionSearchView` resolves the event with `_resolve_owned_event` and `EventCapability.SUBMISSIONS`.
The owner, a co-organizer, and a judge get access. A moderator does not.
The view requires the `ctf:event:read` scope for POST, as the range-access POST requires a read scope.
`ClosedJSONParser` and a `ClosedSerializer` reject duplicate and unknown body fields.

| Body field | Type | Effect |
| --- | --- | --- |
| `result` | `correct` or `incorrect` | Filters by correctness |
| `participant` | UUID | Filters by participant |
| `challenge` | UUID | Filters by challenge |
| `submitted_after`, `submitted_before` | ISO 8601 time | Filters by submission time, inclusive. A reversed range gets a 400 response. |
| `search` | Text, 100 characters maximum | Case-insensitive literal match on participant name, challenge name, or submitted value |
| `page`, `page_size` | Integer; `page_size` 1 to 200, default 50 | Selects one page |

An invalid field gets a 400 response in the shared error envelope.
`filter_event_submissions` limits the participant and the challenge of every row to the event before it applies a filter.
A participant or challenge of another event thus gives no rows.
The ORM builds each filter; the view uses no raw SQL.
Rows are newest first, with the row ID as a stable tie-breaker.

The response has `submissions`, `count`, `page`, `page_size`, and `next_page`, as the event list does.
Each row has the submission ID, participant ID and name, challenge ID and name, correctness, submitted value, points, attempt number, and time.
The row does not have the participant email, the source IP address, or an authored `CTFFlag` value.
A signed receipt keeps its stored redaction marker.
The response has no-cache headers.

### Participant attempts API

`GET /api/v1/ctf/challenges/<challenge_id>/submissions/` returns the participant's own attempts on one challenge.
`ChallengeSubmissionListView` resolves the live challenge first.
It admits the participant for the challenge event with `viewing_participant_for_credential`.
It then applies `assert_challenge_readable_for_participant`, as the challenge detail does.
Thus a hidden, unreleased, or locked-by-prerequisite challenge gets 403, and so does a disqualified participant.

Each row has the submission ID, correctness, submitted value, points, attempt number, and time.
The `page` query parameter selects a page of 100 rows, newest first.
The response has `submissions`, `total`, `page`, `next_page`, and `history_visible`.
`history_visible` is the setting of the challenge's event.
The response has no-cache headers.

| Condition | Outcome |
| --- | --- |
| Unknown or deleted challenge | 404 |
| No exact participation for the challenge event | 404 |
| Authority outage | 503 |
| Challenge not readable for the participant | 403 |
| Invalid `page` | 400 |
| Setting off | 200 with no rows, a zero total, and `history_visible` false |

### Participant self-history setting

Both personal history views admit the participant first.
They then read `submission_history_visible` from the participant's event.
When the setting is off, they return no rows and a zero total.

The **Account** page reads the setting from the current-event payload, which is optional there.
An omitted value means on.
The challenge page reads `history_visible` from the attempts response.
Thus it uses the challenge's event, which can differ from the active event.
Both pages show a short note in place of the history when it is off.
Play feedback, attempt limits, scoring, and the organizer log do not change.

### Organizer page

The Monitoring page gets a **Submissions** tab.
The event detail page links to `/ctf/admin/events/<event_id>/submissions/`, which shows the same log.
That route needs only a signed-in user, because a judge can have the event grant without the organizer role.
The API makes the event decision on each read.

The log has a result selector, a search field, two time fields, and an **Apply** button.
A participant or challenge name in a row sets that filter.
Each active filter shows as a removable badge.
The participant and challenge filters need no participant or challenge list, so a judge can use them.

The log has previous and next page buttons.
React renders the submitted value as text.
The query key holds a filter revision number, not the search text.
The query keeps no data after the log unmounts.
The log reads again when the browser tab gets focus, and shows no rows until that read completes.
A 401 or 403 response clears the search text.

The challenge page shows 100 attempts at a time, with **Newer** and **Older** buttons.

## Systems security engineering

| Asset | Threat | Control | Verification |
| --- | --- | --- | --- |
| Submitted values of an event | An actor without submission authority reads them | `_resolve_owned_event` with `EventCapability.SUBMISSIONS` and live event policy | API tests: moderator 403, other organizer 403, judge 200 |
| Submissions of another event | A participant or challenge ID of another event selects rows | The query limits rows to the route event first | API test with a foreign participant ID |
| Search text | A flag in the search text goes into a URL or a log | POST body; the view does not log the body; the AWS and GCP databases log no SQL text | API test sends the search in the body |
| Database | A filter injects SQL | Typed serializer fields and ORM lookups only | API tests for invalid fields |
| Service availability | A large event returns all rows | `page_size` maximum 200; challenge attempt pages of 100 | API tests of the limits |
| Participant contact data | The log exposes email or source IP | The row omits `email` and `ip_address` | API test asserts the fields are absent |
| Authored flags | A view exposes a `CTFFlag` answer | The rows read only `CTFSubmission.submitted_flag` | API test with a different authored value |
| Signed receipts | A view exposes a receipt credential | The write path stores a redaction marker; the reads do not change it | Existing receipt tests; the reads add no path |
| Other participants' attempts | A participant reads a teammate's attempts | The attempts view selects rows by the admitted participant only | API test with a teammate's submission |
| Participant self-history | A participant reads history when the organizer turned it off | Both views check the setting after admission | API tests with the setting off |
| Response caches | A shared cache keeps a submitted value | No-cache headers on the three history responses | API tests of `Cache-Control` |
| Browser page | A submitted value injects markup | React renders text | Page test with a markup-like value |
| Organizer browser tab | A tab shows submitted values after a sign-out in another tab | The log reads again on focus and withholds rows until the read completes; a denial clears the search text | Page test with a denied read after focus |

Residual risk: a user with access to an unlocked session can read the submitted values that the page shows.

## Data flows

```mermaid
flowchart LR
    subgraph OrgBrowser[Organizer or event staff browser]
        Tab[Submissions log] --> OrgHook[Event submission search]
        Form[Event form] --> EventWrite[Event update]
    end
    subgraph PartBrowser[Participant browser]
        Account[Account page] --> EventQuery[Current event query]
        Account --> SelfHook[Personal history queries]
        Challenge[Challenge page] --> SelfHook
    end
    OrgHook -->|POST events/id/submissions/search with filter body| LogAPI[Event submission log API]
    EventWrite -->|PATCH events/id with submission_history_visible| EventAPI[Event API]
    EventQuery -->|GET event| CurrentAPI[Current event API]
    SelfHook -->|GET submissions and challenges/id/submissions| SelfAPI[Personal history APIs]
    LogAPI --> Policy[Event policy: event.manage_submissions]
    LogAPI --> Query[filter_event_submissions]
    Query -->|event-scoped rows| DB[(Events, participants, submissions)]
    EventAPI -->|setting| DB
    CurrentAPI -->|setting| DB
    SelfAPI --> Admission[Credential admission]
    SelfAPI -->|setting and own rows| DB
    DB -->|connections, durations, lock waits; no SQL text| Logs[(Database logs)]
```

Trust boundaries: browser to portal, portal to identity and policy services, and portal to database.
The change adds no worker, network destination, or store.

## Policy and architecture as code

- ADR-028-R4 permits the organizer log and the participant challenge attempts. ADR-028-R2 keeps the Account history to correct values.
- `tests/contracts/identity_authorization_surfaces.json` records `ctf_events_submissions_search_create` with `event.manage_submissions` on the event, and `ctf_challenges_submissions_retrieve` with `event.participate` on the challenge.
- A `browser-route` row in `tests/contracts/identity_authorization_surfaces.json` records the `admin_event_submissions` SPA shell route.
- The OpenAPI changes are additive under ADR-040. The setting is an optional field on the existing event responses.
- `HasCTFEndpointScope.schema_scopes` gives `PlatformAutoSchema` the scopes that each CTF view declares.
  One scope is published as `x-required-scopes`.
  A view that admits either of two scopes publishes them as `x-accepted-scopes`, which means any one of them.
- The AWS RDS parameter group logs connections, durations, and lock waits, but no SQL text.
  An ADR-004-R11 exception records the CKV2_AWS_30 decision, as on GCP (#2084).
- Import boundaries do not change.

## References

| Source | Section | Use |
| --- | --- | --- |
| <https://docs.djangoproject.com/en/6.0/ref/models/querysets/> | Field lookups: `icontains`, `gte`, `lte` (6.0) | Builds the filters and the search |
| <https://www.django-rest-framework.org/api-guide/serializers/> | Validation (3.18) | Validates the search body and the time range |
| <https://api-security.owasp.org/editions/2023/en/0xa1-broken-object-level-authorization/> | How To Prevent | Limits rows to the authorized event and participant |
| <https://api-security.owasp.org/editions/2023/en/0xa4-unrestricted-resource-consumption/> | How To Prevent | Sets the page and row limits |
| <https://owasp.org/www-community/vulnerabilities/Information_exposure_through_query_strings_in_url> | Description | Moves the search text into the request body |

## Non-goals

Export, team filters, bracket filters, organizer edits of submissions, and new indexes.
