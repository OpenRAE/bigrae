/**
 * Fetch-boundary test double for the SPA API client. Tests drive the real
 * client (`@/api/client`): it builds a real `Request`, and this double answers
 * it from a `vi.fn` handler that receives the request as the server sees it.
 *
 *   const mockApi = mockApiServer();
 *   mockApi.mockResolvedValue({ id: "t1" });
 *   expect(mockApi).toHaveBeenCalledWith("/ctf/team/", { method: "POST", body: { name: "Blue" } });
 *
 * The handler receives the path relative to `/api/v1` (another major keeps its
 * full `/api/v2/...` path) and `{ method, query?, body? }`. A resolved value is
 * the JSON response (`undefined` is 204; a `Response` is sent as is). A rejected
 * `ApiError` becomes the shared error envelope with its status. Any other
 * rejection is a network failure.
 */
import { beforeEach, vi } from "vitest";

import { ApiError } from "@/api/errors";

export interface ApiCall {
  method: string;
  query?: Record<string, string>;
  body?: unknown;
}

export type ApiHandler = (path: string, call: ApiCall) => unknown;

const API_V1 = "/api/v1";

async function readBody(request: Request): Promise<unknown> {
  if (request.headers.get("Content-Type")?.startsWith("multipart/form-data")) {
    return request.formData();
  }
  const text = await request.text();
  return text ? JSON.parse(text) : undefined;
}

async function describeRequest(request: Request): Promise<[string, ApiCall]> {
  const url = new URL(request.url);
  const path = url.pathname.startsWith(`${API_V1}/`) ? url.pathname.slice(API_V1.length) : url.pathname;
  const call: ApiCall = { method: request.method };
  if (url.searchParams.size) call.query = Object.fromEntries(url.searchParams);
  const body = await readBody(request);
  if (body !== undefined) call.body = body;
  return [path, call];
}

function respond(value: unknown): Response {
  if (value instanceof Response) return value;
  if (value === undefined) return new Response(null, { status: 204 });
  return Response.json(value);
}

function errorResponse(error: ApiError): Response {
  const envelope = { code: error.code, message: error.message, details: error.details, request_id: error.requestId };
  return Response.json({ error: envelope }, { status: error.status });
}

/** Answer every API request in this test file from the returned handler. */
export function mockApiServer() {
  const handler = vi.fn<ApiHandler>();
  beforeEach(() => {
    vi.stubGlobal("fetch", async (request: Request) => {
      const [path, call] = await describeRequest(request);
      try {
        return respond(await handler(path, call));
      } catch (error) {
        if (error instanceof ApiError) return errorResponse(error);
        throw error;
      }
    });
  });
  return handler;
}
