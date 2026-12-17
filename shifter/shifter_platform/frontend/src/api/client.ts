/**
 * Single typed API client for the SPA. It is an `openapi-fetch` client over the
 * generated `openapi-typescript` schemas, so each call names a literal schema
 * path and the schema gives its method, parameters, request body, and response
 * type. Every ADR-029 API-client convention lives here, not in components:
 *  - schema paths under `/api/v1/` (or a `/api/v2/` operation), single origin, `credentials: same-origin`
 *  - session cookie is the browser credential; no bearer token is sent
 *  - `X-CSRFToken` header on unsafe methods (from the csrftoken cookie)
 *  - `X-Request-ID` propagation for client/server log correlation
 *  - parse the shared error envelope into a typed `ApiError`
 * Retry/polling policy is owned by the TanStack Query client, not here.
 *
 *   api.get("/api/v1/ctf/challenges/{challenge_id}/", { params: { path: { challenge_id } }, signal })
 */
import createClient, {
  defaultPathSerializer,
  type ClientPathsWithMethod,
  type FetchResponse,
  type MaybeOptionalInit,
  type Middleware,
} from "openapi-fetch";

import { getCsrfToken } from "./csrf";
import { ApiError, type ApiErrorEnvelope } from "./errors";
import type { paths as V1Paths } from "./schema";
import type { paths as V2Paths } from "./schema-v2";

/** Every operation the SPA can call. v2 holds only operations whose v1 contract changed (ADR-040). */
export type ApiPaths = V1Paths & V2Paths;

const UNSAFE_METHODS = new Set(["POST", "PUT", "PATCH", "DELETE"]);

function newRequestId(): string {
  // crypto.randomUUID exists only in secure contexts (HTTPS / localhost). Over
  // plain HTTP (a LAN/dev origin) it is undefined, so fall back to
  // getRandomValues, which is available in insecure contexts and is a CSPRNG
  // (not the Math.random PRNG SonarCloud S2245 flags).
  if (typeof crypto.randomUUID === "function") {
    return crypto.randomUUID();
  }
  const bytes = new Uint8Array(16);
  crypto.getRandomValues(bytes);
  return `req-${Array.from(bytes, (byte) => byte.toString(16).padStart(2, "0")).join("")}`;
}

