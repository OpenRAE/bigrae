/**
 * Administer usage report (#325): each user's compute, storage, and NGFW usage
 * over a selected UTC period. The server authorizes `installation.read_usage`
 * on every request and owns all totals; this page only selects the period and
 * formats quantity-seconds as hours. The period lives in the page address, so a
 * refresh or shared link reproduces the same query.
 *
 * Unknown quantities are shown separately and are never counted as zero.
 */
import { useState } from "react";
import { Link, useSearchParams } from "react-router";

import { ApiError } from "@/api/errors";
import type { UsageTotals } from "@/api/types";
import { useUsageReport, type UsagePeriod } from "@/api/usage";
import { PageHeader } from "@/components/page-header";
import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import { Card } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Skeleton } from "@/components/ui/skeleton";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";

import { formatTimestamp } from "./format";
import { userPath } from "./routes";

const SECONDS_PER_HOUR = 3600;
const DAY_MS = 24 * 60 * 60 * 1000;
const DATE_SHAPE = /^\d{4}-\d{2}-\d{2}$/;

const hours = new Intl.NumberFormat("en", { minimumFractionDigits: 2, maximumFractionDigits: 2 });

function formatHours(seconds: number): string {
  return hours.format(seconds / SECONDS_PER_HOUR);
}

/** Midnight UTC at the start of a `YYYY-MM-DD` day, or undefined for another value. */
function utcDayStart(value: string | null): Date | undefined {
  if (!value || !DATE_SHAPE.test(value)) return undefined;
  const day = new Date(`${value}T00:00:00Z`);
  return Number.isNaN(day.getTime()) ? undefined : day;
}

/** Convert inclusive UTC days `from..to` into the half-open API period `[from, to + 1 day)`. */
function parsePeriod(params: URLSearchParams): UsagePeriod | undefined {
  const from = utcDayStart(params.get("from"));
  const to = utcDayStart(params.get("to"));
  if (!from || !to) return undefined;
  const page = Number(params.get("page") ?? "1");
  return {
    start: from.toISOString(),
    end: new Date(to.getTime() + DAY_MS).toISOString(),
    page: Number.isInteger(page) && page > 1 ? page : undefined,
  };
}

export function UsagePage() {
  const [params, setParams] = useSearchParams();
  const period = parsePeriod(params);
  const [draft, setDraft] = useState({ from: params.get("from") ?? "", to: params.get("to") ?? "" });
  const query = useUsageReport(period);

  function applyPeriod(event: React.FormEvent) {
    event.preventDefault();
    // A new period resets to the first page.
    setParams(new URLSearchParams({ from: draft.from, to: draft.to }));
  }

  function goToPage(page: number) {
    const next = new URLSearchParams(params);
    if (page > 1) {
      next.set("page", String(page));
    } else {
      next.delete("page");
    }
    setParams(next);
  }

  return (
    <>
      <PageHeader title="Usage" description="Compute, storage, and NGFW usage for each user" />

      <form className="mb-4 grid grid-cols-1 gap-3 sm:grid-cols-3" onSubmit={applyPeriod} aria-label="Usage period">
        <div className="flex flex-col gap-1.5">
          <Label htmlFor="usage-from">From (UTC)</Label>
          <Input id="usage-from" type="date" required value={draft.from} onChange={(event) => setDraft({ ...draft, from: event.target.value })} />
        </div>
        <div className="flex flex-col gap-1.5">
          <Label htmlFor="usage-to">To (UTC)</Label>
          <Input id="usage-to" type="date" required value={draft.to} onChange={(event) => setDraft({ ...draft, to: event.target.value })} />
        </div>
        <div className="flex items-end">
          <Button type="submit" variant="outline" size="sm">
            Show usage
          </Button>
        </div>
      </form>

      <Card className="overflow-hidden py-0" aria-busy={query.isFetching}>
        <UsageBody period={period} query={query} />
      </Card>

      {query.data && (query.data.next || query.data.previous) ? (
        <div className="mt-4 flex items-center gap-2">
          <Button variant="outline" size="sm" disabled={!query.data.previous} onClick={() => goToPage((period?.page ?? 1) - 1)}>
            Previous
          </Button>
          <Button variant="outline" size="sm" disabled={!query.data.next} onClick={() => goToPage((period?.page ?? 1) + 1)}>
            Next
          </Button>
        </div>
      ) : null}
    </>
  );
}

