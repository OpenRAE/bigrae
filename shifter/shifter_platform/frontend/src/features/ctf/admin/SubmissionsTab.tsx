import { useEffect, useState } from "react";

import { useCtfEventSubmissions } from "@/api/ctfAdmin";
import { ApiError } from "@/api/errors";
import type { CtfEventSubmissionRow, CtfEventSubmissionSearch } from "@/api/types";
import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import { Skeleton } from "@/components/ui/skeleton";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";

import { formatDateTime, fromDateTimeLocalValue } from "../format";

const PAGE_SIZE = 50;
const ALL_RESULTS = "all";

type ResultChoice = typeof ALL_RESULTS | "correct" | "incorrect";

interface NamedFilter {
  id: string;
  name: string;
}

interface Draft {
  result: ResultChoice;
  search: string;
  after: string;
  before: string;
}

interface Applied {
  draft: Draft;
  participant: NamedFilter | null;
  challenge: NamedFilter | null;
  revision: number;
}

const EMPTY_DRAFT: Draft = { result: ALL_RESULTS, search: "", after: "", before: "" };

/** Build the closed search body from the applied filters; empty filters are omitted. */
function searchBody(applied: Applied, page: number): CtfEventSubmissionSearch {
  const { draft, participant, challenge } = applied;
  const after = fromDateTimeLocalValue(draft.after);
  const before = fromDateTimeLocalValue(draft.before);
  return {
    ...(draft.result === ALL_RESULTS ? {} : { result: draft.result }),
    ...(draft.search ? { search: draft.search } : {}),
    ...(after ? { submitted_after: after } : {}),
    ...(before ? { submitted_before: before } : {}),
    ...(participant ? { participant: participant.id } : {}),
    ...(challenge ? { challenge: challenge.id } : {}),
    page,
    page_size: PAGE_SIZE,
  };
}

function FilterBadge({ label, onClear }: Readonly<{ label: string; onClear: () => void }>) {
  return (
    <Badge variant="secondary" className="gap-1">
      {label}
      <button type="button" className="ml-1 hover:text-foreground" aria-label={`Remove filter ${label}`} onClick={onClear}>
        ×
      </button>
    </Badge>
  );
}

function SubmissionRows({
  rows,
  onParticipant,
  onChallenge,
}: Readonly<{
  rows: CtfEventSubmissionRow[];
  onParticipant: (filter: NamedFilter) => void;
  onChallenge: (filter: NamedFilter) => void;
}>) {
  return (
    <Card className="overflow-hidden py-0">
      <Table>
        <TableHeader>
          <TableRow className="hover:bg-transparent">
            <TableHead className="w-[180px]">Time</TableHead>
            <TableHead>Participant</TableHead>
            <TableHead>Challenge</TableHead>
            <TableHead className="w-[110px]">Result</TableHead>
            <TableHead>Submitted value</TableHead>
            <TableHead className="w-[80px]">Points</TableHead>
          </TableRow>
        </TableHeader>
        <TableBody>
          {rows.map((row) => (
            <TableRow key={row.id}>
              <TableCell className="text-sm text-muted-foreground">{formatDateTime(row.submitted_at)}</TableCell>
              <TableCell>
                <button
                  type="button"
                  className="underline-offset-4 hover:underline"
                  onClick={() => onParticipant({ id: row.participant_id, name: row.participant_name })}
                >
                  {row.participant_name}
                </button>
              </TableCell>
              <TableCell>
                <button
                  type="button"
                  className="underline-offset-4 hover:underline"
                  onClick={() => onChallenge({ id: row.challenge_id, name: row.challenge_name })}
                >
                  {row.challenge_name}
                </button>
              </TableCell>
              <TableCell>
                <Badge variant={row.is_correct ? "default" : "outline"}>{row.is_correct ? "Correct" : "Incorrect"}</Badge>
              </TableCell>
              <TableCell className="whitespace-normal">
                <code className="break-all font-mono text-xs">{row.submitted_flag}</code>
              </TableCell>
              <TableCell>{row.points_awarded}</TableCell>
            </TableRow>
          ))}
        </TableBody>
      </Table>
    </Card>
  );
}

