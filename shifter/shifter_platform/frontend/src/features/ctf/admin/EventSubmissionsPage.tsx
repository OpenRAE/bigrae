import { useParams } from "react-router";

import { PageHeader } from "@/components/page-header";

import { SubmissionsTab } from "./SubmissionsTab";

/**
 * The submission log of one event on its own page (CTF-1305). Event staff such
 * as judges can hold the submission review grant without the organizer role or
 * event read access, so this page needs neither; the API authorizes each read.
 */
export function EventSubmissionsPage() {
  const eventId = useParams().eventId ?? "";
  return (
    <>
      <PageHeader title="Submissions" description="Every flag submission of this event" />
      <SubmissionsTab eventId={eventId} />
    </>
  );
}
