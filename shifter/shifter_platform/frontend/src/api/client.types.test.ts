/**
 * Compile-time contract checks for the schema-bound client (#2875).
 * `npm run typecheck` fails when a call that is not in the schema compiles.
 * The calls are never sent: `rejectedCalls` is only type-checked.
 */
import { expect, it } from "vitest";

import { api, apiDownload } from "./client";

const ID = "11111111-1111-4111-8111-111111111111";

export function rejectedCalls() {
  // @ts-expect-error The path is not in the schema.
  void api.get("/api/v1/not-a-route/");
  // @ts-expect-error The schema has no GET for this path.
  void api.get("/api/v1/workspaces/{workspace_uuid}/rename/", { params: { path: { workspace_uuid: ID } } });
  // @ts-expect-error A required path parameter is missing.
  void api.post("/api/v1/workspaces/{workspace_uuid}/rename/", { body: { name: "x" } });
  // @ts-expect-error A required request body is missing.
  void api.post("/api/v1/workspaces/{workspace_uuid}/rename/", { params: { path: { workspace_uuid: ID } } });
  // @ts-expect-error The request body has a field the schema does not declare.
  void api.post("/api/v1/workspaces/{workspace_uuid}/rename/", { params: { path: { workspace_uuid: ID } }, body: { name: "x", nope: 1 } });
  // @ts-expect-error The request body field has the wrong type.
  void api.post("/api/v1/workspaces/{workspace_uuid}/rename/", { params: { path: { workspace_uuid: ID } }, body: { name: 1 } });
  // @ts-expect-error The operation has no request body.
  void api.post("/api/v1/workspaces/{workspace_uuid}/archive/", { params: { path: { workspace_uuid: ID } }, body: { name: "x" } });
  // @ts-expect-error The query parameter is not in the schema.
  void api.get("/api/v1/audit/", { params: { query: { nope: "x" } } });
  // @ts-expect-error A caller cannot redirect the transport.
  void api.get("/api/v1/bootstrap/", { baseUrl: "https://example.test" });
  // @ts-expect-error A binary upload field takes a file, not a string.
  void api.post("/api/v2/ctf/challenges/{challenge_id}/files/", { params: { path: { challenge_id: ID } }, body: { file: "flag.txt" } });
  // @ts-expect-error The download path is not in the schema.
  void apiDownload("post", "/api/v1/not-a-download/", { expectedMediaType: "application/octet-stream", maxBytes: 1 });
}

export async function inferredResults() {
  // The success type comes from the schema; no caller supplies it.
  const bootstrap = await api.get("/api/v1/bootstrap/");
  const removed: undefined = await api.delete("/api/v1/workspaces/{workspace_uuid}/owners/{principal_uuid}/", {
    params: { path: { workspace_uuid: ID, principal_uuid: ID } },
  });
  return { bootstrap, removed };
}

it("keeps the compile-time contract checks out of the runtime", () => {
  expect(typeof rejectedCalls).toBe("function");
});
