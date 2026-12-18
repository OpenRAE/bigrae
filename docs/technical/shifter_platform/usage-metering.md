# Usage metering

Reference for the per-user usage ledger, its capture points, and the administrator report.

Issue [#325](https://github.com/OpenRAE/bigrae/issues/325) requires per-user records of compute, storage, and NGFW usage.
An administrator must total that usage for each user over a selected period.
The [usage metering preflight](../../architecture/usage-metering-preflight-325.md) records the binding constraints.
ADRs 001, 025, 040, 043, 046, and 066 govern this design. It adds no new ADR or layer.

## Scope

The meter records platform-observed resource consumption.
It does not record prices, invoices, provider bills, or currency amounts.
The Administer **Cost** page stays unavailable until a cost source exists ([#1708](https://github.com/OpenRAE/bigrae/issues/1708)).

| Meter | Quantity | Interval opens | Interval closes | Report unit |
| --- | --- | --- | --- | --- |
| `compute` | Count of realized range instances | Range becomes `ready` | Range leaves `ready` | Instance-hours |
| `storage` | Sum of provisioned disk sizes of the realized members, in GB | Range becomes `ready` | Cleanup is verified absent | GB-hours |
| `ngfw` | 1 for each NGFW device | NGFW becomes `ready` | NGFW leaves `ready` | NGFW-hours |

Storage stays open while a range is paused or failed, because disks can exist in these states.
A `destroyed` result closes storage only with `VERIFIED_ABSENT` cleanup evidence (ADR-063-R4).
Without that evidence, residual disks can remain. Storage then continues as an interval with an unknown quantity.
A later destroy result with verified-absent evidence closes it.

Compute counts only observed `ready` time. Provision and teardown time before `ready` is not counted.

The meter covers RAES ranges (`raes-range` operations) and NGFW devices.
Legacy RangeSpec ranges are not metered. Their provision and destroy results do not pass through the authoritative applier.
Issue [#2554](https://github.com/OpenRAE/bigrae/issues/2554) removes that path.
Installation-owned warm-pool generations are not metered. A claimed generation starts metering when it becomes `ready` for its claimant.

Migration `0131_usage_interval` opens intervals at the cutover for resources that consume capacity at that time.
A RAES range that reached `ready` and is not destroyed gets storage. A `ready` range also gets compute. A `ready` NGFW device gets its interval.
The migration locks each Range row, then each NGFW row, and records no usage before the cutover.

## Architecture

Engine owns the ledger, because Engine owns realized resources and their lifecycle state.
The `config` composition root owns the HTTP report. It reads the ledger only through the `engine.services` facade.

```mermaid
flowchart LR
    Provisioner[Provisioner Job] -->|Operation result envelope| Inbox[(OperationResultInbox)]
    subgraph Engine [Engine trust boundary]
        Inbox -->|Validated, fenced result| Applier[Operation result applier]
        Applier -->|Status transition| Domain[(Range and NGFW Instance)]
        Applier -->|Open or close interval, same transaction| Ledger[(UsageInterval)]
        Moves[Owner, scope, and workspace move services] -->|Split interval, same transaction| Ledger
        Ledger -->|SQL aggregate| Report[Usage report service]
    end
    Admin[Administrator browser or API client] -->|HTTPS GET period| API[Usage API in config]
    API -->|Bounded period and actor| Report
    Report -->|installation.read_usage check| Authz[Authorization provider]
    Report -->|Per-user totals| API
    API -->|JSON totals| Admin
```

### Components

| Component | Location | Responsibility |
| --- | --- | --- |
| `UsageInterval` model | `engine/models/_usage.py` | Durable intervals with meter, resource, quantity, attribution, and times |
| Capture service | `engine/services/_usage/capture.py` | Opens, closes, and splits intervals from the current resource state |
| Report service | `engine/services/_usage/report.py` | Authorizes the reader and totals intervals for one period |
| Usage API | `config/api_usage.py` | Validates the query, maps errors, and serializes totals |
| Usage page | `frontend/src/features/administer/UsagePage.tsx` | Period selector and per-user table |

### Capture points

The operation result applier calls the capture service after it applies a `raes-range` or `ngfw` result.
An attached NGFW changes only in the cascade step, under the Instance lock that the step takes after the Range lock.
The call uses the inbox row's `created_at` as the observation time.
That time is stable, so a retried transaction records the same instant.
The applier already holds the resource lock, and the interval write shares its transaction.
A rejected, stale, or repeated result applies no transition, so it changes no interval.

Range owner moves, range scope moves, and workspace rebinds split open intervals at the move time.
The split closes each open interval and opens a copy with the new attribution at the same instant.
A warm-pool claim changes attribution before the range becomes `ready`, so no interval is open to split.
The move service holds the range lock, and the split shares its transaction.
Earlier usage keeps the owner and scope that were current when it occurred.

### Data model

Each interval stores the following values.
Resource identity is a UUID without a foreign key, so deletion of a range or device keeps its history.

- `meter`: `compute`, `storage`, or `ngfw`.
- `resource_uuid`: the Range UUID or the NGFW Instance UUID.
- `quantity`: a positive integer, or null when the quantity is unknown.
- `owner_principal_uuid` and `user_id`: the owner when the interval opened. Both are null for an NGFW device without a request.
- `scope_kind`, `account_id`, `organization_id`, `workspace_id`: the resource scope when the interval opened.
- `started_at` and `ended_at`: a half-open interval. A null end means the interval is open.

Database constraints enforce one open interval for each meter and resource, and `ended_at >= started_at`.
A realized member key is `<node address>#<index>`, and each member gets its node's disk size.
A storage quantity is null when any realized member has no recorded node disk size.
A compute quantity is null when the range has no realized instance projection.

### Report

The report accepts a UTC `start` and `end`, with `start < end` and at most 366 days.
It captures one cutoff time, the earlier of `end` and the current time.
For each interval, it clips the interval to `[start, cutoff)` in SQL and sums the overlap.
It groups by owner, meter, and quantity, then multiplies quantity by seconds in exact integers.

Each row identifies the owner by principal UUID and user ID.
It returns `compute_instance_seconds`, `storage_gb_seconds`, and `ngfw_seconds`.
It also returns `compute_unknown_seconds` and `storage_unknown_seconds` for intervals with an unknown quantity.
Unknown usage is not reported as zero.

The response returns `metering_started_at`, the time the ledger migration was applied. Earlier usage is not recorded.
The report builds every owner group before the API selects the requested page.

## Security

| Asset | Threat | Control | Verification |
| --- | --- | --- | --- |
| Usage records | A forged or replayed provisioner result changes usage | The applier validates envelope, version, digest, generation, ownership, and step order before capture | Applier tests for stale, conflicting, and repeated results |
| Usage records | A later owner change rewrites history | Move services split intervals in the move transaction | Owner and scope move tests |
| Usage records | Deletion erases history | No foreign key to the resource; no cascade | Model test that deletes a range |
| Usage report | An unauthorized principal reads per-user usage | `installation.read_usage` check on each request; temporary credentials denied; authorization failure denies | API tests for denied, temporary, and provider-failure cases |
| Usage report | A large period or result exhausts resources | Period limit, SQL aggregation, indexed time columns, page-number pagination | API validation tests |
| Usage report | An error leaks internal details | The shared error envelope returns authored messages only | API error tests |

The provisioner gets no write grant on the ledger table (ADR-043).
The report adds no secret, environment variable, external service, or provider call.
Principal UUIDs and user IDs are confidential customer data. Only `installation.read_usage` holders receive them.

## Authorization

`installation.read_usage` is an administrative installation action.
The Application Administrator and Installation Operator policies hold every administrative installation action, so both hold it.
An administrator can delegate it through a custom policy, as for `installation.read_audit`.
The bootstrap response returns `can_read_usage` as a navigation hint. The API makes the decision.

## API

`GET /api/v1/administer/usage/?start=<ISO 8601>&end=<ISO 8601>&page=<n>`

The query serializer rejects unknown parameters, repeated values, and naive times.
The report service rejects reversed periods and periods longer than 366 days.
Errors use the shared envelope: 400 for invalid input, 403 for a denied read, and 503 when the authorization provider is not available.
A denied read writes an `access_denied` audit record.
The response pages per-user rows, 50 rows to a page.

The **Administer > Usage** page selects whole UTC days.
It sends the first selected day at 00:00 UTC as `start` and the day after the last selected day as `end`.

## Limits

- Usage before the ledger migration is not recorded. Lifecycle timestamps cannot rebuild repeated pause and resume cycles.
- Times are platform observation times. They are not provider billing times.
- A range that fails before `ready` records no usage, but its partial resources can exist.
- A range that was destroyed before the cutover is not metered, also when its cleanup is not verified.
- A result that a worker from before the upgrade applies during the rollout changes no interval. The resource's next result corrects the interval.
