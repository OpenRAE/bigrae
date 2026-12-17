import { useEffect, useMemo, useRef, useState } from "react";
import { Link, useNavigate, useParams } from "react-router";

import { Loader2 } from "lucide-react";

import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert";

import { useCreateCtfEvent, useCtfEvent, useCtfScenarios, useUpdateCtfEvent } from "@/api/ctfAdmin";
import { ApiError, describeMutationError } from "@/api/errors";
import type { ContentScopeOption, CtfEventDetail, CtfEventWrite } from "@/api/types";
import { contentScopeKey, useContentScopes } from "@/api/scenarios";

import { fromDateTimeLocalValue, toDateTimeLocalValue } from "../format";
import { ctfAdminEventPath, ctfAdminEventsPath } from "../routes";

export const NO_SCENARIO = "__none__";

type LiveNotificationKind = NonNullable<CtfEventWrite["live_notifications"]>[number];

/** Live notification kinds an organizer can select, in display order (CTF-802, ADR-072). */
export const LIVE_NOTIFICATION_OPTIONS: ReadonlyArray<{ kind: LiveNotificationKind; label: string }> = [
  { kind: "messages", label: "Live message alerts" },
  { kind: "challenge_released", label: "New challenge released" },
  { kind: "first_blood", label: "First blood" },
  { kind: "position_changed", label: "Scoreboard position changes" },
  { kind: "range_ready", label: "Range ready" },
];

interface FormState {
  workspace: string;
  name: string;
  description: string;
  public_registration_enabled: boolean;
  event_start: string;
  event_end: string;
  registration_deadline: string;
  scenario_id: string;
  team_mode: boolean;
  team_size_limit: string;
  max_participants: string;
  range_spinup_minutes: string;
  submission_cooldown_seconds: string;
  attempt_limit_mode: string;
  attempt_limit_cooldown_seconds: string;
  auto_cleanup: boolean;
  cleanup_delay_hours: string;
  rules: string;
  reminder_hours: string;
  event_timezone: string;
  capacity_hints: string;
  logo_url: string;
  theme_color: string;
  visible_os_types: string;
  scoreboard_visibility: string;
  rating_visibility: string;
  participant_challenge_stats_visible: boolean;
  submission_history_visible: boolean;
  scoring_mode: string;
  live_notifications: LiveNotificationKind[];
  participant_shared_password: string;
  disable_participant_shared_password: boolean;
}

const EMPTY: FormState = {
  workspace: "",
  name: "",
  description: "",
  public_registration_enabled: false,
  event_start: "",
  event_end: "",
  registration_deadline: "",
  scenario_id: "",
  team_mode: false,
  team_size_limit: "",
  max_participants: "",
  range_spinup_minutes: "30",
  submission_cooldown_seconds: "0",
  attempt_limit_mode: "lockout",
  attempt_limit_cooldown_seconds: "300",
  auto_cleanup: true,
  cleanup_delay_hours: "24",
  rules: "",
  reminder_hours: "24, 1",
  event_timezone: "UTC",
  capacity_hints: "",
  logo_url: "",
  theme_color: "",
  visible_os_types: "kali",
  scoreboard_visibility: "public",
  rating_visibility: "public",
  participant_challenge_stats_visible: false,
  submission_history_visible: true,
  scoring_mode: "standard",
  live_notifications: LIVE_NOTIFICATION_OPTIONS.map((option) => option.kind),
  participant_shared_password: "",
  disable_participant_shared_password: false,
};

function fromEvent(event: CtfEventDetail): FormState {
  return {
    workspace: event.workspace ?? "",
    name: event.name ?? "",
    description: event.description ?? "",
    public_registration_enabled: Boolean(event.public_registration_enabled),
    event_start: toDateTimeLocalValue(event.event_start),
    event_end: toDateTimeLocalValue(event.event_end),
    registration_deadline: toDateTimeLocalValue(event.registration_deadline),
    scenario_id: event.scenario_id ?? "",
    team_mode: Boolean(event.team_mode),
    team_size_limit: event.team_size_limit == null ? "" : String(event.team_size_limit),
    max_participants: event.max_participants == null ? "" : String(event.max_participants),
    range_spinup_minutes: String(event.range_spinup_minutes ?? 30),
    submission_cooldown_seconds: String(event.submission_cooldown_seconds ?? 0),
    attempt_limit_mode: event.attempt_limit_mode || "lockout",
    attempt_limit_cooldown_seconds: String(event.attempt_limit_cooldown_seconds ?? 300),
    auto_cleanup: Boolean(event.auto_cleanup),
    cleanup_delay_hours: String(event.cleanup_delay_hours ?? 24),
    rules: event.rules ?? "",
    reminder_hours: (event.reminder_hours ?? [24, 1]).join(", "),
    event_timezone: event.event_timezone || "UTC",
    capacity_hints: Object.keys(event.capacity_hints ?? {}).length
      ? JSON.stringify(event.capacity_hints, null, 2)
      : "",
    logo_url: event.logo_url ?? "",
    theme_color: event.theme_color ?? "",
    visible_os_types: (event.visible_os_types ?? ["kali"]).join(", "),
    scoreboard_visibility: event.scoreboard_visibility || "public",
    rating_visibility: event.rating_visibility || "public",
    participant_challenge_stats_visible: Boolean(event.participant_challenge_stats_visible),
    submission_history_visible: event.submission_history_visible ?? true,
    scoring_mode: event.scoring_mode || "standard",
    live_notifications: LIVE_NOTIFICATION_OPTIONS.map((option) => option.kind).filter((kind) =>
      (event.live_notifications ?? []).includes(kind),
    ),
    participant_shared_password: "",
    disable_participant_shared_password: false,
  };
}

