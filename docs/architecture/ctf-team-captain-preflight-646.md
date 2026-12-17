# Team captain controls (#646 / CTF-503)

> **Issue-scoped preflight, 2026-11-02.** This note gives design constraints only.
> It gives no feature implementation or deployment evidence. The supplied issue
> #646 is the delivery contract. The [current handbook](../technical/architecture.md),
> the ADR registry, and the current source remain authoritative.

The change closes two gaps. Captains cannot dissolve teams that have recorded
solves. Organizers can reassign captaincy through the API and the SPA.
The existing ADR-001 service boundaries, ADR-019 boundary testing, ADR-052 audit
discipline, and [ADR-066](../adr/066-account-principal-resource-scope.md)
authorization are sufficient. The change needs no new ADR, role system,
repository layer, workflow engine, or configuration. Paths in this note are
relative to `shifter/shifter_platform/`, unless the text gives a different root.

The data flow has these steps:

1. Untrusted browser or API IDs.
2. The authenticated DRF boundary.
3. Persisted team and event resolution, and the exact policy decision.
4. The team service, with locked invariants.
5. The database mutation, with the existing audit and invalidation.
6. A minimal response.

The database is the source of truth for membership and captaincy. No browser
claim crosses that boundary as authority. The change adds no new process or
external data flow.

## Domain decisions and boundaries

`ctf.services.team` owns both rules. Keep participant authorization and
organizer authorization as separate entry points. The two entry points share
the small captain-assignment write and its membership invariant.

Organizer reassignment takes an explicit team, a target participant, and the
actor credential and admission. It must not impersonate the old captain. It
must not require that captain to stay eligible to compete. It must not expose a
`skip_captain_check` or `force` switch. Use `assert_event_action` and the
existing `event.manage_teams` action for API admission and for direct service
callers.

Another trusted caller can use the explicit actor and team as its extension
point. Authority never comes from request Boolean values or from a participant
identity.

The target must resolve through the live participant manager to a member of
the live target team in the same event. Reassignment changes only `captain`,
through the normal save path. It does not join a participant. It does not
change the identity, participation role, standing, scores, customer
membership, or event authority of the participant. Allow recovery from null or
stale captain references.

Do not add a restriction to ranked players or active competitors. The
requirement says that the target is a member. The existing transfer accepts a
live teammate.
Reassignment to the current captain can succeed with no change. Captaincy is a
team management fact. It is not an OpenFGA role, event staff assignment,
cohort, workspace, or customer account membership.

Keep these executable predicates in the service tests:

```text
assignable(T, P) = live(T) AND live(P) AND P.team_id = T.id
                  AND P.event_id = T.event_id
has_solves(T) = exists live CTFSubmission S:
               S.is_correct AND S.participant.team_id = T.id
               AND S.participant.event_id = T.event_id
captain_dissolution(T, actor) requires current captain authority AND NOT has_solves(T)
organizer_assignment(T, P, actor) requires event.manage_teams(T.event) AND assignable(T, P)
```

Use correct submissions, including zero-point solves, for this predicate. The
ranking eligibility of the participant does not change the result. Incorrect
attempts and awards are not solves. Do not use `total_score`, `cached_score`,
`cached_solve_count`, hidden status, or `ranked_participant_q` as the denial
predicate. Caches and rankings intentionally exclude contributions that still
exist.

An ORM relationship join does not apply the default manager of the related
participant. Make an explicit decision about this difference. Do not silently
remove the recorded solves of soft-deleted members.

**Attribution limit:** A submission stores a participant. It does not store the
team at the time of the solve. Existing team scoring follows current
membership. The predicate above uses the same attribution and the active
submission records. A submission that is explicitly soft-deleted is not an
active solve. The history of a member who left cannot prove that this team
solved a challenge.

Do not claim an immutable historical ban. Do not add a historical team ledger
as an incidental fix. If "recorded" must include removed submissions or the
solves of former members, get an explicit contract decision before you write
code for it. The current schema cannot reliably reconstruct historical team
ownership.

`leave_team` also deletes the team of a captain who is the only member. The
same dissolution precondition must apply to that branch before the code clears
membership. Ordinary member leave and captain transfer keep their existing
behavior. Do not put this restriction in `CTFTeam.delete()` or in generic model
validation. Organizer event teardown and maintenance are different operations.

