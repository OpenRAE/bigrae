import js from "@eslint/js";
import jsxA11yX from "eslint-plugin-jsx-a11y-x";
import react from "eslint-plugin-react";
import reactHooks from "eslint-plugin-react-hooks";
import security from "eslint-plugin-security";
import globals from "globals";
import tseslint from "typescript-eslint";

const SPA_TS_FILES = ["frontend/src/**/*.{ts,tsx}"];

export default tseslint.config(
  {
    ignores: [
      "frontend/dist",
      "frontend/coverage",
      "frontend/playwright-report",
      "frontend/test-results",
      "frontend/src/api/schema.d.ts",
      "static/js/vendor/**",
    ],
  },
  js.configs.recommended,
  ...tseslint.configs.recommended.map((config) => ({
    ...config,
    files: config.files ?? SPA_TS_FILES,
  })),
  {
    files: SPA_TS_FILES,
    languageOptions: {
      ecmaVersion: 2022,
      sourceType: "module",
      globals: { ...globals.browser },
      parserOptions: { ecmaFeatures: { jsx: true } },
    },
    plugins: {
      react,
      "react-hooks": reactHooks,
      "jsx-a11y-x": jsxA11yX,
    },
    settings: { react: { version: "detect" } },
    rules: {
      ...react.configs.flat.recommended.rules,
      ...react.configs.flat["jsx-runtime"].rules,
      ...reactHooks.configs.recommended.rules,
      ...jsxA11yX.configs.recommended.rules,
      "@typescript-eslint/no-unused-vars": ["error", { argsIgnorePattern: "^_", varsIgnorePattern: "^_" }],
    },
  },
  {
    files: ["frontend/src/**/*.test.{ts,tsx}", "frontend/src/test/**/*.{ts,tsx}"],
    languageOptions: { globals: { ...globals.node } },
  },
  {
    files: ["static/js/**/*.js"],
    ignores: ["static/js/**/*.test.js", "static/js/__mocks__/**"],
    plugins: { security },
    languageOptions: {
      globals: {
        ...globals.browser,
        // xterm.js globals loaded via script tags
        Terminal: "readonly",
        FitAddon: "readonly",
        WebLinksAddon: "readonly",
      },
    },
    rules: {
      ...security.configs.recommended.rules,
      "no-unused-vars": ["error", { argsIgnorePattern: "^_", varsIgnorePattern: "^init" }],
    },
  },
);
