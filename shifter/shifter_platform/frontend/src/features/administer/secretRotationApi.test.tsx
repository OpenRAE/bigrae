import type { ReactNode } from "react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, renderHook, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it } from "vitest";

import { mockApiServer } from "@/test/api";

import {
  secretRotationKeys,
  useResetSecretRotation,
  useRotateSecretNow,
  useSecretRotationSettings,
  useUpdateSecretRotation,
} from "./secretRotationApi";

const mockApi = mockApiServer();

beforeEach(() => {
  mockApi.mockReset();
  mockApi.mockResolvedValue({ targets: [] });
});

function wrapper(client: QueryClient) {
  function Wrapper({ children }: Readonly<{ children: ReactNode }>) {
    return <QueryClientProvider client={client}>{children}</QueryClientProvider>;
  }
  return Wrapper;
}

function seededClient(): QueryClient {
  const client = new QueryClient();
  client.setQueryData(secretRotationKeys.settings(), { targets: [] });
  return client;
}

describe("secretRotationApi hooks (#3032)", () => {
  it("loads secret rotation settings", async () => {
    const client = new QueryClient();
    const { result } = renderHook(() => useSecretRotationSettings(), { wrapper: wrapper(client) });
    await waitFor(() => expect(result.current.isSuccess).toBe(true));
    expect(mockApi).toHaveBeenCalledTimes(1);
  });

  it("invalidates cached settings after update, reset, and immediate rotate", async () => {
    const client = seededClient();
    const { result: update } = renderHook(() => useUpdateSecretRotation("database"), { wrapper: wrapper(client) });
    await act(async () => {
      await update.current.mutateAsync({ expected_revision: 1, interval: "never" });
    });
    await waitFor(() => expect(client.getQueryState(secretRotationKeys.settings())?.isInvalidated).toBe(true));

    client.setQueryData(secretRotationKeys.settings(), { targets: [] });
    const { result: reset } = renderHook(() => useResetSecretRotation("database"), { wrapper: wrapper(client) });
    await act(async () => {
      await reset.current.mutateAsync({ expected_revision: 2 });
    });
    await waitFor(() => expect(client.getQueryState(secretRotationKeys.settings())?.isInvalidated).toBe(true));

    client.setQueryData(secretRotationKeys.settings(), { targets: [] });
    const { result: rotate } = renderHook(() => useRotateSecretNow("database"), { wrapper: wrapper(client) });
    await act(async () => {
      await rotate.current.mutateAsync();
    });
    await waitFor(() => expect(client.getQueryState(secretRotationKeys.settings())?.isInvalidated).toBe(true));
  });
});
