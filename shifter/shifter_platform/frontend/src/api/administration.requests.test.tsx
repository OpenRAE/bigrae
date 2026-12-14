import type { ReactNode } from "react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, renderHook } from "@testing-library/react";
import { beforeEach, describe, expect, it } from "vitest";

import { mockApiServer } from "@/test/api";

import { addScopeMember, removeScopeMember, type Scope } from "./account-administration";
import {
  useReplaceGroupLeasePolicy,
  useReplaceTenantLeasePolicy,
  useResetGroupLeasePolicy,
  useResetTenantLeasePolicy,
} from "./administer";

const mockApi = mockApiServer();

const SCOPE_UUID = "11111111-1111-4111-8111-111111111111";
const PRINCIPAL = "22222222-2222-4222-8222-222222222222";

function lastCall() {
  const [path, call] = mockApi.mock.calls.at(-1) ?? [];
  return { path, method: call?.method, body: call?.body };
}

beforeEach(() => {
  mockApi.mockReset();
  mockApi.mockResolvedValue({});
});

describe("scope membership commands", () => {
  // An account membership names the principal kind; the organization and
  // workspace operations accept only the principal.
  it.each<[Scope["kind"], string, object]>([
    ["account", `/accounts/${SCOPE_UUID}/memberships/`, { principal_uuid: PRINCIPAL, principal_kind: "human" }],
    ["organization", `/organizations/${SCOPE_UUID}/memberships/`, { principal_uuid: PRINCIPAL }],
    ["workspace", `/workspaces/${SCOPE_UUID}/memberships/`, { principal_uuid: PRINCIPAL }],
  ])("adds and removes a %s member", async (kind, path, body) => {
    const scope: Scope = { kind, uuid: SCOPE_UUID };

    await addScopeMember(scope, { principal_uuid: PRINCIPAL, principal_kind: "human" });
    expect(lastCall()).toEqual({ path, method: "POST", body });

    await removeScopeMember(scope, PRINCIPAL);
    expect(lastCall()).toEqual({ path: `${path}${PRINCIPAL}/`, method: "DELETE", body: undefined });
  });
});

describe("Mission Control lease policy commands", () => {
  function wrapper({ children }: { children: ReactNode }) {
    const client = new QueryClient({ defaultOptions: { mutations: { retry: false } } });
    return <QueryClientProvider client={client}>{children}</QueryClientProvider>;
  }

  const policy = { expected_revision: 3, initial_days: 7, extension_days: 7, maximum_days: 30, extensions_enabled: true };
  const reset = { expected_revision: 3 };

  it("replaces and resets the tenant policy", async () => {
    const replace = renderHook(() => useReplaceTenantLeasePolicy(), { wrapper });
    await act(() => replace.result.current.mutateAsync(policy));
    expect(lastCall()).toEqual({ path: "/administer/mission-control/lease-policy/tenant/", method: "PUT", body: policy });

    const restore = renderHook(() => useResetTenantLeasePolicy(), { wrapper });
    await act(() => restore.result.current.mutateAsync(reset));
    expect(lastCall()).toEqual({ path: "/administer/mission-control/lease-policy/tenant/reset/", method: "POST", body: reset });
  });

  it("replaces and resets a group policy", async () => {
    const replace = renderHook(() => useReplaceGroupLeasePolicy(4), { wrapper });
    await act(() => replace.result.current.mutateAsync(policy));
    expect(lastCall()).toEqual({ path: "/administer/mission-control/lease-policy/groups/4/", method: "PUT", body: policy });

    const restore = renderHook(() => useResetGroupLeasePolicy(4), { wrapper });
    await act(() => restore.result.current.mutateAsync(reset));
    expect(lastCall()).toEqual({ path: "/administer/mission-control/lease-policy/groups/4/reset/", method: "POST", body: reset });
  });
});
