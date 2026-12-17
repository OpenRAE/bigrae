/** TanStack Query bindings for scoped authorization administration (#2315). */
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";

import { api } from "./client";
import { isApiError } from "./errors";
import type { components } from "./schema";
import type { AuthorizationMutation } from "./types";

type Schemas = components["schemas"];

export type AuthorizationScope = string | Readonly<{
  kind: "installation" | "account" | "organization" | "workspace";
  uuid?: string;
  accountUuid?: string;
}>;

export const authorizationKeys = {
  all: ["authorization"] as const,
  catalog: () => ["authorization", "catalog"] as const,
  predefinedCatalog: () => ["authorization", "predefined-catalog"] as const,
  groups: (workspaceUuid: AuthorizationScope) => ["authorization", workspaceUuid, "groups"] as const,
  policies: (workspaceUuid: AuthorizationScope) => ["authorization", workspaceUuid, "policies"] as const,
  operation: (workspaceUuid: AuthorizationScope, operationUuid: string) =>
    ["authorization", workspaceUuid, "operations", operationUuid] as const,
};

/** The schema path parameters of one authorization scope. A bare string is a workspace UUID. */
type ScopeTarget =
  | { kind: "installation" }
  | { kind: "account" | "workspace"; path: { target_uuid: string } }
  | { kind: "organization"; path: { account_uuid: string; target_uuid: string } };

function scopeTarget(scope: AuthorizationScope): ScopeTarget {
  if (typeof scope === "string") return { kind: "workspace", path: { target_uuid: scope } };
  const target_uuid = scope.uuid ?? "";
  if (scope.kind === "installation") return { kind: "installation" };
  if (scope.kind === "organization") return { kind: "organization", path: { account_uuid: scope.accountUuid ?? "", target_uuid } };
  return { kind: scope.kind, path: { target_uuid } };
}

function readGroups(scope: AuthorizationScope, signal: AbortSignal) {
  const target = scopeTarget(scope);
  switch (target.kind) {
    case "installation": return api.get("/api/v1/administer/authorization/groups/", { signal });
    case "account": return api.get("/api/v1/accounts/{target_uuid}/authorization/groups/", { params: { path: target.path }, signal });
    case "organization": return api.get("/api/v1/accounts/{account_uuid}/organizations/{target_uuid}/authorization/groups/", { params: { path: target.path }, signal });
    case "workspace": return api.get("/api/v1/workspaces/{target_uuid}/authorization/groups/", { params: { path: target.path }, signal });
  }
}

function readPolicies(scope: AuthorizationScope, signal: AbortSignal) {
  const target = scopeTarget(scope);
  switch (target.kind) {
    case "installation": return api.get("/api/v1/administer/authorization/policies/", { signal });
    case "account": return api.get("/api/v1/accounts/{target_uuid}/authorization/policies/", { params: { path: target.path }, signal });
    case "organization": return api.get("/api/v1/accounts/{account_uuid}/organizations/{target_uuid}/authorization/policies/", { params: { path: target.path }, signal });
    case "workspace": return api.get("/api/v1/workspaces/{target_uuid}/authorization/policies/", { params: { path: target.path }, signal });
  }
}

type MetadataCommand = Schemas["CreateAuthorizationMetadata"];

function createGroup(scope: AuthorizationScope, body: MetadataCommand) {
  const target = scopeTarget(scope);
  switch (target.kind) {
    case "installation": return api.post("/api/v1/administer/authorization/groups/", { body });
    case "account": return api.post("/api/v1/accounts/{target_uuid}/authorization/groups/", { params: { path: target.path }, body });
    case "organization": return api.post("/api/v1/accounts/{account_uuid}/organizations/{target_uuid}/authorization/groups/", { params: { path: target.path }, body });
    case "workspace": return api.post("/api/v1/workspaces/{target_uuid}/authorization/groups/", { params: { path: target.path }, body });
  }
}

function createPolicy(scope: AuthorizationScope, body: MetadataCommand) {
  const target = scopeTarget(scope);
  switch (target.kind) {
    case "installation": return api.post("/api/v1/administer/authorization/policies/", { body });
    case "account": return api.post("/api/v1/accounts/{target_uuid}/authorization/policies/", { params: { path: target.path }, body });
    case "organization": return api.post("/api/v1/accounts/{account_uuid}/organizations/{target_uuid}/authorization/policies/", { params: { path: target.path }, body });
    case "workspace": return api.post("/api/v1/workspaces/{target_uuid}/authorization/policies/", { params: { path: target.path }, body });
  }
}

