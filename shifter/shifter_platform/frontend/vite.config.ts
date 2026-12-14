import { fileURLToPath, URL } from "node:url";

import tailwindcss from "@tailwindcss/vite";
import react from "@vitejs/plugin-react";
import { defineConfig } from "vitest/config";

const firebaseTestAliases =
  process.env.VITEST === "true"
    ? [
        {
          find: /^https:\/\/www\.gstatic\.com\/firebasejs\/[^/]+\/firebase-app\.js$/,
          replacement: fileURLToPath(new URL("./src/test/__mocks__/firebase-app.js", import.meta.url)),
        },
        {
          find: /^https:\/\/www\.gstatic\.com\/firebasejs\/[^/]+\/firebase-auth\.js$/,
          replacement: fileURLToPath(new URL("./src/test/__mocks__/firebase-auth.js", import.meta.url)),
        },
      ]
    : [];

// The SPA is served by Django/WhiteNoise from STATIC_ROOT under /static/spa/.
// Vite emits a content-hashed single bundle plus a build manifest; the Django
// SPA host view resolves the entry through the
// WhiteNoise staticfiles manifest. See docs/architecture/spa-cutover-architecture-1300.md.
export default defineConfig({
  base: "/static/spa/",
  plugins: [react(), tailwindcss()],
  resolve: {
    alias: [
      { find: "@", replacement: fileURLToPath(new URL("./src", import.meta.url)) },
      ...firebaseTestAliases,
    ],
  },
  build: {
    outDir: fileURLToPath(new URL("../static/spa", import.meta.url)),
    emptyOutDir: true,
    manifest: true,
    rollupOptions: {
      input: fileURLToPath(new URL("./src/main.tsx", import.meta.url)),
      // Single bundle: avoids WhiteNoise re-hashing breaking split-chunk URLs
      // that are hard-coded inside the JS (the entry+css are resolved via the
      // manifest; there are no other asset references to rewrite).
      output: { inlineDynamicImports: true },
    },
  },
  server: {
    // Dev-only: proxy the API to the Django/Daphne backend so cookies and CSRF
    // behave same-origin during `npm run dev`. SPA-owned page paths are
    // client-routed by Vite's SPA fallback and must
    // NOT be proxied, or the client router never resolves them in dev (#1369).
    proxy: {
      "/api": "http://localhost:8000",
    },
  },
  test: {
    globals: true,
    environment: "./src/test/environment.ts",
    setupFiles: ["./src/test/setup.ts"],
    css: true,
    exclude: ["e2e/**", "node_modules/**", "dist/**"],
    coverage: {
      provider: "v8",
      allowExternal: true,
      reportsDirectory: "./coverage",
      reporter: ["text", ["lcov", { projectRoot: fileURLToPath(new URL("..", import.meta.url)) }]],
      include: [
        "src/**/*.{ts,tsx}",
        fileURLToPath(new URL("../static/js/**/*.js", import.meta.url)),
      ],
      // Only tests, test support, vendor bundles, and the generated OpenAPI
      // projection are excluded. The first-party entrypoint (main.tsx),
      // composition root, and static scripts stay measured (#1526, #3056).
      exclude: [
        "src/**/*.test.{ts,tsx}",
        "src/test/**",
        "src/api/schema.d.ts",
        fileURLToPath(new URL("../static/js/vendor/**", import.meta.url)),
        fileURLToPath(new URL("../static/js/**/*.test.js", import.meta.url)),
        fileURLToPath(new URL("../static/js/__mocks__/**", import.meta.url)),
      ],
      // Absolute non-regression floors for the SPA, each one point under the
      // measured baseline to absorb run-to-run variance (the #1529 convention in
      // docs/dev/testing.md). Scoped to `src/**/*.{ts,tsx}` so static script
      // coverage cannot mask a SPA regression (#3056).
      thresholds: {
        "src/**/*.{ts,tsx}": {
          statements: 79,
          branches: 70,
          functions: 74,
          lines: 81,
        },
      },
    },
  },
});
