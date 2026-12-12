// GitHub Actions workflow-dispatch helpers for the shifter-ops MCP
// server (GCE guest image builds — issue #505, PLAT-001.10).
//
// User-controlled values land as literal argv elements via
// buildGhWorkflowRunArgs; no shell interpolation (ADR-010). The GitHub
// token stays child-environment-only (resolved inside ghExec). The target
// repository comes from GH_REPO or the clone's gh default repository
// (resolveGithubRepo, ADR-069); a dispatch without one fails closed.

import {
  buildGhWorkflowRunArgs,
  ghExec,
  resolveGithubRepo,
  resolveProtectedImageRef,
} from "./lib.js";

// GCE guest image builds (issue #505, PLAT-001.10). The dispatch `--ref` is
// the single source of truth for the built branch and is restricted to
// dev/main before dispatch (#1656): a feature-branch copy of the workflow
// could otherwise weaken its own inline protected-ref gate. The GCE workflows
// check out the dispatched ref (github.sha) rather than a separate free-form
// input, so the branch reported here is the branch actually built.
export function triggerGceImageWorkflow({
  workflow,
  inputs,
  ref,
  actionsPath,
}, ghOptions = {}) {
  const branch = resolveProtectedImageRef(ref);
  const repo = resolveGithubRepo(ghOptions);
  ghExec(
    buildGhWorkflowRunArgs({
      workflow,
      repo,
      ref: branch,
      inputs,
    }),
    ghOptions,
  );
  return (
    `Triggered ${workflow} for ${inputs.image_type} on ref ${branch}. ` +
    `View at: https://github.com/${repo}/actions/workflows/${actionsPath}`
  );
}
