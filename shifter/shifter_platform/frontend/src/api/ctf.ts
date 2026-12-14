/**
 * TanStack Query hooks for the CTF participant workspace API surface (#1372).
 * All caching, invalidation, and retry policy live here; components call these
 * hooks and never fetch directly. The SPA uses the canonical `/api/v1/ctf/` DRF
 * routes only — it never touches the legacy `/ctf/` Django page/form URLs.
 */
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { api, apiDownload } from "./client";
import { ApiError } from "./errors";
import type { components } from "./schema";
import type {
  CtfContentImages,
  CtfEventPage,
  CtfProfileUpdateRequest,
  CtfScoreboardKind,
  CtfTeam,
  CtfTeamRegenerateCodeRequest,
} from "./types";

/** Query-key segment for the organizer challenge lists (shared by the read key and its invalidations). */
const ADMIN_CHALLENGES_KEY = "admin-challenges";

/** Background image copies finish within a scheduler cycle or two (#2090). */
export const CONTENT_IMAGE_POLL_MS = 30_000;

/**
 * A scoring event shows on an open scoreboard within 30 seconds (CTF-401, #576).
 * One interval plus one request must fit that budget. Live socket hints only
 * accelerate this; they are optional and recipient-specific (ADR-072).
 */
export const SCOREBOARD_POLL_MS = 15_000;

const SCOREBOARD_REFRESH = {
  refetchInterval: SCOREBOARD_POLL_MS,
  refetchOnWindowFocus: true,
  refetchOnReconnect: true,
} as const;

export const ctfKeys = {
  all: ["ctf"] as const,
  currentEvent: () => ["ctf", "current-event"] as const,
  challenges: () => ["ctf", "challenges"] as const,
  challengeAll: () => ["ctf", "challenge"] as const,
  challenge: (id: string) => ["ctf", "challenge", id] as const,
  team: () => ["ctf", "team"] as const,
  profile: () => ["ctf", "profile"] as const,
  pages: () => ["ctf", "pages"] as const,
  contentImages: () => ["ctf", "content-images"] as const,
  eventContentImages: (eventId: string) =>
    ["ctf", "event-content-images", eventId] as const,
  briefing: () => ["ctf", "briefing"] as const,
  eventPages: (eventId: string) => ["ctf", "event-pages", eventId] as const,
  analytics: (eventId: string) => ["ctf", "analytics", eventId] as const,
  submissions: () => ["ctf", "submissions"] as const,
  // Under the submissions prefix, so a submission refreshes it (invalidatePlay).
  challengeAttempts: (challengeId: string, page: number) =>
    ["ctf", "submissions", "challenge", challengeId, page] as const,
  rangeStatus: () => ["ctf", "range-status"] as const,
  scoreboard: (eventId: string, bracketId?: string, kind?: CtfScoreboardKind) =>
    ["ctf", "scoreboard", eventId, bracketId ?? null, kind ?? null] as const,
  organizerScoreboard: (eventId: string, bracketId?: string) =>
    ["ctf", "organizer-scoreboard", eventId, bracketId ?? null] as const,
  // The revision stands for the applied filters, so search text stays out of the key.
  eventSubmissions: (eventId: string, revision: number, page: number) =>
    ["ctf", "event-submissions", eventId, revision, page] as const,
  // Organizer read keys (distinct namespaces from the participant reads above).
  events: () => ["ctf", "events"] as const,
  event: (id: string) => ["ctf", "event", id] as const,
  scenarios: () => ["ctf", "scenarios"] as const,
  adminChallenges: (eventId: string) =>
    ["ctf", ADMIN_CHALLENGES_KEY, eventId] as const,
  adminChallengesAll: () => ["ctf", ADMIN_CHALLENGES_KEY] as const,
  adminChallenge: (id: string) => ["ctf", "admin-challenge", id] as const,
  hints: (challengeId: string) => ["ctf", "hints", challengeId] as const,
  files: (challengeId: string) => ["ctf", "files", challengeId] as const,
  prerequisites: (challengeId: string) =>
    ["ctf", "prerequisites", challengeId] as const,
  participants: (eventId: string) => ["ctf", "participants", eventId] as const,
  registrationRequests: (eventId: string) =>
    ["ctf", "registration-requests", eventId] as const,
  participant: (id: string) => ["ctf", "participant", id] as const,
  awards: (participantId: string) => ["ctf", "awards", participantId] as const,
  ranges: (eventId: string) => ["ctf", "ranges", eventId] as const,
  scoreTimeline: (participantId: string) =>
    ["ctf", "score-timeline", participantId] as const,
  eventStaff: (eventId: string) => ["ctf", "event-staff", eventId] as const,
  eventTasks: (eventId: string) => ["ctf", "event-tasks", eventId] as const,
  webhooks: (eventId: string) => ["ctf", "webhooks", eventId] as const,
};

