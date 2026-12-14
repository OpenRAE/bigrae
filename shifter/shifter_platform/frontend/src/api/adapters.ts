import { useInfiniteQuery, useMutation, useQueryClient } from "@tanstack/react-query";

import { api } from "./client";
import type { components } from "./schema";

export type Adapter = components["schemas"]["RuntimePluginView"];
export type AdapterInstall = components["schemas"]["RuntimePluginInstall"];
export type AdapterAction = components["schemas"]["RuntimePluginAction"]["action"];
type Credentials = NonNullable<AdapterInstall["registry_credentials"]>;
const key = (organization: string) => ["installed-plugins", organization] as const;

export function useAdapters(organization: string) {
  return useInfiniteQuery({
    queryKey: key(organization), enabled: Boolean(organization),
    initialPageParam: null as string | null,
    queryFn: ({ signal, pageParam }) => api.get("/api/v1/cms/organizations/{organization_uuid}/plugins/", {
      params: { path: { organization_uuid: organization }, query: { cursor: pageParam ?? undefined } }, signal }),
    getNextPageParam: (page) => page.next_cursor,
    refetchInterval: (query) => query.state.data?.pages.some((page) =>
      page.results.some((row) => row.state === "checking")) ? 3000 : false,
  });
}

export function useInstallAdapter(organization: string) {
  const client = useQueryClient();
  return useMutation({
    mutationFn: (body: AdapterInstall) =>
      api.post("/api/v1/cms/organizations/{organization_uuid}/plugins/", { params: { path: { organization_uuid: organization } }, body }),
    onSuccess: () => client.invalidateQueries({ queryKey: key(organization) }),
  });
}

export function useSetAdapterState(organization: string) {
  const client = useQueryClient();
  return useMutation({
    mutationFn: ({ id, action, registry_credentials }: { id: string; action: AdapterAction; registry_credentials?: Credentials }) =>
      api.post("/api/v1/cms/organizations/{organization_uuid}/plugins/{plugin_id}/actions/", {
        params: { path: { organization_uuid: organization, plugin_id: id } }, body: { action, registry_credentials } }),
    onSuccess: () => client.invalidateQueries({ queryKey: key(organization) }),
  });
}
