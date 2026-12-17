/**
 * @vitest-environment jsdom
 * @vitest-environment-options {"url": "https://portal.example.com/identity/login/"}
 */
// Tests for the Identity Platform corporate sign-in / registration module.
//
// identity_platform_auth.js is a browser ES module: it imports the Firebase
// modular SDK from the gstatic CDN (mapped to local mocks via Vitest
// resolve.alias) and, on load, wires the native email+password form and the
// TOTP MFA flows. Each test rebuilds the DOM and config, imports the module
// fresh, and drives a flow through the mocked Firebase SDK, asserting the
// resulting DOM/section/banner state.

// The anonymous config deliberately carries no allowlist policy (issue #1920):
// email admission is enforced server-side and by the provider beforeCreate hook,
// so the browser module must operate without allowedEmailDomain/allowedEmails.
const CONFIG = {
  apiKey: "test-api-key",
  authDomain: "test.firebaseapp.com",
  projectId: "test-project",
  sessionExchangeUrl: "/identity/session/",
  dashboardUrl: "/dashboard/",
  verificationContinueUrl: "https://portal.example.com/identity/login/",
  issuer: "Shifter",
  totpDisplayName: "Shifter TOTP",
};

const DOM = `
    <div id="auth-banner" class="banner"></div>
    <section id="identity-auth-section" class="section">
        <h2 id="identity-auth-title"></h2>
        <form id="identity-auth-form">
            <input id="identity-email" type="email">
            <input id="identity-password" type="password">
            <button id="identity-auth-submit" type="submit" disabled></button>
        </form>
    </section>
    <section id="identity-verify-email-section" class="section">
        <p id="identity-verify-email-copy"></p>
        <button id="identity-back-to-login" type="button"></button>
    </section>
    <section id="identity-totp-enrollment-section" class="section">
        <div id="identity-totp-qr-url"></div>
        <div id="identity-totp-secret"></div>
        <input id="identity-totp-enrollment-code" type="text">
        <button id="identity-totp-enrollment-submit" type="button"></button>
    </section>
    <section id="identity-totp-signin-section" class="section">
        <input id="identity-totp-signin-code" type="text">
        <button id="identity-totp-signin-submit" type="button"></button>
    </section>
`;

// @ts-expect-error -- untyped Vitest mock module
type FbAuthMock = typeof import("./__mocks__/firebase-auth.js");
// @ts-expect-error -- untyped Vitest mock module
type FbAppMock = typeof import("./__mocks__/firebase-app.js");

function flush(): Promise<void> {
  return new Promise((resolve) => setTimeout(resolve, 0));
}

function el<T extends HTMLElement = HTMLElement>(id: string): T {
  return document.getElementById(id) as T;
}

function bannerText(): string {
  return el("auth-banner").textContent ?? "";
}

function visibleSections(): string[] {
  return Array.from(document.querySelectorAll(".section.visible")).map((s) => s.id);
}

function makeUser(overrides: Record<string, unknown> = {}) {
  return {
    email: "worker@corp.example",
    emailVerified: true,
    getIdToken: vi.fn(async () => "id-token"),
    ...overrides,
  };
}

// Build the DOM + config script, import the module fresh, and let its
// top-level async bootstrap (setPersistence -> listener wiring) settle.
async function bootstrap(
  configOverrides: Record<string, unknown> = {},
  { withConfig = true }: { withConfig?: boolean } = {},
): Promise<{ fbAuth: FbAuthMock; fbApp: FbAppMock }> {
  vi.resetModules();
  document.body.innerHTML = DOM;
  if (withConfig) {
    const script = document.createElement("script");
    script.id = "identity-platform-config";
    script.type = "application/json";
    script.textContent = JSON.stringify({ ...CONFIG, ...configOverrides });
    document.body.appendChild(script);
  }
  // @ts-expect-error -- untyped Vitest mock module
  const fbAuth = await import("./__mocks__/firebase-auth.js");
  // @ts-expect-error -- untyped Vitest mock module
  const fbApp = await import("./__mocks__/firebase-app.js");
  // @ts-expect-error -- untyped static JS module
  await import("../../../static/js/identity_platform_auth.js");
  await flush();
  return { fbAuth, fbApp };
}

function submitLogin(email: string, password: string): Promise<void> {
  el<HTMLInputElement>("identity-email").value = email;
  el<HTMLInputElement>("identity-password").value = password;
  el("identity-auth-form").dispatchEvent(new Event("submit", { bubbles: true, cancelable: true }));
  return flush();
}

