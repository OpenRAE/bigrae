/**
 * TanStack Query hooks for the Mission Control API surface (#1370). All
 * caching, invalidation, and retry policy live here; components call these
 * hooks and never fetch directly. Request and response types come from the
 * generated OpenAPI schema through the typed client (#2875).
 */
import { useInfiniteQuery, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { api, apiDownload } from "./client";
import { ApiError } from "./errors";
import type { components } from "./schema";
import type { RangeStatus } from "./types";

type Schemas = components["schemas"];
export type LaunchRangeRequest = Schemas["LaunchRange"];
export type RangeLifecycleRequest = Schemas["RangeLifecycle"];
export type NgfwCreateRequest = Schemas["NGFWCreate"];
export type CredentialCreateRequest = Schemas["CredentialCreate"];
export type UploadInitiateRequest = Schemas["UploadInitiate"];
export type UploadCompleteRequest = Schemas["UploadComplete"];
export type UploadCancelRequest = Schemas["UploadCancel"];

const MC_NS = "mission-control";

export const missionControlKeys = {
  all: [MC_NS] as const,
  currentRange: [MC_NS, "range", "current"] as const,
  historyAll: [MC_NS, "range", "history"] as const,
  history: (workspace = "") => [MC_NS, "range", "history", workspace] as const,
  agents: (workspace = "") => [MC_NS, "agents", workspace] as const,
  scenarios: (workspace = "") => [MC_NS, "scenarios", workspace] as const,
  launchWorkspaces: [MC_NS, "launch-workspaces"] as const,
  ngfwList: [MC_NS, "ngfw", "list"] as const,
};

function invalidateRange(queryClient: ReturnType<typeof useQueryClient>) {
  queryClient.invalidateQueries({ queryKey: missionControlKeys.currentRange });
  queryClient.invalidateQueries({ queryKey: missionControlKeys.historyAll });
}

// Statuses that mean "the backend is still working on this"
// (see `shared.enums.ResourceStatus` / ResourceStatusEnum). Polling
// stops once the range lands in a stable state (ready/paused) or a terminal
// one (destroyed/failed) — the ADR-025-R4 fallback until the websocket
// upgrade (a later chunk) replaces it.
const TRANSIENT_RANGE_STATUSES: ReadonlySet<RangeStatus> = new Set([
  "pending",
  "provisioning",
  "pausing",
  "resuming",
  "destroying",
]);

const RANGE_POLL_INTERVAL_MS = 4000;

export function useCurrentRange() {
  return useQuery({
    queryKey: missionControlKeys.currentRange,
    queryFn: ({ signal }) => api.get("/api/v1/mission-control/range/", { signal }),
    refetchInterval: (query) => {
      const status = query.state.data?.range?.status;
      return status && TRANSIENT_RANGE_STATUSES.has(status) ? RANGE_POLL_INTERVAL_MS : false;
    },
  });
}

export function useRangeHistory(workspace = "") {
  return useQuery({
    queryKey: missionControlKeys.history(workspace),
    queryFn: ({ signal }) => api.get("/api/v1/mission-control/ranges/", {
      signal, params: { query: { workspace_uuid: workspace || undefined } },
    }),
  });
}

export function useAgents(workspace = "") {
  return useQuery({
    queryKey: missionControlKeys.agents(workspace),
    queryFn: ({ signal }) => api.get("/api/v1/mission-control/agents/", {
      signal, params: { query: { workspace_uuid: workspace || undefined } },
    }),
  });
}

export function useScenarios(workspace = "") {
  return useQuery({
    queryKey: missionControlKeys.scenarios(workspace),
    queryFn: ({ signal }) => api.get("/api/v1/mission-control/scenarios/", {
      signal, params: { query: { workspace_uuid: workspace || undefined } },
    }),
  });
}

export function useLaunchWorkspaces() {
  const query = useInfiniteQuery({
    queryKey: missionControlKeys.launchWorkspaces,
    initialPageParam: 0,
    queryFn: ({ signal, pageParam }) => api.get("/api/v1/mission-control/launch-workspaces/", {
      signal, params: { query: { offset: pageParam, limit: 100 } },
    }),
    getNextPageParam: (last, _pages, offset) =>
      last.workspaces.length && offset + last.workspaces.length < last.count ? offset + last.workspaces.length : undefined,
  });
  return { ...query, data: query.data ? {
    count: query.data.pages[0].count,
    personal_available: query.data.pages[0].personal_available,
    workspaces: Array.from(new Map(query.data.pages.flatMap(page => page.workspaces).map(item => [item.uuid, item])).values()),
  } : undefined };
}

export function useNgfwList() {
  return useQuery({
    queryKey: missionControlKeys.ngfwList,
    queryFn: ({ signal }) => api.get("/api/v1/mission-control/ngfw/list/", { signal }),
  });
}

export function useLaunchRange() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (body: LaunchRangeRequest) =>
      api.post("/api/v1/mission-control/range/launch/", { body }),
    onSuccess: () => invalidateRange(queryClient),
  });
}

