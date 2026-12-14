/**
 * Vitest's jsdom environment with a correct multipart request body.
 *
 * Vitest keeps Node's `fetch` and `Request` but jsdom's `Blob`, `File`, and
 * `FormData`. Its `Request` copies a jsdom `FormData` into Node's `FormData`
 * and appends each file as a plain Node `Blob`. On Node 24, undici then wraps
 * that `Blob` with the global `File`, which is jsdom's, and the part loses its
 * bytes and its name. This environment appends each file as a Node `File` with
 * its name, type, and bytes, so the request carries what a browser sends.
 */
import { File as NodeFile } from "node:buffer";

import { builtinEnvironments, type Environment } from "vitest/environments";

type Global = Record<string, unknown> & typeof globalThis;

const environment: Environment = {
  name: "jsdom-multipart",
  viteEnvironment: "client",
  async setup(global: Global, options) {
    const NodeFormData = global.FormData;
    const jsdom = await builtinEnvironments.jsdom.setup(global, options);
    const { Blob: DomBlob, File: DomFile, FormData: DomFormData } = global;
    const CompatRequest = global.Request;
    // jsdom keeps a Blob's bytes on its implementation object. Vitest reads
    // them the same way, because jsdom's Blob cannot return them synchronously.
    const impl = Object.getOwnPropertySymbols(Object.getOwnPropertyDescriptors(new DomBlob()))[0];
    // The DOM types do not model Node's `File`, which is a `Blob` at run time.
    const toNodeFile = (blob: Blob) => {
      const bytes = (blob as unknown as Record<symbol, { _buffer: Buffer }>)[impl]._buffer;
      const name = blob instanceof DomFile ? blob.name : "blob";
      return new NodeFile([bytes], name, { type: blob.type }) as unknown as Blob;
    };

    global.Request = class Request extends CompatRequest {
      constructor(input: RequestInfo | URL, init?: RequestInit) {
        if (init?.body instanceof DomFormData) {
          const body = new NodeFormData();
          init.body.forEach((value, name) => body.append(name, value instanceof DomBlob ? toNodeFile(value) : value));
          init = { ...init, body };
        }
        super(input, init);
      }
    };
    return jsdom;
  },
};

export default environment;