Use one service precondition at the participant dissolution boundaries. Keep
the existing bulk membership invalidation and soft deletion of `disband_team`.
A denial must change nothing.

## Cross-cutting layers to reuse

| Layer | Existing owner and required behavior |
| --- | --- |
| Authentication and browser boundary | `config/_drf_settings.py`, `shared.api_tokens.authentication`, `shared.api.permissions`, and `frontend/src/api/client.ts`. Keep fail-closed credential resolution, bearer authentication, session CSRF, same-origin transport, and request correlation. Do not add a CSRF exemption. Do not put a credential in a URL. |
| Endpoint scopes and resource policy | `ctf.api._base.CTF_ORGANIZER_PERMISSIONS`, organizer `_EVENT_WRITE`, `_resolve_owned_event(..., capability="teams")` or its explicit action option, `_credential`, and `ctf.services.authorization.assert_event_action`. Get the event from the persisted team and require `event.manage_teams`. Transport scope alone gives no access. In `unified_authorization.require_event_action`, keep exact credential ceilings, event ancestry, and the difference between unavailable and denied. Do not copy legacy owner, staff, or superuser checks. |
| Policy vocabulary and coverage | `ctf.services.event._staff_policy` and `shared.authorization` define the action and capability model. Add a row for each new operation to `tests/contracts/identity_authorization_surfaces.json`. This includes an organizer read projection. Each row records the actual action and the persisted resource locator. `tests/contracts/test_identity_authorization_surfaces.py` compares the rows with the generated OpenAPI document. The `participants` capability of a moderator is not sufficient for team administration. |
| Parsing and wire shapes | DRF parsers, `TeamMemberRequestSerializer` (`participant_id` UUID), `extend_schema`, and `ctf.api.serializers` are the canonical transport definitions. Use the existing UUID body. Validate team membership in the service, not in a second serializer validator. URL UUID converters validate the path shape. Write only the minimum organizer response or read projection that is necessary. Never serialize a full ORM model. |
| Contract generation and SPA | `manage.py api_contract`, `openapi/v1.json`, frontend `npm run gen:api`, generated `src/api/schema.d.ts`, and `src/api/types.ts` own schema generation and aliases. Use `ctfAdmin.ts`, `ctfAdminOps.ts`, `apiFetch`, `ctfKeys`, TanStack mutations, `describeMutationError`, and the existing form, button, and confirmation components. Do not edit generated types manually. Do not add parallel fetch, error, or state frameworks. |
| UI admission and disclosure | Organizer participant pages are examples for mutation UX. They do not give authority for a teams action. Their participant payloads expose `team_name`, but not a reliable team identifier or member roster. Supply only the necessary stable IDs, display names, and captain state through an authorized projection. Do not load the unrestricted participant directory only to build a team picker. Obey pagination, and limit each selection to the target team. Hide or disable controls with the existing capability pattern. Server policy stays authoritative. |
| Join secret | `ctf.api.projections.participant_team` and `ParticipantTeamSerializer` intentionally disclose `invite_code` only to the actual captain. This response depends on the actor. Do not use it for an organizer as if the organizer is that captain. Organizer reassignment needs no invite code, email, principal credential, or submitted flag. Keep the redaction for the old and new captain after a refresh. |
| Persistence and model validation | `CTFBaseModel.save/full_clean`, `SoftDeleteManager`, `CTFParticipant.clean`, `CTFSubmission.clean`, `transaction.atomic`, and row locks remain canonical. Participant validation covers same-event and team-mode membership. `CTFTeam.captain` is only a nullable FK, and it does not enforce captain membership. Thus, service checks are necessary. Do not add a migration or a global non-null constraint that breaks team creation or recovery. |
| Effects and access invalidation | `ctf.signals`, `ctf.bridges.cms_invalidate_model_access_authority`, typed `shared.model_access.AuthorityInvalidation`, and the bounded 62-member invalidation batches of disband already cover membership and deletion changes. Bulk updates bypass save signals. Thus, keep the explicit invalidation. A change to only the captain does not change membership authority. Do not create new policy tuples, invalidation jobs, or scoreboard work for it. |
| Exceptions and envelopes | Use `CTFStateError` to refuse a team with solves. Use `CTFNotFoundError` for absent or invalid members. Use `CTFPermissionError` for denied actors. Participant team views already map errors through `ctf_error_response`, which returns 409 for a state conflict. Organizer views use `_CtfApiError` and `_raise_*`. `shared.api.errors` owns `{error: {code, message, request_id?}}` and DRF errors. Translate each expected domain failure explicitly. Keep policy outages as safe 503 responses. Do not add a new exception hierarchy. Do not put raw model, DB, or provider text, or exception details, in public responses. |
| Audit and observability | Organizer `_audit.audit_admin_event_mutation` is the example for a database-only mutation. The audit and the mutation share a transaction, so a strict audit failure rolls back the mutation. Keep the shared policy and audit provenance path. Do not use the intent and outcome workflow for external effects here. Use module loggers, bounded operation, actor, team, and target IDs, `shared.log_sanitize.safe_log_value`, and shared request IDs. Do not record raw request bodies, invite codes, credentials, or flags. Do not add a new audit store. A log before commit is not proof of a committed mutation. |
| Configuration, secrets, host and runtime | This is an in-process Django and database change. Existing event `team_mode` validation and configuration-free authorization actions are sufficient. `config/_product_env.py`, `_env_manifest.py`, `env-manifest.json`, installation parsers, secret bindings, OS argv and environment, workers, cloud IAM, Helm, and Terraform need no new input or change. Do not add a secret, subprocess, shell argument, external transfer, deployment flag, or runtime bypass. |
| Repository enforcement | Root `.ground-control.yaml` (`github_repo` is canonical), `.gc/plan-rules.md`, `.importlinter`, `scripts/check_layer_imports/layer_imports.yaml`, the ADR registry and exceptions, pre-commit, and `.github/workflows/_quality.yml` remain authoritative. Keep writes in CTF services. Send cross-domain calls through existing bridges and facades. Do not add a dependency, guard exception, private scenario material, or copied workflow. |

