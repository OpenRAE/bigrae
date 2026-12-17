/**
 * CTF password reveal toggle tests.
 */

function buildMarkup(): string {
  return `
        <form>
            <input id="id_password" name="password" type="password" value="hunter2">
        </form>
    `;
}

const domContentLoadedListeners: EventListenerOrEventListenerObject[] = [];

async function loadModule(markup: string = buildMarkup()): Promise<void> {
  vi.resetModules();
  document.body.innerHTML = markup;
  // @ts-expect-error -- untyped static JS module
  await import("../../../static/js/ctf-password-reveal.js");
  document.dispatchEvent(new Event("DOMContentLoaded"));
}

describe("ctf-password-reveal", () => {
  beforeEach(() => {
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

  it("adds a toggle button beside a password input", async () => {
    await loadModule();
    const input = document.getElementById("id_password") as HTMLInputElement;
    const button = document.querySelector(".ctf-reveal-toggle") as HTMLButtonElement;
    expect(button).not.toBeNull();
    expect(button.getAttribute("aria-pressed")).toBe("false");
    expect(button.getAttribute("aria-label")).toBe("Show password");
    expect(input.closest(".ctf-password-wrap")).not.toBeNull();
  });

  it("toggles the input between password and text", async () => {
    await loadModule();
    const input = document.getElementById("id_password") as HTMLInputElement;
    const button = document.querySelector(".ctf-reveal-toggle") as HTMLButtonElement;

    expect(input.type).toBe("password");
    button.click();
    expect(input.type).toBe("text");
    expect(button.getAttribute("aria-pressed")).toBe("true");
    expect(button.getAttribute("aria-label")).toBe("Hide password");

    button.click();
    expect(input.type).toBe("password");
    expect(button.getAttribute("aria-pressed")).toBe("false");
    expect(button.getAttribute("aria-label")).toBe("Show password");
  });

  it("skips an input that is already wired", async () => {
    await loadModule(`
            <form>
                <input id="plain" name="password" type="password">
                <input id="wired" name="confirm" type="password" data-reveal-wired="1">
            </form>
        `);
    expect(document.querySelectorAll(".ctf-reveal-toggle").length).toBe(1);
    expect((document.getElementById("plain") as HTMLElement).closest(".ctf-password-wrap")).not.toBeNull();
    expect((document.getElementById("wired") as HTMLElement).closest(".ctf-password-wrap")).toBeNull();
  });
});
