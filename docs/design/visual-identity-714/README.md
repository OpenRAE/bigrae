# BigRAE identity studies

On 2026-12-17 the maintainer selected **B, Clarity**.
The [BigRAE brand guidelines](../brand/guidelines.md) define the final identity.
The studies below are the selection record. They are not identity masters.

Three interactive design fakes for #714. Not production UI. Every range,
resource, person, workspace, timestamp and observation is fictional. Navigation
labels are visual specimens; the available interactions are listed below.

Open `index.html` directly in a browser, or serve only this directory:

```bash
python3 -m http.server 8714 --bind 127.0.0.1 --directory docs/design/visual-identity-714
```

- [A: Vector](http://127.0.0.1:8714/?concept=a): graphite queue and inspector.
- [B: Clarity](http://127.0.0.1:8714/?concept=b): light relationship workspace.
- [C: Meridian](http://127.0.0.1:8714/?concept=c): petrol exercise command view.

The top bar switches studies and light/dark modes. “Identity & typography” shows
the mark, monochrome/small-size variants, palette, type and sample voice.
In A and C, search/filter ranges and select rows to change the inspector.
In B, select a workstation to inspect its connection. Exercise-brief and
inspection actions open dismissible demo dialogs. No API calls, provisioning,
remote connections, analytics, persistence or browser storage are used.

Static previews: [Vector](previews/vector.png), [Clarity](previews/clarity.png),
[Meridian](previews/meridian.png). These are browser captures of the local
studies, with the same repository license as their source; they are not imported
into the application. They were captured again on 2026-12-17 after the change to
the BigRAE name.

See [research and rationale](research.md) and [verification](verification.md).

## Asset provenance

| Asset | Source / creator | License | Modifications / derivatives |
| --- | --- | --- | --- |
| Three geometric mark studies in `studies.js` | Original study artwork authored for #714; not traced from reference products | Repository MIT license; legal notices remain unchanged | Inline inert SVG geometry; monochrome and size specimens reuse the same paths. `marks.svg` is a provisional A favicon. These are studies, not finalized identity masters. |
| Navigation geometry in `studies.js` | Original basic study drawings | Repository MIT license | Temporary presentation drawings only; production keeps existing Lucide. |
| Gradient fields and layout code | Original study work | Repository MIT license | CSS only; no third-party image or texture |
| IBM Plex Sans 400 / 600 Latin WOFF2 | IBM; `@fontsource/ibm-plex-sans@5.3.0` | SIL OFL 1.1; `fonts/ibm-plex-sans-LICENSE.txt` | Unmodified package files; no font derivatives |
| IBM Plex Mono 400 Latin WOFF2 | IBM; `@fontsource/ibm-plex-mono@5.3.0` | SIL OFL 1.1; `fonts/ibm-plex-mono-LICENSE.txt` | Unmodified package file |
| Source Sans 3 400 / 600 Latin WOFF2 | Adobe; `@fontsource/source-sans-3@5.3.0` | SIL OFL 1.1; `fonts/source-sans-3-LICENSE.txt` | Unmodified package files |
| Barlow 600 Latin WOFF2 | Jeremy Tribby / Barlow Project; `@fontsource/barlow@5.3.0` | SIL OFL 1.1; `fonts/barlow-LICENSE.txt` | Unmodified package file |

Only Latin subsets are bundled for these English review fixtures. Choosing a
font for production requires evaluating all supported scripts and retaining
appropriate fallback and license coverage. Font choice does not require a
second runtime delivery mechanism.

External product screenshots and brand assets are **not redistributed** in this
directory. They were viewed for research and are linked from the research note.
The cited products do not endorse these designs. No trademark clearance claim
is made for the provisional original marks.

## Continuation boundary

The direction choice is complete.
The brand guidelines contain the refined mark, the source and derivative inventory, the palette contrast evidence, and the voice guide.
Runtime adoption is separate work under UX-001 and UX-002.
The dated [verification](verification.md) record covers the studies only, not the final assets.
