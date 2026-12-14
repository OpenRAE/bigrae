import type { ReactNode } from "react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, renderHook } from "@testing-library/react";
import { beforeEach, describe, expect, it } from "vitest";

import { mockApiServer, type MultipartBody, type MultipartFile } from "@/test/api";

import {
  type CtfRangeAction,
  useAddCtfFlag,
  useAddCtfHint,
  useAddCtfParticipant,
  useAddCtfPrerequisite,
  useAssignCtfBracket,
  useCreateCtfChallenge,
  useCtfParticipantRangeAction,
  useDeleteCtfChallenge,
  useDeleteCtfChallengeFile,
  useDeleteCtfEvent,
  useDeleteCtfHint,
  useDeleteCtfPrerequisite,
  useForceDeleteCtfEvent,
  useGrantCtfAward,
  useProvisionCtfEventRanges,
  useProvisionCtfEventSpares,
  useRemoveCtfFlag,
  useUnbanCtfParticipant,
  useUploadCtfChallengeFile,
} from "./ctfAdmin";

const mockApi = mockApiServer();

function wrapper({ children }: { children: ReactNode }) {
  const client = new QueryClient({ defaultOptions: { mutations: { retry: false } } });
  return <QueryClientProvider client={client}>{children}</QueryClientProvider>;
}

/** Run one organizer command and return the request the server receives. */
async function send<T>(hook: () => { mutateAsync: (value: T) => Promise<unknown> }, value: T) {
  const { result } = renderHook(hook, { wrapper });
  await act(() => result.current.mutateAsync(value));
  const [path, call] = mockApi.mock.calls.at(-1) ?? [];
  return { path, method: call?.method, body: call?.body };
}

beforeEach(() => {
  mockApi.mockReset();
  mockApi.mockResolvedValue({ event_id: "e1" });
});

describe("organizer event and content commands", () => {
  it("deletes and force-deletes an event", async () => {
    expect(await send(() => useDeleteCtfEvent(), "e1")).toEqual({ path: "/ctf/events/e1/", method: "DELETE", body: undefined });
    expect(await send(() => useForceDeleteCtfEvent("e1"), "Spring CTF")).toEqual({
      path: "/ctf/events/e1/force-delete/",
      method: "POST",
      body: { confirmation_name: "Spring CTF" },
    });
  });

  it("creates and deletes a challenge", async () => {
    expect(await send(() => useCreateCtfChallenge("e1"), { name: "Warmup" })).toEqual({
      path: "/ctf/events/e1/challenges/",
      method: "POST",
      body: { name: "Warmup" },
    });
    expect(await send(() => useDeleteCtfChallenge(), "c1")).toEqual({ path: "/ctf/challenges/c1/", method: "DELETE", body: undefined });
  });

  it("adds and removes flags, hints, files, and prerequisites", async () => {
    const flag = { flag: "flag{x}", flag_type: "static", case_sensitive: true, order: 0 };
    expect(await send(() => useAddCtfFlag("c1"), flag)).toEqual({ path: "/ctf/challenges/c1/flags/add/", method: "POST", body: flag });
    expect(await send(() => useRemoveCtfFlag("c1"), "f1")).toMatchObject({ path: "/ctf/flags/f1/remove/", method: "POST" });
    expect(await send(() => useAddCtfHint("c1"), { text: "Look closer" })).toEqual({
      path: "/ctf/challenges/c1/hints/",
      method: "POST",
      body: { text: "Look closer" },
    });
    expect(await send(() => useDeleteCtfHint("c1"), "h1")).toMatchObject({ path: "/ctf/hints/h1/delete/", method: "POST" });
    expect(await send(() => useDeleteCtfChallengeFile("c1"), "file1")).toMatchObject({ path: "/ctf/files/file1/delete/", method: "POST" });
    expect(await send(() => useAddCtfPrerequisite("c1"), { required_challenge_id: "c0" })).toEqual({
      path: "/ctf/challenges/c1/prerequisites/",
      method: "POST",
      body: { required_challenge_id: "c0" },
    });
    expect(await send(() => useDeleteCtfPrerequisite("c1"), "pr1")).toMatchObject({ path: "/ctf/prerequisites/pr1/delete/", method: "POST" });
  });

  it("uploads a challenge file as multipart through the v2 operation", async () => {
    const file = new File(["notes"], "notes.txt", { type: "text/plain" });
    const sent = await send(() => useUploadCtfChallengeFile("c1"), { file, displayName: "" });
    expect(sent).toMatchObject({ path: "/api/v2/ctf/challenges/c1/files/", method: "POST" });
    const body = sent.body as MultipartBody;
    expect([...body.keys()]).toEqual(["file"]);
    const part = body.get("file") as MultipartFile;
    expect(part.name).toBe("notes.txt");
    await expect(part.text()).resolves.toBe("notes");
  });
});

describe("organizer participant commands", () => {
  it("adds a participant, grants an award, and assigns a bracket", async () => {
    const participant = { name: "Blue", email: "blue@example.com" };
    expect(await send(() => useAddCtfParticipant("e1"), participant)).toEqual({
      path: "/ctf/events/e1/participants/",
      method: "POST",
      body: participant,
    });
    expect(await send(() => useGrantCtfAward("p1"), { points: 50, reason: "Writeup" })).toEqual({
      path: "/ctf/participants/p1/awards/",
      method: "POST",
      body: { points: 50, reason: "Writeup" },
    });
    expect(await send(() => useAssignCtfBracket("p1"), null)).toEqual({
      path: "/ctf/participants/p1/bracket/",
      method: "POST",
      body: { bracket_id: null },
    });
  });

  it("unbans a participant without a body", async () => {
    expect(await send(() => useUnbanCtfParticipant("p1"), {})).toEqual({ path: "/ctf/participants/p1/unban/", method: "POST", body: undefined });
  });
});

describe("organizer range commands", () => {
  it("provisions event ranges and spares", async () => {
    expect(await send(() => useProvisionCtfEventRanges("e1"), undefined)).toMatchObject({ path: "/ctf/events/e1/ranges/provision/", method: "POST" });
    expect(await send(() => useProvisionCtfEventSpares("e1"), 3)).toEqual({ path: "/ctf/events/e1/spares/", method: "POST", body: { count: 3 } });
  });

  it.each<CtfRangeAction>(["provision", "destroy", "stop", "start", "restart"])("sends the %s participant range action", async (action) => {
    expect(await send(() => useCtfParticipantRangeAction("p1", "e1"), action)).toMatchObject({
      path: `/ctf/participants/p1/range/${action}/`,
      method: "POST",
    });
  });
});