/** The write-only shared password: turn it off, set a new value, or leave it unchanged. */
function sharedPasswordPayload(state: FormState): Pick<CtfEventWrite, "participant_password_override"> {
  if (state.disable_participant_shared_password) return { participant_password_override: "" };
  if (state.participant_shared_password) return { participant_password_override: state.participant_shared_password };
  return {};
}

function intOrNull(value: string): number | null {
  const trimmed = value.trim();
  if (trimmed === "") return null;
  const parsed = Number(trimmed);
  return Number.isFinite(parsed) ? parsed : null;
}

function intOr(value: string, fallback: number): number {
  return intOrNull(value) ?? fallback;
}

/** Parse "24, 1"-style input into the reminder-hours list (CTF-1005). */
function parseReminderHours(text: string): number[] {
  return text
    .split(",")
    .map((part) => Number.parseInt(part.trim(), 10))
    .filter((n) => Number.isFinite(n) && n > 0 && n <= 720);
}

/** Parse the organizer's capacity-hints JSON; invalid or empty input becomes {}. */
function parseCapacityHints(text: string): Record<string, unknown> {
  if (!text.trim()) return {};
  try {
    const parsed: unknown = JSON.parse(text);
    return parsed && typeof parsed === "object" && !Array.isArray(parsed)
      ? (parsed as Record<string, unknown>)
      : {};
  } catch {
    return {};
  }
}

function toPayload(state: FormState): CtfEventWrite {
  return {
    ...(state.workspace ? { workspace: state.workspace } : {}),
    name: state.name,
    description: state.description,
    public_registration_enabled: state.public_registration_enabled,
    event_start: fromDateTimeLocalValue(state.event_start) ?? "",
    event_end: fromDateTimeLocalValue(state.event_end) ?? "",
    registration_deadline: fromDateTimeLocalValue(state.registration_deadline),
    scenario_id: state.scenario_id,
    team_mode: state.team_mode,
    team_size_limit: intOrNull(state.team_size_limit),
    max_participants: intOrNull(state.max_participants),
    range_spinup_minutes: intOr(state.range_spinup_minutes, 30),
    submission_cooldown_seconds: intOr(state.submission_cooldown_seconds, 0),
    attempt_limit_mode: state.attempt_limit_mode,
    attempt_limit_cooldown_seconds: intOr(state.attempt_limit_cooldown_seconds, 300),
    auto_cleanup: state.auto_cleanup,
    cleanup_delay_hours: intOr(state.cleanup_delay_hours, 24),
    rules: state.rules,
    reminder_hours: parseReminderHours(state.reminder_hours),
    event_timezone: state.event_timezone.trim() || "UTC",
    capacity_hints: parseCapacityHints(state.capacity_hints),
    logo_url: state.logo_url.trim(),
    theme_color: state.theme_color.trim(),
    visible_os_types: state.visible_os_types
      .split(",")
      .map((part) => part.trim().toLowerCase())
      .filter(Boolean),
    scoreboard_visibility: state.scoreboard_visibility,
    rating_visibility: state.rating_visibility,
    participant_challenge_stats_visible: state.participant_challenge_stats_visible,
    submission_history_visible: state.submission_history_visible,
    scoring_mode: state.scoring_mode,
    live_notifications: state.live_notifications,
    ...sharedPasswordPayload(state),
  };
}

/** Render the edit-mode loading / not-found states, or null when the form itself should render. */
export function renderEditLoadState(
  mode: "create" | "edit",
  existing: ReturnType<typeof useCtfEvent>,
): React.ReactNode {
  if (mode !== "edit") return null;
  if (existing.isLoading) {
    return (
      <div className="grid place-items-center py-24 text-muted-foreground">
        <Loader2 className="size-6 animate-spin" aria-label="Loading event" />
      </div>
    );
  }
  if (existing.isError) {
    return (
      <Alert variant="destructive">
        <AlertTitle>Event not found</AlertTitle>
        <AlertDescription>
          This event may have been deleted.{" "}
          <Link className="underline" to={ctfAdminEventsPath()}>
            Back to events
          </Link>
          .
        </AlertDescription>
      </Alert>
    );
  }
  return null;
}

