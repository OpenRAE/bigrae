/**
 * Organizer operations hooks split from ctfAdmin.ts (file-size gate): event
 * lifecycle and scheduler controls, staff, challenge-pack transfer, results
 * export, and webhooks. Import via "@/api/ctfAdmin" (re-exported) or here.
 */

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { api } from "./client";
import { ctfKeys } from "./ctf";
import type {
  CtfEventPageWrite,
  CtfCleanupControlRequest,
  CtfEventLifecycleAction,
  CtfEventStaffAssignRequest,
  CtfWebhookWrite,
} from "./types";

// --- Event lifecycle + scheduler controls (CTF-007, #526, CTF-1003) -------

export function useCtfEventLifecycle(eventId: string) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (action: CtfEventLifecycleAction) =>
      api.post("/api/v1/ctf/events/{event_id}/lifecycle/", { params: { path: { event_id: eventId } }, body: { action } }),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ctfKeys.event(eventId) });
      queryClient.invalidateQueries({ queryKey: ctfKeys.events() });
      queryClient.invalidateQueries({ queryKey: ctfKeys.eventTasks(eventId) });
    },
  });
}

export function useCtfEventTasks(eventId: string, enabled = true) {
  return useQuery({
    queryKey: ctfKeys.eventTasks(eventId),
    enabled: enabled && Boolean(eventId),
    queryFn: ({ signal }) => api.get("/api/v1/ctf/events/{event_id}/tasks/", { params: { path: { event_id: eventId } }, signal }),
  });
}

export function useRunCtfTaskNow(eventId: string) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (taskId: string) =>
      api.post("/api/v1/ctf/events/{event_id}/tasks/{task_id}/run/", { params: { path: { event_id: eventId, task_id: taskId } } }),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ctfKeys.eventTasks(eventId) }),
  });
}

export function useCtfCleanupControl(eventId: string) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (body: CtfCleanupControlRequest) =>
      api.post("/api/v1/ctf/events/{event_id}/cleanup/", { params: { path: { event_id: eventId } }, body }),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ctfKeys.eventTasks(eventId) }),
  });
}

// --- Event staff (CTF-607) ------------------------------------------------

export function useCtfEventStaff(eventId: string, enabled = true) {
  return useQuery({
    queryKey: ctfKeys.eventStaff(eventId),
    enabled: enabled && Boolean(eventId),
    queryFn: ({ signal }) =>
      api.get("/api/v1/ctf/events/{event_id}/staff-members/", { params: { path: { event_id: eventId } }, signal }),
  });
}

export function useAssignCtfEventStaff(eventId: string) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (body: CtfEventStaffAssignRequest) =>
      api.post("/api/v1/ctf/events/{event_id}/staff-members/", { params: { path: { event_id: eventId } }, body }),
    onSettled: () => queryClient.invalidateQueries({ queryKey: ctfKeys.eventStaff(eventId) }),
  });
}

export function useRevokeCtfEventStaff(eventId: string) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (principalUuid: string) =>
      api.delete("/api/v1/ctf/events/{event_id}/staff-members/{principal_uuid}/", {
        params: { path: { event_id: eventId, principal_uuid: principalUuid } },
      }),
    onSettled: () => queryClient.invalidateQueries({ queryKey: ctfKeys.eventStaff(eventId) }),
  });
}

/** Transfer canonical ownership to a current co-organizer (owner-only, #1922). */
export function useTransferCtfEventOwnership(eventId: string) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (principalUuid: string) =>
      api.post("/api/v1/ctf/events/{event_id}/ownership/transfer/", {
        params: { path: { event_id: eventId } },
        body: { principal_uuid: principalUuid },
      }),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ctfKeys.event(eventId) });
      queryClient.invalidateQueries({ queryKey: ctfKeys.events() });
    },
    onSettled: () => queryClient.invalidateQueries({ queryKey: ctfKeys.eventStaff(eventId) }),
  });
}

// --- Notifications --------------------------------------------------------

export { useAnnounceCtfNotification } from "./ctfCommunications";

// --- Analytics + custom pages (CTF-1302/1303) -----------------------------

export function useCtfEventAnalytics(eventId: string, enabled = true) {
  return useQuery({
    queryKey: ctfKeys.analytics(eventId),
    enabled: enabled && Boolean(eventId),
    queryFn: ({ signal }) =>
      api.get("/api/v1/ctf/events/{event_id}/analytics/", { params: { path: { event_id: eventId } }, signal }),
  });
}

export function useCtfEventPages(eventId: string, enabled = true) {
  return useQuery({
    queryKey: ctfKeys.eventPages(eventId),
    enabled: enabled && Boolean(eventId),
    queryFn: ({ signal }) => api.get("/api/v1/ctf/events/{event_id}/pages/", { params: { path: { event_id: eventId } }, signal }),
  });
}

export function useCreateCtfEventPage(eventId: string) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (body: CtfEventPageWrite) =>
      api.post("/api/v1/ctf/events/{event_id}/pages/", { params: { path: { event_id: eventId } }, body }),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ctfKeys.eventPages(eventId) }),
  });
}

export function useUpdateCtfEventPage(eventId: string) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: ({ pageId, ...body }: Partial<CtfEventPageWrite> & { pageId: string }) =>
      api.put("/api/v1/ctf/pages/{page_id}/", { params: { path: { page_id: pageId } }, body }),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ctfKeys.eventPages(eventId) }),
  });
}

export function useDeleteCtfEventPage(eventId: string) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (pageId: string) => api.delete("/api/v1/ctf/pages/{page_id}/", { params: { path: { page_id: pageId } } }),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ctfKeys.eventPages(eventId) }),
  });
}

// --- Import/export + webhooks (CTF-1101..1104, CTF-1203) -------------------

export function exportCtfChallenges(eventId: string, fmt: "bigrae" | "shifter" | "ctfd") {
  return api.get("/api/v1/ctf/events/{event_id}/challenges/export/", {
    params: { path: { event_id: eventId }, query: { fmt } },
  });
}

export function useImportCtfChallenges(eventId: string) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (payload: Record<string, unknown>) =>
      api.post("/api/v1/ctf/events/{event_id}/challenges/import-pack/", {
        params: { path: { event_id: eventId } },
        body: { payload },
      }),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ctfKeys.adminChallenges(eventId) }),
  });
}

export function exportCtfResults(eventId: string) {
  return api.get("/api/v1/ctf/events/{event_id}/results/export/", { params: { path: { event_id: eventId } } });
}

export function useCtfWebhooks(eventId: string, enabled = true) {
  return useQuery({
    queryKey: ctfKeys.webhooks(eventId),
    enabled: enabled && Boolean(eventId),
    queryFn: ({ signal }) => api.get("/api/v1/ctf/events/{event_id}/webhooks/", { params: { path: { event_id: eventId } }, signal }),
  });
}

export function useCreateCtfWebhook(eventId: string) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (body: CtfWebhookWrite) =>
      api.post("/api/v1/ctf/events/{event_id}/webhooks/", { params: { path: { event_id: eventId } }, body }),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ctfKeys.webhooks(eventId) }),
  });
}

export function useDeleteCtfWebhook(eventId: string) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (webhookId: string) => api.delete("/api/v1/ctf/webhooks/{webhook_id}/", { params: { path: { webhook_id: webhookId } } }),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ctfKeys.webhooks(eventId) }),
  });
}
