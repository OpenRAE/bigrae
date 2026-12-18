# Usage metering

Use this guide to total each user's compute, storage, and NGFW usage for a period.
The totals are installation-wide. A workspace selection does not restrict them.

## Access

You need current `installation.read_usage` authority and a credential that permits that action.
Application administrators and installation operators hold this action.
An administrator can delegate it through a custom policy.
The server checks authorization on each request.

## What it shows

Each row identifies one user by user ID and principal UUID.

| Column | Meaning |
| --- | --- |
| Compute (instance-hours) | Realized range instances multiplied by the hours the range was ready |
| Storage (GB-hours) | Provisioned disk GB of every realized instance multiplied by the hours from ready until cleanup is verified |
| NGFW (hours) | Hours that each NGFW device was ready |

Storage includes paused and failed time, because the disks can still exist.
After a range is destroyed, storage continues until the cleanup check confirms that no disk remains. Until then, those hours show as unknown.
When a range has no recorded instance count or disk size, the page shows those hours separately as unknown.
Unknown usage is not counted as zero.

The totals are platform observation times. They are not provider bills or prices.
Usage before metering started is not recorded. The page shows that start time.
Resources that were running or paused at that time are metered from that time.
Legacy RangeSpec ranges and installation-owned warm-pool ranges are not metered.

When a range moves to a different owner or workspace, earlier usage stays with the earlier owner.

## Select a period

1. Open **Administer > Usage**.
2. Set **From (UTC)** to the first day of the period.
3. Set **To (UTC)** to the last day of the period.
4. Select **Show usage**.

The period includes both days and must not be longer than 366 days.
A period that ends in the future is totaled to the current time.
The page address retains the period.
Share that address only with an authorized recipient. It does not grant access.

## API

`GET /api/v1/administer/usage/?start=<ISO 8601>&end=<ISO 8601>`

Times must include a time zone. `end` is not included in the period.
The API returns usage in quantity-seconds, 50 users to a page.
See the [usage metering reference](../technical/shifter_platform/usage-metering.md) for the fields and limits.
