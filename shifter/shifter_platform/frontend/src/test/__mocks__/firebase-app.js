import { vi } from "vitest";

// Test double for the Firebase modular app SDK (loaded in production from the
// gstatic CDN). Mapped in via Vitest test-only resolve.alias so the auth
// module's gstatic imports resolve to controllable mocks.
export const initializeApp = vi.fn(() => ({ name: "[DEFAULT]" }));
export const getApps = vi.fn(() => []);
export const getApp = vi.fn(() => ({ name: "[DEFAULT]" }));
