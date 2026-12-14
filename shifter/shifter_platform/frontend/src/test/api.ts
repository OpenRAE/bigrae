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
import { File } from "node:buffer";

import { beforeEach, vi } from "vitest";

import { ApiError } from "@/api/errors";

export interface ApiCall {
  method: string;
  query?: Record<string, string>;
  body?: unknown;
}

export type ApiHandler = (path: string, call: ApiCall) => unknown;

const API_V1 = "/api/v1";

function indexOf(bytes: Uint8Array, search: Uint8Array, from: number): number {
  for (let at = from; at <= bytes.length - search.length; at++) {
    if (search.every((byte, offset) => bytes[at + offset] === byte)) return at;
  }
  return -1;
}

/** A file part of a multipart body. */
export type MultipartFile = File;

/** The fields of a multipart body, by name. The client sends each name once. */
export type MultipartBody = Map<string, string | MultipartFile>;

/**
 * Read a `multipart/form-data` request body as the server sees it.
 *
 * Node's own `Request.formData()` cannot run in the jsdom environment on
 * Node 24: its parser builds each part with the global `File`, which jsdom
 * replaces, and then rejects that `File` against the class it loaded first.
 * jsdom's `File` also cannot return its bytes. This reader decodes the parts
 * the client serializes (RFC 7578) and builds each file with Node's `File`.
 */
export async function readMultipart(request: Request): Promise<MultipartBody> {
  const boundary = /boundary=(?:"([^"]+)"|([^;]+))/.exec(request.headers.get("Content-Type") ?? "");
  if (!boundary) throw new Error("multipart request has no boundary");
  const encoder = new TextEncoder();
  const delimiter = encoder.encode(`\r\n--${boundary[1] ?? boundary[2]}`);
  const separator = encoder.encode("\r\n\r\n");
  const decoder = new TextDecoder();
  // Prefix CRLF so the first delimiter matches like every later one.
  const bytes = new Uint8Array([...encoder.encode("\r\n"), ...new Uint8Array(await request.arrayBuffer())]);
  const form: MultipartBody = new Map();
  let start = indexOf(bytes, delimiter, 0);
  while (start !== -1) {
    const partStart = start + delimiter.length + 2;
    if (decoder.decode(bytes.subarray(start + delimiter.length, partStart)) === "--") break;
    const end = indexOf(bytes, delimiter, partStart);
    if (end === -1) throw new Error("multipart body has no closing delimiter");
    const split = indexOf(bytes, separator, partStart);
    const headers = decoder.decode(bytes.subarray(partStart, split));
    const content = bytes.slice(split + separator.length, end);
    const name = /name="([^"]*)"/.exec(headers)?.[1];
    if (name === undefined) throw new Error("multipart part has no name");
    const filename = /filename="([^"]*)"/.exec(headers)?.[1];
    const type = /^content-type:\s*(.+)$/im.exec(headers)?.[1].trim() ?? "";
    if (form.has(name)) throw new Error(`multipart field ${name} repeats`);
    form.set(name, filename === undefined ? decoder.decode(content) : new File([content], filename, { type }));
    start = end;
  }
  return form;
}

async function readBody(request: Request): Promise<unknown> {
  if (request.headers.get("Content-Type")?.startsWith("multipart/form-data")) {
    return readMultipart(request);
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
