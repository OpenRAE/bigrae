# ADR-010: MCP servers invoke external CLIs via argv arrays, never shell strings

## Status

Accepted.

## Scope

`repository`

## Decision

Every MCP server (mcp/\*) that shells out to an external CLI (aws, kubectl,
gcloud, docker, etc.) executes the binary via spawn/spawnSync/execFile with an
argv array. Shell strings concatenated into execSync are forbidden.
Tool-argument values that must be interpreted as remote shell content (for example, ssm
send-command --parameters) ride as a single argv element, not as a quoted shell
substring.

## Rules

### ADR-010-R1

MCP servers must not import execSync from child_process; AWS CLI invocations run
through argv-array helpers (for example, mcp/ops/lib.js
buildAwsArgv/awsExec/awsJson/awsText).

### ADR-010-R2

JSON payloads for CLI parameters (for example, ssm send-command --parameters) are
JSON.stringify'd into a single argv element. Shell escaping is not an acceptable
remediation strategy for command-execution boundaries.

## Enforcement

- agent-policy
- pre-commit
- ci

## Evidence

- `mcp/shared/aws-helpers.js`
- `mcp/ops/SECURITY.md`
- `mcp/ops/lib.js`
- `mcp/ops/index.js`
- `mcp/ops/lib.test.js`
- `mcp/ops/spawn-roundtrip.test.js`
- `mcp/ngfw/SECURITY.md`
- `mcp/ngfw/lib.js`
- `mcp/ngfw/index.js`
- `mcp/ngfw/lib.test.js`
- `mcp/ngfw/script-execution.test.js`
- `scripts/adr_guard/adr_guard.py`