/**
 * Browsers report unparseable number input (like "1e") as an empty value, which
 * would otherwise save as an intentional blank: for team size, unlimited (CTF-505).
 */
function firstUnparsedNumberInput(form: HTMLFormElement): HTMLInputElement | null {
  const inputs = Array.from(form.querySelectorAll<HTMLInputElement>('input[type="number"]'));
  return inputs.find((input) => input.validity.badInput) ?? null;
}

function submitEventForm(
  event: React.FormEvent,
  opts: Readonly<{
    state: FormState;
    mode: "create" | "edit";
    eventId: string;
    create: ReturnType<typeof useCreateCtfEvent>;
    update: ReturnType<typeof useUpdateCtfEvent>;
    navigate: ReturnType<typeof useNavigate>;
  }>,
) {
  event.preventDefault();
  const payload = toPayload(opts.state);
  if (opts.mode === "create") {
    opts.create.mutate(payload, { onSuccess: (result) => opts.navigate(ctfAdminEventPath(result.id)) });
  } else if (opts.eventId) {
    opts.update.mutate(payload, { onSuccess: () => opts.navigate(ctfAdminEventPath(opts.eventId)) });
  }
}

/** Form state, error mapping, and submit plumbing for EventFormPage. */
export function useEventFormState(mode: "create" | "edit") {
  const navigate = useNavigate();
  const params = useParams();
  const eventId = mode === "edit" ? (params.eventId ?? "") : "";

  const existing = useCtfEvent(eventId, mode === "edit");
  const [catalogOffset, setCatalogOffset] = useState(0);
  const [selectedCatalog, setSelectedCatalog] = useState<ContentScopeOption | null>(null);
  const catalogs = useContentScopes(catalogOffset);
  const catalog = selectedCatalog ?? catalogs.data?.results[0] ?? null;
  const listedCatalogs = catalogs.data?.results ?? [];
  const catalogChoices = catalog && !listedCatalogs.some((row) => contentScopeKey(row) === contentScopeKey(catalog))
    ? [catalog, ...listedCatalogs] : listedCatalogs;
  const scenarios = useCtfScenarios(catalog);
  const create = useCreateCtfEvent();
  const update = useUpdateCtfEvent(eventId);
  const mutation = mode === "create" ? create : update;

  const [state, setState] = useState<FormState>(EMPTY);
  const [initialized, setInitialized] = useState(mode === "create");
  const [inputError, setInputError] = useState<string | null>(null);
  const formRef = useRef<HTMLFormElement>(null);

  useEffect(() => {
    if (mode === "edit" && existing.data && !initialized) {
      setState(fromEvent(existing.data));
      setInitialized(true);
    }
  }, [mode, existing.data, initialized]);

  const fieldErrors = useMemo(
    () => (mutation.error instanceof ApiError ? mutation.error.fieldErrors() : {}),
    [mutation.error],
  );

  useEffect(() => {
    if (Object.keys(fieldErrors).length > 0) {
      formRef.current?.querySelector<HTMLElement>('[aria-invalid="true"]')?.focus();
    }
  }, [fieldErrors]);

  const nonFieldError =
    inputError ??
    (Object.keys(fieldErrors).length === 0
      ? describeMutationError(mutation.error, "The event could not be saved.")
      : null);

  function set<K extends keyof FormState>(key: K, value: FormState[K]) {
    setState((prev) => ({ ...prev, [key]: value }));
  }

  function selectCatalog(value: string) {
    setSelectedCatalog(catalogChoices.find((row) => contentScopeKey(row) === value) ?? null);
    setState((previous) => ({ ...previous, scenario_id: "" }));
  }

  function browseCatalogs(offset: number) {
    setSelectedCatalog(catalog);
    setCatalogOffset(offset);
  }

  function firstError(field: string): string | undefined {
    return fieldErrors[field]?.[0];
  }

  function onSubmit(event: React.FormEvent<HTMLFormElement>) {
    const unparsed = firstUnparsedNumberInput(event.currentTarget);
    if (unparsed) {
      event.preventDefault();
      unparsed.focus();
      setInputError(`${unparsed.labels?.[0]?.textContent ?? "A number field"} is not a valid number.`);
      return;
    }
    setInputError(null);
    submitEventForm(event, { state, mode, eventId, create, update, navigate });
  }

  return {
    eventId, existing, scenarios, mutation, state, formRef, nonFieldError, set, firstError, onSubmit, navigate,
    catalog, catalogs, catalogChoices, catalogOffset, selectCatalog, browseCatalogs,
  };
}
