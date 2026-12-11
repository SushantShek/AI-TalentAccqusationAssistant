"use client";

import Link from "next/link";
import { LogOut } from "lucide-react";
import {
  Badge,
  Button,
  buttonVariants,
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
  DescriptionItem,
  DescriptionList,
  SkeletonText,
} from "@interview/ui";
import { ErrorNotice } from "@/components/ErrorNotice";
import { PageHeader } from "@/components/PageHeader";
import { API_BASE_URL } from "@/lib/api/client";
import { useMe } from "@/lib/api/hooks";
import { ROLE_LABELS } from "@/lib/api/labels";
import { useAuth } from "@/lib/auth/AuthProvider";
import { OIDC_CLIENT_ID, OIDC_ISSUER, SIGN_IN_PATH } from "@/lib/auth/config";

function List({ items, mono = false }: { items: string[]; mono?: boolean }) {
  if (items.length === 0) return <span className="text-fg-subtle">None</span>;
  return (
    <span className="flex flex-wrap gap-1">
      {items.map((item) => (
        <Badge key={item} tone="outline" className={mono ? "font-mono" : undefined}>
          {item}
        </Badge>
      ))}
    </span>
  );
}

export default function SettingsPage() {
  const me = useMe();
  const { mode, user, signOut } = useAuth();

  return (
    <>
      <PageHeader
        title="Settings"
        description="Your effective identity as the API sees it, and session controls."
        actions={
          <Button variant="outline" leftIcon={<LogOut className="h-4 w-4" aria-hidden />} onClick={() => void signOut()}>
            Sign out
          </Button>
        }
      />

      <div className="grid gap-4 lg:grid-cols-[2fr_1fr]">
        <Card>
          <CardHeader>
            <CardTitle>Who you are</CardTitle>
            <CardDescription>
              Returned by <code className="font-mono text-xs">GET /api/v1/me</code>; access decisions use these attributes.
            </CardDescription>
          </CardHeader>
          <CardContent>
            {me.isPending ? (
              <SkeletonText lines={6} />
            ) : me.isError ? (
              <ErrorNotice error={me.error} onRetry={() => void me.refetch()} subject="your profile" />
            ) : (
              <DescriptionList>
                <DescriptionItem term="Subject">
                  <span className="font-mono text-xs">{me.data.id}</span>
                </DescriptionItem>
                <DescriptionItem term="Email">{me.data.email ?? <span className="text-fg-subtle">None</span>}</DescriptionItem>
                <DescriptionItem term="Roles">
                  {me.data.roles.length === 0 ? (
                    <span className="text-fg-subtle">None</span>
                  ) : (
                    <span className="flex flex-wrap gap-1">
                      {me.data.roles.map((role) => (
                        <Badge key={role} tone="accent">
                          {ROLE_LABELS[role] ?? role}
                        </Badge>
                      ))}
                    </span>
                  )}
                </DescriptionItem>
                <DescriptionItem term="Clearances">
                  <List items={me.data.clearances} mono />
                </DescriptionItem>
                <DescriptionItem term="Regions">
                  <List items={me.data.regions} mono />
                </DescriptionItem>
                <DescriptionItem term="Business units">
                  <List items={me.data.business_units} />
                </DescriptionItem>
                <DescriptionItem term="Assigned requisitions" className="sm:col-span-2">
                  {me.data.assigned_requisitions.length === 0 ? (
                    <span className="text-fg-subtle">None</span>
                  ) : (
                    <ul className="flex flex-col gap-1">
                      {me.data.assigned_requisitions.map((id) => (
                        <li key={id}>
                          <Link href={`/requisitions/${id}`} className="font-mono text-xs text-accent hover:underline">
                            {id}
                          </Link>
                        </li>
                      ))}
                    </ul>
                  )}
                </DescriptionItem>
              </DescriptionList>
            )}
          </CardContent>
        </Card>

        <Card>
          <CardHeader>
            <CardTitle>Session</CardTitle>
            <CardDescription>How this console authenticates to the API.</CardDescription>
          </CardHeader>
          <CardContent className="flex flex-col gap-4">
            <DescriptionList className="sm:grid-cols-1">
              <DescriptionItem term="Auth mode">
                <Badge tone={mode === "dev" ? "warning" : "success"}>{mode === "dev" ? "Dev principal header" : "OIDC (PKCE)"}</Badge>
              </DescriptionItem>
              <DescriptionItem term="Signed in as">
                <span className="font-mono text-xs">{user?.email ?? user?.id ?? "-"}</span>
              </DescriptionItem>
              <DescriptionItem term="API base URL">
                <span className="font-mono text-xs">{API_BASE_URL}</span>
              </DescriptionItem>
              {mode === "oidc" && (
                <>
                  <DescriptionItem term="Issuer">
                    <span className="font-mono text-xs">{OIDC_ISSUER}</span>
                  </DescriptionItem>
                  <DescriptionItem term="Client">
                    <span className="font-mono text-xs">{OIDC_CLIENT_ID}</span>
                  </DescriptionItem>
                </>
              )}
            </DescriptionList>
            {mode === "dev" && (
              <Link href={SIGN_IN_PATH} className={buttonVariants({ variant: "outline", size: "sm" })}>
                Switch dev principal
              </Link>
            )}
          </CardContent>
        </Card>
      </div>
    </>
  );
}
