/**
 * CTF time-zone select preselection tests (#582).
 */

function buildMarkup(selected: string): string {
  const mark = (value: string): string => (value === selected ? " selected" : "");
  return `
        <form>
            <select name="time_zone" id="id_time_zone">
                <option value=""${mark("")}>Event time zone (UTC)</option>
                <option value="Asia/Tokyo"${mark("Asia/Tokyo")}>Asia/Tokyo</option>
                <option value="Europe/Paris"${mark("Europe/Paris")}>Europe/Paris</option>
            </select>
        </form>
    `;
}

const domContentLoadedListeners: EventListenerOrEventListenerObject[] = [];

async function loadModule(browserZone: string, selected = ""): Promise<HTMLSelectElement> {
  vi.resetModules();
  vi.spyOn(Intl, "DateTimeFormat").mockImplementation(
    () =>
      ({
        resolvedOptions: () => ({ timeZone: browserZone }),
      }) as unknown as Intl.DateTimeFormat,
  );
  document.body.innerHTML = buildMarkup(selected);
  // @ts-expect-error -- untyped static JS module
  await import("../../../static/js/ctf-time-zone-select.js");
  document.dispatchEvent(new Event("DOMContentLoaded"));
  return document.getElementById("id_time_zone") as HTMLSelectElement;
}

describe("ctf-time-zone-select", () => {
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

  it("selects the browser zone when it is an option", async () => {
    expect((await loadModule("Europe/Paris")).value).toBe("Europe/Paris");
  });

  it("keeps the event default when the browser zone is not an option", async () => {
    expect((await loadModule("Mars/Olympus")).value).toBe("");
  });

  it("keeps a value the server already selected", async () => {
    expect((await loadModule("Europe/Paris", "Asia/Tokyo")).value).toBe("Asia/Tokyo");
  });
});
