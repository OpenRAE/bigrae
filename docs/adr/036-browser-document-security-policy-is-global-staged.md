# ADR-036: Browser document security policy is global, staged, and deny-by-default

## Status

Accepted.

## Scope

`shifter_platform`

## Decision

Legacy Django pages and the platform SPA share one application-owned browser
security policy. Django's native CSP middleware deploys a single reviewed
candidate in report-only mode before enforcement; Referrer-Policy and
Permissions-Policy are global response headers; browser violations flow to a
bounded same-origin collector and the existing monitored log pipeline.
Route-local weakening and policy-source expansion are governed exceptions, not
alternate policy systems. Enforcement amendment (#2090): the reviewed candidate
is enforced by default; report-only is a degraded rollback state that requires
an ADR-036 exception.

## Rules

### ADR-036-R1

The portal MUST use Django's native ContentSecurityPolicyMiddleware and
SECURE_CSP / SECURE_CSP_REPORT_ONLY settings as the single CSP authority for
legacy templates, SPA hosts, redirects, errors, APIs, and static responses. The
candidate is deployed report-only before the same policy is promoted to
enforcement; ingress, templates, third-party middleware, and per-view decorators
must not create parallel CSP authorities. Enforcement amendment (#2090):
BROWSER_CSP_MODE defaults to enforce. Setting report-only removes browser
enforcement and therefore requires an ADR-036 exception with owner and expiry
(R4).

### ADR-036-R2

An enforced policy MUST remain deny-by-default and MUST NOT contain
unsafe-inline, unsafe-eval, unsafe-hashes, wildcard sources, or broad scheme
sources. Inline handlers and styles are removed; executable inline elements use
Django's per-response nonce only when extraction is materially worse, or a
reviewed byte-stable hash. External origins are exact, justified by the browser
dependency inventory, version-pinned, and SRI-protected where supported.
Enforcement amendment (#2090): style-src carries Django's per-response nonce
because SPA libraries create style elements at run time. Only the SPA host
template reads the nonce, and that response is not cacheable. The SPA stamps the
nonce only on script-created style elements; parser-inserted markup and style
attributes stay blocked. Script sources receive no nonce. img-src stays 'self'
data:. External images in organizer content are copied at save time into
platform storage through the SSRF-guarded pinned HTTPS helper and the
credential-less content-egress proxy (HTTPS only, public addresses, no
redirects, 5 MiB, raster type allowlist) and served from the portal origin to
authorized users; an image without a ready copy renders as a link.

### ADR-036-R3

CSP reporting MUST use a bounded same-origin, POST-only collector that accepts
standard browser report envelopes, performs no authenticated/domain mutation,
minimizes and sanitizes attacker-controlled fields, and emits through the
existing structured application log pipeline. Raw payload persistence, report
samples, secret-bearing endpoint URLs, and global WAF/Cloud Armor weakening are
prohibited.

### ADR-036-R4

Referrer-Policy same-origin and the reviewed Permissions-Policy capability
denylist apply globally, while explicitly more restrictive responses such as CTF
invite registration may retain no-referrer. Any temporary or route-specific CSP
disable/override, source or browser-capability expansion, or other weaker policy
requires a docs/adr/exceptions.yaml entry for ADR-036 with owner, reason,
expiry, affected paths, and regression coverage; permanent global policy changes
amend the reviewed policy evidence instead. Overrides replace the complete base
policy and therefore are exceptional.

## Enforcement

- agent-policy

## Evidence

- `https://github.com/Brad-Edwards/bigrae/issues/1520`
- `docs/architecture/rev1/security.md`
- [Browser Security Policy Preflight (#1520)](https://github.com/OpenRAE/bigrae/blob/a1dbd59ec1b869200779bd822184cb1dcce4ede5/docs/_deprecated/architecture/browser-security-policy-preflight-1520.md)
- `docs/architecture/browser-csp-enforcement-design-2090.md`
- `https://docs.djangoproject.com/en/6.0/ref/csp/`
