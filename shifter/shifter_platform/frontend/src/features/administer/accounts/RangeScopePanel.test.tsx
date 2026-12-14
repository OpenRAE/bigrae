import { screen, waitFor } from "@testing-library/react";
import { expect, it } from "vitest";
import { renderRoute, setupUser } from "@/test/utils";
import { RangeScopePanel } from "./RangeScopePanel";
import { mockApiServer } from "@/test/api";

const mockApi = mockApiServer();

it("confirms a range move using its correlation and a public destination UUID", async () => {
  const request = "11111111-1111-1111-1111-111111111111";
  const destination = "22222222-2222-2222-2222-222222222222";
  mockApi.mockImplementation(path => Promise.resolve(path.endsWith("range-scoping/") ? { count: 1, next: null, results: [{ request_id: request, owner_id: null, status: "ready", scenario_id: "synthetic", is_reassignable: true }] } : { changed: true }));
  const user = setupUser();
  renderRoute(<RangeScopePanel workspaceUuid="source" />);
  expect(await screen.findByText(/Principal owner/)).toBeInTheDocument();
  await user.click(await screen.findByRole("button", { name: "Move synthetic" }));
  await user.type(screen.getByLabelText("Destination workspace UUID"), destination);
  expect(mockApi).not.toHaveBeenCalledWith(`/cms/ranges/${request}/scope/`, expect.objectContaining({ method: "POST" }));
  await user.click(screen.getByRole("button", { name: "Confirm range move" }));
  await waitFor(() => expect(mockApi).toHaveBeenCalledWith(`/cms/ranges/${request}/scope/`, expect.objectContaining({ method: "POST", body: { target_workspace_uuid: destination } })));
});