function sendGroupMembership(scope: AuthorizationScope, group_uuid: string, body: Schemas["NativeMembershipMutation"]) {
  const target = scopeTarget(scope);
  switch (target.kind) {
    case "installation": return api.post("/api/v1/administer/authorization/groups/{group_uuid}/memberships/", { params: { path: { group_uuid } }, body });
    case "account": return api.post("/api/v1/accounts/{target_uuid}/authorization/groups/{group_uuid}/memberships/", { params: { path: { ...target.path, group_uuid } }, body });
    case "organization": return api.post("/api/v1/accounts/{account_uuid}/organizations/{target_uuid}/authorization/groups/{group_uuid}/memberships/", { params: { path: { ...target.path, group_uuid } }, body });
    case "workspace": return api.post("/api/v1/workspaces/{target_uuid}/authorization/groups/{group_uuid}/memberships/", { params: { path: { ...target.path, group_uuid } }, body });
  }
}

function sendPolicyAssignment(scope: AuthorizationScope, policy_uuid: string, body: Schemas["RoleAssignmentMutation"]) {
  const target = scopeTarget(scope);
  switch (target.kind) {
    case "installation": return api.post("/api/v1/administer/authorization/policies/{policy_uuid}/assignments/", { params: { path: { policy_uuid } }, body });
    case "account": return api.post("/api/v1/accounts/{target_uuid}/authorization/policies/{policy_uuid}/assignments/", { params: { path: { ...target.path, policy_uuid } }, body });
    case "organization": return api.post("/api/v1/accounts/{account_uuid}/organizations/{target_uuid}/authorization/policies/{policy_uuid}/assignments/", { params: { path: { ...target.path, policy_uuid } }, body });
    case "workspace": return api.post("/api/v1/workspaces/{target_uuid}/authorization/policies/{policy_uuid}/assignments/", { params: { path: { ...target.path, policy_uuid } }, body });
  }
}

function sendPolicyAction(scope: AuthorizationScope, policy_uuid: string, body: Schemas["PolicyActionMutation"]) {
  const target = scopeTarget(scope);
  switch (target.kind) {
    case "installation": return api.post("/api/v1/administer/authorization/policies/{policy_uuid}/actions/", { params: { path: { policy_uuid } }, body });
    case "account": return api.post("/api/v1/accounts/{target_uuid}/authorization/policies/{policy_uuid}/actions/", { params: { path: { ...target.path, policy_uuid } }, body });
    case "organization": return api.post("/api/v1/accounts/{account_uuid}/organizations/{target_uuid}/authorization/policies/{policy_uuid}/actions/", { params: { path: { ...target.path, policy_uuid } }, body });
    case "workspace": return api.post("/api/v1/workspaces/{target_uuid}/authorization/policies/{policy_uuid}/actions/", { params: { path: { ...target.path, policy_uuid } }, body });
  }
}

function sendDirectAssignment(scope: AuthorizationScope, body: Schemas["DirectActionAssignmentMutation"]) {
  const target = scopeTarget(scope);
  switch (target.kind) {
    case "installation": return api.post("/api/v1/administer/authorization/direct-assignments/", { body });
    case "account": return api.post("/api/v1/accounts/{target_uuid}/authorization/direct-assignments/", { params: { path: target.path }, body });
    case "organization": return api.post("/api/v1/accounts/{account_uuid}/organizations/{target_uuid}/authorization/direct-assignments/", { params: { path: target.path }, body });
    case "workspace": return api.post("/api/v1/workspaces/{target_uuid}/authorization/direct-assignments/", { params: { path: target.path }, body });
  }
}

