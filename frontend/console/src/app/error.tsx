"use client";

import { useEffect } from "react";
import { Alert, Button } from "@interview/ui";

export default function RootError({ error, reset }: { error: Error & { digest?: string }; reset: () => void }) {
  useEffect(() => {
    console.error(error);
  }, [error]);

  return (
    <div className="mx-auto max-w-xl px-4 py-16">
      <Alert
        tone="danger"
        title="Something went wrong"
        action={
          <Button size="sm" onClick={reset}>
            Try again
          </Button>
        }
      >
        {error.message || "An unexpected error occurred."}
        {error.digest && <span className="mt-1 block font-mono text-xs">Ref {error.digest}</span>}
      </Alert>
    </div>
  );
}
