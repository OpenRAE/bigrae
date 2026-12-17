// GitHub Actions image tools for the shifter-ops MCP server: GCE guest image
// builds (issue #505, PLAT-001.10; #2668). AWS AMI build and promotion tools
// are retired with their workflows (ADR-073, #3047). The workflow-dispatch
// mechanics live in github-actions.js (injected via deps).

import { registerTool } from "../policy.js";
import { ok, err } from "../respond.js";
import { GceImageTypeSchema, SafePath } from "../schemas.js";

function registerBuildGceImage(ctx, { triggerGceImageWorkflow }) {
  registerTool(ctx, {
    name: "build_gce_image",
    klass: "infra_mutation",
    description:
      "Trigger packer-gcp.yml to build, validate, and publish a GCE guest image. Requires GH_TOKEN or GITHUB_TOKEN.",
    schema: {
      image_type: GceImageTypeSchema,
      ref: SafePath.optional().describe(
        "Protected branch to build from (dev or main; default dev)",
      ),
    },
    handler: async ({ image_type, ref }) => {
      try {
        return ok(
          triggerGceImageWorkflow({
            workflow: "packer-gcp.yml",
            inputs: { image_type },
            ref,
            actionsPath: "packer-gcp.yml",
          }),
        );
      } catch (e) {
        return err(e);
      }
    },
  });
}

export function registerImagesTools(ctx, deps) {
  registerBuildGceImage(ctx, deps);
}