## Concurrency and integrity conditions

After an organizer reassignment, an authorization check against a previously
loaded `participant.team` is stale. Before you change captaincy or dissolve a
team, check captain authority and target membership again against locked
current rows. Do not share only the assignment statement and leave participant
transfer outside that serialization. That would let a former captain overwrite
the reassignment of an organizer.

Member removal, leave, join or switch, transfer, and disband can also race with
selection. A successful assignment must not knowingly leave a departed target
as captain. An idempotent assignment with no change still requires current
authorization and valid membership.

The existing team row lock and an `exists()` check do **not** alone make
dissolution atomic with the recording of a solve.
`submission._record_submission_locked` locks the participant and then the
challenge, and inserts the submission. Scoring can then lock the team.
`scoring._maintenance.recompute_team_score` explicitly requires the participant
lock before the team lock. Team join, leave, and disband currently take the
team before participant writes, which is the opposite order.

When disband reads, a solve can be uncommitted. When disband later updates
members, a deadlock can occur. Dynamic decay also recomputes multiple
participants and teams. Do not add team-then-participant locks and then claim
that the race is solved. Do not move external flag verification under locks.

The implementation design must set a bounded, consistent serialization protocol
for the affected membership, dissolution, assignment, and submission writers.
The protocol must validate again each membership snapshot taken before locking.
Use existing transactions and locks. A global mutex, new queue, or speculative
retry framework is not necessary.

On PostgreSQL, prove two results. A solve committed before the dissolution
serialization point prevents deletion. If dissolution wins first, the existing
locked submission membership gate refuses the submission. Do not use nullable
`select_related("team")` outer joins under `FOR UPDATE`. SQLite cannot prove
these properties.

Broader membership defects are existing risks. An example is a switch to
another team while the participant is still captain of the old team. These
defects do not give permission for an unrelated rewrite.

## Evidence required from implementation; non-goals

Use `tests/ctf/test_team_api.py`, `test_team_submission.py`,
`test_event_staff_api.py`, `test_drf_api_token_access.py`,
`test_unified_authorization.py`, and the PostgreSQL pattern in
`test_services/test_submission_concurrency.py`. Use
`tests/contracts/test_identity_authorization_surfaces.py` for the inventory
rows. Cover the direct services and the HTTP and SPA behavior:

