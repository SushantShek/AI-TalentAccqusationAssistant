"use client";

import { Suspense, useEffect, useRef, useState } from "react";
import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { Alert, buttonVariants, Spinner } from "@interview/ui";
import { useAuth } from "@/lib/auth/AuthProvider";
import { SIGN_IN_PATH } from "@/lib/auth/config";

export default function CallbackPage() {
  return (
    <Suspense fallback={<Spinner label="Completing sign-in" className="mx-auto" />}>
      <Callback />
    </Suspense>
  );
}

function Callback() {
  const params = useSearchParams();
  const router = useRouter();
  const { handleCallback } = useAuth();
  const [error, setError] = useState<string | null>(null);
  const started = useRef(false);

  useEffect(() => {
    // The PKCE state is single-use; guard against StrictMode's double effect run.
    if (started.current) return;
    started.current = true;
    handleCallback(new URLSearchParams(params.toString()))
      .then((returnTo) => router.replace(returnTo))
      .catch((err: unknown) => setError(err instanceof Error ? err.message : "Sign-in failed."));
  }, [handleCallback, params, router]);

  if (error) {
    return (
      <div className="w-full">
        <Alert
          tone="danger"
          title="Sign-in could not be completed"
          action={
            <Link href={SIGN_IN_PATH} className={buttonVariants({ size: "sm", variant: "outline" })}>
              Try again
            </Link>
          }
        >
          {error}
        </Alert>
      </div>
    );
  }
  return <Spinner label="Completing sign-in" className="mx-auto" />;
}
