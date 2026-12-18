/**
 * TanStack Query hook for the Administer usage report (#325). The
 * `/api/v1/administer/usage/` endpoint authorizes `installation.read_usage` on
 * every request and returns per-user totals in quantity-seconds. Types come
 * from the generated OpenAPI contract.
 */
import { useQuery } from "@tanstack/react-query";

import { api } from "./client";

/** A half-open UTC period `[start, end)` as ISO 8601 strings, plus the page. */
export interface UsagePeriod {
  start: string;
  end: string;
  page?: number;
}

export const usageKeys = {
  all: ["usage"] as const,
  report: (period: UsagePeriod) => ["usage", "report", period] as const,
};

export function useUsageReport(period: UsagePeriod | undefined) {
  // The query stays disabled until a period is chosen, so the empty value is never sent.
  const selected = period ?? { start: "", end: "" };
  return useQuery({
    queryKey: usageKeys.report(selected),
    enabled: period !== undefined,
    queryFn: ({ signal }) =>
      api.get("/api/v1/administer/usage/", {
        signal,
        params: { query: { start: selected.start, end: selected.end, page: selected.page } },
      }),
  });
}
