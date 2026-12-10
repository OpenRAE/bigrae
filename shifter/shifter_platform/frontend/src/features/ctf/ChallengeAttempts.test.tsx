import { beforeEach, describe, expect, it, vi } from "vitest";
import { screen, within } from "@testing-library/react";

import { renderRoute, setupUser } from "@/test/utils";

vi.mock("@/api/client", () => ({ apiFetch: vi.fn() }));

import { apiFetch } from "@/api/client";

import { ChallengeAttempts } from "./ChallengeAttempts";

const mockApi = vi.mocked(apiFetch);
const ATTEMPTS_PATH = "/ctf/challenges/c1/submissions/";

function attempt(overrides: Record<string, unknown>) {
  return {
    id: "a1",
    is_correct: false,
    points_awarded: 0,
    attempt_number: 1,
    submitted_at: "2026-11-01T10:00:00Z",
    submitted_flag: "flag{guess}",
    ...overrides,
  };
}

function attemptPage(rows: unknown[], overrides: Record<string, unknown> = {}) {
  return { submissions: rows, total: rows.length, page: 1, next_page: null, history_visible: true, ...overrides };
}

beforeEach(() => {
  mockApi.mockReset();
});

describe("ChallengeAttempts (CTF-1305)", () => {
  it("lists each own attempt with its result and value as text", async () => {
    mockApi.mockResolvedValue(
      attemptPage([
        attempt({ id: "a2", is_correct: true, points_awarded: 100, submitted_flag: "<b>flag{right}</b>" }),
        attempt({ id: "a1" }),
      ]),
    );
    renderRoute(<ChallengeAttempts challengeId="c1" />);

    const section = await screen.findByRole("region", { name: "Your attempts" });
    const rows = (await within(section).findAllByRole("row")).slice(1);
    expect(rows).toHaveLength(2);
    expect(within(rows[0]).getByText("Correct")).toBeInTheDocument();
    // A markup-like value renders as literal text, never as HTML.
    expect(within(rows[0]).getByText("<b>flag{right}</b>")).toBeInTheDocument();
    expect(within(rows[1]).getByText("Incorrect")).toBeInTheDocument();
    expect(within(rows[1]).getByText("flag{guess}")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Older" })).not.toBeInTheDocument();
    expect(mockApi).toHaveBeenCalledWith(ATTEMPTS_PATH, expect.objectContaining({ query: { page: 1 } }));
  });

  it("pages to older attempts and back", async () => {
    const user = setupUser();
    mockApi.mockImplementation((_path: string, options?: { query?: { page?: number } }) =>
      Promise.resolve(
        options?.query?.page === 2
          ? attemptPage([attempt({ id: "old", submitted_flag: "flag{oldest}" })], { total: 101, page: 2 })
          : attemptPage([attempt({})], { total: 101, next_page: 2 }),
      ),
    );
    renderRoute(<ChallengeAttempts challengeId="c1" />);

    await user.click(await screen.findByRole("button", { name: "Older" }));
    expect(await screen.findByText("flag{oldest}")).toBeInTheDocument();
    expect(screen.getByText("101 attempts, page 2")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Older" })).toBeDisabled();

    await user.click(screen.getByRole("button", { name: "Newer" }));
    expect(await screen.findByText("flag{guess}")).toBeInTheDocument();
  });

  it("follows the challenge event's setting from the response", async () => {
    mockApi.mockResolvedValue(attemptPage([], { history_visible: false }));
    renderRoute(<ChallengeAttempts challengeId="c1" />);

    expect(
      await screen.findByText("The organizer turned off submission history for this event."),
    ).toBeInTheDocument();
    expect(mockApi).not.toHaveBeenCalledWith("/ctf/me/event/", expect.anything());
  });

  it("shows an empty state before any attempt", async () => {
    mockApi.mockResolvedValue(attemptPage([]));
    renderRoute(<ChallengeAttempts challengeId="c1" />);

    expect(await screen.findByText("No attempts yet.")).toBeInTheDocument();
  });

  it("shows an error when the attempts read fails", async () => {
    mockApi.mockRejectedValue(new Error("boom"));
    renderRoute(<ChallengeAttempts challengeId="c1" />);

    expect(await screen.findByText("Could not load your attempts")).toBeInTheDocument();
    expect(screen.queryByText(/turned off submission history/)).not.toBeInTheDocument();
  });
});