// Path parameters are percent-encoded, but a parameter of `.` or `..` stays a
// dot segment that the URL parser resolves, and the `Request` constructor
// removes it before any middleware sees the URL. Refuse a serialized path with
// a dot segment (plain or percent-encoded), a backslash, or a fragment, so a
// parameter cannot send a request to another endpoint (client-side path
// traversal).
const UNSAFE_API_PATH = /(?:^|\/)(?:\.|%2e){1,2}(?:[/?]|$)|[\\#]/i;

function safePathSerializer(pathname: string, pathParams: Record<string, unknown>): string {
  const path = defaultPathSerializer(pathname, pathParams);
  if (UNSAFE_API_PATH.test(path)) {
    throw new ApiError(400, { code: "invalid_path", message: "The request path is not valid." });
  }
  return path;
}

const requestHeaders: Middleware = {
  onRequest({ request }) {
    request.headers.set("X-Request-ID", newRequestId());
    if (UNSAFE_METHODS.has(request.method)) {
      request.headers.set("X-CSRFToken", getCsrfToken());
    }
  },
};

const client = createClient<ApiPaths>({
  baseUrl: globalThis.location.origin,
  credentials: "same-origin",
  pathSerializer: safePathSerializer,
  // Resolve `fetch` per request, not once at import, so a replaced global
  // (a polyfill or a test double) is the one that sends the request.
  fetch: (request) => globalThis.fetch(request),
});
client.use(requestHeaders);

type Method = "get" | "post" | "put" | "patch" | "delete";
type Path<M extends Method> = ClientPathsWithMethod<typeof client, M>;
type Init<M extends Method, P extends Path<M>> = MaybeOptionalInit<ApiPaths[P], M>;

/** The options a caller may set. Transport options (base URL, fetch, headers, credentials) stay in this module. */
type CallOptions<M extends Method, P extends Path<M>> = Pick<
  NonNullable<Init<M, P>>,
  Extract<keyof NonNullable<Init<M, P>>, "params" | "body" | "signal" | "bodySerializer">
>;

// A fixed (not inferred) options type keeps TypeScript's excess-property
// check, so an unknown body field or query parameter fails the type check.
type CallArgs<M extends Method, P extends Path<M>> =
  undefined extends Init<M, P> ? [options?: CallOptions<M, P>] : [options: CallOptions<M, P>];

type SuccessData<R> = R extends { data: infer D; error?: never } ? D : never;
type Operation<M extends Method, P extends Path<M>> = ApiPaths[P][M] & Record<string | number, unknown>;
type ResponseData<M extends Method, P extends Path<M>> = SuccessData<
  FetchResponse<Operation<M, P>, object, `${string}/${string}`>
>;

// `data` is set when `response.ok`; the caller reads it only then.
type RawResult<D> = { data: D; error?: unknown; response: Response };
// The public methods below check every call against the schema; this
// implementation signature only forwards the checked options and names the
// response type that the schema gives the checked call.
const send = client.request as unknown as <D = unknown>(
  method: Method,
  path: string,
  init?: object & { parseAs?: "json" | "stream" },
) => Promise<RawResult<D>>;

function shapeCheckedEnvelope(payload: unknown): ApiErrorEnvelope | undefined {
  const error = (payload as { error?: unknown } | null | undefined)?.error;
  if (typeof error !== "object" || error === null) return undefined;
  const { code, message } = error as Record<string, unknown>;
  return typeof code === "string" && typeof message === "string" ? (error as ApiErrorEnvelope) : undefined;
}

/**
 * Convert an error response into a typed `ApiError`. A body without the shared
 * envelope (empty, a proxy or HTML error page, or malformed JSON) gets a fixed
 * message, so the body text never reaches an error message.
 */
function errorFromPayload(status: number, payload: unknown): ApiError {
  return new ApiError(status, shapeCheckedEnvelope(payload) ?? { code: "error", message: `Request failed (${status})` });
}

function method<M extends Method>(name: M) {
  return async <P extends Path<M>>(path: P, ...args: CallArgs<M, P>): Promise<ResponseData<M, P>> => {
    const { data, error, response } = await send<ResponseData<M, P>>(name, path, args[0]);
    if (!response.ok) {
      throw errorFromPayload(response.status, error);
    }
    return data;
  };
}

/** Schema-checked API calls. Each resolves to the response data or rejects with `ApiError`. */
export const api = {
  get: method("get"),
  post: method("post"),
  put: method("put"),
  patch: method("patch"),
  delete: method("delete"),
};

/** Serialize a multipart request body. Pass it as `bodySerializer` for a `multipart/form-data` operation. */
export function formDataBody(body: object): FormData {
  const form = new FormData();
  for (const [name, value] of Object.entries(body)) {
    if (value !== undefined && value !== null) {
      form.append(name, value instanceof Blob ? value : String(value));
    }
  }
  return form;
}

export interface DownloadOptions {
  expectedMediaType: string;
  maxBytes: number;
}

function parseErrorPayload(text: string): unknown {
  try {
    return text ? JSON.parse(text) : undefined;
  } catch {
    return undefined;
  }
}

/** Fetch a bounded binary response while retaining the canonical JSON error path. */
export async function apiDownload<M extends Method, P extends Path<M>>(
  methodName: M,
  path: P,
  download: DownloadOptions,
  ...args: CallArgs<M, P>
): Promise<Blob> {
  const { error, response } = await send(methodName, path, { ...args[0], parseAs: "stream" });
  if (!response.ok) {
    throw errorFromPayload(response.status, error);
  }
  if (response.status === 202) {
    throw errorFromPayload(response.status, parseErrorPayload(await response.text()));
  }
  const mediaType = response.headers.get("Content-Type")?.split(";", 1)[0]?.trim().toLowerCase() ?? "";
  if (mediaType !== download.expectedMediaType.toLowerCase()) {
    throw new ApiError(502, { code: "unexpected_response", message: "The server returned an invalid download." });
  }

  const contentLength = Number(response.headers.get("Content-Length"));
  if (Number.isFinite(contentLength) && contentLength > download.maxBytes) {
    throw new ApiError(502, { code: "unexpected_response", message: "The download exceeded the allowed size." });
  }
  const bytes = await response.arrayBuffer();
  if (bytes.byteLength > download.maxBytes) {
    throw new ApiError(502, { code: "unexpected_response", message: "The download exceeded the allowed size." });
  }
  return new Blob([bytes], { type: download.expectedMediaType });
}