export function useCtfCurrentEvent(enabled = true) {
  return useQuery({
    queryKey: ctfKeys.currentEvent(),
    enabled,
    queryFn: ({ signal }) =>
      api.get("/api/v1/ctf/me/event/", { signal }),
  });
}

export function useCtfChallenges() {
  return useQuery({
    queryKey: ctfKeys.challenges(),
    queryFn: ({ signal }) =>
      api.get("/api/v1/ctf/me/challenges/", { signal }),
  });
}

export function useCtfChallenge(challengeId: string, enabled = true, poll = true) {
  return useQuery({
    queryKey: ctfKeys.challenge(challengeId),
    enabled: enabled && Boolean(challengeId),
    // A mounted detail page refreshes statistics within the 30-second bound and
    // discovers both directions of the per-event visibility setting (CTF-407).
    ...(poll ? SCOREBOARD_REFRESH : {}),
    queryFn: ({ signal }) =>
      api.get("/api/v1/ctf/me/challenges/{challenge_id}/", {
        params: { path: { challenge_id: challengeId } },
        signal,
      }),
  });
}

export function useCtfTeam() {
  return useQuery({
    queryKey: ctfKeys.team(),
    // A 404 is the server's ordinary "not on a team" answer (solo events /
    // unassigned), so it resolves to null rather than an error state.
    queryFn: async ({ signal }): Promise<CtfTeam | null> => {
      try {
        return await api.get("/api/v1/ctf/me/team/", { signal });
      } catch (error) {
        if (error instanceof ApiError && error.status === 404) return null;
        throw error;
      }
    },
  });
}

/**
 * The participant's own submission history, which carries their correct flag
 * values (#3002). The cache keeps no data after the last observer unmounts, the
 * data is always stale, and the query refetches each time the tab regains focus.
 * With the consumer withholding values during a fetch, the page shows only a
 * response for the current session, never a value retained from another account.
 */
export function useCtfSubmissions(enabled = true) {
  return useQuery({
    queryKey: ctfKeys.submissions(),
    enabled,
    queryFn: ({ signal }) =>
      api.get("/api/v1/ctf/submissions/", { signal }),
    staleTime: 0,
    gcTime: 0,
    refetchOnWindowFocus: "always",
  });
}

/**
 * One page of the participant's own attempts on one challenge (CTF-1305). The
 * response carries the challenge event's history setting. Values are personal,
 * so no data stays after unmount and each read is fresh.
 */
export function useCtfChallengeAttempts(challengeId: string, page = 1) {
  return useQuery({
    queryKey: ctfKeys.challengeAttempts(challengeId, page),
    enabled: Boolean(challengeId),
    queryFn: ({ signal }) =>
      api.get("/api/v1/ctf/challenges/{challenge_id}/submissions/", {
        params: { path: { challenge_id: challengeId }, query: { page } },
        signal,
      }),
    staleTime: 0,
    gcTime: 0,
    refetchOnWindowFocus: "always",
  });
}

export function useCtfRangeStatus() {
  return useQuery({
    queryKey: ctfKeys.rangeStatus(),
    queryFn: ({ signal }) =>
      api.get("/api/v1/ctf/range/status/", { signal }),
  });
}

/**
 * Public participant scoreboard. `kind` selects the individual or team board
 * (#2968); without it the server returns the event's default board.
 */
export function useCtfScoreboard(
  eventId: string,
  bracketId?: string,
  enabled = true,
  kind?: CtfScoreboardKind,
) {
  return useQuery({
    queryKey: ctfKeys.scoreboard(eventId, bracketId, kind),
    enabled: enabled && Boolean(eventId),
    queryFn: ({ signal }) =>
      api.get("/api/v1/ctf/events/{event_id}/scoreboard/", {
        params: { path: { event_id: eventId }, query: { bracket: bracketId || undefined, kind } },
        signal,
      }),
    ...SCOREBOARD_REFRESH,
  });
}

