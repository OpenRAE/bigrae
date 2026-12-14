# ADR-014: MCP servers expose either least-privilege general surfaces or policy-gated operator agent surfaces

## Status

Accepted.

## Scope

`repository`

## Decision

MCP servers in this repo fall into two classes. General-purpose MCP servers
(where the client is not a trusted operator agent loop) must default to
non-secret, non-mutating observability; privileged operations on those surfaces
require a separate approved operator workflow with authenticated actor context,
per-tool RBAC, environment allowlisting, and auditability, and otherwise must
not be registered as tools. Operator agent surfaces (for example, `mcp/ops`, where the
intended client IS the operator's own agent loop and agents are meant to perform
writes, mutations, secret retrieval, and remote execution as routine work) MAY
expose privileged capability, but MUST gate it through a structured per-tool
policy layer with capability classes, environment policy with explicit prod
confirmation, dry-run defaults for destructive and arbitrary classes, secret
references instead of raw values in MCP responses, structured per-call audit,
session profile gating, and out-of-band confirmation for apex operations.
Neither class may advertise auth-bypass procedures in tool descriptions
reachable via MCP `list_tools`. Phased rollout for `mcp/ops`: this ADR is
accepted at the design level; the runtime enforcement invariant of R5/R6 is
delivered incrementally across issue #777 (introduces the policy seam in
`mcp/ops/policy.js` + `.shifter.yaml`) and sub-issues #1198 (cheap defenses), #1199
(mid-cost), #1200 (expensive), #1201 (convert all 45 tool registrations), and #1202
(surface invariant tests). The invariant is fully enforced on the live server
only when every sub-issue has shipped. Until then, the policy seam exists but
`mcp/ops/index.js` still calls `server.tool(...)` directly, and `.shifter.yaml`
/ `SHIFTER_OPS_PROFILE` have no runtime effect on the registered tool surface.

## Rules

### ADR-014-R1

General-purpose MCP tool surfaces (those whose intended client is not a trusted
operator agent loop) must not expose plaintext secret retrieval, arbitrary SQL,
arbitrary SSM/shell/PowerShell execution, infrastructure termination,
auth-bypass tunnel helpers, or other privileged production administration
directly to any connected client. Operator agent surfaces are governed by
ADR-014-R5, not R1.

### ADR-014-R2

MCP argument schemas, environment selectors, and local AWS profiles are
validation and credential-selection mechanisms, not authorization boundaries.
They are inputs to the policy layer required by ADR-014-R5 on operator agent
surfaces, and they do not substitute for the separate approved operator workflow
required by ADR-014-R1 on general-purpose surfaces.

### ADR-014-R3

MCP surface hardening changes must include negative surface tests or equivalent
review evidence that the surface invariants hold: forbidden tool names absent
(R1 surfaces), or capability-class gates intact (R5 surfaces).

### ADR-014-R4

MCP outputs, error envelopes, and logs must not return raw secret values,
private keys, DB passwords, OIDC client secrets, full secret-bearing URLs, raw
SQL payloads, shell command bodies, or multiline user input. On operator agent
surfaces, secret-bearing tools must return references resolvable only inside the
server process.

### ADR-014-R5

Operator agent MCP surfaces (servers whose intended client IS the operator's own
trusted agent loop) MAY expose privileged capability but MUST gate every tool
through a structured per-tool policy layer declaring its capability class
(observability, named_db_read, named_db_write, secret_handle, ssm_named,
ssm_arbitrary, db_arbitrary, infra_mutation, dev_bypass_tunnel, or equivalent).
The policy layer MUST enforce: environment policy with no implicit prod and
explicit prod confirmation for prod-touching calls; dry-run defaults for
destructive and arbitrary classes; secret references (not raw values) in MCP
responses; structured per-call audit; session profile gating that suppresses
class registration at startup; out-of-band operator confirmation for apex
operations (prod termination, drop-table, secret rotation, equivalent).

### ADR-014-R6

MCP tool descriptions reachable via `list_tools` must not advertise auth-bypass
procedures, bypass URLs, or step-by-step authentication-circumvention
instructions, regardless of server class. Policy layers MAY support a
description-redaction flag for bypass-class tools so the capability can remain
registered while the description text is sanitized.

### ADR-014-R7

Operator agent MCP surfaces that connect to managed databases through
transport-layer tunneling MUST preserve TLS verification end-to-end. `mcp/ops`
connects to RDS Postgres via an SSM port forward; the `pg.Pool` configuration MUST
keep `rejectUnauthorized: true` and target the real DB endpoint for SNI /
hostname verification (via `ssl.servername` or an equivalent verified path).
Disabling verification (`rejectUnauthorized: false`)—even with a documented
exception—is not an acceptable answer to the hostname-mismatch problem the
tunnel creates.

## Enforcement

- agent-policy
- ci

## Evidence

- [MCP Ops Privileged Surface Preflight (revised)](https://github.com/OpenRAE/bigrae/blob/a1dbd59ec1b869200779bd822184cb1dcce4ede5/docs/_deprecated/architecture/mcp-ops-privileged-surface-preflight-777.md)
- `.shifter.yaml`
- `mcp/ops/policy.js`
- `mcp/ops/policy.test.js`
- `mcp/ops/SECURITY.md`
- `mcp/ops/lib.js`
- `mcp/shared/aws-helpers.js`
- `mcp/ngfw/SECURITY.md`
- `mcp/ngfw/tool-surface.test.js`
- `shifter/installation/schema.py`
- `shifter/installation/contract.py`
- `shifter/installation/errors.py`
- `shifter/shifter_platform/shared/auth.py`
- `shifter/shifter_platform/shared/audit`
- `shifter/shifter_platform/config/dev_auth.py`
- `shifter/shifter_platform/config/settings.py`
- `shifter/shifter_platform/shared/log_sanitize.py`
