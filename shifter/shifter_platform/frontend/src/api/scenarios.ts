/**
 * TanStack Query hooks for the Scenario Editor API surface (#1371). All caching,
 * invalidation, and retry policy live here; components call these hooks and never
 * fetch directly. The SPA uses the canonical `/api/v1/cms/` DRF routes only — it
 * never touches the legacy `/scenario-editor/` Django form/action URLs.
 */
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { api } from "./client";
import type { ContentScopeOption, ScenarioMetadataUpdate } from "./types";

export const scenarioKeys = {
  all: ["scenarios"] as const,
  catalog: (scope: ContentScopeOption | null) => ["scenarios", "catalog", scope?.scope_kind, scope?.account, scope?.organization, scope?.workspace] as const,
  contentScopes: (offset: number) => ["scenarios", "content-scopes", offset] as const,
  detail: (id: string) => ["scenarios", "detail", id] as const,
  realizability: (id: string) => ["scenarios", "realizability", id] as const,
};

function invalidateScenarios(queryClient: ReturnType<typeof useQueryClient>, scenarioId?: string) {
  queryClient.invalidateQueries({ queryKey: scenarioKeys.all });
  if (scenarioId !== undefined) {
    queryClient.invalidateQueries({ queryKey: scenarioKeys.detail(scenarioId) });
  }
}

export function contentScopeKey(scope: ContentScopeOption): string {
  return JSON.stringify([scope.scope_kind, scope.account, scope.organization, scope.workspace]);
}

export function useContentScopes(offset: number) {
  return useQuery({
    queryKey: scenarioKeys.contentScopes(offset),
    queryFn: ({ signal }) => api.get("/api/v1/cms/content-scopes/", { signal, params: { query: { offset, limit: 50 } } }),
  });
}

export function useScenarioCatalog(scope: ContentScopeOption | null) {
  return useQuery({
    queryKey: scenarioKeys.catalog(scope),
    enabled: scope !== null,
    queryFn: ({ signal }) => api.get("/api/v1/cms/catalog/", {
      signal,
      params: {
        // A null scope part is absent from the query, as the schema states.
        query: scope ? {
          scope_kind: scope.scope_kind,
          account: scope.account ?? undefined,
          organization: scope.organization ?? undefined,
          workspace: scope.workspace ?? undefined,
        } : undefined,
      },
    }),
  });
}

/**
 * Backend realizability for one scenario (#1581, ADR-034-R3).
 *
 * The server owns the whole assessment; this only renders it. A non-realizable
 * result is a normal 200 response, so it is data, not a query error. The read is
 * deliberately separate from `useScenario` because it compiles the pack's SDL —
 * keeping it out of the detail query means opening a scenario never pays that
 * cost until the panel asks for it.
 */
export function useScenarioRealizability(scenarioId: string, enabled = true) {
  return useQuery({
    queryKey: scenarioKeys.realizability(scenarioId),
    enabled: enabled && Boolean(scenarioId),
    queryFn: ({ signal }) =>
      api.get("/api/v1/cms/scenarios/{scenario_id}/realizability/", { params: { path: { scenario_id: scenarioId } }, signal }),
  });
}

export function useScenario(scenarioId: string, enabled = true) {
  return useQuery({
    queryKey: scenarioKeys.detail(scenarioId),
    enabled: enabled && Boolean(scenarioId),
    queryFn: ({ signal }) =>
      api.get("/api/v1/cms/scenarios/{scenario_id}/", { params: { path: { scenario_id: scenarioId } }, signal }),
  });
}

export function useUpdateScenarioMetadata(scenarioId: string) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (body: ScenarioMetadataUpdate) =>
      api.patch("/api/v1/cms/scenarios/{scenario_id}/metadata/", { params: { path: { scenario_id: scenarioId } }, body }),
    onSuccess: () => invalidateScenarios(queryClient, scenarioId),
  });
}
