/**
 * TanStack Query hook for the administrator audit / activity-history API
 * (#1947, PLAT-240). All caching and retry policy live here; components call this
 * hook and never fetch directly. Every call goes to the canonical, staff-session
 * `/api/v1/audit/` DRF surface — the authoritative, deployment-global read over
 * the immutable `shared.audit` record (ADR-045/046-R7). The audit store has no
 * per-row workspace scope, so no workspace UUID filters or authorizes it.
 *
 * Types come from the generated OpenAPI contract (`AuditLog`,
 * `PaginatedAuditLogList` re-exported from `./types`); this module never
 * hand-copies an audit DTO. The filter object is normalized into the query key so
 * a refresh or shared link reproduces the same query with no local storage.
 */
import { useQuery } from "@tanstack/react-query";

import { api } from "./client";
import { ApiError } from "./errors";

/** The structured filter surface: event type (`action`), entity, actor, and time.
 *
 * `entityId` / `actorId` are carried as the raw query value. The schema types
 * them as integers, so a malformed id fails the query with a 400 `ApiError` and
 * sends no request. The client never drops the filter and broadens the result. */
export interface AuditFilters {
  action?: string;
  entityType?: string;
  entityId?: string;
  actorType?: string;
  actorId?: string;
  actorPrincipalUuid?: string;
  requestId?: string;
  fromDate?: string;
  toDate?: string;
  page?: number;
}

export const auditKeys = {
  all: ["audit"] as const,
  list: (filters: AuditFilters) => ["audit", "list", filters] as const,
};

/** A whole-number id filter: a format pre-check only (ADR-029); the server validates the value. */
function idFilter(value: string | undefined): number | undefined {
  if (value === undefined) return undefined;
  if (!/^-?\d+$/.test(value)) {
    throw new ApiError(400, { code: "invalid_filter", message: "The filter value is not valid." });
  }
  return Number(value);
}

export function useAuditEvents(filters: AuditFilters) {
  return useQuery({
    queryKey: auditKeys.list(filters),
    queryFn: ({ signal }) =>
      api.get("/api/v1/audit/", {
        signal,
        params: { query: {
          action: filters.action || undefined,
          entity_type: filters.entityType || undefined,
          entity_id: idFilter(filters.entityId),
          actor_type: filters.actorType || undefined,
          actor_id: idFilter(filters.actorId),
          actor_principal_uuid: filters.actorPrincipalUuid || undefined,
          request_id: filters.requestId || undefined,
          from_date: filters.fromDate || undefined,
          to_date: filters.toDate || undefined,
          page: filters.page,
        } },
      }),
  });
}
