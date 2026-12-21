/**
 * TanStack Query hooks for the portal secret rotation administration API (#3032).
 *
 * Uses the canonical schema-bound `@/api/client` transport and generated
 * OpenAPI types from `@/api/schema` (ADR-029-R4, ADR-040).
 */
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { api } from "@/api/client";
import type { components } from "@/api/schema";

export type SecretRotationTargetStatus = components["schemas"]["SecretRotationTargetStatus"];
export type RotationInterval = SecretRotationTargetStatus["baseline"];
export type SecretRotationTarget = SecretRotationTargetStatus["target"];

export const secretRotationKeys = {
  all: ["administer", "secret-rotation"] as const,
  settings: () => ["administer", "secret-rotation", "settings"] as const,
};

function invalidateSecretRotation(queryClient: ReturnType<typeof useQueryClient>) {
  queryClient.invalidateQueries({ queryKey: secretRotationKeys.all });
}

export function useSecretRotationSettings() {
  return useQuery({
    queryKey: secretRotationKeys.settings(),
    queryFn: ({ signal }) => api.get("/api/v1/administer/secret-rotation/", { signal }),
  });
}

export function useUpdateSecretRotation(target: SecretRotationTarget) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (body: components["schemas"]["UpdateSecretRotation"]) =>
      api.put("/api/v1/administer/secret-rotation/{target}/", {
        params: { path: { target } },
        body,
      }),
    retry: false,
    onSuccess: () => invalidateSecretRotation(queryClient),
  });
}

export function useResetSecretRotation(target: SecretRotationTarget) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (body: components["schemas"]["ResetSecretRotation"]) =>
      api.post("/api/v1/administer/secret-rotation/{target}/reset/", {
        params: { path: { target } },
        body,
      }),
    retry: false,
    onSuccess: () => invalidateSecretRotation(queryClient),
  });
}

export function useRotateSecretNow(target: SecretRotationTarget) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: () =>
      api.post("/api/v1/administer/secret-rotation/{target}/rotate/", {
        params: { path: { target } },
      }),
    retry: false,
    onSuccess: () => invalidateSecretRotation(queryClient),
  });
}
