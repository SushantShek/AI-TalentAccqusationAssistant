"use client";

import { useState } from "react";
import { RefreshCw, ShieldAlert, ShieldCheck } from "lucide-react";
import { Alert, Badge, Button, Card, CardContent, DescriptionItem, DescriptionList, EmptyState, Field, SkeletonText, Textarea, useToast } from "@interview/ui";
import { ErrorNotice } from "@/components/ErrorNotice";
import { ApiError, describeError } from "@/lib/api/client";
import { useIdv, useIdvDecision } from "@/lib/api/hooks";
import { IDV_VERDICT_LABELS } from "@/lib/api/labels";
import type { IdvVerdictKind } from "@/lib/api/types";
import { formatDateTime, formatPercent, truncateMiddle } from "@/lib/format";

const VERDICT_TONE: Record<IdvVerdictKind, "success" | "danger" | "warning"> = { pass: "success", fail: "danger", needs_review: "warning" };

export function IdvTab({ interviewId, canDecide }: { interviewId: string; canDecide: boolean }) {
  const idv = useIdv(interviewId);
  const decide = useIdvDecision(interviewId);
  const { toast } = useToast();
  const [note, setNote] = useState("");

  if (idv.isPending) return <SkeletonText lines={6} />;

  if (idv.isError) {
    if (idv.error instanceof ApiError && idv.error.isForbidden) {
      return (
        <Alert tone="warning" title="Needs IDV clearance" icon={<ShieldAlert className="h-4 w-4 text-warning" aria-hidden />}>
          ID-check verdicts and captured frames are only shown to accounts holding the <code className="font-mono text-xs">idv</code> clearance for this region and business unit.
        </Alert>
      );
    }
    if (idv.error instanceof ApiError && idv.error.isNotFound) {
      return <EmptyState compact icon={<ShieldCheck className="h-7 w-7" />} title="No ID check yet" description="The check runs after consent, before the first question." />;
    }
    return <ErrorNotice error={idv.error} onRetry={() => void idv.refetch()} subject="the ID check" />;
  }

  const check = idv.data;
  const hasFrames = Boolean(check.id_frame_url || check.selfie_frame_url);

  const submit = (decision: "confirmed" | "rejected") =>
    decide.mutate(
      { decision, note: note.trim() || null },
      {
        onSuccess: () => toast({ title: decision === "confirmed" ? "ID check confirmed" : "ID check rejected", tone: decision === "confirmed" ? "success" : "warning" }),
        onError: (error) => toast({ title: "Decision not recorded", description: describeError(error), tone: "danger" }),
      },
    );

  return (
    <div className="grid gap-4 lg:grid-cols-[1fr_1fr]">
      <Card>
        <CardContent className="flex flex-col gap-4 p-5">
          <div className="flex flex-wrap items-center gap-2">
            <Badge tone={VERDICT_TONE[check.verdict]} className="text-sm">
              {IDV_VERDICT_LABELS[check.verdict] ?? check.verdict}
            </Badge>
            <span className="text-xs text-fg-muted">
              Attempt {check.attempt} · {check.provider} · {formatDateTime(check.created_at)}
            </span>
          </div>
          <DescriptionList>
            <DescriptionItem term="Match score">{check.match_score != null ? formatPercent(check.match_score, 1) : "Not provided"}</DescriptionItem>
            <DescriptionItem term="Payload hash">
              <span className="font-mono text-xs" title={check.payload_hash}>
                {check.payload_hash ? truncateMiddle(check.payload_hash, 10, 6) : "-"}
              </span>
            </DescriptionItem>
            <DescriptionItem term="Reason codes" className="sm:col-span-2">
              {check.reason_codes.length === 0 ? (
                <span className="text-fg-subtle">None</span>
              ) : (
                <span className="flex flex-wrap gap-1">
                  {check.reason_codes.map((code) => (
                    <Badge key={code} tone="outline" className="font-mono">
                      {code}
                    </Badge>
                  ))}
                </span>
              )}
            </DescriptionItem>
          </DescriptionList>

          {check.reviewer_decision ? (
            <Alert tone={check.reviewer_decision === "confirmed" ? "success" : "danger"} title={check.reviewer_decision === "confirmed" ? "Confirmed by a reviewer" : "Rejected by a reviewer"}>
              {check.reviewer_id && <span className="font-mono text-xs">{check.reviewer_id}</span>}
              {check.reviewer_decision === "rejected" && " The report stays blocked from publishing."}
            </Alert>
          ) : canDecide ? (
            <div className="flex flex-col gap-3 border-t border-border pt-4">
              <p className="text-sm font-medium">Record your decision</p>
              <p className="text-xs text-fg-muted">Publishing is blocked until a human confirms the check. The decision, provider payload hash and frame keys are written to the audit log.</p>
              <Field label="Note" hint="Optional; recorded with the decision.">
                <Textarea value={note} onChange={(e) => setNote(e.target.value)} rows={2} />
              </Field>
              <div className="flex flex-wrap gap-2">
                <Button onClick={() => submit("confirmed")} loading={decide.isPending && decide.variables?.decision === "confirmed"} disabled={decide.isPending}>
                  Confirm identity
                </Button>
                <Button variant="danger" onClick={() => submit("rejected")} loading={decide.isPending && decide.variables?.decision === "rejected"} disabled={decide.isPending}>
                  Reject
                </Button>
              </div>
            </div>
          ) : (
            <Alert tone="neutral">Awaiting a recruiter or reviewer decision.</Alert>
          )}
        </CardContent>
      </Card>

      <Card>
        <CardContent className="flex flex-col gap-3 p-5">
          <div className="flex items-center justify-between">
            <p className="text-sm font-medium">Captured frames</p>
            {hasFrames && (
              <Button variant="ghost" size="sm" onClick={() => void idv.refetch()} leftIcon={<RefreshCw className="h-4 w-4" aria-hidden />}>
                Refresh links
              </Button>
            )}
          </div>
          {hasFrames ? (
            <>
              <div className="grid grid-cols-2 gap-3">
                {check.id_frame_url && <Frame url={check.id_frame_url} label="ID document" />}
                {check.selfie_frame_url && <Frame url={check.selfie_frame_url} label="Live selfie" />}
              </div>
              <p className="text-xs text-fg-muted">Pre-signed links expire after about 5 minutes; refresh if an image stops loading. Frames are stored in the region&apos;s ID vault and never sent to a language model.</p>
            </>
          ) : (
            <p className="text-sm text-fg-muted">No frames are available: either none were captured or your account lacks the clearance to view them.</p>
          )}
        </CardContent>
      </Card>
    </div>
  );
}

function Frame({ url, label }: { url: string; label: string }) {
  return (
    <figure className="flex flex-col gap-1">
      <div className="aspect-[4/3] overflow-hidden rounded-md border border-border bg-surface-sunken">
        {/* eslint-disable-next-line @next/next/no-img-element -- short-lived pre-signed URL from the ID vault */}
        <img src={url} alt={`${label} frame`} className="h-full w-full object-contain" />
      </div>
      <figcaption className="text-xs text-fg-muted">{label}</figcaption>
    </figure>
  );
}