- Correct zero-point solves refuse dissolution.
- Incorrect attempts and awards alone allow dissolution.
- Correct submissions of ineligible members still count.
- A captain who is the only member cannot bypass the refusal with leave.
- A denial keeps the membership, captain, deletion, and invalidation state.

Make the stated soft-delete and current-membership semantics explicit in the
evidence.

Prove these cases:

- Reassignment by the owner or an authorized co-organizer.
- Denial for an unrelated event and for insufficient capability or scope.
- Policy unavailability.
- Malformed, missing, and out-of-team targets.
- Recovery from a stale or null captain.
- Concurrent submission and dissolution, and concurrent transfer, removal, and
  reassignment.
- Audit rollback.

SPA evidence must show an accessible organizer action, pending and error
handling, and refreshed captain state. It must also show cache invalidation of
each affected organizer and participant team projection. Keep invite secrets out
of organizer responses and non-captain refreshes.

ADR-019 requires real first-party service behavior. Mock only external
boundaries, such as policy provider I/O. Do not mock captain or solve helpers.

Targeted mutation evidence should detect removal of the solve guard, the
last-member guard, the membership or event checks, or the organizer action
check. Run targeted tests locally. Full suites belong in CI. Keep the ADR guard,
Ruff and the relevant import checks, generated-contract drift checks, frontend
typing, and targeted component tests.

This preflight changes guidance only. It does not implement the feature, write
tests, change requirement status or traceability, publish a PR, or deploy
anything.

The implementation does not redesign scoring or history. It does not restrict
all membership changes after solves or repair historical captain rows. It does
not expose a general team CRUD API, expand staff powers, change event
ownership, or add notifications. A larger transactional correction can be
necessary to satisfy the race invariant. That correction must stay explicit
and bounded, and must not be hidden in an endpoint patch.

## Implementation design

The organizer action selects a participant on the participant detail page.
The request names the persisted team and the selected participant UUID.
The response returns captain state without invite codes.
The detail projection adds stable team and captain IDs.

Team mutations lock current members in primary-key order before they lock the team.
Member locks use NOWAIT and return a state conflict when a member is busy.
This prevents a cycle with dynamic scoring, which can hold another member first.
The mutations then compare current membership with the snapshot.
A changed snapshot produces a state conflict with no writes.

Join locks the joining participant before the target team.
Submission already locks its participant before it maintains team scores.
These locks serialize dissolution with submission, without external verification under locks.
The service checks captain authority again after locking.
This protocol keeps the participant-before-team scoring order.
Tests must prove the protocol on PostgreSQL.

References: Django 6.0 QuerySet API, select_for_update and exists,
https://docs.djangoproject.com/en/6.0/ref/models/querysets/ .
DRF permissions, object-level checks,
https://www.django-rest-framework.org/api-guide/permissions/ .
Existing service and policy boundaries stay intact.
Thus, no deployment or ADR change is necessary.

The browser is outside the server trust boundary.
The credential and event-policy checks protect team ownership against forged IDs.
The service verifies membership again to protect against stale browser state.
The database transaction protects captain changes and the strict audit record together.
Domain conflicts keep the team and its member references.
No invite secret crosses the organizer response boundary.

## Delivered behavior and evidence map

`_require_no_solves` in `ctf/services/team.py` implements the solve restriction.
Both disband and last-member leave call the restriction before they change membership.
The zero-point API regression and cached-score tests cover this criterion.

Organizer reassignment uses `reassign_captain` and the organizer `TeamCaptainView`.
The participant detail card offers assignment to actors with team capability.
API tests cover success, unrelated actors, and targets outside the team.
The component tests cover the action, errors, and capability visibility.
PostgreSQL tests cover both orders of submission and dissolution.

The protocol can refuse a busy team before a concurrent submission commits.
The caller refreshes state and then tries again.
There is no automatic retry and no discarded write.

Review made the concurrency evidence stronger.
The solve-first test requires NOWAIT refusal before it commits the solve.
The dissolution-first test observes the PostgreSQL lock wait of the submission before it commits dissolution.
This forces database overlap and does not depend on thread scheduling.
Mutation checks remove member locking and locked membership validation independently.

The authorization surface inventory, `tests/contracts/identity_authorization_surfaces.json`, also records the new team endpoint.
Its persisted team locator maps to `event.manage_teams` on the event.
The change did not alter the historical baseline.
