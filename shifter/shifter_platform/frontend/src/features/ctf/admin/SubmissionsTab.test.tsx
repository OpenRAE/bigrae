import { beforeEach, describe, expect, it, vi } from "vitest";
import { act, screen, waitFor, within } from "@testing-library/react";
import { focusManager } from "@tanstack/react-query";

import { renderRoute, setupUser } from "@/test/utils";

vi.mock("@/api/client", () => ({ apiFetch: vi.fn() }));

import { apiFetch } from "@/api/client";
import { ApiError } from "@/api/errors";
import { createQueryClient } from "@/api/queryClient";

import { SubmissionsTab } from "./SubmissionsTab";

const mockApi = vi.mocked(apiFetch);
const SEARCH_PATH = "/ctf/events/e1/submissions/search/";

function row(overrides: Record<string, unknown>) {
  return {
    id: "s1",
    participant_id: "p1",
    participant_name: "Ada",
    challenge_id: "c1",
    challenge_name: "Web 101",
    is_correct: false,
    submitted_flag: "flag{guess}",
    points_awarded: 0,
    attempt_number: 1,
    submitted_at: "2026-11-01T10:00:00Z",
    ...overrides,
  };
}

function page(rows: unknown[], overrides: Record<string, unknown> = {}) {
  return { submissions: rows, count: rows.length, page: 1, page_size: 50, next_page: null, ...overrides };
}

/** The body of the most recent search request. */
function lastBody(): Record<string, unknown> {
  const calls = mockApi.mock.calls.filter(([path]) => path === SEARCH_PATH);
  return calls.at(-1)?.[1]?.body as Record<string, unknown>;
}

beforeEach(() => {
  mockApi.mockReset();
  focusManager.setFocused(undefined);
});

describe("SubmissionsTab (CTF-1305)", () => {
  it("posts the first page and lists each submission with its value as text", async () => {
    mockApi.mockResolvedValue(
      page([row({ id: "s2", is_correct: true, points_awarded: 100, submitted_flag: "<b>flag{right}</b>" }), row({})]),
    );
    renderRoute(<SubmissionsTab eventId="e1" />);

    const rows = (await screen.findAllByRole("row")).slice(1);
    expect(rows).toHaveLength(2);
    expect(within(rows[0]).getByText("Correct")).toBeInTheDocument();
    // A markup-like value renders as literal text, never as HTML.
    expect(within(rows[0]).getByText("<b>flag{right}</b>")).toBeInTheDocument();
    expect(within(rows[1]).getByText("Incorrect")).toBeInTheDocument();
    expect(screen.getByText("2 submissions, page 1")).toBeInTheDocument();
    expect(mockApi).toHaveBeenCalledWith(SEARCH_PATH, expect.objectContaining({ method: "POST" }));
    expect(lastBody()).toEqual({ page: 1, page_size: 50 });
  });

  it("sends the search, result, and time filters in the body when applied", async () => {
    const user = setupUser();
    mockApi.mockResolvedValue(page([row({})]));
    renderRoute(<SubmissionsTab eventId="e1" />);
    await screen.findByText("flag{guess}");

    await user.type(screen.getByLabelText("Search"), "flag{{");
    await user.click(screen.getByRole("combobox", { name: "Result" }));
    await user.click(await screen.findByRole("option", { name: "Incorrect" }));
    await user.type(screen.getByLabelText("From"), "2026-11-01T09:00");
    await user.click(screen.getByRole("button", { name: "Apply" }));

    await waitFor(() => expect(lastBody()).toMatchObject({ search: "flag{", result: "incorrect", page: 1 }));
    expect(lastBody().submitted_after).toBe(new Date("2026-11-01T09:00").toISOString());
    expect(mockApi.mock.calls.every(([path]) => !String(path).includes("flag"))).toBe(true);
  });

  it("filters by a participant or challenge from a row and clears the filter", async () => {
    const user = setupUser();
    mockApi.mockResolvedValue(page([row({})]));
    renderRoute(<SubmissionsTab eventId="e1" />);

    await user.click(await screen.findByRole("button", { name: "Ada" }));
    await waitFor(() => expect(lastBody()).toMatchObject({ participant: "p1" }));
    await user.click(await screen.findByRole("button", { name: "Web 101" }));
    await waitFor(() => expect(lastBody()).toMatchObject({ participant: "p1", challenge: "c1" }));

    await user.click(screen.getByRole("button", { name: "Remove filter Participant: Ada" }));
    await waitFor(() => expect(lastBody()).not.toHaveProperty("participant"));
    expect(lastBody()).toMatchObject({ challenge: "c1" });
  });

  it("pages forward with the same filters", async () => {
    const user = setupUser();
    mockApi.mockResolvedValue(page([row({})], { count: 51, next_page: 2 }));
    renderRoute(<SubmissionsTab eventId="e1" />);

    await user.click(await screen.findByRole("button", { name: "Next" }));

    await waitFor(() => expect(lastBody()).toMatchObject({ page: 2, page_size: 50 }));
  });

  it("withholds rows when the tab returns and clears the search after the session ends", async () => {
    const user = setupUser();
    mockApi.mockResolvedValue(page([row({ submitted_flag: "flag{first-session}" })]));
    // The app query client disables focus refetch by default; the hook must override it.
    renderRoute(<SubmissionsTab eventId="e1" />, { queryClient: createQueryClient() });
    await screen.findByText("flag{first-session}");
    await user.type(screen.getByLabelText("Search"), "flag{{secret}");
    await user.click(screen.getByRole("button", { name: "Apply" }));
    await screen.findByText("flag{first-session}");

    // Another tab signed out; the next read is denied.
    mockApi.mockRejectedValue(new ApiError(403, { code: "permission_denied", message: "Forbidden" }));
    act(() => {
      focusManager.setFocused(false);
      focusManager.setFocused(true);
    });

    await waitFor(() => expect(screen.queryByText("flag{first-session}")).not.toBeInTheDocument());
    expect(await screen.findByText("Could not load submissions")).toBeInTheDocument();
    await waitFor(() => expect(screen.getByLabelText("Search")).toHaveValue(""));
    focusManager.setFocused(undefined);
  });

  it("shows an error when the search fails", async () => {
    mockApi.mockRejectedValue(new Error("boom"));
    renderRoute(<SubmissionsTab eventId="e1" />);

    expect(await screen.findByText("Could not load submissions")).toBeInTheDocument();
  });
});
