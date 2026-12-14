# Range-to-workspace scoping administration (technical)

This reference describes range-to-workspace scoping administration (PLAT-237, issue #1944). It covers the scoped range query and the command that changes workspace scope. It is constrained by PLAT-241 (cloud-agnostic, proven components) and the
architecture preflight at
[Range-to-workspace scoping administration preflight (#1944)](https://github.com/OpenRAE/bigrae/blob/a1dbd59ec1b869200779bd822184cb1dcce4ede5/docs/_deprecated/architecture/range-workspace-scoping-administration-preflight-1944.md).

## What is administered

A range's workspace binding is the scalar `workspace_id` copied from CMS request
intent to the CMS range projection and the Engine range. It is a soft reference,
not a cross-layer ForeignKey (ADR-001-R2, ADR-046). This feature administers that
one fact. It never changes the range owner, source, lifecycle, lease, or access.

## Authority

Native scope administration uses current credentials, action ceilings, and SQL-owned ancestry.
`PolicyWorkspaceRangeScopeListView` calls `policy_list_range_scope_bindings`.
`PolicyRangeWorkspaceRebindView` calls `policy_rebind_range_workspace`.
Both services are exported through `cms.services`.
The owning Workspaces service authorizes the source and destination before mutation.
Legacy owner/admin roles and staff flags are not the current authority boundary.

The API accepts admitted bearer credentials or current browser sessions.
Browser mutations require CSRF. Invalid bearer proof fails before session fallback.
The destination must be live.
The retained owner needs destination-workspace membership; account membership alone is insufficient.

Current local proof and expected ancestry are checked again under the owning locks.
Unavailable policy cannot authorize a partial move.

## Service and persistence boundary

CMS owns request intent, the range projection, and both administration operations. ADR-001 permits CMS to compose `engine.services` and `workspaces.services`. The seam lives in
`cms/services/_policy_range_scope.py`.

`policy_list_range_scope_bindings(actor, provider, *, workspace_uuid)` authorizes the current credential on the exact workspace and returns an ordered queryset of
its range projections for the API to paginate. An explicit DRF serializer exposes request UUID, owner ID, source, status, scenario, timestamps, and derived `is_reassignable`. It is not a `ModelSerializer`. It exposes no internal ID, range specification, address, credential, or ORM object.

`policy_rebind_range_workspace(actor, provider, *, request_id, target_workspace_uuid, audit)` runs
policy admission before a `transaction.atomic` block.
The operation:

1. locks and uniquely resolves the CMS Request and its one RangeInstance and
   confirms they carry the same expected source scope;
2. fails closed for a range that is not Mission Control sourced (see below);
3. prepares current source and destination policy with `authorize_policy_range_rebind`. The locked commit checks that admitted ancestry is unchanged;
4. calls `engine.services.rebind_range_workspace_by_request` with expected-source
   compare-and-set semantics; and
5. moves CMS projections and quota reservation to the target. It writes a strict request-attributed `shared.audit` event with internal IDs and old/new scope. Any failure rolls back the transaction.

A range that a principal owns has no Django owner and can have account-only ancestry.
`policy_rebind_range_workspace` sends that range to `rebind_scoped_range_workspace` in `cms/services/_scoped_range_scope.py`.
That move authorizes the source and destination parents with `manage_range_scope` through the configured provider.
It moves the Engine range with `engine.services.prepare_range_scope_move` and `commit_range_scope_move`.
The commit records the custody change, and the CMS projections and quota reservation move in the same transaction.

The transaction also records the exact old and new parent edges for OpenFGA.
After commit, OpenFGA replaces the old edge with the new edge in one write.
The command confirms the new edge before it reports success.
If the range's first parent is still unpublished, the move writes the new edge directly.
A delayed creation write cannot restore the old edge.

Under the locks, the owner must be a member of the exact destination workspace.
The source may be an archived workspace, so ranges can leave it.
The destination must be live.
The scope resolvers admit an archived workspace only when the source side of this move asks for it.
The commit requires exactly one Engine range for the request and fails closed on a duplicate.
The Engine compare-and-set below refuses a principal-owned range, so no other path can move one.

Moving to the current consistent binding is an authorized idempotent no-op that
writes no mutation audit. Missing, duplicate, or disagreeing projections return a bounded conflict. Concurrent moves and unexpected Engine bindings also conflict. The command does not silently repair or overwrite them.

If publication fails after commit, the API returns `publication_pending`.
Retry the same move to confirm the recorded parent.
Operators can also run `python manage.py reconcile_range_authorization --request-id <uuid>`.
The range fails authorization while its SQL and OpenFGA ancestry differ.
Further moves wait until OpenFGA confirms the recorded parent.
The upgrade stages old scope moves with retained source ancestry for the same reconciliation command.

After an OpenFGA restore, the command can replay the latest move even when SQL records its earlier confirmation.

## Engine compare-and-set

`engine.services.rebind_range_workspace_by_request` was changed from an
unconditional bulk update to an expected-source compare-and-set. It takes a row
lock, resolves exactly one Engine range for the request, and returns a
`RangeWorkspaceRebindOutcome` (`UPDATED`, `UNCHANGED`, `NOT_FOUND`, or
`SOURCE_MISMATCH`); a duplicate projection raises `RangeProjectionIntegrityError`.
The Engine still never resolves or authorizes a workspace (ADR-046-R1). The owner-rehome path in `cms/services/_range_reassign.py` supplies the expected current binding. A non-success outcome rolls back that path.

## Domain-owned aggregates fail closed

A range that belongs to an immutable domain-owned workspace aggregate, such as an
ADR-051 capture-the-flag event, cannot be moved independently.
The shared aggregate boundary detects retained domain ownership.
The scope command uses this boundary to refuse independent moves.

## API surface

Both routes live under the CMS API at `/api/v1/cms/`:

- `GET workspaces/<uuid:workspace_uuid>/range-scoping/` lists the ranges scoped to
  a workspace, paginated. An unknown or unauthorized workspace returns one opaque
  404. The response uses `owner_id: null` for owners without a Django user ID.
- `POST ranges/<uuid:request_id>/scope/` reassigns a range's scope. The body
  is a closed `{ "target_workspace_uuid": "<uuid>" }`. The classified
  `RangeScopeAdminError` maps to a bounded status: 404 when the range is absent or its source cannot be administered. Target-ineligible, conflict, and not-reassignable outcomes return an opaque 409. A malformed target
  UUID is a 400 at the serializer.

The committed OpenAPI contract (`openapi/v1.json`) and the generated frontend
types (`frontend/src/api/schema.d.ts`) are regenerated with `npm run gen:api`.

## SPA surface

`WorkspaceAdministrationPanel.tsx` includes `RangeScopePanel.tsx` under
`frontend/src/features/administer/accounts/`. The panel lists the ranges and
accepts the UUID of the destination workspace.
It uses server-derived action hints and public UUIDs.
The server reauthorizes each command and checks target state and owner eligibility.

## Cloud neutrality

Reassignment changes SQL custody and the OpenFGA parent.
It dispatches no cloud infrastructure work.
The move preserves pinned egress and provider placement.
Destination workspace quota still applies.
