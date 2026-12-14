import type { ReactNode } from "react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, renderHook, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it } from "vitest";

import { mockApiServer } from "@/test/api";

import {
  type AuthorizationScope,
  useAuthorizationGroups,
  useAuthorizationOperation,
  useAuthorizationPolicies,
  useCreateAuthorizationGroup,
  useCreateAuthorizationPolicy,
  useDirectAssignment,
  useGroupMembership,
  usePolicyAction,
  usePolicyAssignment,
  usePredefinedAssignment,
  useReconcileAuthorizationOperation,
} from "./authorization";

const mockApi = mockApiServer();

const ACCOUNT = "11111111-1111-4111-8111-111111111111";
const ORGANIZATION = "22222222-2222-4222-8222-222222222222";
const WORKSPACE = "33333333-3333-4333-8333-333333333333";
const SUBJECT = "44444444-4444-4444-8444-444444444444";

// Each scope reaches its own authorization root. A wrong branch would send a
// command to another tenant scope, so every hook is checked for every scope.
const SCOPES: ReadonlyArray<[string, AuthorizationScope, string]> = [
  ["installation", { kind: "installation" }, "/administer/authorization"],
  ["account", { kind: "account", uuid: ACCOUNT }, `/accounts/${ACCOUNT}/authorization`],
  [
    "organization",
    { kind: "organization", uuid: ORGANIZATION, accountUuid: ACCOUNT },
    `/accounts/${ACCOUNT}/organizations/${ORGANIZATION}/authorization`,
  ],
  ["workspace", WORKSPACE, `/workspaces/${WORKSPACE}/authorization`],
];

function wrapper({ children }: { children: ReactNode }) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false }, mutations: { retry: false } } });
  return <QueryClientProvider client={client}>{children}</QueryClientProvider>;
}

function lastCall() {
  const [path, call] = mockApi.mock.calls.at(-1) ?? [];
  return { path, method: call?.method };
}

const subject = { subject_kind: "principal", subject_uuid: SUBJECT, effect: "grant" } as const;

beforeEach(() => {
  mockApi.mockReset();
  mockApi.mockResolvedValue({ results: [], state: "applied" });
});

describe.each(SCOPES)("authorization requests for the %s scope", (_name, scope, root) => {
  it("reads groups and policies from the scope root", async () => {
    const groups = renderHook(() => useAuthorizationGroups(scope), { wrapper });
    await waitFor(() => expect(groups.result.current.isSuccess).toBe(true));
    expect(lastCall()).toEqual({ path: `${root}/groups/`, method: "GET" });

    const policies = renderHook(() => useAuthorizationPolicies(scope), { wrapper });
    await waitFor(() => expect(policies.result.current.isSuccess).toBe(true));
    expect(lastCall()).toEqual({ path: `${root}/policies/`, method: "GET" });
  });

  it("creates groups and policies in the scope root", async () => {
    const group = renderHook(() => useCreateAuthorizationGroup(scope), { wrapper });
    await act(() => group.result.current.mutateAsync({ name: "Analysts", description: "" }));
    expect(lastCall()).toEqual({ path: `${root}/groups/`, method: "POST" });

    const policy = renderHook(() => useCreateAuthorizationPolicy(scope), { wrapper });
    await act(() => policy.result.current.mutateAsync({ name: "Reviewers", description: "" }));
    expect(lastCall()).toEqual({ path: `${root}/policies/`, method: "POST" });
  });

  it("sends each relationship command to the scope root", async () => {
    const commands: Array<[string, () => void]> = [];
    const membership = renderHook(() => useGroupMembership(scope, "g1"), { wrapper });
    commands.push(["/groups/g1/memberships/", () => membership.result.current.mutate({ principal_uuid: SUBJECT, effect: "grant" })]);
    const assignment = renderHook(() => usePolicyAssignment(scope, "p1"), { wrapper });
    commands.push(["/policies/p1/assignments/", () => assignment.result.current.mutate(subject)]);
    const action = renderHook(() => usePolicyAction(scope, "p1"), { wrapper });
    commands.push(["/policies/p1/actions/", () => action.result.current.mutate({ action: "view", effect: "grant" })]);
    const direct = renderHook(() => useDirectAssignment(scope), { wrapper });
    commands.push(["/direct-assignments/", () => direct.result.current.mutate({ ...subject, action: "view" })]);
    const predefined = renderHook(() => usePredefinedAssignment(scope), { wrapper });
    commands.push(["/predefined-assignments/", () => predefined.result.current.mutate({ ...subject, policy_code: "viewer" })]);

    for (const [suffix, send] of commands) {
      act(send);
      await waitFor(() => expect(lastCall()).toEqual({ path: `${root}${suffix}`, method: "POST" }));
    }
  });

  it("reads and reconciles an operation in the scope root", async () => {
    const operation = renderHook(() => useAuthorizationOperation(scope, "op1"), { wrapper });
    await waitFor(() => expect(operation.result.current.isSuccess).toBe(true));
    expect(lastCall()).toEqual({ path: `${root}/operations/op1/`, method: "GET" });

    const reconcile = renderHook(() => useReconcileAuthorizationOperation(scope, "op1"), { wrapper });
    await act(() => reconcile.result.current.mutateAsync());
    expect(lastCall()).toEqual({ path: `${root}/operations/op1/`, method: "POST" });
  });
});

describe("a root organization operation", () => {
  const scope: AuthorizationScope = { kind: "organization", uuid: ORGANIZATION };

  it("uses the organization path without an account ancestor", async () => {
    const operation = renderHook(() => useAuthorizationOperation(scope, "op1"), { wrapper });
    await waitFor(() => expect(operation.result.current.isSuccess).toBe(true));
    expect(lastCall()).toEqual({ path: `/organizations/${ORGANIZATION}/authorization/operations/op1/`, method: "GET" });

    const reconcile = renderHook(() => useReconcileAuthorizationOperation(scope, "op1"), { wrapper });
    await act(() => reconcile.result.current.mutateAsync());
    expect(lastCall()).toEqual({ path: `/organizations/${ORGANIZATION}/authorization/operations/op1/`, method: "POST" });
  });
});
