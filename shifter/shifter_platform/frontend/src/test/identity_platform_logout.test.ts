/**
 * @vitest-environment jsdom
 * @vitest-environment-options {"url": "https://portal.example.com/identity/logout/"}
 */
// Tests for the Identity Platform logout module.
//
// identity_platform_logout.js is a browser ES module: it imports the Firebase
// modular SDK from the gstatic CDN (mapped to local mocks via Vitest
// resolve.alias) and, on load, signs the user out and navigates to a
// validated same-origin path. jsdom's location.assign is a non-configurable
// no-op that logs an unimplemented-navigation notice, so the redirect target is
// asserted through the exported sameOriginPath guard rather than the sink.

const CONFIG = {
  apiKey: "test-api-key",
  authDomain: "test.firebaseapp.com",
  projectId: "test-project",
  redirectUrl: "/dashboard/",
};

function flush(): Promise<void> {
  return new Promise((resolve) => setTimeout(resolve, 0));
}

async function loadModule({ withConfig = true, config = CONFIG } = {}) {
  vi.resetModules();
  document.body.innerHTML = "";
  if (withConfig) {
    const script = document.createElement("script");
    script.id = "identity-platform-logout-config";
    script.type = "application/json";
    script.textContent = JSON.stringify(config);
    document.body.appendChild(script);
  }
  // @ts-expect-error -- untyped Vitest mock module
  const fbAuth = await import("./__mocks__/firebase-auth.js");
  // @ts-expect-error -- untyped Vitest mock module
  const fbApp = await import("./__mocks__/firebase-app.js");
  // @ts-expect-error -- untyped static JS module
  const mod = await import("../../../static/js/identity_platform_logout.js");
  return { fbAuth, fbApp, mod };
}

beforeEach(() => {
  // Suppress jsdom's unimplemented-navigation notice from location.assign.
  vi.spyOn(console, "error").mockImplementation(() => {});
});

afterEach(() => {
  vi.restoreAllMocks();
});

describe("sameOriginPath", () => {
  let sameOriginPath: (value: unknown) => string | null;

  beforeEach(async () => {
    ({
      mod: { sameOriginPath },
    } = await loadModule({ withConfig: false }));
  });

  it.each([["/dashboard/"], ["/ctf/events/42?tab=scores#top"], ["/"]])(
    "accepts same-origin path %s",
    (input) => {
      expect(sameOriginPath(input)).toBe(input);
    },
  );

  it.each([
    ["//evil.example/path"], // protocol-relative
    ["https://evil.example/"], // absolute URL
    ["javascript:alert(1)"], // script scheme
    ["/\\evil.example"], // backslash escape
    ["dashboard"], // missing leading slash
    [""], // empty
    [null],
    [undefined],
    [42],
  ])("rejects unsafe redirect %p", (input) => {
    expect(sameOriginPath(input)).toBeNull();
  });
});

describe("module bootstrap", () => {
  it("signs the user out when config is present", async () => {
    const { fbAuth, fbApp } = await loadModule({ withConfig: true });
    await flush();
    expect(fbApp.initializeApp).toHaveBeenCalledWith(
      expect.objectContaining({ apiKey: "test-api-key", projectId: "test-project" }),
    );
    expect(fbAuth.signOut).toHaveBeenCalledTimes(1);
  });

  it("does not sign out when the config element is absent", async () => {
    const { fbAuth } = await loadModule({ withConfig: false });
    expect(fbAuth.signOut).not.toHaveBeenCalled();
  });
});

describe("runLogout", () => {
  it("logs and continues when sign-out fails", async () => {
    const { fbAuth, mod } = await loadModule({ withConfig: false });
    fbAuth.signOut.mockRejectedValueOnce(new Error("network down"));
    await mod.runLogout({ apiKey: "k", redirectUrl: "/x/" });
    expect(console.error).toHaveBeenCalledWith("Identity Platform logout failed", expect.any(Error));
  });
});
