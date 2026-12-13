/**
 * TanStack Query hooks for the CTF organizer (admin) workspace API surface
 * (#1372). Split from `ctf.ts` so each file stays within the size budget.
 *
 * The organizer workspace mutates through the same canonical `/api/v1/ctf/`
 * routes; caching, invalidation, and retry policy live here. Reads use the
 * organizer key namespaces declared on `ctfKeys`; mutations invalidate the
 * affected list/detail reads. All calls go through the shared schema-checked
 * `api` client.
 */
import { skipToken, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { api, formDataBody } from "./client";
import { CONTENT_IMAGE_POLL_MS, ctfKeys } from "./ctf";
import type {
  ContentScopeOption,
  CtfChallengeWrite,
  CtfEventSubmissionSearch,
  CtfEventWrite,
  CtfFlagWrite,
  CtfHintWrite,
  CtfOrganizerContentImages,
  CtfOrganizerParticipantDetail,
  CtfParticipantAdd,
  CtfParticipantPasswordRequest,
  CtfPublicRegistrationDispositionAction,
  CtfPrerequisiteWrite,
} from "./types";

// --- Events ---------------------------------------------------------------

export function useCtfEvents(page = 1, search = "") {
  const query = { page, page_size: 50, search };
  return useQuery({
    queryKey: [...ctfKeys.events(), query],
    queryFn: ({ signal }) => api.get("/api/v1/ctf/events/", { params: { query }, signal }),
  });
}

export function useCtfEvent(eventId: string, enabled = true) {
  return useQuery({
    queryKey: ctfKeys.event(eventId),
    enabled: enabled && Boolean(eventId),
    queryFn: ({ signal }) => api.get("/api/v1/ctf/events/{event_id}/", { params: { path: { event_id: eventId } }, signal }),
  });
}

export function useCtfScenarios(scope: ContentScopeOption | null) {
  // A null scope field is absent from the query string.
  const query = scope ? {
    scope_kind: scope.scope_kind,
    account: scope.account ?? undefined,
    organization: scope.organization ?? undefined,
    workspace: scope.workspace ?? undefined,
  } : undefined;
  return useQuery({
    queryKey: [...ctfKeys.scenarios(), query],
    queryFn: query
      ? ({ signal }) => api.get("/api/v1/ctf/scenario-options/", { params: { query }, signal })
      : skipToken,
  });
}

export function useCreateCtfEvent() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (body: CtfEventWrite) =>
      api.post("/api/v1/ctf/events/", { body }),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ctfKeys.events() }),
  });
}

export function useUpdateCtfEvent(eventId: string) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (body: CtfEventWrite) =>
      api.put("/api/v1/ctf/events/{event_id}/", { params: { path: { event_id: eventId } }, body }),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ctfKeys.event(eventId) });
      queryClient.invalidateQueries({ queryKey: ctfKeys.events() });
    },
  });
}

export function useDeleteCtfEvent() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (eventId: string) => api.delete("/api/v1/ctf/events/{event_id}/", { params: { path: { event_id: eventId } } }),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ctfKeys.events() }),
  });
}

export function useForceDeleteCtfEvent(eventId: string) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (confirmationName: string) =>
      api.post("/api/v1/ctf/events/{event_id}/force-delete/", {
        params: { path: { event_id: eventId } },
        body: { confirmation_name: confirmationName },
      }),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ctfKeys.events() }),
  });
}

/**
 * Refresh a managed event's content to the configured, digest-pinned revision
 * (#1971). `expectedCurrentDigest` is the optimistic fence the organizer
 * currently sees; the server owns the target. Invalidates the event detail and
 * its challenge lists so corrected titles/flags surface immediately.
 */
export function useRefreshCtfEventContent(eventId: string) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (expectedCurrentDigest: string) =>
      api.post("/api/v1/ctf/events/{event_id}/content/refresh/", {
        params: { path: { event_id: eventId } },
        body: { expected_current_digest: expectedCurrentDigest },
      }),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ctfKeys.event(eventId) });
      queryClient.invalidateQueries({ queryKey: ctfKeys.challenges() });
    },
  });
}

// --- Challenges -----------------------------------------------------------

