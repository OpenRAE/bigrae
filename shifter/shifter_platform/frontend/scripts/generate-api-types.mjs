/**
 * Generate the SPA API types from the committed OpenAPI artifacts (ADR-040).
 *
 * This is the openapi-typescript CLI output plus one documented transform: a
 * `format: binary` schema becomes `Blob`, so a multipart request body takes the
 * browser file object (https://openapi-ts.dev/node#example-blob-types). Local
 * generation (`npm run gen:types`) and the CI drift gate both run this script.
 */
import { writeFile } from "node:fs/promises";

import openapiTS, { COMMENT_HEADER, astToString } from "openapi-typescript";
import ts from "typescript";

const BLOB = ts.factory.createTypeReferenceNode(ts.factory.createIdentifier("Blob"));
const NULL = ts.factory.createLiteralTypeNode(ts.factory.createNull());

const ARTIFACTS = [
  ["../openapi/v1.json", "src/api/schema.d.ts"],
  ["../openapi/v2.json", "src/api/schema-v2.d.ts"],
];

function binaryAsBlob(schemaObject) {
  if (schemaObject.format === "binary") {
    return schemaObject.nullable ? ts.factory.createUnionTypeNode([BLOB, NULL]) : BLOB;
  }
  return undefined;
}

for (const [source, target] of ARTIFACTS) {
  const ast = await openapiTS(new URL(source, `file://${process.cwd()}/`), { transform: binaryAsBlob });
  await writeFile(target, `${COMMENT_HEADER}${astToString(ast)}`);
}
