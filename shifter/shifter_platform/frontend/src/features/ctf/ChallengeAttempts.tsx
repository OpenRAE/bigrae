import { useState } from "react";

import { useCtfChallengeAttempts } from "@/api/ctf";
import type { CtfChallengeAttemptList } from "@/api/types";
import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent } from "@/components/ui/card";
import { Skeleton } from "@/components/ui/skeleton";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";

import { formatDateTime } from "./format";

function AttemptRows({ data }: Readonly<{ data: CtfChallengeAttemptList }>) {
  return (
    <Table className="mt-3">
      <TableHeader>
        <TableRow className="hover:bg-transparent">
          <TableHead>Time</TableHead>
          <TableHead>Result</TableHead>
          <TableHead>Submitted value</TableHead>
        </TableRow>
      </TableHeader>
      <TableBody>
        {data.submissions.map((attempt) => (
          <TableRow key={attempt.id}>
            <TableCell className="text-sm text-muted-foreground">{formatDateTime(attempt.submitted_at)}</TableCell>
            <TableCell>
              <Badge variant={attempt.is_correct ? "default" : "outline"}>
                {attempt.is_correct ? "Correct" : "Incorrect"}
              </Badge>
            </TableCell>
            <TableCell className="whitespace-normal">
              <code className="break-all font-mono text-xs">{attempt.submitted_flag}</code>
            </TableCell>
          </TableRow>
        ))}
      </TableBody>
    </Table>
  );
}

/**
 * The participant's own attempts on one challenge, newest first, one page at a
 * time (CTF-1305). The response carries the challenge event's history setting.
 */
export function ChallengeAttempts({ challengeId }: Readonly<{ challengeId: string }>) {
  const [page, setPage] = useState(1);
  const query = useCtfChallengeAttempts(challengeId, page);

  let body;
  if (query.isPending || query.fetchStatus !== "idle") {
    // Show values only after a completed read, so another session never shows earlier attempts.
    body = <Skeleton className="mt-3 h-16 w-full" />;
  } else if (query.isError) {
    body = (
      <Alert variant="destructive" className="mt-3">
        <AlertTitle>Could not load your attempts</AlertTitle>
        <AlertDescription>Please retry.</AlertDescription>
      </Alert>
    );
  } else if (!query.data.history_visible) {
    body = (
      <p className="mt-2 text-sm text-muted-foreground">The organizer turned off submission history for this event.</p>
    );
  } else if (query.data.total === 0) {
    body = <p className="mt-2 text-sm text-muted-foreground">No attempts yet.</p>;
  } else {
    body = (
      <>
        <AttemptRows data={query.data} />
        {page > 1 || query.data.next_page != null ? (
          <div className="mt-3 flex items-center justify-between text-xs text-muted-foreground">
            <span>
              {query.data.total} attempts, page {query.data.page}
            </span>
            <div className="flex gap-2">
              <Button variant="outline" size="sm" disabled={page <= 1} onClick={() => setPage(page - 1)}>
                Newer
              </Button>
              <Button
                variant="outline"
                size="sm"
                disabled={query.data.next_page == null}
                onClick={() => setPage(page + 1)}
              >
                Older
              </Button>
            </div>
          </div>
        ) : null}
      </>
    );
  }
  return (
    <Card className="mt-6">
      <CardContent>
        <section aria-labelledby="challenge-attempts-heading">
          <h2 id="challenge-attempts-heading" className="text-sm font-semibold">
            Your attempts
          </h2>
          {body}
        </section>
      </CardContent>
    </Card>
  );
}