export function useCtfEventChallenges(eventId: string, enabled = true) {
  return useQuery({
    queryKey: ctfKeys.adminChallenges(eventId),
    enabled: enabled && Boolean(eventId),
    queryFn: ({ signal }) =>
      api.get("/api/v1/ctf/events/{event_id}/challenges/", { params: { path: { event_id: eventId } }, signal }),
  });
}

/** Poll interval while any image copy of the event is pending; no polling otherwise. */
export function eventContentImagesRefetchInterval(data: CtfOrganizerContentImages | undefined): number | false {
  return data?.images.some((image) => image.status === "pending") ? CONTENT_IMAGE_POLL_MS : false;
}

/** Every external image of an event with its copy state (#2090). */
export function useCtfEventContentImages(eventId: string | undefined) {
  return useQuery({
    queryKey: ctfKeys.eventContentImages(eventId ?? ""),
    enabled: Boolean(eventId),
    queryFn: ({ signal }) => api.get("/api/v1/ctf/events/{event_id}/content-images/", { params: { path: { event_id: eventId ?? "" } }, signal }),
    refetchInterval: (query) => eventContentImagesRefetchInterval(query.state.data),
  });
}

export function useCtfOrganizerChallenge(challengeId: string, enabled = true) {
  return useQuery({
    queryKey: ctfKeys.adminChallenge(challengeId),
    enabled: enabled && Boolean(challengeId),
    queryFn: ({ signal }) =>
      api.get("/api/v1/ctf/challenges/{challenge_id}/", { params: { path: { challenge_id: challengeId } }, signal }),
  });
}

export function useCreateCtfChallenge(eventId: string) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (body: CtfChallengeWrite) =>
      api.post("/api/v1/ctf/events/{event_id}/challenges/", { params: { path: { event_id: eventId } }, body }),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ctfKeys.adminChallenges(eventId) }),
  });
}

export function useUpdateCtfChallenge(challengeId: string) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (body: CtfChallengeWrite) =>
      api.put("/api/v1/ctf/challenges/{challenge_id}/", { params: { path: { challenge_id: challengeId } }, body }),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ctfKeys.adminChallenge(challengeId) });
      queryClient.invalidateQueries({ queryKey: ctfKeys.adminChallengesAll() });
    },
  });
}

export function useDeleteCtfChallenge() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (challengeId: string) =>
      api.delete("/api/v1/ctf/challenges/{challenge_id}/", { params: { path: { challenge_id: challengeId } } }),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ctfKeys.adminChallengesAll() }),
  });
}

// --- Flags (write-only from the organizer UI) -----------------------------

export function useAddCtfFlag(challengeId: string) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (body: CtfFlagWrite) =>
      api.post("/api/v1/ctf/challenges/{challenge_id}/flags/add/", { params: { path: { challenge_id: challengeId } }, body }),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ctfKeys.adminChallenge(challengeId) }),
  });
}

export function useRemoveCtfFlag(challengeId: string) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (flagId: string) => api.post("/api/v1/ctf/flags/{flag_id}/remove/", { params: { path: { flag_id: flagId } } }),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ctfKeys.adminChallenge(challengeId) }),
  });
}

// --- Hints ----------------------------------------------------------------

export function useCtfChallengeHints(challengeId: string, enabled = true) {
  return useQuery({
    queryKey: ctfKeys.hints(challengeId),
    enabled: enabled && Boolean(challengeId),
    queryFn: ({ signal }) => api.get("/api/v1/ctf/challenges/{challenge_id}/hints/", { params: { path: { challenge_id: challengeId } }, signal }),
  });
}

export function useAddCtfHint(challengeId: string) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (body: CtfHintWrite) =>
      api.post("/api/v1/ctf/challenges/{challenge_id}/hints/", { params: { path: { challenge_id: challengeId } }, body }),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ctfKeys.hints(challengeId) });
      queryClient.invalidateQueries({ queryKey: ctfKeys.adminChallenge(challengeId) });
    },
  });
}

export function useDeleteCtfHint(challengeId: string) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (hintId: string) => api.post("/api/v1/ctf/hints/{hint_id}/delete/", { params: { path: { hint_id: hintId } } }),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ctfKeys.hints(challengeId) });
      queryClient.invalidateQueries({ queryKey: ctfKeys.adminChallenge(challengeId) });
    },
  });
}

