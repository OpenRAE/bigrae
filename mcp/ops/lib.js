// Shared constants and helpers for the shifter-ops MCP server.
//
// AWS-CLI argv-array helpers (`buildAwsArgv`, `awsExec`, `awsJson`,
// `awsText`, `buildSsmSendCommandArgs`, plus `REGION` and
// `getProfile`) live in `mcp/shared/aws-helpers.js` and are
// re-exported here so existing call sites in this package — and the
// per-tool argv builders below — keep working unchanged. The shared
// module governs the argv-array contract that ADR-010 enforces;
// see `mcp/ngfw/lib.js` and `mcp/ops/SECURITY.md` for context.

import { spawnSync } from "node:child_process";
import { fileURLToPath } from "node:url";

export {
  REGION,
  getProfile,
  buildAwsArgv,
  awsExec,
  awsJson,
  awsText,
  buildSsmSendCommandArgs,
} from "../shared/aws-helpers.js";

// --- GitHub Actions (gh CLI) ---

/** Root of the clone that contains this server; gh reads its default repository there. */
const CLONE_ROOT = fileURLToPath(new URL("../..", import.meta.url));

/** github.com `<owner>/<repo>` shape that the dispatch argv and links expect. */
const GITHUB_REPO_PATTERN = /^[A-Za-z0-9-]+\/[A-Za-z0-9._-]+$/;

/** Protected integration branch for prod AMI promotion workflows. */
export const PROMOTE_AMI_REF = "dev";

/** Protected refs a base/DC AMI build or promotion may be dispatched from (#1656). */
export const PROTECTED_AMI_REFS = Object.freeze(["dev", "main"]);

/** Default protected ref for base/DC AMI builds (issue #1656). */
export const BUILD_AMI_REF = "dev";

export const BASE_AMI_TYPES = Object.freeze([
  "kali",
  "ubuntu",
  "windows",
  "dc",
]);

// GCE guest image builds (issue #505, PLAT-001.10). packer-gcp.yml builds,
// validates, and publishes one guest; no promotion step exists (#2668). The
// order matches the `image_type` choices in .github/workflows/packer-gcp.yml.
export const GCE_IMAGE_TYPES = Object.freeze([
  "ubuntu",
  "kali",
  "dc-prebaked",
]);

/**
 * Build argv for `gh workflow run`. User-controlled values land as
 * literal argv elements; no shell interpolation (ADR-010).
 */
export function buildGhWorkflowRunArgs({ workflow, repo, ref, inputs = {} }) {
  if (typeof workflow !== "string" || workflow.trim() === "") {
    throw new TypeError("buildGhWorkflowRunArgs: workflow is required");
  }
  if (typeof repo !== "string" || repo.trim() === "") {
    throw new TypeError("buildGhWorkflowRunArgs: repo is required");
  }
  if (typeof ref !== "string" || ref.trim() === "") {
    throw new TypeError("buildGhWorkflowRunArgs: ref is required");
  }
  if (!inputs || typeof inputs !== "object" || Array.isArray(inputs)) {
    throw new TypeError("buildGhWorkflowRunArgs: inputs must be an object");
  }
  const args = ["workflow", "run", workflow, "--repo", repo, "--ref", ref];
  for (const [key, value] of Object.entries(inputs)) {
    args.push("-f", `${key}=${String(value)}`);
  }
  return args;
}

export function resolveGhToken(env = process.env) {
  const token = env.GH_TOKEN || env.GITHUB_TOKEN;
  if (typeof token !== "string" || token.trim() === "") {
    throw new Error(
      "GitHub token not configured. Set GH_TOKEN or GITHUB_TOKEN in the MCP environment.",
    );
  }
  return token.trim();
}

function ghOperationLabel(args) {
  if (!Array.isArray(args) || args.length < 2) return "gh";
  return `gh ${args.slice(0, 2).join(" ")}`;
}

function defaultGhRunner(argv, options) {
  return spawnSync("gh", argv, options); // NOSONAR
}

