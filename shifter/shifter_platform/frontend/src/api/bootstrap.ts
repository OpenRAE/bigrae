import { useQuery } from "@tanstack/react-query";

import { api } from "./client";

export const bootstrapKey = ["bootstrap"] as const;

/**
 * Load the SPA session bootstrap payload once (principal, permission flags,
 * feature flags). Retries are disabled: a failure here (401/expired session)
 * should surface immediately so the app can redirect to login.
 */
export function useBootstrap() {
  return useQuery({
    queryKey: bootstrapKey,
    queryFn: ({ signal }) => api.get("/api/v1/bootstrap/", { signal }),
    retry: false,
    staleTime: Infinity,
  });
}