// --- Files ----------------------------------------------------------------

export function useCtfChallengeFiles(challengeId: string, enabled = true) {
  return useQuery({
    queryKey: ctfKeys.files(challengeId),
    enabled: enabled && Boolean(challengeId),
    queryFn: ({ signal }) =>
      api.get("/api/v1/ctf/challenges/{challenge_id}/files/", { params: { path: { challenge_id: challengeId } }, signal }),
  });
}

export function useUploadCtfChallengeFile(challengeId: string) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: ({ file, displayName }: { file: File; displayName?: string }) =>
      api.post("/api/v2/ctf/challenges/{challenge_id}/files/", {
        params: { path: { challenge_id: challengeId } },
        body: { file, display_name: displayName || undefined },
        bodySerializer: formDataBody,
      }),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ctfKeys.files(challengeId) }),
  });
}

export function useDeleteCtfChallengeFile(challengeId: string) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (fileId: string) => api.post("/api/v1/ctf/files/{file_id}/delete/", { params: { path: { file_id: fileId } } }),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ctfKeys.files(challengeId) }),
  });
}

// --- Prerequisites --------------------------------------------------------

export function useCtfChallengePrerequisites(challengeId: string, enabled = true) {
  return useQuery({
    queryKey: ctfKeys.prerequisites(challengeId),
    enabled: enabled && Boolean(challengeId),
    queryFn: ({ signal }) =>
      api.get("/api/v1/ctf/challenges/{challenge_id}/prerequisites/", { params: { path: { challenge_id: challengeId } }, signal }),
  });
}

export function useAddCtfPrerequisite(challengeId: string) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (body: CtfPrerequisiteWrite) =>
      api.post("/api/v1/ctf/challenges/{challenge_id}/prerequisites/", {
        params: { path: { challenge_id: challengeId } },
        body,
      }),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ctfKeys.prerequisites(challengeId) }),
  });
}

export function useDeleteCtfPrerequisite(challengeId: string) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (prerequisiteId: string) =>
      api.post("/api/v1/ctf/prerequisites/{prerequisite_id}/delete/", { params: { path: { prerequisite_id: prerequisiteId } } }),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ctfKeys.prerequisites(challengeId) }),
  });
}

// --- Participants ---------------------------------------------------------

export function useCtfParticipants(eventId: string, enabled = true) {
  return useQuery({
    queryKey: ctfKeys.participants(eventId),
    enabled: enabled && Boolean(eventId),
    queryFn: ({ signal }) =>
      api.get("/api/v1/ctf/events/{event_id}/participants/", { params: { path: { event_id: eventId } }, signal }),
  });
}

export function useCtfPublicRegistrationRequests(eventId: string, enabled = true) {
  return useQuery({
    queryKey: ctfKeys.registrationRequests(eventId),
    enabled: enabled && Boolean(eventId),
    queryFn: ({ signal }) =>
      api.get("/api/v1/ctf/events/{event_id}/registration-requests/", {
        params: { path: { event_id: eventId } },
        signal,
      }),
  });
}

export function useDispositionCtfPublicRegistrationRequest(eventId: string) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: ({ requestId, action }: { requestId: string; action: CtfPublicRegistrationDispositionAction }) =>
      api.post("/api/v1/ctf/registration-requests/{request_id}/disposition/", {
        params: { path: { request_id: requestId } },
        body: { action },
      }),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ctfKeys.registrationRequests(eventId) });
      queryClient.invalidateQueries({ queryKey: ctfKeys.participants(eventId) });
      queryClient.invalidateQueries({ queryKey: ctfKeys.event(eventId) });
    },
  });
}

export function useCtfParticipant(participantId: string, enabled = true) {
  return useQuery({
    queryKey: ctfKeys.participant(participantId),
    enabled: enabled && Boolean(participantId),
    queryFn: ({ signal }) =>
      api.get("/api/v1/ctf/participants/{participant_id}/", { params: { path: { participant_id: participantId } }, signal }),
  });
}

