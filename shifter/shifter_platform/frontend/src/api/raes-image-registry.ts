/**
 * TanStack Query hooks for the RAES image registry API (#1566). Caching,
 * invalidation, and retry policy live here; components call these hooks and never
 * fetch directly. The SPA uses the canonical `/api/v1/cms/` DRF routes only, which
 * delegate to the single validated `engine.services` write path.
 */
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { api } from "./client";
import type { RaesImageMappingDisable, RaesImageMappingRegister } from "./types";

export const raesImageMappingKeys = {
  all: ["raes-image-mappings"] as const,
  list: (includeDisabled: boolean) => ["raes-image-mappings", "list", includeDisabled] as const,
};

export function useRaesImageMappings(includeDisabled = true) {
  return useQuery({
    queryKey: raesImageMappingKeys.list(includeDisabled),
    queryFn: ({ signal }) =>
      api.get("/api/v1/cms/raes-image-mappings/", { params: { query: { include_disabled: includeDisabled } }, signal }),
  });
}

export function useRegisterRaesImageMapping() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (body: RaesImageMappingRegister) => api.post("/api/v1/cms/raes-image-mappings/", { body }),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: raesImageMappingKeys.all }),
  });
}

export function useDisableRaesImageMapping() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (body: RaesImageMappingDisable) =>
      api.post("/api/v1/cms/raes-image-mappings/disable/", { body }),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: raesImageMappingKeys.all }),
  });
}
