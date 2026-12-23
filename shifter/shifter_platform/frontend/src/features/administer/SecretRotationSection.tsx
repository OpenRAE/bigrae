import { useState, type FormEvent } from "react";

import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Skeleton } from "@/components/ui/skeleton";

import {
  useResetSecretRotation,
  useRotateSecretNow,
  useSecretRotationSettings,
  useUpdateSecretRotation,
  type RotationInterval,
  type SecretRotationTargetStatus,
} from "./secretRotationApi";

const TARGET_LABELS: Record<string, { title: string; description: string }> = {
  database: {
    title: "Database master password",
    description: "RDS-managed master credential in AWS Secrets Manager.",
  },
  cognito: {
    title: "Cognito client secret",
    description: "Portal OIDC client secret bundle rotated with two-secret overlap.",
  },
  django: {
    title: "Django signing key",
    description: "Staged Django SECRET_KEY rotation with fallback signing key overlap.",
  },
  "field-encryption": {
    title: "Field encryption key",
    description: "MultiFernet key ring rotation with batch re-encryption before retiring old keys.",
  },
  "guacamole-json-auth": {
    title: "Guacamole JSON-auth key",
    description: "Hex signing key rotated with coordinated Guacamole and portal refresh.",
  },
  "guacamole-db": {
    title: "Guacamole database password",
    description: "Cloud SQL guacamole_admin password rotated with runtime secret refresh.",
  },
  "openfga-preshared": {
    title: "OpenFGA preshared keys",
    description: "Zero-downtime rotation using OpenFGA's overlapping preshared key list.",
  },
  redis: {
    title: "Redis AUTH string",
    description: "Standard Memorystore Redis AUTH string (requires Memorystore Cluster IAM auth for zero-downtime rotation).",
  },
  "dc-domain-password": {
    title: "DC domain password",
    description:
      "Seed secret for Windows domain controllers. Updating the secret store alone does not rotate live controllers.",
  },
};

const STARTUP_BOUND_TARGETS = new Set([
  "cognito",
  "django",
  "field-encryption",
  "guacamole-json-auth",
  "guacamole-db",
  "openfga-preshared",
]);

function formatInterval(value: RotationInterval): string {
  return value === "never" ? "Never" : `${value} days`;
}

function initialDaysInput(item: SecretRotationTargetStatus): string {
  if (item.effective !== "never") {
    return String(item.effective);
  }
  return item.baseline === "never" ? "30" : String(item.baseline);
}

function formatLastRotation(item: SecretRotationTargetStatus): string {
  if (item.last_rotation_status === "pending") {
    return "Pending verification";
  }
  if (item.last_rotation_status === "failed") {
    return item.last_rotation_error_code ? `Failed (${item.last_rotation_error_code})` : "Failed";
  }
  return item.last_rotated_at ?? "Not recorded";
}

function rotationErrorMessage(localError: string | null, mutationError: unknown): string {
  if (localError) {
    return localError;
  }
  return mutationError instanceof Error ? mutationError.message : "Try again.";
}