/**
 * Organizer monitoring scoreboard. Unlike {@link useCtfScoreboard} (the public,
 * participant-facing read that honors `scoreboard_visible`/freeze and returns the
 * `scoreboard_hidden` sentinel), this hits the organizer-authenticated endpoint
 * that always returns the full ranking payload regardless of visibility/freeze.
 * Use it only from organizer surfaces; keep the participant scoreboard on the
 * public hook.
 */
export function useCtfOrganizerScoreboard(
  eventId: string,
  bracketId?: string,
  enabled = true,
) {
  return useQuery({
    queryKey: ctfKeys.organizerScoreboard(eventId, bracketId),
    enabled: enabled && Boolean(eventId),
    queryFn: ({ signal }) =>
      api.get("/api/v1/ctf/events/{event_id}/organizer-scoreboard/", {
        params: {
          path: { event_id: eventId },
          query: bracketId ? { bracket: bracketId } : undefined,
        },
        signal,
      }),
    ...SCOREBOARD_REFRESH,
  });
}

/**
 * Invalidate the play-affecting reads after a submission or hint unlock: the
 * challenge detail (attempts/hints/solved), the browse list (solve status), the
 * current-event projection (score/rank), and the submission history.
 */
function invalidatePlay(
  queryClient: ReturnType<typeof useQueryClient>,
  challengeId: string,
) {
  queryClient.invalidateQueries({ queryKey: ctfKeys.challenge(challengeId) });
  queryClient.invalidateQueries({ queryKey: ctfKeys.challenges() });
  queryClient.invalidateQueries({ queryKey: ctfKeys.currentEvent() });
  queryClient.invalidateQueries({ queryKey: ctfKeys.submissions() });
  // A solve or unlock can make more content, and its images, readable (#2090).
  queryClient.invalidateQueries({ queryKey: ctfKeys.contentImages() });
}

export function useSubmitFlag(challengeId: string) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (flag: string) =>
      api.post("/api/v1/ctf/challenges/{challenge_id}/submit/", {
        params: { path: { challenge_id: challengeId } },
        body: { flag },
      }),
    onSuccess: () => invalidatePlay(queryClient, challengeId),
  });
}

export function useUseHint(challengeId: string) {
  const queryClient = useQueryClient();
  return useMutation({
    // Omit `hint_id` to unlock the next hint in order, or pass one to unlock a
    // specific hint (mirrors the server's UseHintRequest contract).
    mutationFn: (hintId?: string) =>
      api.post("/api/v1/ctf/challenges/{challenge_id}/hint/", {
        params: { path: { challenge_id: challengeId } },
        body: hintId ? { hint_id: hintId } : {},
      }),
    onSuccess: () => invalidatePlay(queryClient, challengeId),
  });
}

/**
 * Refresh the challenge list and every challenge detail. Their team solve
 * attribution depends on team membership and member display names.
 */
function invalidateChallengeReads(queryClient: ReturnType<typeof useQueryClient>) {
  queryClient.invalidateQueries({ queryKey: ctfKeys.challenges() });
  queryClient.invalidateQueries({ queryKey: ctfKeys.challengeAll() });
}

function useTeamMutation<TBody, TResult>(send: (body: TBody) => Promise<TResult>) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: send,
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ctfKeys.team() });
      queryClient.invalidateQueries({ queryKey: ctfKeys.currentEvent() });
      // Membership decides `team_solved`, which the challenge list groups by (#2998),
      // and `team_solved_by` on the list and detail (#2997).
      invalidateChallengeReads(queryClient);
    },
  });
}

type TeamName = components["schemas"]["TeamCreateRequest"];
type TeamMember = components["schemas"]["TeamMemberRequest"];

export function useCreateTeam() {
  return useTeamMutation((body: TeamName) => api.post("/api/v1/ctf/me/team/create/", { body }));
}

export function useJoinTeam() {
  return useTeamMutation((body: components["schemas"]["TeamJoinRequest"]) =>
    api.post("/api/v1/ctf/me/team/join/", { body }),
  );
}

export function useRenameTeam() {
  return useTeamMutation((body: TeamName) => api.post("/api/v1/ctf/me/team/rename/", { body }));
}

export function useRegenerateTeamCode() {
  return useTeamMutation((body: CtfTeamRegenerateCodeRequest) =>
    api.post("/api/v1/ctf/me/team/regenerate-code/", { body }),
  );
}

export function useTransferCaptaincy() {
  return useTeamMutation((body: TeamMember) =>
    api.post("/api/v1/ctf/me/team/transfer-captaincy/", { body }),
  );
}

