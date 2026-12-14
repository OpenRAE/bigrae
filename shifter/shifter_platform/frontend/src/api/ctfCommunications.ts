/** Scoped communication writes and bounded organizer reads. */
import { useRef } from "react";
import { keepPreviousData, useInfiniteQuery, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { api } from "./client";
import type { components } from "./schema";
import type { components as componentsV2 } from "./schema-v2";

const COMMUNICATIONS_PATH = "/api/v1/ctf/communications/";

const COMMUNICATION_QUERY_KEY = "ctf-communications";

export type Campaign = components["schemas"]["CommunicationCampaignSummary"];
type CampaignList = components["schemas"]["CampaignList"];
export type CommunicationTargets = componentsV2["schemas"]["CommunicationTargetOptionsScan"];
export type CommunicationPreview = components["schemas"]["CommunicationPreview"];
export type DeliveryReport = components["schemas"]["CommunicationDeliveryReport"];
export type RecipientPage = components["schemas"]["CommunicationRecipientPage"];
export type CommunicationActivity = components["schemas"]["CommunicationActivity"];
export type AcknowledgementPolicy = "none" | "read" | "explicit";

export type CommunicationParent = { kind: "account" | "organization" | "workspace"; id: string };

/** One draft for events with the same explicit parent. */
export type DraftInput = {
  parent: CommunicationParent;
  eventIds: string[];
  title: string;
  subject: string;
  body: string;
  channels?: ("in_app" | "email")[];
  acknowledgementPolicy?: AcknowledgementPolicy;
  /** UTC ISO instant for a scheduled send; omitted for send now. */
  dueAt?: string;
};

type Input = { subject: string; body: string; scheduled_at?: string };
type Pending = { current: { fingerprint: string; campaignId: string; revisionId?: string } | null };

const keys = {
  all: [COMMUNICATION_QUERY_KEY] as const,
  event: (eventId: string) => [COMMUNICATION_QUERY_KEY, eventId] as const,
  targets: (parent?: CommunicationParent) => [COMMUNICATION_QUERY_KEY, "targets", parent?.kind, parent?.id] as const,
  parent: (parent: CommunicationParent) => [COMMUNICATION_QUERY_KEY, "parent", parent.kind, parent.id] as const,
  campaign: (campaignId: string) => [COMMUNICATION_QUERY_KEY, "campaign", campaignId] as const,
  preview: (campaignId: string, revisionId: string) =>
    [COMMUNICATION_QUERY_KEY, "campaign", campaignId, "preview", revisionId] as const,
};

/** The one owner query field that names a communication parent. */
function parentQuery(parent: CommunicationParent): { account?: string; organization?: string; workspace?: string } {
  return { [parent.kind]: parent.id };
}

export function draftBody(input: DraftInput) {
  const [first] = input.eventIds;
  return {
    [input.parent.kind]: input.parent.id,
    title: input.title,
    subject: input.subject,
    body: input.body,
    target_event_ids: input.eventIds,
    audience_spec:
      input.eventIds.length > 1
        ? { kind: "multi_event" as const, event_ids: input.eventIds }
        : { kind: "event" as const, event_ids: [first] },
    trigger_spec: input.dueAt ? { kind: "absolute_time" as const, due_at: input.dueAt } : { kind: "manual" as const },
    channels: input.channels ?? ["in_app"],
    acknowledgement_policy: input.acknowledgementPolicy ?? "none",
  };
}

export function createDraft(input: DraftInput) {
  return api.post(COMMUNICATIONS_PATH, { body: draftBody(input) });
}

export function reviseDraft(campaignId: string, content: { subject: string; body: string }) {
  return api.post("/api/v1/ctf/communications/{campaign_id}/revisions/", {
    params: { path: { campaign_id: campaignId } },
    body: content,
  });
}

/** Release the reviewed revision; a retry reuses the same campaign and occurrence. */
export function releaseCommunication(campaignId: string, revisionId?: string, occurrenceKey = "initial") {
  return api.post("/api/v1/ctf/communications/{campaign_id}/release/", {
    params: { path: { campaign_id: campaignId } },
    body: revisionId ? { occurrence_key: occurrenceKey, revision_id: revisionId } : { occurrence_key: occurrenceKey },
  });
}

async function parentForEvent(eventId: string): Promise<CommunicationParent> {
  const event = await api.get("/api/v1/ctf/events/{event_id}/", { params: { path: { event_id: eventId } } });
  if (event.workspace) return { kind: "workspace", id: event.workspace };
  if (event.organization) return { kind: "organization", id: event.organization };
  if (event.account) return { kind: "account", id: event.account };
  throw new Error("Communication access to this event scope is unavailable.");
}

export async function submitCommunication(eventId: string, input: Input, pending: Pending) {
  const fingerprint = JSON.stringify([eventId, input]);
  if (pending.current?.fingerprint !== fingerprint) {
    const campaign = await createDraft({
      parent: await parentForEvent(eventId), eventIds: [eventId],
      title: input.subject, subject: input.subject, body: input.body, dueAt: input.scheduled_at,
    });
    pending.current = { fingerprint, campaignId: campaign.id, revisionId: campaign.latest_revision?.id };
  }
  const result = await releaseCommunication(pending.current.campaignId, pending.current.revisionId);
  pending.current = null;
  return result;
}

export function useAnnounceCtfNotification(eventId: string) {
  const client = useQueryClient();
  const pending = useRef<Pending["current"]>(null);
  return useMutation({
    mutationFn: (input: Input) => submitCommunication(eventId, input, pending),
    onSuccess: () => client.invalidateQueries({ queryKey: keys.all }),
  });
}

export function useCtfCommunications(eventId: string) {
  return useInfiniteQuery({ queryKey: keys.event(eventId), enabled: Boolean(eventId),
    initialPageParam: 0,
    getNextPageParam: (page: CampaignList) => page.next_offset ?? undefined,
    queryFn: async ({ pageParam }) => {
    const parent = await parentForEvent(eventId);
    return api.get(COMMUNICATIONS_PATH, {
      params: { query: { ...parentQuery(parent), event_id: eventId, limit: 25, offset: pageParam } },
    });
  } });
}

export function useCancelCtfCommunication(eventId?: string) {
  const client = useQueryClient();
  return useMutation({ mutationFn: (campaignId: string) => api.post(
    "/api/v1/ctf/communications/{campaign_id}/cancel/", { params: { path: { campaign_id: campaignId } }, body: {} },
  ), onSuccess: () => client.invalidateQueries({ queryKey: eventId ? keys.event(eventId) : keys.all }) });
}

// --- Multi-event console (#2052) -----------------------------------------------

// Each page scans one bounded window; a page can be empty while next_cursor continues.
export function useCommunicationTargets(parent?: CommunicationParent) {
  return useInfiniteQuery({
    queryKey: keys.targets(parent),
    initialPageParam: undefined as string | undefined,
    getNextPageParam: (page: CommunicationTargets) => page.next_cursor ?? undefined,
    queryFn: ({ pageParam, signal }) =>
      api.get("/api/v2/ctf/communications/target-options/", {
        params: { query: { ...(parent ? parentQuery(parent) : {}), limit: 100, cursor: pageParam } },
        signal,
      }),
  });
}

export function useParentCommunications(parent: CommunicationParent) {
  return useInfiniteQuery({
    queryKey: keys.parent(parent),
    enabled: Boolean(parent.id),
    initialPageParam: 0,
    getNextPageParam: (page: CampaignList) => page.next_offset ?? undefined,
    queryFn: ({ pageParam, signal }) =>
      api.get(COMMUNICATIONS_PATH, {
        params: { query: { ...parentQuery(parent), limit: 25, offset: pageParam } },
        signal,
      }),
  });
}

export function useCommunication(campaignId: string) {
  return useQuery({
    queryKey: keys.campaign(campaignId),
    enabled: Boolean(campaignId),
    queryFn: ({ signal }) =>
      api.get("/api/v1/ctf/communications/{campaign_id}/", { params: { path: { campaign_id: campaignId } }, signal }),
  });
}

export function useCommunicationPreview(campaignId: string, revisionId: string) {
  return useQuery({
    queryKey: keys.preview(campaignId, revisionId),
    enabled: Boolean(campaignId && revisionId),
    queryFn: ({ signal }) =>
      api.get("/api/v1/ctf/communications/{campaign_id}/preview/", {
        params: { path: { campaign_id: campaignId }, query: { revision_id: revisionId } },
        signal,
      }),
  });
}

// Bounded refresh while any delivery command or scheduled release is still pending.
const DELIVERY_REFRESH_MS = 15_000;

function hasPendingWork(pages: DeliveryReport[] | undefined): boolean {
  return (pages ?? []).some((page) =>
    page.results.some(
      (occurrence) =>
        occurrence.status === "scheduled" ||
        occurrence.totals.channels.some((channel) => channel.queued + channel.claimed + channel.retry_due > 0),
    ),
  );
}

export function useCommunicationDelivery(campaignId: string) {
  return useInfiniteQuery({
    queryKey: [...keys.campaign(campaignId), "delivery"],
    enabled: Boolean(campaignId),
    initialPageParam: 0,
    getNextPageParam: (page: DeliveryReport) => page.next_offset ?? undefined,
    refetchInterval: (query) => (hasPendingWork(query.state.data?.pages) ? DELIVERY_REFRESH_MS : false),
    queryFn: ({ pageParam, signal }) =>
      api.get("/api/v1/ctf/communications/{campaign_id}/delivery/", {
        params: { path: { campaign_id: campaignId }, query: { limit: 25, offset: pageParam } },
        signal,
      }),
  });
}

export function useCommunicationRecipients(campaignId: string, intentId: string, eventId: string, offset: number) {
  return useQuery({
    queryKey: [...keys.campaign(campaignId), "recipients", intentId, eventId, offset],
    enabled: Boolean(campaignId && intentId && eventId),
    placeholderData: keepPreviousData,
    queryFn: ({ signal }) =>
      api.get("/api/v1/ctf/communications/{campaign_id}/recipients/", {
        params: {
          path: { campaign_id: campaignId },
          query: { intent_id: intentId, event_id: eventId, limit: 50, offset },
        },
        signal,
      }),
  });
}

export function useCommunicationActivity(campaignId: string) {
  return useQuery({
    queryKey: [...keys.campaign(campaignId), "activity"],
    enabled: Boolean(campaignId),
    queryFn: ({ signal }) =>
      api.get("/api/v1/ctf/communications/{campaign_id}/activity/", {
        params: { path: { campaign_id: campaignId } },
        signal,
      }),
  });
}

export function useCreateCommunicationDraft() {
  return useMutation({ mutationFn: createDraft });
}

export function useReviseCommunication(campaignId: string) {
  return useMutation({ mutationFn: (content: { subject: string; body: string }) => reviseDraft(campaignId, content) });
}

export function useReleaseCommunication() {
  const client = useQueryClient();
  return useMutation({
    mutationFn: ({ campaignId, revisionId }: { campaignId: string; revisionId: string }) =>
      releaseCommunication(campaignId, revisionId),
    onSuccess: () => client.invalidateQueries({ queryKey: keys.all }),
  });
}
