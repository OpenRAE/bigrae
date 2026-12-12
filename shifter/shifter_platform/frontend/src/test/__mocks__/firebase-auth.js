import { vi } from "vitest";

// Test double for the Firebase modular auth SDK. Each export is a vi.fn mock so
// tests can drive sign-in, registration, email-verification, and TOTP MFA flows
// and assert how the auth module reacts.
export const inMemoryPersistence = { type: "NONE" };

// onAuthStateChanged stores the most recent observer so a test can simulate the
// SDK firing an auth-state change.
export let lastAuthObserver = null;
export const onAuthStateChanged = vi.fn((auth, observer) => {
  lastAuthObserver = observer;
  return () => {};
});

// Shared auth instance so a test can mutate currentUser after the module under
// test has captured the reference at import time.
export const authInstance = { currentUser: null };
export const getAuth = vi.fn(() => authInstance);
export const setPersistence = vi.fn(async () => {});
export const signInWithEmailAndPassword = vi.fn(async () => ({ user: {} }));
export const signOut = vi.fn(async () => {});
export const reload = vi.fn(async () => {});
export const sendEmailVerification = vi.fn(async () => {});
export const multiFactor = vi.fn(() => ({
  enrolledFactors: [],
  getSession: vi.fn(async () => ({ session: "s" })),
  enroll: vi.fn(async () => {}),
}));
export const getMultiFactorResolver = vi.fn(() => ({
  hints: [],
  resolveSignIn: vi.fn(async () => ({ user: {} })),
}));
export const TotpMultiFactorGenerator = {
  FACTOR_ID: "totp",
  generateSecret: vi.fn(async () => ({
    generateQrCodeUrl: () => "otpauth://totp/Shifter",
    secretKey: "SECRETKEY234567",
  })),
  assertionForEnrollment: vi.fn(() => ({ assertion: "enroll" })),
  assertionForSignIn: vi.fn(() => ({ assertion: "signin" })),
};
