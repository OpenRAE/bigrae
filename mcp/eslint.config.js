import security from "eslint-plugin-security";

export default [
  {
    files: ["**/*.js"],
    plugins: { security },
    rules: {
      ...Object.fromEntries(
        Object.keys(security.configs.recommended.rules).map((rule) => [rule, "error"]),
      ),
      // Object keys come from Zod-validated enums, internal IDs, or internal
      // iteration. They are not raw user input.
      "security/detect-object-injection": "off",
    },
  },
  {
    files: ["ngfw/tool-surface.test.js"],
    rules: {
      // The test assembles a regular expression from its closed, static tool-name
      // inventory to verify registration syntax; no runtime input reaches it.
      "security/detect-non-literal-regexp": "off",
    },
  },
  {
    files: ["ops/schemas.js"],
    rules: {
      // The reported request validators are anchored, linear character-class
      // patterns with closed maximum shapes; they contain no nested quantifier.
      "security/detect-unsafe-regex": "off",
    },
  },
];