function UsageBody({
  period,
  query,
}: Readonly<{
  period: UsagePeriod | undefined;
  query: ReturnType<typeof useUsageReport>;
}>) {
  if (!period) {
    return <EmptyState title="Choose a period" detail="Select the first and last UTC day to total each user's usage." />;
  }
  if (query.isLoading) {
    return (
      <div className="space-y-3 p-4">
        {[0, 1, 2].map((row) => (
          <Skeleton key={row} className="h-10 w-full" />
        ))}
      </div>
    );
  }
  if (query.isError) {
    return <UsageError error={query.error} />;
  }
  const data = query.data;
  if (!data) return null;

  return (
    <>
      <p className="border-b px-4 py-3 text-sm text-muted-foreground">
        Totals to {formatTimestamp(data.cutoff)}.{" "}
        {data.metering_started_at
          ? `Usage before ${formatTimestamp(data.metering_started_at)} was not recorded.`
          : "The metering start time is not available."}
      </p>
      {data.results.length === 0 ? (
        <EmptyState title="No usage in this period" detail="No user had recorded compute, storage, or NGFW usage." />
      ) : (
        <UsageTable rows={data.results} />
      )}
    </>
  );
}

function UsageTable({ rows }: Readonly<{ rows: UsageTotals[] }>) {
  return (
    <Table>
      <TableHeader>
        <TableRow className="hover:bg-transparent">
          <TableHead>User</TableHead>
          <TableHead className="text-right">Compute (instance-hours)</TableHead>
          <TableHead className="text-right">Storage (GB-hours)</TableHead>
          <TableHead className="text-right">NGFW (hours)</TableHead>
        </TableRow>
      </TableHeader>
      <TableBody>
        {rows.map((row) => (
          <TableRow key={`${row.owner_principal_uuid ?? ""}:${row.user_id ?? ""}`}>
            <TableCell className="text-sm">
              {row.user_id === null ? null : <Link to={userPath(row.user_id)}>User {row.user_id}</Link>}
              {row.owner_principal_uuid ? <span className="block font-mono text-xs">{row.owner_principal_uuid}</span> : null}
            </TableCell>
            <QuantityCell seconds={row.compute_instance_seconds} unknownSeconds={row.compute_unknown_seconds} unknownLabel="with unknown instance count" />
            <QuantityCell seconds={row.storage_gb_seconds} unknownSeconds={row.storage_unknown_seconds} unknownLabel="with unknown GB" />
            <QuantityCell seconds={row.ngfw_seconds} unknownSeconds={0} unknownLabel="" />
          </TableRow>
        ))}
      </TableBody>
    </Table>
  );
}

function QuantityCell({
  seconds,
  unknownSeconds,
  unknownLabel,
}: Readonly<{ seconds: number; unknownSeconds: number; unknownLabel: string }>) {
  return (
    <TableCell className="text-right text-sm tabular-nums">
      {formatHours(seconds)}
      {unknownSeconds > 0 ? (
        <span className="block text-xs text-muted-foreground">
          + {formatHours(unknownSeconds)} h {unknownLabel}
        </span>
      ) : null}
    </TableCell>
  );
}

function UsageError({ error }: Readonly<{ error: unknown }>) {
  let title = "Could not load usage";
  let detail = "Please retry. If the problem persists, contact an administrator.";
  if (error instanceof ApiError && error.status === 403) {
    title = "You do not have permission to view usage";
    detail = "Usage totals require the installation.read_usage permission.";
  } else if (error instanceof ApiError && error.status === 400) {
    title = "That period is not valid";
    detail = "The first day must not be after the last day, and the period must not be longer than 366 days.";
  }
  return (
    <div className="p-4">
      <Alert variant="destructive">
        <AlertTitle>{title}</AlertTitle>
        <AlertDescription>{detail}</AlertDescription>
      </Alert>
    </div>
  );
}

function EmptyState({ title, detail }: Readonly<{ title: string; detail: string }>) {
  return (
    <div className="grid place-items-center px-6 py-16 text-center">
      <p className="text-sm font-medium">{title}</p>
      <p className="mt-1 text-sm text-muted-foreground">{detail}</p>
    </div>
  );
}