export function ghExec(args, options = {}) {
  if (!Array.isArray(args)) {
    throw new TypeError(
      "gh CLI args must be an argv array, not a shell string.",
    );
  }
  const {
    cwd,
    env = process.env,
    runner = defaultGhRunner,
    timeoutMs = 60000,
    token,
  } = options;
  const ghToken = token ?? resolveGhToken(env);
  const label = ghOperationLabel(args);
  const result = runner(args, {
    cwd,
    encoding: "utf-8",
    timeout: timeoutMs,
    env: { ...env, GH_TOKEN: ghToken, GITHUB_TOKEN: ghToken },
  });
  if (result.error) {
    const wrapped = new Error(`${label}: ${result.error.message}`);
    wrapped.cause = result.error;
    throw wrapped;
  }
  if (result.status !== 0) {
    const stderr = (result.stderr || "").trim();
    const detail = stderr || `exited with status ${result.status}`;
    throw new Error(`${label}: ${detail}`);
  }
  return (result.stdout || "").trim();
}

/**
 * Resolve the repository that workflow dispatches target (ADR-069 rule 4).
 * An explicit GH_REPO in the MCP environment wins. Otherwise use the clone's
 * gh default repository (`gh repo set-default --view`). Do not fall back to
 * `gh repo view`: without a default it selects the upstream remote. When
 * neither value is set, the dispatch fails closed. `options` are the ghExec
 * options; `cwd` defaults to the clone root.
 */
export function resolveGithubRepo(options = {}) {
  const { env = process.env, cwd = CLONE_ROOT } = options;
  const explicit = (env.GH_REPO ?? "").trim();
  const repo =
    explicit ||
    ghExec(["repo", "set-default", "--view"], { ...options, env, cwd });
  if (!repo) {
    throw new Error(
      "GitHub repository not configured. Set GH_REPO=<owner>/<repo> in the MCP environment, or run `gh repo set-default <owner>/<repo>` in the clone.",
    );
  }
  if (!GITHUB_REPO_PATTERN.test(repo)) {
    throw new Error(`GitHub repository must be <owner>/<repo>; got '${repo}'`);
  }
  return repo;
}

function defaultGitRunner(argv, options) {
  return spawnSync("git", argv, options); // NOSONAR
}

/**
 * Resolve the current git branch for workflow `--ref`, mirroring
 * `scripts/ami.sh`. Falls back to `defaultRef` when git is unavailable.
 */
export function resolveGitRef(cwd, options = {}) {
  const { runner = defaultGitRunner, defaultRef = "dev" } = options;
  const result = runner(["rev-parse", "--abbrev-ref", "HEAD"], {
    cwd,
    encoding: "utf-8",
    timeout: 5000,
  });
  if (result.error || result.status !== 0) {
    return defaultRef;
  }
  const ref = (result.stdout || "").trim();
  if (!ref || ref === "HEAD") {
    return defaultRef;
  }
  return ref;
}

/**
 * Resolve + validate the dispatch ref for base/DC AMI build/promote workflows.
 *
 * Base builds and prod promotions run only from a protected ref (dev|main): a
 * feature-branch copy of the workflow could otherwise weaken its own inline
 * protected-ref gate before it runs (#1656). Default to BUILD_AMI_REF (dev) and
 * reject any non-protected ref rather than dispatch the working-tree branch.
 */
export function resolveProtectedAmiRef(ref) {
  const branch = ref ?? BUILD_AMI_REF;
  if (!PROTECTED_AMI_REFS.includes(branch)) {
    throw new Error(
      `AMI workflow ref must be a protected branch (${PROTECTED_AMI_REFS.join(" or ")}); got '${branch}'`,
    );
  }
  return branch;
}

// --- AWS ---

export const LOG_GROUPS = {
  "network-firewall": {
    dev: "/aws/network-firewall/dev-range",
    prod: "/aws/network-firewall/prod-range",
  },
  rds: {
    dev: "/aws/rds/instance/dev-portal-db/postgresql",
    prod: "/aws/rds/instance/prod-portal-db/postgresql",
  },
};

/**
 * Resolve a component shorthand (e.g. "rds") to its CloudWatch
 * log group name, or return the input as-is if it's already a log group path.
 */
export function resolveLogGroup(componentOrPath, env) {
  const entry = LOG_GROUPS[componentOrPath];
  if (entry) {
    return entry[env];
  }
  return componentOrPath;
}

/**
 * Build EC2 describe-instances filters array.
 */
export function buildInstanceFilters({ name_filter, include_terminated } = {}) {
  const filters = [];
  if (name_filter) {
    filters.push({ Name: "tag:Name", Values: [name_filter] });
  }
  const states = ["pending", "running", "stopping", "stopped"];
  if (include_terminated) {
    states.push("shutting-down", "terminated");
  }
  filters.push({ Name: "instance-state-name", Values: states });
  return filters;
}

