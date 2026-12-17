import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { readMultipart, type MultipartFile } from "@/test/api";

import { api, apiDownload, formDataBody } from "./client";
import { ApiError } from "./errors";

const WORKSPACE = "11111111-1111-4111-8111-111111111111";
const PRINCIPAL = "22222222-2222-4222-8222-222222222222";
const VPN = { expectedMediaType: "application/x-openvpn-profile", maxBytes: 64 * 1024 };

/** Serve one response for every request and record each `Request` the client sends. */
function serve(response: () => Response) {
  const requests: Request[] = [];
  vi.stubGlobal("fetch", vi.fn(async (request: Request) => {
    requests.push(request);
    return response();
  }));
  return requests;
}

const json = (body: unknown, status = 200) => () => Response.json(body, { status });

beforeEach(() => {
  document.cookie = "csrftoken=tok123";
});

afterEach(() => {
  vi.unstubAllGlobals();
});

describe("api", () => {
  it("sends a schema path to the same origin with its path and query parameters", async () => {
    const requests = serve(json({ results: [], next: null }));

    await api.get("/api/v1/audit/", { params: { query: { action: "login_failed", page: 2, entity_id: undefined } } });

    const url = new URL(requests[0].url);
    expect(url.origin).toBe(globalThis.location.origin);
    expect(url.pathname).toBe("/api/v1/audit/");
    expect(Object.fromEntries(url.searchParams)).toEqual({ action: "login_failed", page: "2" });
    expect(requests[0].credentials).toBe("same-origin");
  });

  it("sends X-CSRFToken, X-Request-ID, and a JSON body on unsafe methods", async () => {
    const requests = serve(json({ uuid: WORKSPACE }));

    await api.post("/api/v1/workspaces/{workspace_uuid}/rename/", { params: { path: { workspace_uuid: WORKSPACE } }, body: { name: "Blue" } });

    const [request] = requests;
    expect(new URL(request.url).pathname).toBe(`/api/v1/workspaces/${WORKSPACE}/rename/`);
    expect(request.method).toBe("POST");
    expect(request.headers.get("X-CSRFToken")).toBe("tok123");
    expect(request.headers.get("X-Request-ID")).toBeTruthy();
    expect(request.headers.get("Content-Type")).toBe("application/json");
    await expect(request.json()).resolves.toEqual({ name: "Blue" });
  });

  it("does not send CSRF on GET", async () => {
    const requests = serve(json({}));

    await api.get("/api/v1/bootstrap/");

    expect(requests[0].headers.get("X-CSRFToken")).toBeNull();
    expect(requests[0].headers.get("X-Request-ID")).toBeTruthy();
  });

  it("still sends X-Request-ID when crypto.randomUUID is unavailable (insecure HTTP context)", async () => {
    const requests = serve(json({}));
    const original = crypto.randomUUID;
    Object.defineProperty(crypto, "randomUUID", { value: undefined, configurable: true });
    try {
      await api.get("/api/v1/bootstrap/");
      expect(requests[0].headers.get("X-Request-ID")).toBeTruthy();
    } finally {
      Object.defineProperty(crypto, "randomUUID", { value: original, configurable: true });
    }
  });

  it.each([".", ".."])("refuses a path parameter that is a dot segment: %s", async (segment) => {
    const requests = serve(json({}));

    await expect(
      api.post("/api/v1/workspaces/{workspace_uuid}/rename/", { params: { path: { workspace_uuid: segment } }, body: { name: "x" } }),
    ).rejects.toMatchObject({ status: 400, code: "invalid_path" });
    expect(requests).toHaveLength(0);
  });

  it.each([
    ["%2e%2e", "%252e%252e"],
    ["a/../b", "a%2F..%2Fb"],
    ["x\\..", "x%5C.."],
    ["x#", "x%23"],
  ])("encodes a path parameter so it stays one segment: %s", async (value, encoded) => {
    const requests = serve(json({}));

    await api.post("/api/v1/workspaces/{workspace_uuid}/rename/", { params: { path: { workspace_uuid: value } }, body: { name: "x" } });

    expect(new URL(requests[0].url).pathname).toBe(`/api/v1/workspaces/${encoded}/rename/`);
  });

  it("returns undefined on 204 No Content", async () => {
    serve(() => new Response(null, { status: 204 }));

    await expect(
      api.delete("/api/v1/workspaces/{workspace_uuid}/owners/{principal_uuid}/", { params: { path: { workspace_uuid: WORKSPACE, principal_uuid: PRINCIPAL } } }),
    ).resolves.toBeUndefined();
  });

  it("parses the shared error envelope into an ApiError", async () => {
    serve(json({ error: { code: "validation_error", message: "Invalid", details: { name: ["Required"] }, request_id: "r-1" } }, 400));

    const error = await api
      .post("/api/v1/workspaces/{workspace_uuid}/rename/", { params: { path: { workspace_uuid: WORKSPACE } }, body: { name: "" } })
      .catch((caught: unknown) => caught);

    expect(error).toBeInstanceOf(ApiError);
    expect(error).toMatchObject({ status: 400, code: "validation_error", requestId: "r-1" });
    expect((error as ApiError).fieldErrors()).toEqual({ name: ["Required"] });
  });

  it.each([
    ["an HTML page", () => new Response("<html><body>Bad Gateway</body></html>", { status: 502, headers: { "Content-Type": "text/html" } })],
    ["an empty body", () => new Response(null, { status: 502 })],
    ["JSON without the envelope", json({ detail: "upstream" }, 502)],
  ])("maps %s to an ApiError without exposing the body", async (_label, response) => {
    serve(response);

    const error = await api.get("/api/v1/bootstrap/").catch((caught: unknown) => caught);

    expect(error).toBeInstanceOf(ApiError);
    expect(error).toMatchObject({ status: 502, code: "error", message: "Request failed (502)" });
  });
});