function sendPredefinedAssignment(scope: AuthorizationScope, body: Schemas["PredefinedRoleMutation"]) {
  const target = scopeTarget(scope);
  switch (target.kind) {
    case "installation": return api.post("/api/v1/administer/authorization/predefined-assignments/", { body });
    case "account": return api.post("/api/v1/accounts/{target_uuid}/authorization/predefined-assignments/", { params: { path: target.path }, body });
    case "organization": return api.post("/api/v1/accounts/{account_uuid}/organizations/{target_uuid}/authorization/predefined-assignments/", { params: { path: target.path }, body });
    case "workspace": return api.post("/api/v1/workspaces/{target_uuid}/authorization/predefined-assignments/", { params: { path: target.path }, body });
  }
}

/** Read one authorization operation. */
function readOperation(scope: AuthorizationScope, operation_uuid: string, signal: AbortSignal) {
  // Root organizer commands have a concrete organization UUID. The owning
  // recovery service derives its account ancestry without a client guess.
  if (typeof scope !== "string" && scope.kind === "organization" && !scope.accountUuid) {
    return api.get("/api/v1/organizations/{target_uuid}/authorization/operations/{operation_uuid}/", { params: { path: { target_uuid: scope.uuid ?? "", operation_uuid } }, signal });
  }
  const target = scopeTarget(scope);
  switch (target.kind) {
    case "installation": return api.get("/api/v1/administer/authorization/operations/{operation_uuid}/", { params: { path: { operation_uuid } }, signal });
    case "account": return api.get("/api/v1/accounts/{target_uuid}/authorization/operations/{operation_uuid}/", { params: { path: { ...target.path, operation_uuid } }, signal });
    case "organization": return api.get("/api/v1/accounts/{account_uuid}/organizations/{target_uuid}/authorization/operations/{operation_uuid}/", { params: { path: { ...target.path, operation_uuid } }, signal });
    case "workspace": return api.get("/api/v1/workspaces/{target_uuid}/authorization/operations/{operation_uuid}/", { params: { path: { ...target.path, operation_uuid } }, signal });
  }
}

/** Reconcile one authorization operation; the same scope rules as readOperation. */
function reconcileOperation(scope: AuthorizationScope, operation_uuid: string) {
  if (typeof scope !== "string" && scope.kind === "organization" && !scope.accountUuid) {
    return api.post("/api/v1/organizations/{target_uuid}/authorization/operations/{operation_uuid}/", { params: { path: { target_uuid: scope.uuid ?? "", operation_uuid } } });
  }
  const target = scopeTarget(scope);
  switch (target.kind) {
    case "installation": return api.post("/api/v1/administer/authorization/operations/{operation_uuid}/", { params: { path: { operation_uuid } } });
    case "account": return api.post("/api/v1/accounts/{target_uuid}/authorization/operations/{operation_uuid}/", { params: { path: { ...target.path, operation_uuid } } });
    case "organization": return api.post("/api/v1/accounts/{account_uuid}/organizations/{target_uuid}/authorization/operations/{operation_uuid}/", { params: { path: { ...target.path, operation_uuid } } });
    case "workspace": return api.post("/api/v1/workspaces/{target_uuid}/authorization/operations/{operation_uuid}/", { params: { path: { ...target.path, operation_uuid } } });
  }
}

export function useAuthorizationCatalog() {
  return useQuery({
    queryKey: authorizationKeys.catalog(),
    queryFn: ({ signal }) => api.get("/api/v1/workspaces/authorization/catalog/", { signal }),
  });
}

export function usePredefinedAuthorizationCatalog() {
  return useQuery({
    queryKey: authorizationKeys.predefinedCatalog(),
    queryFn: ({ signal }) => api.get("/api/v1/workspaces/authorization/predefined-catalog/", { signal }),
  });
}

export function useAuthorizationGroups(workspaceUuid: AuthorizationScope) {
  return useQuery({
    queryKey: authorizationKeys.groups(workspaceUuid),
    enabled: Boolean(workspaceUuid),
    queryFn: ({ signal }) => readGroups(workspaceUuid, signal),
  });
}

export function useAuthorizationPolicies(workspaceUuid: AuthorizationScope) {
  return useQuery({
    queryKey: authorizationKeys.policies(workspaceUuid),
    enabled: Boolean(workspaceUuid),
    queryFn: ({ signal }) => readPolicies(workspaceUuid, signal),
  });
}