function SecretRotationCard({ item }: { readonly item: SecretRotationTargetStatus }) {
  const meta = TARGET_LABELS[item.target] ?? {
    title: item.target,
    description: "Managed portal secret rotation target.",
  };
  const capability = item.capability ?? "supported";
  const supported = capability === "supported";
  const [mode, setMode] = useState<"days" | "never">(item.effective === "never" ? "never" : "days");
  const [daysInput, setDaysInput] = useState<string>(() => initialDaysInput(item));
  const [localError, setLocalError] = useState<string | null>(null);

  const update = useUpdateSecretRotation(item.target);
  const reset = useResetSecretRotation(item.target);
  const rotate = useRotateSecretNow(item.target);

  const busy = !supported || update.isPending || reset.isPending || rotate.isPending;
  const mutationError = update.error ?? reset.error ?? rotate.error;

  const minDays = STARTUP_BOUND_TARGETS.has(item.target) ? 2 : 1;
  const handleSubmit = (event: FormEvent) => {
    event.preventDefault();
    if (!supported) {
      return;
    }
    setLocalError(null);
    if (mode === "never") {
      update.mutate({ expected_revision: item.revision, interval: "never" });
      return;
    }
    const parsed = Number(daysInput);
    if (!Number.isInteger(parsed) || parsed < minDays || parsed > 365) {
      setLocalError(
        minDays > 1
          ? `Enter a whole number of days between ${minDays} and 365 (daily refresh overlap).`
          : "Enter a whole number of days between 1 and 365.",
      );
      return;
    }
    update.mutate({ expected_revision: item.revision, interval: parsed });
  };

  return (
    <Card data-testid={`secret-rotation-card-${item.target}`}>
      <CardHeader>
        <CardTitle>{meta.title}</CardTitle>
        <CardDescription>{meta.description}</CardDescription>
      </CardHeader>
      <CardContent className="space-y-4">
        <dl className="grid grid-cols-2 gap-3 text-sm sm:grid-cols-3">
          <div>
            <dt className="text-muted-foreground">Default</dt>
            <dd className="font-medium">{formatInterval(item.baseline)}</dd>
          </div>
          <div>
            <dt className="text-muted-foreground">Effective</dt>
            <dd className="font-medium">
              {formatInterval(item.effective)} ({item.effective_source === "runtime" ? "UI override" : "deployment"})
            </dd>
          </div>
          <div>
            <dt className="text-muted-foreground">Last rotation</dt>
            <dd className="font-medium">{formatLastRotation(item)}</dd>
          </div>
        </dl>

        {!supported && (
          <Alert>
            <AlertTitle>{capability === "not_applicable" ? "Not applicable" : "Automatic rotation unavailable"}</AlertTitle>
            <AlertDescription>
              {item.capability_reason || "This secret does not support automatic rotation on this backend."}
            </AlertDescription>
          </Alert>
        )}

        {(localError || mutationError) && (
          <Alert variant="destructive">
            <AlertTitle>Rotation update failed</AlertTitle>
            <AlertDescription>{rotationErrorMessage(localError, mutationError)}</AlertDescription>
          </Alert>
        )}

        <form className="space-y-3" onSubmit={handleSubmit}>
          <div className="flex flex-wrap items-center gap-4">
            <label className="flex items-center gap-2 text-sm">
              <input
                type="radio"
                name={`rotation-mode-${item.target}`}
                checked={mode === "days"}
                onChange={() => setMode("days")}
                disabled={busy}
              />{" "}
              Rotate every (days)
            </label>
            <label className="flex items-center gap-2 text-sm">
              <input
                type="radio"
                name={`rotation-mode-${item.target}`}
                checked={mode === "never"}
                onChange={() => setMode("never")}
                disabled={busy}
              />{" "}
              Never
            </label>
          </div>

          {mode === "days" && (
            <div className="max-w-44 space-y-1">
              <Label htmlFor={`rotation-days-${item.target}`}>Interval (days)</Label>
              <Input
                id={`rotation-days-${item.target}`}
                type="number"
                min={minDays}
                max={365}
                step={1}
                value={daysInput}
                onChange={(event) => setDaysInput(event.target.value)}
                disabled={busy}
              />
            </div>
          )}

          <div className="flex flex-wrap gap-2">
            <Button type="submit" disabled={busy}>
              Save interval
            </Button>
            {item.override !== null && (
              <Button
                type="button"
                variant="outline"
                disabled={busy}
                onClick={() => reset.mutate({ expected_revision: item.revision })}
              >
                Reset to default
              </Button>
            )}
            <Button
              type="button"
              variant="secondary"
              disabled={busy}
              onClick={() => rotate.mutate()}
            >
              Rotate now
            </Button>
          </div>
        </form>
      </CardContent>
    </Card>
  );
}

export function SecretRotationSection() {
  const settings = useSecretRotationSettings();

  return (
    <section className="space-y-4" aria-labelledby="secret-rotation-heading">
      <div>
        <h2 id="secret-rotation-heading" className="text-xl font-semibold">
          Secret rotation
        </h2>
        <p className="mt-2 text-sm text-muted-foreground">
          Set an automatic rotation interval in days (1–365) or Never for each supported portal secret. You can also
          start an immediate rotation at any time, including when automatic rotation is set to Never.
        </p>
      </div>

      {settings.isLoading && <Skeleton className="h-40 w-full" aria-label="Loading secret rotation settings" />}

      {settings.isError && (
        <Alert variant="destructive">
          <AlertTitle>Could not load secret rotation settings</AlertTitle>
          <AlertDescription>Refresh the page to try again.</AlertDescription>
        </Alert>
      )}

      {settings.data && (
        <div className="grid gap-4 xl:grid-cols-2">
          {settings.data.targets.map((item) => (
            <SecretRotationCard key={`${item.target}:${item.revision}`} item={item} />
          ))}
        </div>
      )}
    </section>
  );
}
