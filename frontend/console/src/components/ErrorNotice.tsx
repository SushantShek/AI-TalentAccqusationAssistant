"use client";

import { Alert, Button } from "@interview/ui";
import { ApiError, API_BASE_URL, describeError, NetworkError } from "@/lib/api/client";
import { useAuth } from "@/lib/auth/AuthProvider";

export interface ErrorNoticeProps {
  error: unknown;
  onRetry?: () => void;
  /** What was being loaded, e.g. "the transcript"; used in the 403 wording. */
  subject?: string;
  className?: string;
}

const CLEARANCE_LABELS: Record<string, string> = {
  pii: "PII",
  idv: "IDV",
};

/** Turns an API error into an inline notice: 403 names the missing clearance, 401 offers sign-in. */
export function ErrorNotice({ error, onRetry, subject = "this", className }: ErrorNoticeProps) {
  const { signIn } = useAuth();
  const retry = onRetry ? (
    <Button size="sm" variant="outline" onClick={onRetry}>
      Retry
    </Button>
  ) : undefined;

  if (error instanceof ApiError) {
    if (error.isUnauthorized) {
      return (
        <Alert
          tone="warning"
          title="Your session has expired"
          className={className}
          action={
            <Button size="sm" onClick={() => void signIn()}>
              Sign in
            </Button>
          }
        >
          Sign in again to continue.
        </Alert>
      );
    }
    if (error.isForbidden) {
      const clearance = error.missingClearance;
      return (
        <Alert tone="warning" title="No access" className={className}>
          {clearance
            ? `Viewing ${subject} needs the ${CLEARANCE_LABELS[clearance]} clearance (“${clearance}”), which your account does not hold.`
            : typeof error.detail === "string"
              ? error.detail
              : `Your roles, region or business unit do not allow access to ${subject}.`}
        </Alert>
      );
    }
    if (error.isNotFound) {
      return (
        <Alert tone="neutral" title="Not found" className={className} action={retry}>
          {typeof error.detail === "string" ? error.detail : `Nothing was found for ${subject}.`}
        </Alert>
      );
    }
  }

  if (error instanceof NetworkError) {
    return (
      <Alert tone="danger" title="The API could not be reached" className={className} action={retry}>
        Check that the backend is running at <code className="font-mono text-xs">{API_BASE_URL}</code>.
      </Alert>
    );
  }

  return (
    <Alert tone="danger" title="Something went wrong" className={className} action={retry}>
      {describeError(error)}
    </Alert>
  );
}
