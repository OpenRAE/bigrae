import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { api } from "./client";
import type { components } from "./schema";

export type FileAsset = components["schemas"]["FileAsset"];
export type FileAssetList = components["schemas"]["FileAssetList"];
export type FileUploadRequest = components["schemas"]["FileUploadInitiate"];
export type FileScope = Pick<FileUploadRequest, "account_uuid" | "organization_uuid" | "workspace_uuid">;

const key = ["file-assets"] as const;

export function useFileAssets(scope: FileScope | null) {
  return useQuery({
    queryKey: [...key, scope?.account_uuid ?? "", scope?.organization_uuid ?? "", scope?.workspace_uuid ?? ""],
    enabled: scope !== null,
    queryFn: ({ signal }) => api.get("/api/v1/mission-control/files/", { signal, params: { query: scope ?? undefined } }),
  });
}

export function useInitiateFileUpload() {
  return useMutation({
    mutationFn: (body: FileUploadRequest) => api.post("/api/v1/mission-control/files/upload/initiate/", { body }),
  });
}

export function useCompleteFileUpload() {
  const client = useQueryClient();
  return useMutation({
    mutationFn: (upload_token: string) =>
      api.post("/api/v1/mission-control/files/upload/complete/", { body: { upload_token } }),
    onSuccess: () => client.invalidateQueries({ queryKey: key }),
  });
}

export function useCancelFileUpload() {
  return useMutation({
    mutationFn: (upload_token: string) =>
      api.post("/api/v1/mission-control/files/upload/cancel/", { body: { upload_token } }),
  });
}

export function useDeleteFileAsset() {
  const client = useQueryClient();
  return useMutation({
    mutationFn: (identifier: number) =>
      api.delete("/api/v1/mission-control/files/{file_id}/", { params: { path: { file_id: identifier } } }),
    onSuccess: () => client.invalidateQueries({ queryKey: key }),
  });
}
