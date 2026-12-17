/**
 * TanStack Query hooks for the retained lease-policy administration API. All
 * caching, invalidation, and retry policy live here; components call these hooks
 * and never fetch directly. Every call goes to the canonical `/api/v1/administer/`
 * DRF surface — the authoritative permission and audit boundary.
 */
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { api } from "./client";
import type { ReplaceMissionControlLeasePolicyRequest, ResetMissionControlLeasePolicyRequest } from "./types";

export const missionControlLeasePolicyKeys = {
  all: ["administer", "mission-control-lease-policy"] as const,
  settings: () => ["administer", "mission-control-lease-policy", "settings"] as const,
};

function invalidateMissionControlLeasePolicy(queryClient: ReturnType<typeof useQueryClient>) {
  queryClient.invalidateQueries({ queryKey: missionControlLeasePolicyKeys.all });
}
export function useMissionControlLeasePolicySettings() {
  return useQuery({
    queryKey: missionControlLeasePolicyKeys.settings(),
    queryFn: ({ signal }) =>
      api.get("/api/v1/administer/mission-control/lease-policy/", { signal }),
  });
}
export function useReplaceTenantLeasePolicy() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (body: ReplaceMissionControlLeasePolicyRequest) =>
      api.put("/api/v1/administer/mission-control/lease-policy/tenant/", { body }),
    retry: false,
    onSuccess: () => invalidateMissionControlLeasePolicy(queryClient),
  });
}

export function useResetTenantLeasePolicy() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (body: ResetMissionControlLeasePolicyRequest) =>
      api.post("/api/v1/administer/mission-control/lease-policy/tenant/reset/", { body }),
    retry: false,
    onSuccess: () => invalidateMissionControlLeasePolicy(queryClient),
  });
}

export function useReplaceGroupLeasePolicy(groupId: number) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (body: ReplaceMissionControlLeasePolicyRequest) =>
      api.put("/api/v1/administer/mission-control/lease-policy/groups/{group_id}/", { params: { path: { group_id: groupId } }, body }),
    retry: false,
    onSuccess: () => invalidateMissionControlLeasePolicy(queryClient),
  });
}

export function useResetGroupLeasePolicy(groupId: number) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (body: ResetMissionControlLeasePolicyRequest) =>
      api.post("/api/v1/administer/mission-control/lease-policy/groups/{group_id}/reset/", { params: { path: { group_id: groupId } }, body }),
    retry: false,
    onSuccess: () => invalidateMissionControlLeasePolicy(queryClient),
  });
}