/**
 * The range lifecycle mutations. The SPA always sends the durable
 * `request_id` UUID correlation key from `RangePresentation`, never the
 * legacy `range_id` the serializer also accepts.
 */
function useRangeLifecycleMutation<T>(send: (body: RangeLifecycleRequest) => Promise<T>) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: send,
    onSuccess: () => invalidateRange(queryClient),
  });
}

export function useCancelRange() {
  return useRangeLifecycleMutation((body) => api.post("/api/v1/mission-control/range/cancel/", { body }));
}

export function useDestroyRange() {
  return useRangeLifecycleMutation((body) => api.post("/api/v1/mission-control/range/destroy/", { body }));
}

export function usePauseRange() {
  return useRangeLifecycleMutation((body) => api.post("/api/v1/mission-control/range/pause/", { body }));
}

export function useResumeRange() {
  return useRangeLifecycleMutation((body) => api.post("/api/v1/mission-control/range/resume/", { body }));
}

export function useExtendRange() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: () => api.post("/api/v1/mission-control/range/extend/"),
    onSuccess: () => invalidateRange(queryClient),
  });
}

const VPN_PROFILE_MEDIA_TYPE = "application/x-openvpn-profile";
const VPN_PROFILE_FILENAME = "shifter-range.ovpn";

export function useDownloadRangeVpnProfile() {
  return useMutation({
    retry: (count, error) => error instanceof ApiError && error.status === 202 && error.code === "vpn_preparing" && count < 24,
    retryDelay: 5000,
    mutationFn: async () => {
      const blob = await apiDownload("post", "/api/v1/mission-control/range/vpn-profile/", {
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

export function useCreateNgfw() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (body: NgfwCreateRequest) =>
      api.post("/api/v1/mission-control/ngfw/", { body }),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: missionControlKeys.ngfwList }),
  });
}

export function useDestroyNgfw() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: ({ appId, confirmName }: { appId: string; confirmName?: string }) =>
      api.post("/api/v1/mission-control/ngfw/{app_id}/destroy/", {
        params: { path: { app_id: appId } },
        body: { confirm_name: confirmName ?? "" },
      }),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: missionControlKeys.ngfwList }),
  });
}

export function useNgfwSshUrl() {
  return useMutation({
    mutationFn: (appId: string) =>
      api.post("/api/v1/mission-control/ngfw/{app_id}/ssh-url/", { params: { path: { app_id: appId } } }),
  });
}

export function useCreateCredential() {
  return useMutation({
    mutationFn: (body: CredentialCreateRequest) =>
      api.post("/api/v1/mission-control/credentials/", { body }),
  });
}

export function useDeleteCredential() {
  return useMutation({
    mutationFn: (credentialId: number) =>
      api.post("/api/v1/mission-control/credentials/{credential_id}/delete/", {
        params: { path: { credential_id: credentialId } },
      }),
  });
}

export function useInitiateUpload() {
  return useMutation({
    mutationFn: (body: UploadInitiateRequest) =>
      api.post("/api/v1/mission-control/upload/initiate/", { body }),
  });
}

export function useCompleteUpload() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (body: UploadCompleteRequest) =>
      api.post("/api/v1/mission-control/upload/complete/", { body }),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: [MC_NS, "agents"] }),
  });
}

export function useCancelUpload() {
  return useMutation({
    mutationFn: (body: UploadCancelRequest) =>
      api.post("/api/v1/mission-control/upload/cancel/", { body }),
  });
}

export type GuacamoleProtocol = "rdp" | "ssh";

/**
 * Queue a Guacamole RDP/SSH bootstrap for a range instance. Returns the
 * queued-request envelope (`request_id` + `status_url`); polling that status
 * endpoint and opening the one-time signed URL is a later chunk's concern —
 * this hook only owns the initial request.
 */
export function useRequestGuacamoleUrl() {
  return useMutation({
    mutationFn: ({ protocol, instanceUuid }: { protocol: GuacamoleProtocol; instanceUuid: string }) =>
      protocol === "rdp"
        ? api.post("/api/v1/mission-control/guacamole/rdp-url/", { body: { instance_uuid: instanceUuid } })
        : api.post("/api/v1/mission-control/guacamole/ssh-url/", { body: { instance_uuid: instanceUuid } }),
  });
}