// --- S3 ---

export const MAX_S3_READ_SIZE = 1024 * 1024; // 1MB

const BINARY_PREFIXES = ["image/", "video/", "audio/"];
const BINARY_TYPES = new Set([
  "application/octet-stream",
  "application/zip",
  "application/gzip",
]);

export function isBinaryContentType(contentType) {
  if (!contentType) return false;
  if (BINARY_TYPES.has(contentType)) return true;
  return BINARY_PREFIXES.some((p) => contentType.startsWith(p));
}

// --- SSM ---

/**
 * Map EC2 PlatformDetails to the correct SSM document name.
 * PlatformDetails values: "Linux/UNIX", "Windows", "Windows with SQL Server", etc.
 */
export function getSsmDocument(platformDetails) {
  if (platformDetails?.toLowerCase().startsWith("windows")) {
    return "AWS-RunPowerShellScript";
  }
  return "AWS-RunShellScript";
}

// --- Per-tool argv builders for the named-vulnerable paths in #763 ---
//
// These exist as pure functions so tests can assert that
// user-controlled values land as literal argv elements without ever
// spawning aws. The handlers in index.js call these and pass the
// result straight to aws()/awsText(). Adding a new
// metacharacter-containing payload to a regression test means
// extending the per-tool test cases in lib.test.js, not editing
// index.js.

/**
 * CloudWatch `logs filter-log-events` argv. The user-supplied
 * `filterPattern` becomes a single argv element; no JSON.stringify
 * wrapping is needed because there is no shell to interpret it.
 */
export function buildFilterLogEventsArgs({ logGroup, filterPattern, limit }) {
  return [
    "logs",
    "filter-log-events",
    "--log-group-name",
    logGroup,
    "--filter-pattern",
    filterPattern,
    "--limit",
    String(limit),
  ];
}

/**
 * Build the `pg.Pool` config for the env-scoped Postgres connection that
 * tunnels through SSM. Issue #1190 — TLS verification was previously
 * disabled (`rejectUnauthorized: false`) to work around the cert/host
 * mismatch caused by tunneling: the cert presented by RDS carries the
 * RDS endpoint in its CN/SAN, but the local node-postgres client
 * connects to `localhost`. The fix preserves verification by setting
 * `servername` on the TLS options to the captured `rdsHost`; Node's
 * `tls.connect` then performs SNI and hostname verification against
 * the real RDS endpoint instead of `localhost`, while the TCP stream
 * still rides the local SSM port forward.
 *
 * The function fails closed: callers must pass a non-empty `rdsHost`
 * captured at tunnel-start time. Reintroducing `rejectUnauthorized:
 * false` requires editing this single helper; the
 * `mcp-ops-tls-strict` adr_guard check backstops accidental
 * regression in any other `mcp/ops/*.js` file.
 *
 * RDS Postgres servers send the full intermediate chain rooted at
 * Amazon Root CA 1, which is present in every mainstream OS root
 * store, so Node's default trust store verifies the chain without a
 * bundled CA. See `mcp/ops/SECURITY.md` § "Database TLS" for the trust
 * model and the procedure to switch to a pinned `ca:` bundle if the
 * default trust store ever proves insufficient.
 */
export function buildPoolConfig({ rdsHost, creds, port }) {
  if (typeof rdsHost !== "string" || rdsHost.trim() === "") {
    throw new TypeError(
      "buildPoolConfig: rdsHost is required (captured at tunnel-start time)",
    );
  }
  if (!creds || typeof creds !== "object") {
    throw new TypeError("buildPoolConfig: creds is required");
  }
  if (typeof port !== "number" || !Number.isInteger(port) || port <= 0) {
    throw new TypeError("buildPoolConfig: port must be a positive integer");
  }
  return {
    host: "localhost",
    port,
    user: creds.username,
    password: creds.password,
    database: creds.dbname,
    ssl: {
      rejectUnauthorized: true,
      // SNI + hostname check fire against the real RDS endpoint, not
      // the localhost target of the SSM port forward.
      servername: rdsHost,
    },
    max: 3,
    connectionTimeoutMillis: 10000,
    idleTimeoutMillis: 30000,
  };
}