/** The organizer submission log of one event (CTF-1305): filter, search, and page through every attempt. */
export function SubmissionsTab({ eventId }: Readonly<{ eventId: string }>) {
  const [draft, setDraft] = useState<Draft>(EMPTY_DRAFT);
  const [applied, setApplied] = useState<Applied>({ draft: EMPTY_DRAFT, participant: null, challenge: null, revision: 0 });
  const [page, setPage] = useState(1);
  const query = useCtfEventSubmissions(eventId, searchBody(applied, page), applied.revision, Boolean(eventId));

  function apply(next: Partial<Omit<Applied, "revision">>) {
    setApplied((current) => ({ ...current, ...next, revision: current.revision + 1 }));
    setPage(1);
  }

  // The search text can hold a flag. Clear it when the session no longer authorizes the read.
  const unauthorized = query.error instanceof ApiError && (query.error.status === 401 || query.error.status === 403);
  useEffect(() => {
    if (!unauthorized) return;
    setDraft((current) => (current.search ? { ...current, search: "" } : current));
    setApplied((current) => (current.draft.search ? { ...current, draft: { ...current.draft, search: "" } } : current));
  }, [unauthorized]);

  let body;
  // Show rows only after a completed read, so a new filter or a refocus never shows earlier rows.
  if (query.isPending || query.fetchStatus !== "idle") {
    body = <Skeleton className="h-48 w-full" />;
  } else if (query.isError) {
    body = (
      <Alert variant="destructive">
        <AlertTitle>Could not load submissions</AlertTitle>
        <AlertDescription>Check the filters and retry.</AlertDescription>
      </Alert>
    );
  } else if (query.data.submissions.length === 0) {
    body = (
      <Card>
        <CardContent className="grid place-items-center px-6 py-16 text-center">
          <p className="text-sm font-medium">No submissions match</p>
        </CardContent>
      </Card>
    );
  } else {
    body = (
      <>
        <SubmissionRows
          rows={query.data.submissions}
          onParticipant={(participant) => apply({ participant })}
          onChallenge={(challenge) => apply({ challenge })}
        />
        <div className="mt-3 flex items-center justify-between text-sm text-muted-foreground">
          <span>
            {query.data.count} submissions, page {query.data.page}
          </span>
          <div className="flex gap-2">
            <Button variant="outline" size="sm" disabled={page <= 1} onClick={() => setPage(page - 1)}>
              Previous
            </Button>
            <Button variant="outline" size="sm" disabled={query.data.next_page == null} onClick={() => setPage(page + 1)}>
              Next
            </Button>
          </div>
        </div>
      </>
    );
  }

  return (
    <div className="space-y-4">
      <form
        className="flex flex-wrap items-end gap-3"
        onSubmit={(event) => {
          event.preventDefault();
          apply({ draft });
        }}
      >
        <div className="flex flex-col gap-2">
          <Label htmlFor="submissions-result">Result</Label>
          <Select value={draft.result} onValueChange={(value) => setDraft({ ...draft, result: value as ResultChoice })}>
            <SelectTrigger id="submissions-result" className="w-36">
              <SelectValue />
            </SelectTrigger>
            <SelectContent>
              <SelectItem value={ALL_RESULTS}>All</SelectItem>
              <SelectItem value="correct">Correct</SelectItem>
              <SelectItem value="incorrect">Incorrect</SelectItem>
            </SelectContent>
          </Select>
        </div>
        <div className="flex flex-col gap-2">
          <Label htmlFor="submissions-search">Search</Label>
          <Input
            id="submissions-search"
            maxLength={100}
            placeholder="Participant, challenge, or value"
            value={draft.search}
            onChange={(event) => setDraft({ ...draft, search: event.target.value })}
            className="w-64"
          />
        </div>
        <div className="flex flex-col gap-2">
          <Label htmlFor="submissions-after">From</Label>
          <Input
            id="submissions-after"
            type="datetime-local"
            value={draft.after}
            onChange={(event) => setDraft({ ...draft, after: event.target.value })}
          />
        </div>
        <div className="flex flex-col gap-2">
          <Label htmlFor="submissions-before">To</Label>
          <Input
            id="submissions-before"
            type="datetime-local"
            value={draft.before}
            onChange={(event) => setDraft({ ...draft, before: event.target.value })}
          />
        </div>
        <Button type="submit" size="sm">
          Apply
        </Button>
      </form>
      {applied.participant || applied.challenge ? (
        <div className="flex flex-wrap gap-2">
          {applied.participant ? (
            <FilterBadge label={`Participant: ${applied.participant.name}`} onClear={() => apply({ participant: null })} />
          ) : null}
          {applied.challenge ? (
            <FilterBadge label={`Challenge: ${applied.challenge.name}`} onClear={() => apply({ challenge: null })} />
          ) : null}
        </div>
      ) : null}
      {body}
    </div>
  );
}
