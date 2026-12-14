import { expect, it } from "vitest";

import { mockApiServer } from "@/test/api";

import { exportCtfChallenges } from "./ctfAdminOps";

const mockApi = mockApiServer();

it.each(["bigrae", "shifter", "ctfd"] as const)("exports challenges in the %s format", async (format) => {
  mockApi.mockResolvedValue({ challenges: [] });

  await expect(exportCtfChallenges("event-1", format)).resolves.toEqual({ challenges: [] });

  expect(mockApi).toHaveBeenCalledWith("/ctf/events/event-1/challenges/export/", {
    method: "GET",
    query: { fmt: format },
  });
});