export function useRemoveTeamMember() {
  return useTeamMutation((body: TeamMember) =>
    api.post("/api/v1/ctf/me/team/remove-member/", { body }),
  );
}

export function useLeaveTeam() {
  return useTeamMutation((_body: void) => api.post("/api/v1/ctf/me/team/leave/"));
}

export function useDisbandTeam() {
  return useTeamMutation((_body: void) => api.post("/api/v1/ctf/me/team/disband/"));
}

export function useCtfProfile() {
  return useQuery({
    queryKey: ctfKeys.profile(),
    queryFn: ({ signal }) =>
      api.get("/api/v1/ctf/me/profile/", { signal }),
  });
}

export function useUpdateCtfProfile() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (body: CtfProfileUpdateRequest) =>
      api.patch("/api/v1/ctf/me/profile/", { body }),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ctfKeys.profile() });
      queryClient.invalidateQueries({ queryKey: ctfKeys.currentEvent() });
      invalidateChallengeReads(queryClient);
    },
  });
}

export function useChangeCtfUsername() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (body: components["schemas"]["UsernameChangeRequest"]) =>
      api.post("/api/v1/ctf/me/username/", { body }),
    onSuccess: () =>
      queryClient.invalidateQueries({ queryKey: ctfKeys.profile() }),
  });
}

/** Poll interval while visible image copies are still pending; no polling otherwise. */
export function contentImagesRefetchInterval(
  data: CtfContentImages | undefined,
): number | false {
  return data?.pending ? CONTENT_IMAGE_POLL_MS : false;
}

/** Ready first-party copies of external images in content the participant can read (#2090). */
export function useCtfContentImages() {
  return useQuery({
    queryKey: ctfKeys.contentImages(),
    queryFn: ({ signal }) =>
      api.get("/api/v1/ctf/me/content-images/", { signal }),
    refetchInterval: (query) => contentImagesRefetchInterval(query.state.data),
  });
}

export function useCtfPages() {
  return useQuery({
    queryKey: ctfKeys.pages(),
    queryFn: ({ signal }) =>
      api.get("/api/v1/ctf/me/pages/", { signal }),
  });
}

/**
 * The active event's participant briefing (#1854). A 404 is the server's proof
 * that the event has no briefing (the caller falls back to generic help),
 * resolved to `null`; any other error is a real failure and surfaces as an
 * error state, so a fetch failure never masquerades as "no briefing".
 */
export function useCtfBriefing() {
  return useQuery({
    queryKey: ctfKeys.briefing(),
    queryFn: ({ signal }): Promise<CtfEventPage | null> =>
      api.get("/api/v1/ctf/me/briefing/", { signal }).catch(
        (error: unknown) => {
          if (error instanceof ApiError && error.status === 404) return null;
          throw error;
        },
      ),
  });
}

export function useRateChallenge(challengeId: string) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (value: number) =>
      api.post("/api/v1/ctf/challenges/{challenge_id}/rate/", {
        params: { path: { challenge_id: challengeId } },
        body: { value },
      }),
    onSuccess: () =>
      queryClient.invalidateQueries({
        queryKey: ctfKeys.challenge(challengeId),
      }),
  });
}

const VPN_PROFILE_MEDIA_TYPE = "application/x-openvpn-profile";
const VPN_PROFILE_FILENAME = "shifter-ctf-range.ovpn";

export function useVpnProfileDownload() {
  return useMutation({
    retry: (count, error) =>
      error instanceof ApiError &&
      error.status === 202 &&
      error.code === "vpn_preparing" &&
      count < 24,
    retryDelay: 5000,
    mutationFn: async () => {
      const blob = await apiDownload("post", "/api/v1/ctf/range/vpn-profile/", {
        expectedMediaType: VPN_PROFILE_MEDIA_TYPE,
        maxBytes: 64 * 1024,
      });
      const url = URL.createObjectURL(blob);
      try {
        const anchor = document.createElement("a");
        anchor.href = url;
        anchor.download = VPN_PROFILE_FILENAME;
        anchor.click();
      } finally {
        URL.revokeObjectURL(url);
      }
    },
  });
}

/**
 * Resolve a presigned download URL for a challenge attachment (used by the
 * imperative download action on the challenge detail page). The endpoint returns
 * a short-lived URL + filename rather than streaming the file, so the caller
 * fetches this then navigates to `url`.
 */
export function fetchCtfFileDownload(fileId: string) {
  return api.get("/api/v1/ctf/files/{file_id}/download/", {
    params: { path: { file_id: fileId } },
  });
}