export function useAddCtfParticipant(eventId: string) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (body: CtfParticipantAdd) =>
      api.post("/api/v1/ctf/events/{event_id}/participants/", { params: { path: { event_id: eventId } }, body }),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ctfKeys.participants(eventId) }),
  });
}

export function useImportCtfParticipants(eventId: string) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (participants: unknown[]) =>
      api.post("/api/v1/ctf/events/{event_id}/participants/import/", {
        params: { path: { event_id: eventId } },
        body: { participants },
      }),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ctfKeys.participants(eventId) }),
  });
}

export function useGrantCtfAward(participantId: string) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (body: { points: number; reason: string }) =>
      api.post("/api/v1/ctf/participants/{participant_id}/awards/", { params: { path: { participant_id: participantId } }, body }),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ctfKeys.awards(participantId) });
      queryClient.invalidateQueries({ queryKey: ctfKeys.participant(participantId) });
    },
  });
}

export function useRevokeCtfAward(participantId: string) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (awardId: string) => api.post("/api/v1/ctf/awards/{award_id}/delete/", { params: { path: { award_id: awardId } } }),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ctfKeys.awards(participantId) });
      queryClient.invalidateQueries({ queryKey: ctfKeys.participant(participantId) });
    },
  });
}



export function useResetCtfParticipantPassword(participantId: string) {
  return useMutation({
    mutationFn: (body: CtfParticipantPasswordRequest) =>
      api.post("/api/v1/ctf/participants/{participant_id}/password/", {
        params: { path: { participant_id: participantId } },
        body,
      }),
    retry: false,
    gcTime: 0,
  });
}

export function useAssignCtfBracket(participantId: string) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (bracketId: string | null) =>
      api.post("/api/v1/ctf/participants/{participant_id}/bracket/", {
        params: { path: { participant_id: participantId } },
        body: { bracket_id: bracketId },
      }),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ctfKeys.participant(participantId) }),
  });
}

/** Moderation actions that return the updated participant detail. Each literal path keeps its own body type. */
const participantActions = {
  ban: (participant_id: string, body: { reason?: string }) =>
    api.post("/api/v1/ctf/participants/{participant_id}/ban/", { params: { path: { participant_id } }, body }),
  unban: (participant_id: string) =>
    api.post("/api/v1/ctf/participants/{participant_id}/unban/", { params: { path: { participant_id } } }),
  disqualify: (participant_id: string, body: { reason?: string }) =>
    api.post("/api/v1/ctf/participants/{participant_id}/disqualify/", { params: { path: { participant_id } }, body }),
  requalify: (participant_id: string) =>
    api.post("/api/v1/ctf/participants/{participant_id}/requalify/", { params: { path: { participant_id } } }),
  role: (participant_id: string, body: { role: string }) =>
    api.post("/api/v1/ctf/participants/{participant_id}/role/", { params: { path: { participant_id } }, body }),
  hidden: (participant_id: string, body: { hidden: boolean }) =>
    api.post("/api/v1/ctf/participants/{participant_id}/hidden/", { params: { path: { participant_id } }, body }),
  username: (participant_id: string, body: { username: string }) =>
    api.post("/api/v1/ctf/participants/{participant_id}/username/", { params: { path: { participant_id } }, body }),
};

function useParticipantAction<TBody>(
  participantId: string,
  send: (participantId: string, body: TBody) => Promise<CtfOrganizerParticipantDetail>,
) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (body: TBody) => send(participantId, body),
    onSuccess: (detail) => {
      queryClient.invalidateQueries({ queryKey: ctfKeys.participant(participantId) });
      queryClient.invalidateQueries({ queryKey: ctfKeys.participants(detail.event_id) });
    },
  });
}

export function useBanCtfParticipant(participantId: string) {
  return useParticipantAction(participantId, participantActions.ban);
}

export function useUnbanCtfParticipant(participantId: string) {
  return useParticipantAction<Record<string, never>>(participantId, participantActions.unban);
}

export function useDisqualifyCtfParticipant(participantId: string) {
  return useParticipantAction(participantId, participantActions.disqualify);
}

export function useRequalifyCtfParticipant(participantId: string) {
  return useParticipantAction<Record<string, never>>(participantId, participantActions.requalify);
}

