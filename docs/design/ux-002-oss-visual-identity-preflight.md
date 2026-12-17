# UX-002 BigRAE visual identity preflight

Architecture preflight refreshed 2026-12-17 against `56110e008`.
Diataxis purpose: explanation for designers and contributors.

This note defines boundaries for [#714](https://github.com/OpenRAE/bigrae/issues/714), UX-001, and UX-002.
It is not an implementation plan.
Existing ADRs supply the rules; this note adds no runtime policy or exception.

## Design-only scope and selected direction

Issue #714 produces original identity assets and repository brand guidelines, without product code changes.
On 2026-12-17 the maintainer selected direction B, Clarity, from the [study review guide](visual-identity-714/README.md).
The [BigRAE brand guidelines](brand/guidelines.md) define the final assets and values.
The three studies remain proposals, not identity masters or production components.
The product name is BigRAE; historical Shifter labels do not establish the final wordmark.
This preflight does not authorize new demos.

The deliverable covers primary/small/monochrome marks, light/dark palettes, type roles, icon rules, voice, provenance, and contrast evidence.
The guideline is [`brand/guidelines.md`](brand/guidelines.md), linked from the design index.
Do not treat the study README or its dated verification as a completed brand guide.
Keep the existing research and verification records dated; do not rewrite their historical results as current evidence.

Runtime adoption, token consolidation under UX-001, and shipped-asset debranding are separate delivery work.
The sections below constrain that later adoption; they do not expand #714 into a portal migration.
Neither design studies nor brand approval establish full UX-001 or UX-002 fulfillment.
Their requirement records are currently `DRAFT`; do not change lifecycle or traceability merely because this preflight exists.

## Later adoption boundary

Later debranding must remove proprietary brand surface area from shipped UI and static surfaces.
Preserve domain-accurate product references that users need to operate ranges.

Remove branding contamination from:

- Django base templates, partials, login/logout pages, and app templates.
- Static CSS, JavaScript, images, favicons, social-card assets, and generated
  static output.
- Public documentation pages that present BigRAE itself.
- Decorative copy, titles, logo marks, color tokens, class names, filenames, and
  UI behavior names derived from proprietary product branding.

Keep legitimate product references in:

- Scenario templates, range configuration, provisioning code, packer scripts,
  Terraform/Kubernetes assets, MCP packages, and tests that describe or validate
  supported product integrations.
- User-facing instructional copy where the product name is required to complete
  a range task, configure an integration, upload an agent, or interpret exercise
  telemetry.
- Existing schema fields and persisted domain concepts such as agent type values
  when renaming would become a data migration or API compatibility problem.

When a string match is ambiguous, classify it by purpose. If the term identifies
BigRAE's own look, navigation, marketing voice, or decorative chrome, remove it.
If it identifies an external product that a range deploys, configures, or teaches,
keep it.

Copyright, licence, dependency-notice, and required contact attributions are a
third category. They are legal provenance, not BigRAE visual identity, and
must not be removed or rewritten as part of debranding without maintainer/legal
direction. This matters for the root `LICENSE`, SPDX notices, and third-party
package licences. It also means acceptance cannot be a blind zero-hit search:
every remaining protected-name hit needs a recorded purpose classification.

## Existing Patterns To Reuse

- The current SPA shell is `shifter/shifter_platform/frontend/src/components/app-shell.tsx`.
  Reuse `components/logo.tsx`, `components/ui/`, and `components/status-chip.tsx` during later adoption.
  Retained Django authentication, invitation, privacy, and admin pages remain in the asset inventory.
  The former app base templates and sidebar partials are retired; do not recreate them.
- The current SPA palette and font imports live in `frontend/src/index.css` under the platform directory.
  `static/css/theme.css` remains for retained Django pages.
  The foundation's `primitive -> semantic -> component` model is the consolidation boundary, not another implemented catalog.
  The former `docs/design/design-system/` examples were removed; do not restore them as a competing source.
- `frontend/src/lib/theme.ts` owns the current `.dark` toggle and `shifter-theme` browser preference.
  The proposed foundation's `data-theme` selectors are not the current runtime contract.
  Do not add a preference store or rename the storage key during visual design.
- `frontend/package.json` owns frontend commands, with ESLint and Stylelint configuration under `frontend/`.
  Use its scripts and existing Vitest/axe/Playwright tests for later product changes.
  Do not copy obsolete Jest commands from older debranding guidance.
- Template context shared across apps flows through existing Django context
  processors in `config/settings.py`. Do not introduce a new global branding
  context unless a real runtime setting is required.
- Cross-layer Python changes, if any become necessary, must follow existing app
  service boundaries and shared contracts under `shifter/shifter_platform/shared`.
  This debranding pass should normally stay in templates, static assets, tests,
  and documentation.
- The reviewed UX-001 boundary in
  `docs/architecture/design-system-single-source-preflight-ux-001.md` and the
  design-system foundation own runtime visual tokens and SPA primitives. The
  identity supplies values and assets to that single catalog; it does not create
  a parallel palette, component library, or SPA-only stylesheet.
- `config/settings.py` staticfiles settings, `shared/spa.py`'s Vite-manifest
  resolver, the portal `Dockerfile` build then `collectstatic` sequence, and
  `scripts/stack-smoke/page_smoke.py` define build and smoke-check boundaries for portal assets. Use
  the build pipeline for portal logos, favicons, and fonts; do not add a
  CDN, runtime asset generator, or ad hoc static URL resolver.
- The existing SPA stack already ships `@fontsource-variable/geist`,
  `@fontsource-variable/geist-mono`, and `lucide-react`. Their lockfile licence
  metadata and the existing component boundary are the starting point for typography/icon decisions.
  Do not vendor copies or introduce a second icon set merely for the identity pass.

## Asset Ownership And Release Boundary

Typography must map display, heading, body, and mono roles onto declared families and fallbacks.
Assess supported scripts, weights, font metrics, and fallback legibility before adopting a study's Latin-only specimens.
Record exact font/icon versions, license files, attribution obligations, and modifications per asset; package license metadata alone is insufficient.
Keep required notices, including font license restrictions on modified names.
Icon rules should specify shared sizes, stroke weight, optical alignment, and labels without creating another icon component family.

The final guideline must name a single source asset for each primary, small-context, and monochrome mark, favicon, and social card.
Record creator/source, licence, modification status, and generated derivatives. A vector source is preferred for BigRAE-owned marks; generated
raster sizes are release artifacts, not independently edited brand sources.
The asset manifest is documentation/provenance, not a runtime model, database
record, or tenant setting.

Audit the entire release path, not only templates.
Include `static/` inputs, Vite imports and `static/spa` output, Django templates, and email templates.
Include public documentation images/HTML, social-preview metadata, and container-collected static output.
The former root `assets/` directory is absent at this baseline; do not resurrect its proprietary artwork.
Treat any later asset inputs as requiring provenance review before reuse. A filename, SVG
metadata/title, CSS custom property, source map, or generated bundle can retain
the prohibited identity even after a visible page changes.

CTF event `logo_url` and `theme_color` are separately persisted,
organizer-authored event content (`ctf.models.event.CTFEvent`, its organizer
serializer, and `EventHomePage`), not the platform mark or token catalog.
`EventHomePage` resolves logos through its content-image map but still uses an inline theme-color style.
That style conflicts with `style-src-attr 'none'`; its presence does not authorize another bypass.
Do not reuse this event-content path for BigRAE identity and
do not change its API, model, validation, or authorization in this work. Its
current URL/colour shape validation is not provenance validation or a safe platform-asset delivery mechanism.
Future changes to event branding require a distinct security and CTF-domain decision.

The identity's extensibility seam is semantic-token roles plus a small documented asset-variant inventory.
Parameterize variants by theme, color treatment, and output size.
A later treatment maps to a semantic token or a declared derivative. It must not require feature-local color edits, duplicated SVG
paths, or a persisted per-tenant branding preference.

## Guardrails

- Use a neutral interim palette with WCAG AA contrast. Do not approximate,
  sample, recolor, or rename proprietary palette values.
- Rename brand-derived CSS classes, custom properties, filenames, and JS module
  names only where the rename removes BigRAE-owned UI contamination. Do not
  rename persisted product fields or scenario schema keys as part of this pass.
- Avoid introducing a design system, token package, theme engine, logo system, or
  runtime tenant branding abstraction. UX-002's final identity and follow-up
  design-system work are separate.
- Keep visual assets original or plain placeholders. Do not trace, simplify,
  recolor, or otherwise derive replacement logos from proprietary marks.
- Treat the existing `ShifterMark` SVG as an implementation input that needs
  provenance and accessibility review, not as evidence that a final logo has
  been approved. Its gradient stops must ultimately consume the canonical
  semantic accent tokens (or be a documented temporary adapter), not become a
  new palette authority. Review repeated SVG gradient IDs when a mark occurs more than once.
  Decorative marks can remain hidden from assistive technology when adjacent text supplies the name.
  A standalone linked mark needs an accessible name; color and shape alone are insufficient.
- Scrub source references and generated/static references together. A template
  that no longer imports an asset is not enough if the branded file still ships.
- Do not use remote image/font/icon URLs, `data:` branding images, user-provided
  CSS values, or runtime-configured asset paths to shortcut an asset swap. They
  weaken the existing CSP/static-artifact boundary and make provenance and
  cacheability unverifiable.
- Review grep hits manually by boundary, not by blanket deletion. Product names
  in provisioning, scenarios, tests, and product setup docs can be correct.
- Preserve authentication, authorization, logging, upload validation, scenario
  validation, and provisioning behavior. This pass is a presentation and shipped
  artifact cleanup, not a domain model change.

## Cross-Cutting Constraints

| Layer | Existing authority | UX-002 requirement |
| --- | --- | --- |
| Browser/CSP | `config/_browser_security.py`, ADR-036 | Assets remain same-origin static files under `img-src`, `font-src`, and `style-src`; no inline styles, new remote source, CSP exception, or policy duplicate. SVG must be inert presentation data, with no script, event handler, foreign object, external reference, or user interpolation. |
| Templates/i18n | Django autoescaping, `{% static %}`, ADR-016 | Preserve Django gettext for names, alt text, titles, and voice copy. The SPA has no translation layer yet; a voice guide must not introduce one. Map any dynamic state to trusted finite classes/labels; never interpolate user data into SVG, CSS, `url(...)`, metadata, or generated class names. |
| SPA/API/auth | `frontend/src/api/client.ts`, generated OpenAPI types, `shared/api/strict_json.py`, `closed_serializer.py`, backend permissions, ADR-029/040 | A visual change creates no fetch client, DTO/schema, browser token, permission check, validation copy, error hierarchy, or client-side authorization rule. Existing error envelopes remain unchanged. |
| Static build/runtime | Vite config, `shared/spa.py`, WhiteNoise manifest storage, Dockerfile | Build assets once, content-hash and resolve them through the existing manifest/static pipeline; do not commit generated SPA output or generate assets per request. The non-root image build must be able to collect every referenced asset. |
| Configuration/secrets/OS | `config/_product_env.py`, `_runtime_env.py`, `installation.contract.GeneratedOutput`, runtime inventories, Dockerfile | No brand setting or secret env binding is needed. Do not pass source artwork, credentials, signed URLs, cookies, or raw generated pages in process arguments or diagnostic output. |
| Logging/persistence/audit | `shared/contracts/log_sanitize.py`, `shared.audit`, existing domain services | No model, migration, preference, audit event, or new logger is warranted. If an inventory check emits diagnostics, report only repo-relative paths and classifications, never raw user content or credentials. |

Voice examples must use authored public messages, not caught exception strings.
`shared/errors.py` owns classification; `safe_user_message` formats text but does not remove secrets.
`shared/api/errors.py` owns the envelope and safe validation details.
`frontend/src/api/errors.ts` owns `ApiError`, field errors, and mutation-error presentation.
A tone guide cannot change error codes, serializer fields, retry behavior, or request-ID correlation.

No new runtime input is required: deployment config, env-binding shapes, secret references, and their validators receive no branding fields.
The design flow is repository assets and prose, reviewed changes, then existing GitHub delivery.
Local review serving must bind loopback and serve only the study directory, never the repository root or credential-bearing paths.
External design tools, hosting, font services, and artifact transfers require approval; tool availability is not approval.
Use synthetic examples without private pack identities or operational evidence.

`mkdocs.yml` excludes `design/` and `architecture/` from the public site.
Repository reviewability satisfies #714; public guide publication would require a separately agreed location under ADR-038.
Do not change MkDocs publication filters or duplicate the guide to make it public during design.
Later documentation branding uses the existing Material configuration, not a second docs site.

These constraints deliberately leave domain schemas, serializers, controllers,
services, repositories, workflow state, exception handling, and observability
ownership where they are. Styling a status is not a status model; hiding or
disabling a control is not authorization or validation.

## Verification Expectations

Before completion, the implementation should run the repo architecture gate:

```bash
python3 scripts/adr_guard/adr_guard.py --all --level ci
```

For this preflight, use the explicit-path documentation checks from `CONTRIBUTING.md` and `git diff --check`.
For later product adoption, use `frontend/package.json` build, typecheck, lint, CSS lint, unit, and browser scripts.
ADR-055 owns the browser matrix and exception policy; do not create another accessibility runner or broaden its baseline.
`frontend/e2e/a11y/matrix.ts` currently selects only dark mode.
A passing current browser lane therefore does not prove light-mode contrast or full WCAG 2.2 AA conformance.

The final guideline needs a reproducible table of permitted foreground/background pairs in both themes.
Record exact values, role, state, type size/weight, ratio, threshold, and pass/fail.
“All combinations” means all documented permitted uses; explicitly forbid unsupported pairings.
Use 4.5:1 for normal text and 3:1 for qualifying large text and meaningful non-text boundaries.
Include action states, links, input outlines, focus, status fills/text, selection, and composed opacity/gradient backgrounds.

Distinguish decorative logo artwork from text and controls that carry meaning; a logo exemption does not exempt nearby UI.
Do not round a failing ratio into a pass.

Reuse the sRGB calculation pattern in `frontend/src/features/ctf/seriesPalette.test.ts` when recording palette evidence.
Its eight categorical chart colors are not semantic success/warning/error states; do not collapse these concepts.
The old study ratios cover selected pairs, not every state or final asset variant.
Browser-rendered checks remain necessary: jsdom/axe cannot establish rendered contrast, and SVG chart text needs separate review.
Keep text/icon/pattern alternatives under UX-014, keyboard focus, reflow, forced colors, and reduced motion in the handoff.
WCAG 2.2 AA under ADR-055 supersedes the older foundation's WCAG 2.1 baseline.

Search templates, static assets, JavaScript, documentation, any root asset inputs, and generated build output.
Use a scoped case-insensitive search and record remaining hits for review. Inspect binary/SVG metadata as well
as text. Classify each remaining protected-name hit as a legal attribution or a required product-integration reference.
None may supply proprietary branding or an unlicensed visual asset. Validate the chosen palette's documented
text, non-text UI, focus, and status treatments in both supported themes using
the existing unit/axe/Playwright accessibility lanes.

## Non-Goals

- No tenant branding, database-backed theme preference, image upload, CMS brand
  editor, network fetch, CDN, or runtime asset-transformation service.
- No change to API contracts, serializers, forms, permissions, auth/CSRF,
  exception envelopes, audit records, logging policy, scenario/provisioner
  schemas, or product-integration terminology.
- No blanket deletion of legally required notices or operational XDR/Cortex/Palo
  Alto references. Their classification is required precisely to avoid conflating
  an OSS visual identity with the platform's supported integrations.
