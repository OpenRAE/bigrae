// SSM command tools for the shifter-ops MCP server.
//
// Each tool descriptor is built by its own module-level factory so the
// registrar stays a thin wiring function.

import { z } from "zod";
import { registerTool } from "../policy.js";
import { ok, err } from "../respond.js";
import {
  getSsmDocument,
  buildSsmSendCommandArgs,
} from "../lib.js";
import {
  EnvSchema,
  Ec2Id,
  SsmCommandId,
  DESC_EC2_INSTANCE_ID,
} from "../schemas.js";

function ssmSendCommandTool({ getProfile, aws, getInstancePlatform }) {
  return {
    name: "ssm_send_command",
    klass: "ssm_arbitrary",
    untrusted_inputs: ["command"],
    description:
      "Run a command on an EC2 instance via SSM. Auto-detects OS to use the correct shell (bash for Linux, PowerShell for Windows).",
    schema: {
      env: EnvSchema,
      instance_id: Ec2Id.describe(DESC_EC2_INSTANCE_ID),
      command: z
        .string()
        .describe("Command to execute (shell for Linux, PowerShell for Windows)"),
    },
    handler: async ({ env, instance_id, command }) => {
      try {
        const profile = getProfile(env);
        const platform = getInstancePlatform(profile, instance_id);
        const docName = getSsmDocument(platform);
        const result = aws(
          profile,
          buildSsmSendCommandArgs({
            instanceId: instance_id,
            docName,
            commands: [command],
          })
        );
        const cmdId = result.Command.CommandId;
        return ok(
          `Command sent (${docName}). ID: ${cmdId}\nUse ssm_get_command_output to check results.`
        );
      } catch (e) {
        return err(e);
      }
    },
  };
}

function ssmGetCommandOutputTool({ getProfile, aws }) {
  return {
    name: "ssm_get_command_output",
    klass: "ssm_arbitrary",
    untrusted_source: "ssm_stdout",
    description: "Get the output of a previously sent SSM command",
    schema: {
      env: EnvSchema,
      command_id: SsmCommandId.describe("SSM command ID"),
      instance_id: Ec2Id.describe("EC2 instance ID the command was sent to"),
    },
    handler: async ({ env, command_id, instance_id }) => {
      try {
        const profile = getProfile(env);
        const result = aws(profile, [
          "ssm",
          "get-command-invocation",
          "--command-id",
          command_id,
          "--instance-id",
          instance_id,
        ]);
        return ok(
          `Status: ${result.Status}\n\n--- stdout ---\n${result.StandardOutputContent}\n--- stderr ---\n${result.StandardErrorContent}`
        );
      } catch (e) {
        return err(e);
      }
    },
  };
}

export function registerSsmTools(ctx, deps) {
  registerTool(ctx, ssmSendCommandTool(deps));
  registerTool(ctx, ssmGetCommandOutputTool(deps));
}
