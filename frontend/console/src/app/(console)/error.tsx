"use client";

import { useEffect } from "react";
import { Alert, Button } from "@interview/ui";

export default function ConsoleError({ error, reset }: { error: Error & { digest?: string }; reset: () => void }) {
  useEffect(() => {
    console.error(error);
  }, [error]);

  return (
    <Alert
      tone="danger"
      title="This page failed to render"
      action={
        <Button size="sm" onClick={reset}>
          Try again
        </Button>
      }
    >
      {error.message || "An unexpected error occurred."}
    </Alert>
  );
}