describe("formDataBody", () => {
  it("sends a multipart body with the file and drops absent fields", async () => {
    const requests = serve(json({ id: "f1" }, 201));
    const file = new File(["flag{x}"], "notes.txt", { type: "text/plain" });

    await api.post("/api/v2/ctf/challenges/{challenge_id}/files/", {
      params: { path: { challenge_id: WORKSPACE } },
      body: { file, display_name: undefined },
      bodySerializer: formDataBody,
    });

    const [request] = requests;
    expect(new URL(request.url).pathname).toBe(`/api/v2/ctf/challenges/${WORKSPACE}/files/`);
    expect(request.headers.get("Content-Type")).toMatch(/^multipart\/form-data; boundary=/);
    expect(request.headers.get("X-CSRFToken")).toBe("tok123");
    const form = await readMultipart(request);
    expect([...form.keys()]).toEqual(["file"]);
    const sent = form.get("file") as MultipartFile;
    expect(sent.name).toBe("notes.txt");
    expect(sent.type).toBe("text/plain");
    await expect(sent.text()).resolves.toBe("flag{x}");
  });

  it("keeps the file name and converts scalar fields to text", () => {
    const file = new File(["data"], "pack.tar", { type: "application/x-tar" });

    const form = formDataBody({ name: "pack", archive: file, order: 2, expected_digest: null });

    expect([...form.keys()]).toEqual(["name", "archive", "order"]);
    expect((form.get("archive") as File).name).toBe("pack.tar");
    expect(form.get("order")).toBe("2");
  });
});

describe("apiDownload", () => {
  const download = () => apiDownload("post", "/api/v1/ctf/range/vpn-profile/", VPN);

  it("preserves unsafe-request protections and returns only a bounded OpenVPN blob", async () => {
    const profile = new TextEncoder().encode("client\nremote vpn.example.test 1194 udp\n");
    const requests = serve(() => new Response(profile, { status: 200, headers: { "Content-Type": "application/x-openvpn-profile" } }));

    const blob = await download();

    expect(blob.type).toBe("application/x-openvpn-profile");
    expect(blob.size).toBe(profile.byteLength);
    expect(requests[0].method).toBe("POST");
    expect(requests[0].headers.get("X-CSRFToken")).toBe("tok123");
    expect(requests[0].credentials).toBe("same-origin");
  });

  it("keeps asynchronous profile preparation separate from a binary download", async () => {
    serve(json({ error: { code: "vpn_preparing", message: "Preparing your VPN profile." } }, 202));

    await expect(download()).rejects.toMatchObject({ status: 202, code: "vpn_preparing" });
  });

  it("parses JSON error envelopes instead of treating them as profile bytes", async () => {
    serve(json({ error: { code: "vpn_not_ready", message: "VPN profile is not ready." } }, 409));

    await expect(download()).rejects.toMatchObject({ status: 409, code: "vpn_not_ready" });
  });

  it("rejects unexpected media types before exposing response bytes", async () => {
    serve(() => new Response("not a profile", { status: 200, headers: { "Content-Type": "text/html" } }));

    await expect(download()).rejects.toMatchObject({ code: "unexpected_response" });
  });

  it("rejects an oversized declared content length before reading bytes", async () => {
    const response = new Response("12345", {
      status: 200,
      headers: { "Content-Type": "application/x-openvpn-profile", "Content-Length": "5" },
    });
    const arrayBuffer = vi.spyOn(response, "arrayBuffer");
    serve(() => response);

    await expect(apiDownload("post", "/api/v1/ctf/range/vpn-profile/", { ...VPN, maxBytes: 4 }))
      .rejects.toMatchObject({ code: "unexpected_response", message: "The download exceeded the allowed size." });
    expect(arrayBuffer).not.toHaveBeenCalled();
  });

  it("rejects oversized response bytes when content length is absent", async () => {
    serve(() => new Response(new Uint8Array(5), { status: 200, headers: { "Content-Type": "application/x-openvpn-profile" } }));

    await expect(apiDownload("post", "/api/v1/ctf/range/vpn-profile/", { ...VPN, maxBytes: 4 }))
      .rejects.toMatchObject({ code: "unexpected_response", message: "The download exceeded the allowed size." });
  });
});
