import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { api, formDataBody } from "./client";
import type { components } from "./schema";
import type { components as V2Components } from "./schema-v2";

export type AdapterPack = components["schemas"]["RuntimePluginPack"];
export type AdapterPackDetail = components["schemas"]["RuntimePluginPackDetail"];
export type AdapterPackUpdate = components["schemas"]["RuntimePluginPackUpdate"];
export type AdapterTargetImageProfile = components["schemas"]["RuntimeTargetImageProfile"];
export type PackRemoval = components["schemas"]["TenantPackRemoval"];
const key = (organization: string) => ["adapter-packs", organization] as const;
export type PackUpload = V2Components["schemas"]["TenantPackUploadRequest"];

export function useUploadPack(organization: string) {
  const client = useQueryClient();
  return useMutation({
    mutationFn: (body: PackUpload) => api.post("/api/v2/cms/organizations/{organization_uuid}/packs/", {
      params: { path: { organization_uuid: organization } }, body, bodySerializer: formDataBody,
    }),
    onSuccess: () => client.invalidateQueries({ queryKey: key(organization) }),
  });
}

export function useAdapterPacks(organization: string, page: number) {
  return useQuery({
    queryKey: [...key(organization), "page", page],
    queryFn: ({ signal }) => api.get("/api/v1/cms/organizations/{organization_uuid}/plugin-packs/", {
      params: { path: { organization_uuid: organization }, query: { page } }, signal }),
  });
}

export function useAdapterPackDetail(organization: string, pack: string) {
  return useQuery({
    queryKey: [...key(organization), "detail", pack], enabled: Boolean(pack),
    queryFn: ({ signal }) => api.get("/api/v1/cms/organizations/{organization_uuid}/plugin-packs/{pack_id}/", {
      params: { path: { organization_uuid: organization, pack_id: pack } }, signal }),
  });
}

export function useBindAdapterPack(organization: string, pack: string) {
  const client = useQueryClient();
  return useMutation({
    mutationFn: (body: AdapterPackUpdate) => api.post("/api/v1/cms/organizations/{organization_uuid}/plugin-packs/{pack_id}/", {
      params: { path: { organization_uuid: organization, pack_id: pack } }, body }),
    onSuccess: () => client.invalidateQueries({ queryKey: key(organization) }),
  });
}

export function useRemovePack(organization: string) {
  const client = useQueryClient();
  return useMutation({
    mutationFn: ({ pack, pack_digest }: { pack: string; pack_digest: string }) => api.post("/api/v1/cms/organizations/{organization_uuid}/packs/{pack_id}/removal/", {
      params: { path: { organization_uuid: organization, pack_id: pack } }, body: { pack_digest },
    }),
    onSuccess: () => client.invalidateQueries({ queryKey: key(organization) }),
  });
}