export function useSetCtfParticipantRole(participantId: string) {
  return useParticipantAction(participantId, participantActions.role);
}

export function useSetCtfParticipantHidden(participantId: string) {
  return useParticipantAction(participantId, participantActions.hidden);
}

export function useRenameCtfParticipant(participantId: string) {
  return useParticipantAction(participantId, participantActions.username);
}

// --- Ranges ---------------------------------------------------------------

export function useCtfEventRanges(eventId: string, enabled = true) {
  return useQuery({
    queryKey: ctfKeys.ranges(eventId),
    enabled: enabled && Boolean(eventId),
    queryFn: ({ signal }) => api.get("/api/v1/ctf/events/{event_id}/ranges/", { params: { path: { event_id: eventId } }, signal }),
  });
}

export function useProvisionCtfEventRanges(eventId: string) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: () =>
      api.post("/api/v1/ctf/events/{event_id}/ranges/provision/", { params: { path: { event_id: eventId } } }),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ctfKeys.ranges(eventId) }),
  });
}

export function useProvisionCtfEventSpares(eventId: string) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (count: number) =>
      api.post("/api/v1/ctf/events/{event_id}/spares/", { params: { path: { event_id: eventId } }, body: { count } }),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ctfKeys.ranges(eventId) }),
  });
}

/** Participant range lifecycle action (provision/destroy/stop/start/restart). */
export type CtfRangeAction = "provision" | "destroy" | "stop" | "start" | "restart";

const rangeActions = {
  provision: (participant_id: string) =>
    api.post("/api/v1/ctf/participants/{participant_id}/range/provision/", { params: { path: { participant_id } } }),
  destroy: (participant_id: string) =>
    api.post("/api/v1/ctf/participants/{participant_id}/range/destroy/", { params: { path: { participant_id } } }),
  stop: (participant_id: string) =>
    api.post("/api/v1/ctf/participants/{participant_id}/range/stop/", { params: { path: { participant_id } } }),
  start: (participant_id: string) =>
    api.post("/api/v1/ctf/participants/{participant_id}/range/start/", { params: { path: { participant_id } } }),
  restart: (participant_id: string) =>
    api.post("/api/v1/ctf/participants/{participant_id}/range/restart/", { params: { path: { participant_id } } }),
} satisfies Record<CtfRangeAction, (participantId: string) => Promise<unknown>>;

export function useCtfParticipantRangeAction(participantId: string, eventId?: string) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (action: CtfRangeAction) => rangeActions[action](participantId),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ctfKeys.participant(participantId) });
      if (eventId) queryClient.invalidateQueries({ queryKey: ctfKeys.ranges(eventId) });
    },
  });
}

// --- Score timeline (analytics) -------------------------------------------

export function useCtfScoreTimeline(participantId: string, enabled = true) {
  return useQuery({
    queryKey: ctfKeys.scoreTimeline(participantId),
    enabled: enabled && Boolean(participantId),
    queryFn: ({ signal }) =>
      api.get("/api/v1/ctf/participants/{participant_id}/score-timeline/", { params: { path: { participant_id: participantId } }, signal }),
  });
}

// --- Submission log (CTF-1305) --------------------------------------------

/**
 * One page of an event's submission log. A read-only POST carries the filters,
 * so search text stays out of URLs. `revision` changes when the applied filters
 * change; the key holds it instead of the search text. No data stays after unmount,
 * and the rows are read again when the tab gets focus.
 */
export function useCtfEventSubmissions(
  eventId: string,
  filters: CtfEventSubmissionSearch,
  revision: number,
  enabled = true,
) {
  const page = filters.page ?? 1;
  return useQuery({
    queryKey: ctfKeys.eventSubmissions(eventId, revision, page),
    enabled: enabled && Boolean(eventId),
    queryFn: ({ signal }) =>
      api.post("/api/v1/ctf/events/{event_id}/submissions/search/", {
        params: { path: { event_id: eventId } },
        body: filters,
        signal,
      }),
    staleTime: 0,
    gcTime: 0,
    // Read again when the tab returns, so a session change in another tab is seen.
    refetchOnWindowFocus: "always",
  });
}

export * from "./ctfAdminOps";
