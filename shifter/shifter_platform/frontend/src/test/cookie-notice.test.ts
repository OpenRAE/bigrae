/**
 * Cookie notice dismissal tests.
 */

const STORAGE_KEY = "shifter.cookieNotice.dismissed.v1";

const buildNoticeMarkup = (): string => `
    <section id="cookie-notice" class="cookie-notice" hidden>
        <p>Strictly necessary browser storage is used for authentication and session behavior.</p>
        <a id="cookie-notice-privacy-link" href="/privacy/">Privacy notice</a>
        <button type="button" id="cookie-notice-dismiss">Dismiss</button>
    </section>
`;

const domContentLoadedListeners: EventListenerOrEventListenerObject[] = [];

async function loadCookieNoticeModule(): Promise<void> {
  vi.resetModules();
  document.body.innerHTML = buildNoticeMarkup();
  // @ts-expect-error -- untyped static JS module
  await import("../../../static/js/cookie-notice.js");
  document.dispatchEvent(new Event("DOMContentLoaded"));
}

describe("cookie-notice", () => {
  beforeEach(() => {
    localStorage.clear();
    const originalAddEventListener = document.addEventListener.bind(document);
    vi.spyOn(document, "addEventListener").mockImplementation(
      (
        type: string,
        listener: EventListenerOrEventListenerObject | null,
        options?: boolean | AddEventListenerOptions,
      ) => {
        if (!listener) return;
        if (type === "DOMContentLoaded") {
          domContentLoadedListeners.push(listener);
        }
        return originalAddEventListener(type, listener, options);
      },
    );
  });

  afterEach(() => {
    for (const listener of domContentLoadedListeners.splice(0)) {
      document.removeEventListener("DOMContentLoaded", listener);
    }
    vi.restoreAllMocks();
  });

  it("shows notice when dismissal key is absent", async () => {
    await loadCookieNoticeModule();
    const notice = document.getElementById("cookie-notice") as HTMLElement;
    expect(notice.hidden).toBe(false);
  });

  it("hides notice when dismissal key is set", async () => {
    localStorage.setItem(STORAGE_KEY, "1");
    await loadCookieNoticeModule();
    const notice = document.getElementById("cookie-notice") as HTMLElement;
    expect(notice.hidden).toBe(true);
  });

  it("dismiss persists storage key and hides notice", async () => {
    await loadCookieNoticeModule();
    const privacyLink = document.getElementById("cookie-notice-privacy-link") as HTMLAnchorElement;
    expect(privacyLink.getAttribute("href")).toBe("/privacy/");
    (document.getElementById("cookie-notice-dismiss") as HTMLButtonElement).click();
    expect(localStorage.getItem(STORAGE_KEY)).toBe("1");
    expect((document.getElementById("cookie-notice") as HTMLElement).hidden).toBe(true);
    expect(privacyLink.getAttribute("href")).toBe("/privacy/");
  });
});
