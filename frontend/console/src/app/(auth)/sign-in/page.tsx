"use client";

import { Suspense, useEffect, useMemo, useState } from "react";
import { useRouter, useSearchParams } from "next/navigation";
import { ShieldCheck } from "lucide-react";
import {
  Alert,
  Badge,
  Button,
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
  Field,
  Spinner,
  Textarea,
  cn,
} from "@interview/ui";
import { useAuth } from "@/lib/auth/AuthProvider";
import { OIDC_ISSUER } from "@/lib/auth/config";
import { DEV_PRESETS, type DevClearance, type DevPrincipal, type DevRole } from "@/lib/auth/dev";

function safeNext(value: string | null): string {
  if (!value || !value.startsWith("/") || value.startsWith("//")) return "/";
  return value;
}

export default function SignInPage() {
  return (
    <Suspense fallback={<Spinner label="Loading sign-in" className="mx-auto" />}>
      <SignIn />
    </Suspense>
  );
}

function SignIn() {
  const params = useSearchParams();
  const next = safeNext(params.get("next"));
  const { mode, status, error, signIn } = useAuth();
  const router = useRouter();

  useEffect(() => {
    if (status === "authenticated") router.replace(next);
  }, [status, next, router]);

  if (status === "loading") return <Spinner label="Restoring your session" className="mx-auto" />;

  return (
    <div className="flex w-full flex-col gap-6">
      <div className="flex items-center gap-3">
        <span className="flex h-10 w-10 items-center justify-center rounded-lg bg-accent text-accent-fg">
          <ShieldCheck className="h-5 w-5" aria-hidden />
        </span>
        <div>
          <h1 className="text-xl font-semibold tracking-tight">Interview Console</h1>
          <p className="text-sm text-fg-muted">Recruiter, reviewer and compliance access</p>
        </div>
      </div>

      {error && <Alert tone="warning">{error}</Alert>}

      {mode === "dev" ? (
        <DevRolePicker next={next} />
      ) : (
        <Card>
          <CardHeader>
            <CardTitle>Sign in</CardTitle>
            <CardDescription>
              You will be redirected to the identity provider at{" "}
              <code className="font-mono text-xs">{OIDC_ISSUER}</code>.
            </CardDescription>
          </CardHeader>
          <CardContent>
            <Button onClick={() => void signIn(next)}>Continue with single sign-on</Button>
          </CardContent>
        </Card>
      )}
    </div>
  );
}

function DevRolePicker({ next }: { next: string }) {
  const { setDevPrincipal } = useAuth();
  const router = useRouter();
  const [role, setRole] = useState<DevRole>("recruiter");
  const [clearances, setClearances] = useState<DevClearance[]>(DEV_PRESETS[0].principal.clearances);
  const [assigned, setAssigned] = useState("");

  const preset = useMemo(() => DEV_PRESETS.find((p) => p.role === role) ?? DEV_PRESETS[0], [role]);

  const choose = (nextRole: DevRole) => {
    setRole(nextRole);
    const p = DEV_PRESETS.find((item) => item.role === nextRole);
    if (p) setClearances(p.principal.clearances);
  };

  const toggleClearance = (clearance: DevClearance) =>
    setClearances((prev) => (prev.includes(clearance) ? prev.filter((c) => c !== clearance) : [...prev, clearance]));

  const submit = () => {
    const principal: DevPrincipal = {
      ...preset.principal,
      clearances,
      assigned_requisitions: assigned
        .split(/[\s,]+/)
        .map((s) => s.trim())
        .filter(Boolean),
    };
    setDevPrincipal(principal);
    router.replace(next);
  };

  return (
    <Card>
      <CardHeader>
        <div className="flex items-center gap-2">
          <CardTitle>Choose a dev principal</CardTitle>
          <Badge tone="warning" size="sm">
            NEXT_PUBLIC_AUTH_MODE=dev
          </Badge>
        </div>
        <CardDescription>
          The API accepts an <code className="font-mono text-xs">X-Dev-Principal</code> header in dev mode. Presets
          mirror the Keycloak dev realm users.
        </CardDescription>
      </CardHeader>
      <CardContent className="flex flex-col gap-5">
        <fieldset className="flex flex-col gap-2">
          <legend className="mb-1 text-sm font-medium">Role</legend>
          <div className="grid gap-2 sm:grid-cols-2">
            {DEV_PRESETS.map((item) => {
              const selected = item.role === role;
              return (
                <label
                  key={item.role}
                  className={cn(
                    "flex cursor-pointer flex-col gap-1 rounded-lg border p-3 text-left transition-colors",
                    "has-[:focus-visible]:ring-2 has-[:focus-visible]:ring-focus",
                    selected ? "border-accent bg-accent-soft" : "border-border hover:bg-surface-sunken",
                  )}
                >
                  <span className="flex items-center gap-2">
                    <input
                      type="radio"
                      name="dev-role"
                      value={item.role}
                      checked={selected}
                      onChange={() => choose(item.role)}
                      className="h-4 w-4 accent-[var(--ui-accent)]"
                    />
                    <span className="text-sm font-semibold">{item.title}</span>
                  </span>
                  <span className="text-xs text-fg-muted">{item.description}</span>
                  <span className="mt-1 flex flex-wrap gap-1">
                    {item.principal.regions.map((r) => (
                      <Badge key={r} size="sm">
                        {r}
                      </Badge>
                    ))}
                    {item.principal.business_units.map((bu) => (
                      <Badge key={bu} size="sm" tone="outline">
                        {bu}
                      </Badge>
                    ))}
                  </span>
                </label>
              );
            })}
          </div>
        </fieldset>

        <fieldset className="flex flex-col gap-2">
          <legend className="mb-1 text-sm font-medium">Clearances</legend>
          <div className="flex flex-wrap gap-4">
            {(["pii", "idv"] as DevClearance[]).map((clearance) => (
              <label key={clearance} className="flex items-center gap-2 text-sm">
                <input
                  type="checkbox"
                  checked={clearances.includes(clearance)}
                  onChange={() => toggleClearance(clearance)}
                  className="h-4 w-4 accent-[var(--ui-accent)]"
                />
                <span className="font-mono text-xs">{clearance}</span>
                <span className="text-fg-muted">
                  {clearance === "pii" ? "transcripts and recordings" : "ID-check verdicts and frames"}
                </span>
              </label>
            ))}
          </div>
        </fieldset>

        <Field
          label="Assigned requisitions"
          hint="Optional. Requisition ids (comma or newline separated) for reviewer and hiring-manager scope checks."
        >
          <Textarea value={assigned} onChange={(e) => setAssigned(e.target.value)} rows={2} className="font-mono text-xs" />
        </Field>

        <div className="flex items-center justify-between gap-3">
          <p className="text-xs text-fg-subtle">
            Principal id <code className="font-mono">{preset.principal.id}</code>
          </p>
          <Button onClick={submit}>Continue as {preset.title}</Button>
        </div>
      </CardContent>
    </Card>
  );
}
