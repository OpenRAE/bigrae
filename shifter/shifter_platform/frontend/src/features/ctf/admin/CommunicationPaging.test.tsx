import { expect, it } from "vitest";
import { screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { renderRoute } from "@/test/utils";
import { mockApiServer } from "@/test/api";
import { MonitoringPage } from "./MonitoringPage";

const mockApi = mockApiServer();

it("loads and cancels a campaign after the first 25 records", async () => {
  mockApi.mockImplementation(async (path, { query }) => {
    if (path === "/ctf/events/e1/") return { workspace: "w1" };
    if (path.includes("/notifications/")) return { notifications: [] };
    if (path === "/ctf/communications/" && query?.offset !== undefined) {
      const offset = Number(query.offset);
      return { results: Array.from({ length: offset ? 1 : 25 }, (_, index) => ({
        id: `c${offset + index + 1}`, title: `Notice ${offset + index + 1}`, status: "draft",
      })), next_offset: offset ? null : 25 };
    }
    return {};
  });
  renderRoute(<MonitoringPage defaultTab="notifications" />, {
    path: "/ctf/admin/events/:eventId/monitoring", initialEntries: ["/ctf/admin/events/e1/monitoring"],
  });
  await screen.findByText("Notice 25 — draft");
  await userEvent.click(await screen.findByRole("button", { name: "Load more communications" }));
  const title = await screen.findByText("Notice 26 — draft");
  await userEvent.click(within(title.parentElement!).getByRole("button", { name: "Cancel unclaimed work" }));
  expect(mockApi).toHaveBeenCalledWith("/ctf/communications/c26/cancel/", expect.objectContaining({ method: "POST" }));
});
