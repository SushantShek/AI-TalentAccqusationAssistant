"use client";

import { useEffect, type ReactNode } from "react";
import { usePathname, useRouter } from "next/navigation";
import { Spinner } from "@interview/ui";
import { useAuth } from "@/lib/auth/AuthProvider";
import { SIGN_IN_PATH } from "@/lib/auth/config";

/** Renders children only for an authenticated session; otherwise sends the user to sign in. */
export function AuthGate({ children }: { children: ReactNode }) {
  const { status } = useAuth();
  const router = useRouter();
  const pathname = usePathname();

  useEffect(() => {
    if (status !== "unauthenticated") return;
    const next = `${pathname}${window.location.search}`;
    router.replace(`${SIGN_IN_PATH}?next=${encodeURIComponent(next)}`);
  }, [status, pathname, router]);

  if (status !== "authenticated") {
    return (
      <div className="flex min-h-[60vh] items-center justify-center">
        <Spinner label={status === "loading" ? "Restoring your session" : "Redirecting to sign in"} />
      </div>
    );
  }
  return <>{children}</>;
}
