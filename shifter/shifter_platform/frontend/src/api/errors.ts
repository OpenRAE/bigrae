/**
 * Typed wrapper over the shared DRF error envelope
 * (`shared.api.errors`): `{ error: { code, message, details?, request_id? } }`.
 */
import type { components } from "./schema";

/** The generated wire shape of the envelope body. */
export type ApiErrorEnvelope = components["schemas"]["ApiErrorBody"];

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

export class ApiError extends Error {
  readonly status: number;
  readonly code: string;
  readonly details?: Record<string, unknown>;
  readonly requestId?: string;

  constructor(status: number, envelope: ApiErrorEnvelope) {
    super(envelope.message || `API error (${status})`);
    this.name = "ApiError";
    this.status = status;
    this.code = envelope.code;
    this.details = isRecord(envelope.details) ? envelope.details : undefined;
    this.requestId = envelope.request_id;
  }

  /** Normalize `details` into a field -> messages map for form display. */
  fieldErrors(): Record<string, string[]> {
    const out: Record<string, string[]> = {};
    if (!this.details) return out;
    for (const [field, raw] of Object.entries(this.details)) {
      if (Array.isArray(raw)) {
        out[field] = raw.map(String);
      } else if (typeof raw === "string") {
        out[field] = [raw];
      } else if (raw != null) {
        out[field] = [JSON.stringify(raw)];
      }
    }
    return out;
  }
}

export function isApiError(value: unknown): value is ApiError {
  return value instanceof ApiError;
}

/**
 * Render a mutation's `error` into user-facing copy: the server-provided
 * message for a typed `ApiError`, `fallbackMessage` for any other error, or
 * `null` when there is no error. Shared by the mission-control forms that
 * surface a single top-of-form server error (ADR-029: no auto-retry, so this
 * is recomputed on every render from the mutation's current error state).
 */
export function describeMutationError(error: unknown, fallbackMessage: string): string | null {
  if (error instanceof ApiError) return error.message;
  if (error) return fallbackMessage;
  return null;
}
