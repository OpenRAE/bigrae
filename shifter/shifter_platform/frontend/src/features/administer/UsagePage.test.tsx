import { beforeEach, describe, expect, it } from "vitest";
import { screen, within } from "@testing-library/react";
import { axe } from "vitest-axe";

import { ApiError } from "@/api/errors";
import type { UsageReport, UsageTotals } from "@/api/types";
import { mockApiServer } from "@/test/api";
import { renderRoute, setupUser } from "@/test/utils";

import { UsagePage } from "./UsagePage";

const mockApi = mockApiServer();

const USAGE_PATH = "/administer/usage";
const PERIOD = `${USAGE_PATH}?from=2026-11-01&to=2026-11-30`;
const PRINCIPAL = "11111111-1111-4111-8111-111111111111";

function totals(overrides: Partial<UsageTotals> = {}): UsageTotals {
  return {
    owner_principal_uuid: PRINCIPAL,
    user_id: 7,
    compute_instance_seconds: 2 * 3600,
    compute_unknown_seconds: 0,
    storage_gb_seconds: 50 * 3600,
    storage_unknown_seconds: 0,
    ngfw_seconds: 5400,
    ...overrides,
  };
}

function report(results: UsageTotals[], overrides: Partial<UsageReport> = {}): UsageReport {
  return {
    start: "2026-11-01T00:00:00Z",
    end: "2026-12-01T00:00:00Z",
    cutoff: "2026-12-01T00:00:00Z",
    metering_started_at: "2026-10-15T00:00:00Z",
    count: results.length,
    next: null,
    previous: null,
    results,
    ...overrides,
  };
}

function renderUsage(initialEntry = USAGE_PATH) {
  return renderRoute(<UsagePage />, { path: USAGE_PATH, initialEntries: [initialEntry] });
}

beforeEach(() => {
  mockApi.mockReset();
});

describe("UsagePage", () => {
  it("asks for a period and sends no request until one is chosen", () => {
    renderUsage();

    expect(screen.getByText("Choose a period")).toBeInTheDocument();
    expect(mockApi).not.toHaveBeenCalled();
  });

  it("requests the inclusive UTC days as a half-open period", async () => {
    mockApi.mockResolvedValue(report([]));
    renderUsage(PERIOD);
    await screen.findByText("No usage in this period");

    expect(mockApi.mock.calls[0][0]).toBe("/administer/usage/");
    expect(mockApi.mock.calls[0][1].query).toEqual({ start: "2026-11-01T00:00:00.000Z", end: "2026-12-01T00:00:00.000Z" });
  });

  it("shows each user's totals in hours", async () => {
    mockApi.mockResolvedValue(report([totals()]));
    renderUsage(PERIOD);

    const table = await screen.findByRole("table");
    const row = within(table).getAllByRole("row")[1];
    expect(within(row).getByText(PRINCIPAL)).toBeInTheDocument();
    expect(within(row).getByRole("link", { name: "User 7" })).toHaveAttribute("href", "/administer/users/7");
    expect(within(row).getByText("2.00")).toBeInTheDocument();
    expect(within(row).getByText("50.00")).toBeInTheDocument();
    expect(within(row).getByText("1.50")).toBeInTheDocument();
  });

  it("reports unknown quantities instead of counting them as zero", async () => {
    mockApi.mockResolvedValue(report([totals({ storage_gb_seconds: 0, storage_unknown_seconds: 7200 })]));
    renderUsage(PERIOD);

    expect(await screen.findByText("+ 2.00 h with unknown GB")).toBeInTheDocument();
  });

  it("states when metering started", async () => {
    mockApi.mockResolvedValue(report([totals()]));
    renderUsage(PERIOD);

    expect(await screen.findByText(/Usage before .* was not recorded/)).toBeInTheDocument();
  });

  it("applies a chosen period through the page address", async () => {
    mockApi.mockResolvedValue(report([]));
    const user = setupUser();
    renderUsage();

    await user.type(screen.getByLabelText("From (UTC)"), "2026-11-01");
    await user.type(screen.getByLabelText("To (UTC)"), "2026-11-02");
    await user.click(screen.getByRole("button", { name: "Show usage" }));

    await screen.findByText("No usage in this period");
    expect(mockApi.mock.calls[0][1].query).toEqual({ start: "2026-11-01T00:00:00.000Z", end: "2026-11-03T00:00:00.000Z" });
  });

  it("explains a denied read", async () => {
    mockApi.mockRejectedValue(new ApiError(403, { code: "permission_denied", message: "Permission denied" }));
    renderUsage(PERIOD);

    expect(await screen.findByText("You do not have permission to view usage")).toBeInTheDocument();
  });

  it("explains an invalid period", async () => {
    mockApi.mockRejectedValue(new ApiError(400, { code: "invalid_period", message: "Invalid request" }));
    renderUsage(PERIOD);

    expect(await screen.findByText("That period is not valid")).toBeInTheDocument();
  });

  it("has no accessibility violations", async () => {
    mockApi.mockResolvedValue(report([totals()]));
    const { container } = renderUsage(PERIOD);
    await screen.findByRole("table");

    const results = await axe(container);
    expect(results.violations).toEqual([]);
  });
});