let fetchMock: ReturnType<typeof vi.fn>;

beforeEach(() => {
  document.cookie = "csrftoken=test-csrf";
  // jsdom's location.assign is a non-configurable no-op that logs an
  // unimplemented-navigation notice rather than navigating; suppress that
  // console noise and assert the redirect via the session-exchange fetch.
  vi.spyOn(console, "error").mockImplementation(() => {});
  fetchMock = vi.fn();
  vi.stubGlobal("fetch", fetchMock);
});

afterEach(() => {
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

describe("bootstrap", () => {
  it("initializes Firebase, sets in-memory persistence, and shows the sign-in form", async () => {
    const { fbApp, fbAuth } = await bootstrap();
    expect(fbApp.initializeApp).toHaveBeenCalledWith(
      expect.objectContaining({ apiKey: "test-api-key", projectId: "test-project" }),
    );
    expect(fbAuth.setPersistence).toHaveBeenCalledTimes(1);
    // No provider session survives a reload to start a later portal session (#2617).
    expect(fbAuth.setPersistence).toHaveBeenCalledWith(expect.anything(), fbAuth.inMemoryPersistence);
    // The template renders the submit button disabled until the handler is attached.
    expect(el<HTMLButtonElement>("identity-auth-submit").disabled).toBe(false);
    expect(fbAuth.onAuthStateChanged).toHaveBeenCalledTimes(1);
    expect(visibleSections()).toEqual(["identity-auth-section"]);
    expect(el("identity-auth-title").textContent).toBe("Sign in");
  });

  it("reuses an already-initialized Firebase app", async () => {
    vi.resetModules();
    document.body.innerHTML = DOM;
    const script = document.createElement("script");
    script.id = "identity-platform-config";
    script.type = "application/json";
    script.textContent = JSON.stringify(CONFIG);
    document.body.appendChild(script);
    // @ts-expect-error -- untyped Vitest mock module
    const fbApp = await import("./__mocks__/firebase-app.js");
    fbApp.getApps.mockReturnValueOnce([{ name: "[DEFAULT]" }]);
    // @ts-expect-error -- untyped Vitest mock module
    await import("./__mocks__/firebase-auth.js");
    // @ts-expect-error -- untyped static JS module
    await import("../../../static/js/identity_platform_auth.js");
    await flush();
    expect(fbApp.getApp).toHaveBeenCalledTimes(1);
    expect(fbApp.initializeApp).not.toHaveBeenCalled();
  });

  it("does nothing without the config script element", async () => {
    const { fbAuth } = await bootstrap({}, { withConfig: false });
    expect(fbAuth.getAuth).not.toHaveBeenCalled();
  });
});

describe("credential submission", () => {
  it("submits any email to the provider without a browser-side allowlist filter", async () => {
    // The browser no longer knows the approved domain; admission is enforced
    // server-side and by the provider beforeCreate hook (issue #1920). An
    // off-domain email is passed straight to the provider, and no policy copy
    // (which would disclose the domain) is shown.
    const { fbAuth } = await bootstrap();
    await submitLogin("intruder@evil.example", "hunter2");
    expect(fbAuth.signInWithEmailAndPassword).toHaveBeenCalledWith(
      expect.anything(),
      "intruder@evil.example",
      "hunter2",
    );
    expect(bannerText()).not.toMatch(/approved/i);
    expect(bannerText()).not.toMatch(/domain/i);
  });

  it("requires both email and password", async () => {
    await bootstrap();
    await submitLogin("", "");
    expect(bannerText()).toMatch(/Email and password are required/);
  });

  it("signs in a corporate user", async () => {
    const { fbAuth } = await bootstrap();
    await submitLogin("worker@corp.example", "s3cret");
    expect(fbAuth.signInWithEmailAndPassword).toHaveBeenCalledWith(
      expect.anything(),
      "worker@corp.example",
      "s3cret",
    );
  });

  it("maps a known credential error to friendly copy", async () => {
    const { fbAuth } = await bootstrap();
    fbAuth.signInWithEmailAndPassword.mockRejectedValueOnce({ code: "auth/invalid-credential" });
    await submitLogin("worker@corp.example", "wrong");
    expect(bannerText()).toBe("Incorrect email or password.");
  });

  it("never surfaces a raw provider message for unmapped errors", async () => {
    // Raw provider/exception text can leak implementation detail; the module
    // must show fixed generic copy instead (issue #1920).
    const { fbAuth } = await bootstrap();
    fbAuth.signInWithEmailAndPassword.mockRejectedValueOnce({
      message: "Identity Platform internal failure at project test-project",
    });
    await submitLogin("worker@corp.example", "pw");
    expect(bannerText()).toBe("Unable to complete sign-in. Please try again.");
    expect(bannerText()).not.toMatch(/Identity Platform/);
    expect(bannerText()).not.toMatch(/test-project/);
  });

  it("routes an MFA-required sign-in to the TOTP challenge", async () => {
    const { fbAuth } = await bootstrap();
    fbAuth.signInWithEmailAndPassword.mockRejectedValueOnce({ code: "auth/multi-factor-auth-required" });
    fbAuth.getMultiFactorResolver.mockReturnValueOnce({
      hints: [{ factorId: "totp", uid: "factor-1" }],
      resolveSignIn: vi.fn(async () => ({ user: makeUser() })),
    });
    await submitLogin("worker@corp.example", "pw");
    expect(visibleSections()).toEqual(["identity-totp-signin-section"]);
  });
});

describe("authenticated-user handling (onAuthStateChanged)", () => {
  async function fireAuthState(user: ReturnType<typeof makeUser>, fbAuth: FbAuthMock): Promise<void> {
    (fbAuth.lastAuthObserver as unknown as (u: unknown) => void)(user);
    await flush();
  }

  it("does not enforce the email allowlist in the browser (server is authoritative)", async () => {
    // The browser no longer signs out an off-domain user or shows domain
    // policy copy (issue #1920); the account proceeds and admission is
    // decided at the server session exchange. With no enrolled factor the
    // flow advances to enrollment rather than a domain rejection.
    const { fbAuth } = await bootstrap();
    await fireAuthState(makeUser({ email: "outsider@evil.example" }), fbAuth);
    expect(fbAuth.signOut).not.toHaveBeenCalled();
    expect(bannerText()).not.toMatch(/approved/i);
    expect(visibleSections()).toEqual(["identity-totp-enrollment-section"]);
  });

  it("sends a verification email when the address is unverified", async () => {
    const { fbAuth } = await bootstrap();
    await fireAuthState(makeUser({ emailVerified: false }), fbAuth);
    expect(fbAuth.sendEmailVerification).toHaveBeenCalled();
    expect(fbAuth.signOut).toHaveBeenCalled();
    expect(visibleSections()).toEqual(["identity-verify-email-section"]);
    expect(el("identity-verify-email-copy").textContent).toMatch(/verification email/);
  });

  it("starts TOTP enrollment when no second factor exists", async () => {
    const { fbAuth } = await bootstrap();
    fbAuth.multiFactor.mockReturnValue({
      enrolledFactors: [],
      getSession: vi.fn(async () => ({ session: "s" })),
      enroll: vi.fn(async () => {}),
    });
    await fireAuthState(makeUser(), fbAuth);
    expect(visibleSections()).toEqual(["identity-totp-enrollment-section"]);
    expect(el("identity-totp-secret").textContent).toBe("SECRETKEY234567");
    // No QR library loaded in jsdom, so it falls back to the otpauth URL text.
    expect(el("identity-totp-qr-url").textContent).toMatch(/^otpauth:/);
  });

  it("renders a scannable QR image when the QR library is loaded", async () => {
    const { fbAuth } = await bootstrap();
    fbAuth.multiFactor.mockReturnValue({
      enrolledFactors: [],
      getSession: vi.fn(async () => ({ session: "s" })),
      enroll: vi.fn(async () => {}),
    });
    vi.stubGlobal(
      "qrcode",
      vi.fn(() => ({
        addData: vi.fn(),
        make: vi.fn(),
        createDataURL: vi.fn(() => "data:image/gif;base64,QRDATA"),
      })),
    );
    await fireAuthState(makeUser(), fbAuth);
    const img = el("identity-totp-qr-url").querySelector("img");
    expect(img).not.toBeNull();
    expect(img?.getAttribute("src")).toBe("data:image/gif;base64,QRDATA");
    expect(el("identity-totp-secret").textContent).toBe("SECRETKEY234567");
  });

  it("exchanges a session and redirects when a factor is enrolled", async () => {
    const { fbAuth } = await bootstrap();
    fbAuth.multiFactor.mockReturnValue({
      enrolledFactors: [{ uid: "factor-1" }],
      getSession: vi.fn(async () => ({ session: "s" })),
      enroll: vi.fn(async () => {}),
    });
    fetchMock.mockResolvedValueOnce({ ok: true, json: async () => ({ redirect_url: "/secure/" }) });
    await fireAuthState(makeUser(), fbAuth);
    expect(fetchMock).toHaveBeenCalledWith("/identity/session/", expect.objectContaining({ method: "POST" }));
    const body = JSON.parse(fetchMock.mock.calls[0][1].body as string);
    expect(body.idToken).toBe("id-token");
    expect(bannerText()).toBe("");
    // The provider session ends once the portal session carries the sign-in (#2617).
    expect(fbAuth.signOut).toHaveBeenCalledTimes(1);
  });

  it("re-enters enrollment when the exchange demands MFA", async () => {
    const { fbAuth } = await bootstrap();
    fbAuth.multiFactor.mockReturnValue({
      enrolledFactors: [{ uid: "factor-1" }],
      getSession: vi.fn(async () => ({ session: "s" })),
      enroll: vi.fn(async () => {}),
    });
    fetchMock.mockResolvedValueOnce({
      ok: false,
      json: async () => ({ error: "mfa_enrollment_required", message: "Enroll now" }),
    });
    await fireAuthState(makeUser(), fbAuth);
    expect(visibleSections()).toEqual(["identity-totp-enrollment-section"]);
  });

  it("re-sends verification when the exchange reports an unverified email", async () => {
    const { fbAuth } = await bootstrap();
    fbAuth.multiFactor.mockReturnValue({
      enrolledFactors: [{ uid: "factor-1" }],
      getSession: vi.fn(async () => ({ session: "s" })),
      enroll: vi.fn(async () => {}),
    });
    fetchMock.mockResolvedValueOnce({
      ok: false,
      json: async () => ({ error: "email_verification_required" }),
    });
    await fireAuthState(makeUser(), fbAuth);
    expect(fbAuth.sendEmailVerification).toHaveBeenCalled();
    expect(visibleSections()).toEqual(["identity-verify-email-section"]);
  });
});

describe("TOTP enrollment completion", () => {
  async function reachEnrollment() {
    const ctx = await bootstrap();
    ctx.fbAuth.multiFactor.mockReturnValue({
      enrolledFactors: [],
      getSession: vi.fn(async () => ({ session: "s" })),
      enroll: vi.fn(async () => {}),
    });
    (ctx.fbAuth.authInstance as { currentUser: unknown }).currentUser = makeUser();
    (ctx.fbAuth.lastAuthObserver as unknown as (u: unknown) => void)(makeUser());
    await flush();
    return ctx;
  }

  it("requires a verification code", async () => {
    await reachEnrollment();
    el("identity-totp-enrollment-submit").dispatchEvent(new Event("click"));
    await flush();
    expect(bannerText()).toMatch(/Verification code is required/);
  });

  it("enrolls the factor and exchanges a session", async () => {
    const { fbAuth } = await reachEnrollment();
    fetchMock.mockResolvedValueOnce({ ok: true, json: async () => ({ redirect_url: "/secure/" }) });
    el<HTMLInputElement>("identity-totp-enrollment-code").value = "123456";
    el("identity-totp-enrollment-submit").dispatchEvent(new Event("click"));
    await flush();
    expect(fbAuth.TotpMultiFactorGenerator.assertionForEnrollment).toHaveBeenCalled();
    expect(fetchMock).toHaveBeenCalledWith("/identity/session/", expect.objectContaining({ method: "POST" }));
  });
});

describe("TOTP sign-in completion", () => {
  async function reachSigninChallenge() {
    const ctx = await bootstrap();
    ctx.fbAuth.signInWithEmailAndPassword.mockRejectedValueOnce({ code: "auth/multi-factor-auth-required" });
    ctx.fbAuth.getMultiFactorResolver.mockReturnValueOnce({
      hints: [{ factorId: "totp", uid: "factor-1" }],
      resolveSignIn: vi.fn(async () => ({ user: makeUser() })),
    });
    await submitLogin("worker@corp.example", "pw");
    return ctx;
  }

  it("requires a code before resolving", async () => {
    await reachSigninChallenge();
    el("identity-totp-signin-submit").dispatchEvent(new Event("click"));
    await flush();
    expect(bannerText()).toMatch(/Verification code is required/);
  });

  it("resolves the challenge with the entered code", async () => {
    const { fbAuth } = await reachSigninChallenge();
    el<HTMLInputElement>("identity-totp-signin-code").value = "654321";
    el("identity-totp-signin-submit").dispatchEvent(new Event("click"));
    await flush();
    expect(fbAuth.TotpMultiFactorGenerator.assertionForSignIn).toHaveBeenCalledWith("factor-1", "654321");
  });
});

describe("back to sign-in", () => {
  it("returns to the auth form from another section", async () => {
    const { fbAuth } = await bootstrap();
    (fbAuth.lastAuthObserver as unknown as (u: unknown) => void)(makeUser({ emailVerified: false }));
    await flush();
    expect(visibleSections()).toEqual(["identity-verify-email-section"]);
    el("identity-back-to-login").dispatchEvent(new Event("click"));
    expect(visibleSections()).toEqual(["identity-auth-section"]);
  });
});

describe("friendly auth-error mapping", () => {
  it.each([
    ["auth/user-disabled", /account is disabled/],
    ["auth/invalid-email", /valid email address/],
    ["auth/too-many-requests", /Too many attempts/],
    ["auth/network-request-failed", /Could not reach the authentication service/],
  ])("maps %s to corporate-friendly copy", async (code, expected) => {
    const { fbAuth } = await bootstrap();
    fbAuth.signInWithEmailAndPassword.mockRejectedValueOnce({ code });
    await submitLogin("worker@corp.example", "pw");
    expect(bannerText()).toMatch(expected);
  });

  it("never reveals account existence for auth/email-already-in-use or auth/user-not-found", async () => {
    const { fbAuth } = await bootstrap();
    fbAuth.signInWithEmailAndPassword.mockRejectedValueOnce({ code: "auth/email-already-in-use" });
    await submitLogin("worker@corp.example", "pw");
    expect(bannerText()).toBe("Unable to complete sign-in. Please try again.");
    expect(bannerText()).not.toMatch(/exists|already/i);

    fbAuth.signInWithEmailAndPassword.mockRejectedValueOnce({ code: "auth/user-not-found" });
    await submitLogin("nobody@corp.example", "pw");
    expect(bannerText()).toBe("Incorrect email or password.");
  });
});

describe("exchange + TOTP guard branches", () => {
  it("shows fixed generic copy, never the server message, when the exchange fails", async () => {
    // The server-provided message must not reach the anonymous DOM; the
    // module shows fixed generic copy and returns to the sign-in form
    // (issue #1920).
    const { fbAuth } = await bootstrap();
    fbAuth.multiFactor.mockReturnValue({
      enrolledFactors: [{ uid: "factor-1" }],
      getSession: vi.fn(async () => ({ session: "s" })),
      enroll: vi.fn(async () => {}),
    });
    fetchMock.mockResolvedValueOnce({
      ok: false,
      json: async () => ({
        error: "identity_platform_auth_failed",
        message: "Session minting failed at test-project",
      }),
    });
    (fbAuth.lastAuthObserver as unknown as (u: unknown) => void)(makeUser());
    await flush();
    expect(bannerText()).toBe("Unable to complete sign-in. Please try again.");
    expect(bannerText()).not.toMatch(/Session minting failed/);
    expect(bannerText()).not.toMatch(/test-project/);
    expect(visibleSections()).toEqual(["identity-auth-section"]);
  });

  it("rejects TOTP sign-in when no challenge is pending", async () => {
    await bootstrap();
    el<HTMLInputElement>("identity-totp-signin-code").value = "123456";
    el("identity-totp-signin-submit").dispatchEvent(new Event("click"));
    await flush();
    expect(bannerText()).toMatch(/No MFA sign-in challenge is pending/);
  });

  it("reports when no enrolled TOTP factor is available for sign-in", async () => {
    const ctx = await bootstrap();
    ctx.fbAuth.signInWithEmailAndPassword.mockRejectedValueOnce({ code: "auth/multi-factor-auth-required" });
    ctx.fbAuth.getMultiFactorResolver.mockReturnValueOnce({
      hints: [{ factorId: "phone", uid: "sms-1" }],
      resolveSignIn: vi.fn(async () => ({ user: makeUser() })),
    });
    await submitLogin("worker@corp.example", "pw");
    el<HTMLInputElement>("identity-totp-signin-code").value = "123456";
    el("identity-totp-signin-submit").dispatchEvent(new Event("click"));
    await flush();
    expect(bannerText()).toMatch(/No authenticator app is set up/);
  });

  it("rejects TOTP enrollment when none is pending", async () => {
    await bootstrap();
    el<HTMLInputElement>("identity-totp-enrollment-code").value = "123456";
    el("identity-totp-enrollment-submit").dispatchEvent(new Event("click"));
    await flush();
    expect(bannerText()).toMatch(/No TOTP enrollment is pending/);
  });
});

describe("session redirect safety", () => {
  // jsdom's location.assign is a non-configurable no-op that cannot be spied
  // on, so these integration tests assert only that the flow completes without
  // error. The open-redirect guard and its application are covered directly by
  // the sameOriginPath / resolveRedirectDestination unit batteries below, which
  // go red if the guard is weakened or dropped from the destination resolution
  // (issue #1920).
  function withEnrolledFactor(fbAuth: FbAuthMock): void {
    fbAuth.multiFactor.mockReturnValue({
      enrolledFactors: [{ uid: "factor-1" }],
      getSession: vi.fn(async () => ({ session: "s" })),
      enroll: vi.fn(async () => {}),
    });
  }

  it("follows a same-origin redirect path from the exchange", async () => {
    const { fbAuth } = await bootstrap();
    withEnrolledFactor(fbAuth);
    fetchMock.mockResolvedValueOnce({ ok: true, json: async () => ({ redirect_url: "/secure/area" }) });
    (fbAuth.lastAuthObserver as unknown as (u: unknown) => void)(makeUser());
    await flush();
    expect(bannerText()).toBe("");
  });

  it("ignores a cross-origin redirect target", async () => {
    const { fbAuth } = await bootstrap();
    withEnrolledFactor(fbAuth);
    fetchMock.mockResolvedValueOnce({
      ok: true,
      json: async () => ({ redirect_url: "https://evil.example/phish" }),
    });
    (fbAuth.lastAuthObserver as unknown as (u: unknown) => void)(makeUser());
    await flush();
    // No error surfaced: the unsafe target is dropped in favour of the
    // configured dashboard rather than navigating off-origin.
    expect(bannerText()).toBe("");
  });

  it("falls back to the dashboard when the exchange omits a redirect", async () => {
    const { fbAuth } = await bootstrap();
    withEnrolledFactor(fbAuth);
    fetchMock.mockResolvedValueOnce({ ok: true, json: async () => ({}) });
    (fbAuth.lastAuthObserver as unknown as (u: unknown) => void)(makeUser());
    await flush();
    expect(bannerText()).toBe("");
  });
});

describe("sameOriginPath (open-redirect guard)", () => {
  let sameOriginPath: (value: unknown) => string | null;

  beforeEach(async () => {
    // Import the module with no config script present so the bootstrap
    // block is skipped and only the exported pure guard is exercised.
    vi.resetModules();
    document.body.innerHTML = DOM;
    // @ts-expect-error -- untyped static JS module
    ({ sameOriginPath } = await import("../../../static/js/identity_platform_auth.js"));
  });

  it.each([["/dashboard/"], ["/secure/area?tab=1#top"], ["/"]])("accepts same-origin path %s", (input) => {
    expect(sameOriginPath(input)).toBe(input);
  });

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

describe("resolveRedirectDestination (guard applied to the sink)", () => {
  let resolveRedirectDestination: (serverRedirect: unknown, fallbackDashboard: unknown) => string;

  beforeEach(async () => {
    vi.resetModules();
    document.body.innerHTML = DOM;
    // @ts-expect-error -- untyped static JS module
    ({ resolveRedirectDestination } = await import("../../../static/js/identity_platform_auth.js"));
  });

  it("uses a same-origin server redirect verbatim", () => {
    expect(resolveRedirectDestination("/secure/area", "/dashboard/")).toBe("/secure/area");
  });

  it("drops a cross-origin server redirect in favour of the dashboard", () => {
    expect(resolveRedirectDestination("https://evil.example/phish", "/dashboard/")).toBe("/dashboard/");
  });

  it("drops a protocol-relative server redirect in favour of the dashboard", () => {
    expect(resolveRedirectDestination("//evil.example/phish", "/dashboard/")).toBe("/dashboard/");
  });

  it("falls back to the dashboard when no server redirect is supplied", () => {
    expect(resolveRedirectDestination(undefined, "/dashboard/")).toBe("/dashboard/");
  });

  it("falls back to the site root when both candidates are unsafe", () => {
    expect(resolveRedirectDestination("https://evil.example/phish", "//evil.example/dash")).toBe("/");
  });
});
