/**
 * jsdom test environment with one fetch implementation.
 *
 * Vitest's jsdom environment keeps Node's `fetch`, `Request`, and `Response`,
 * but replaces `Blob`, `File`, and `FormData` with jsdom's classes. A browser
 * has one implementation of all six. Node's multipart parser builds parts with
 * the global `File` and rejects jsdom's, so a test cannot read a multipart
 * request body. This environment keeps Node's `Blob`, `File`, and `FormData`
 * and uses jsdom for the DOM.
 */
import { builtinEnvironments, type Environment } from "vitest/environments";

const FETCH_BODY_GLOBALS = ["Blob", "File", "FormData"] as const;

const environment: Environment = {
  name: "jsdom-node-fetch",
  viteEnvironment: "client",
  async setup(global: Record<string, unknown>, options) {
    const node = FETCH_BODY_GLOBALS.map((name) => [name, global[name]] as const);
    const jsdom = await builtinEnvironments.jsdom.setup(global, options);
    for (const [name, value] of node) global[name] = value;
    return jsdom;
  },
};

export default environment;
