"use client";

import { useEffect } from "react";
import { Alert, Button, Dialog, Input } from "@interview/ui";
import { CopyButton } from "@/components/CopyButton";
import { ErrorNotice } from "@/components/ErrorNotice";
import { useJoinLink } from "@/lib/api/hooks";
import { formatDateTime } from "@/lib/format";

export function JoinLinkDialog({ open, onClose, interviewId }: { open: boolean; onClose: () => void; interviewId: string }) {
  const joinLink = useJoinLink();
  const { mutate, reset } = joinLink;

  useEffect(() => {
    if (open) mutate(interviewId);
    else reset();
  }, [open, interviewId, mutate, reset]);

  return (
    <Dialog
      open={open}
      onClose={onClose}
      title="Join link"
      description="A one-time link for the candidate. Issuing a new one invalidates the previous link."
      footer={<Button onClick={onClose}>Done</Button>}
    >
      {joinLink.isPending || joinLink.isIdle ? (
        <p className="text-sm text-fg-muted">Creating the join link…</p>
      ) : joinLink.isError ? (
        <ErrorNotice error={joinLink.error} onRetry={() => mutate(interviewId)} subject="the join link" />
      ) : (
        <div className="flex flex-col gap-3">
          <div className="flex items-center gap-2">
            <Input readOnly value={joinLink.data.join_url} className="font-mono text-xs" aria-label="Join link" onFocus={(e) => e.currentTarget.select()} />
            <CopyButton value={joinLink.data.join_url} label="Copy link" toastTitle="Join link copied" />
          </div>
          <Alert tone="neutral">Expires {formatDateTime(joinLink.data.expires_at)}. Share it only with the candidate.</Alert>
        </div>
      )}
    </Dialog>
  );
}