function useCreateMetadata(workspaceUuid: AuthorizationScope, kind: "groups" | "policies") {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (body: MetadataCommand) =>
      kind === "groups" ? createGroup(workspaceUuid, body) : createPolicy(workspaceUuid, body),
    retry: false,
    onSuccess: () =>
      queryClient.invalidateQueries({
        queryKey:
          kind === "groups"
            ? authorizationKeys.groups(workspaceUuid)
            : authorizationKeys.policies(workspaceUuid),
      }),
  });
}

export const useCreateAuthorizationGroup = (workspaceUuid: AuthorizationScope) =>
  useCreateMetadata(workspaceUuid, "groups");
export const useCreateAuthorizationPolicy = (workspaceUuid: AuthorizationScope) =>
  useCreateMetadata(workspaceUuid, "policies");

/** A relationship command body without its client-generated idempotency key. */
type Command<B> = Omit<B, "idempotency_key">;

export function useRelationshipMutation<B extends { idempotency_key: string }>(send: (body: B) => Promise<AuthorizationMutation>) {
  const [recovering, setRecovering] = useState(false);
  const mutation = useMutation({
    mutationFn: (command: { send: (body: B) => Promise<AuthorizationMutation>; body: B }) => command.send(command.body),
    retry: false,
  });
  // Transport/5xx failures may follow a committed write. Only known admission
  // failures allow editing; an uncertain command retains both its target and body.
  const rejected = isApiError(mutation.error) && [400, 401, 403, 404, 405, 422].includes(mutation.error.status);
  const uncertain = mutation.isError && (recovering || !rejected);
  return {
    ...mutation,
    uncertain,
    mutate: (body: Command<B>) => {
      if (mutation.isPending || uncertain) return;
      setRecovering(false);
      // TypeScript cannot prove that Omit<B, K> plus K is B for a generic B.
      // The spread keeps every command field, and the key is the only added field.
      mutation.mutate({ send, body: { ...body, idempotency_key: crypto.randomUUID() } as B });
    },
    retryCommand: () => {
      if (uncertain && mutation.variables) {
        setRecovering(true);
        mutation.mutate(mutation.variables);
      }
    },
  };
}

export function useGroupMembership(workspaceUuid: AuthorizationScope, groupUuid: string) {
  return useRelationshipMutation((body: Schemas["NativeMembershipMutation"]) => sendGroupMembership(workspaceUuid, groupUuid, body));
}

export function usePolicyAssignment(workspaceUuid: AuthorizationScope, policyUuid: string) {
  return useRelationshipMutation((body: Schemas["RoleAssignmentMutation"]) => sendPolicyAssignment(workspaceUuid, policyUuid, body));
}

export function usePolicyAction(workspaceUuid: AuthorizationScope, policyUuid: string) {
  return useRelationshipMutation((body: Schemas["PolicyActionMutation"]) => sendPolicyAction(workspaceUuid, policyUuid, body));
}

export function useDirectAssignment(workspaceUuid: AuthorizationScope) {
  return useRelationshipMutation((body: Schemas["DirectActionAssignmentMutation"]) => sendDirectAssignment(workspaceUuid, body));
}

export function usePredefinedAssignment(workspaceUuid: AuthorizationScope) {
  return useRelationshipMutation((body: Schemas["PredefinedRoleMutation"]) => sendPredefinedAssignment(workspaceUuid, body));
}

export function useAuthorizationOperation(
  workspaceUuid: AuthorizationScope,
  operationUuid: string,
  enabled = true,
) {
  return useQuery({
    queryKey: authorizationKeys.operation(workspaceUuid, operationUuid),
    enabled: enabled && Boolean(workspaceUuid) && Boolean(operationUuid),
    queryFn: ({ signal }) => readOperation(workspaceUuid, operationUuid, signal),
    retry: false,
    refetchInterval: (query) => {
      const state = query.state.data?.state;
      const pending = state === "requested" || state === "unresolved";
      return pending && query.state.dataUpdateCount < 10 ? 1000 : false;
    },
  });
}

export function useReconcileAuthorizationOperation(workspaceUuid: AuthorizationScope, operationUuid: string) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: () => reconcileOperation(workspaceUuid, operationUuid),
    retry: false,
    onSuccess: async (result) => {
      const queryKey = authorizationKeys.operation(workspaceUuid, operationUuid);
      await queryClient.cancelQueries({ queryKey });
      queryClient.setQueryData(queryKey, result);
    },
  });
}
