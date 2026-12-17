/** Account administration clients; types come from the generated v1 contract. */
import { useState } from "react";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { api } from "./client";
import type { components } from "./schema";

export type AdministrationSchemas = components["schemas"];
export type Account = AdministrationSchemas["AccountView"];
export type Organization = AdministrationSchemas["OrganizationView"];
export type Workspace = AdministrationSchemas["WorkspaceView"];
export type MembershipPage = AdministrationSchemas["AccountMemberPage"];
export type Scope = Readonly<{ kind: "account" | "organization" | "workspace"; uuid: string }>;
type HierarchyPending = AdministrationSchemas["HierarchyPendingReceipt"];

const ADMINISTRATION_KEY = "account-administration";

/** Read an administration resource. Every administration mutation invalidates every administration query. */
export function useAdministrationQuery<T>(key: readonly unknown[], read: (signal: AbortSignal) => Promise<T>, enabled = true) {
  return useQuery({
    queryKey: [ADMINISTRATION_KEY, ...key],
    enabled,
    queryFn: ({ signal }) => read(signal),
  });
}

export function useAdministrationMutation<T, B = void>(send: (body: B) => Promise<T>) {
  const client = useQueryClient();
  return useMutation({
    mutationFn: send,
    retry: false,
    onSuccess: () => client.invalidateQueries({ queryKey: [ADMINISTRATION_KEY] }),
  });
}

/** The members of one administration scope. Each scope kind has its own operation. */
export function readScopeMembers(scope: Scope, query: { offset: number; limit: number }, signal: AbortSignal) {
  switch (scope.kind) {
    case "account":
      return api.get("/api/v1/accounts/{account_uuid}/memberships/", { params: { path: { account_uuid: scope.uuid }, query }, signal });
    case "organization":
      return api.get("/api/v1/organizations/{target_uuid}/memberships/", { params: { path: { target_uuid: scope.uuid }, query }, signal });
    case "workspace":
      return api.get("/api/v1/workspaces/{target_uuid}/memberships/", { params: { path: { target_uuid: scope.uuid }, query }, signal });
  }
}

export type ScopeMemberCommand = Readonly<{ principal_uuid: string; principal_kind: AdministrationSchemas["AccountMemberCommand"]["principal_kind"] }>;

export function addScopeMember(scope: Scope, command: ScopeMemberCommand) {
  switch (scope.kind) {
    case "account":
      return api.post("/api/v1/accounts/{account_uuid}/memberships/", { params: { path: { account_uuid: scope.uuid } }, body: command });
    case "organization":
      return api.post("/api/v1/organizations/{target_uuid}/memberships/", { params: { path: { target_uuid: scope.uuid } }, body: { principal_uuid: command.principal_uuid } });
    case "workspace":
      return api.post("/api/v1/workspaces/{target_uuid}/memberships/", { params: { path: { target_uuid: scope.uuid } }, body: { principal_uuid: command.principal_uuid } });
  }
}

export function removeScopeMember(scope: Scope, principalUuid: string) {
  switch (scope.kind) {
    case "account":
      return api.delete("/api/v1/accounts/{account_uuid}/memberships/{principal_uuid}/", { params: { path: { account_uuid: scope.uuid, principal_uuid: principalUuid } } });
    case "organization":
      return api.delete("/api/v1/organizations/{target_uuid}/memberships/{principal_uuid}/", { params: { path: { target_uuid: scope.uuid, principal_uuid: principalUuid } } });
    case "workspace":
      return api.delete("/api/v1/workspaces/{target_uuid}/memberships/{principal_uuid}/", { params: { path: { target_uuid: scope.uuid, principal_uuid: principalUuid } } });
  }
}

function isPending(result: unknown): result is HierarchyPending {
  return typeof result === "object" && result !== null && "publication_state" in result && result.publication_state === "pending";
}

/** Resume an accepted creation using its server-issued receipt and original body. */
export function useHierarchyCreation<T, B extends object>(send: (body: B & { publication_receipt?: string }) => Promise<T>) {
  const [pendingPublication, setPendingPublication] = useState<HierarchyPending | null>(null);
  const [declaration, setDeclaration] = useState<B | null>(null);
  const create = useAdministrationMutation(send);
  const accept = (result: T) => {
    if (isPending(result)) {
      setPendingPublication(result);
    } else {
      setPendingPublication(null);
      setDeclaration(null);
    }
  };
  return {
    ...create,
    pendingPublication,
    mutate: (body: B) => {
      if (pendingPublication) return;
      setDeclaration(body);
      create.mutate(body, { onSuccess: accept });
    },
    retryPublication: () => {
      if (pendingPublication && declaration) {
        create.mutate({ ...declaration, publication_receipt: pendingPublication.publication_receipt }, { onSuccess: accept });
      }
    },
  };
}
