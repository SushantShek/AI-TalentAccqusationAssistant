"use client";

import { useState } from "react";
import Link from "next/link";
import { CircleCheck, Lock, Send } from "lucide-react";
import { Alert, Badge, Button, Card, CardContent, CardDescription, CardHeader, CardTitle, Dialog, useToast } from "@interview/ui";
import { describeError } from "@/lib/api/client";
import { usePublish } from "@/lib/api/hooks";
import { IDV_VERDICT_LABELS, REPORT_STATUS_LABELS } from "@/lib/api/labels";
import type { ReportOut, ReportStatus } from "@/lib/api/types";
import { formatDateTime, truncateMiddle } from "@/lib/format";

export const STATUS_TONE: Record<ReportStatus, "neutral" | "warning" | "success" | "danger"> = {
  draft: "neutral",
  in_review: "warning",
  published: "success",
  blocked: "danger",
  incomplete: "warning",
};

export function PublishPanel({ report, canPublish }: { report: ReportOut; canPublish: boolean }) {
  const publish = usePublish(report.id);
  const { toast } = useToast();
  const [confirm, setConfirm] = useState(false);
  const published = report.status === "published";
  const blockers = report.publish_blockers ?? [];
  const overridesMissingReason = report.overrides.filter((o) => !o.reason || o.reason.trim().length < 10).length;
  const blocked = blockers.length > 0 || overridesMissingReason > 0;

  const doPublish = () =>
    publish.mutate(undefined, {
      onSuccess: () => {
        setConfirm(false);
        toast({ title: "Report published", description: "Readable by roles whose attributes match the requisition.", tone: "success" });
      },
      onError: (error) => toast({ title: "Publish failed", description: describeError(error), tone: "danger" }),
    });

  return (
    <Card>
      <CardHeader>
        <CardTitle className="flex items-center gap-2">
          {published ? <Lock className="h-4 w-4 text-success" aria-hidden /> : <Send className="h-4 w-4 text-fg-muted" aria-hidden />}
          {published ? "Published" : "Publish"}
        </CardTitle>
        <CardDescription>
          {published ? "The report is read-only. Reviewer overrides stay recorded beside the model's grades." : "Publishing needs a confirmed ID check and a reason on every override."}
        </CardDescription>
      </CardHeader>
      <CardContent className="flex flex-col gap-3">
        <div className="flex flex-wrap items-center gap-2 text-sm">
          <Badge tone={STATUS_TONE[report.status]}>{REPORT_STATUS_LABELS[report.status] ?? report.status}</Badge>
          <span className="text-xs text-fg-muted">Version {report.version}</span>
        </div>

        {published ? (
          <Alert tone="success" icon={<CircleCheck className="h-4 w-4 text-success" aria-hidden />}>
            Published {formatDateTime(report.published_at)}
            {report.published_by && (
              <>
                {" "}
                by <span className="font-mono text-xs">{truncateMiddle(report.published_by, 8, 4)}</span>
              </>
            )}
            .
          </Alert>
        ) : (
          <>
            <ul className="flex flex-col gap-1.5 text-sm">
              <li className="flex items-center gap-2">
                <StatusDot ok={report.idv?.reviewer_decision === "confirmed"} />
                <span>
                  ID check{" "}
                  {report.idv ? (
                    <>
                      {IDV_VERDICT_LABELS[report.idv.verdict]} · {report.idv.reviewer_decision ? `${report.idv.reviewer_decision} by a human` : "awaiting human confirmation"}
                    </>
                  ) : (
                    "not recorded"
                  )}
                </span>
                <Link href={`/interviews/${report.interview_id}`} className="ml-auto text-xs text-accent hover:underline">
                  Review
                </Link>
              </li>
              <li className="flex items-center gap-2">
                <StatusDot ok={overridesMissingReason === 0} />
                <span>
                  {report.overrides.length} override{report.overrides.length === 1 ? "" : "s"}
                  {overridesMissingReason > 0 && `, ${overridesMissingReason} without a reason`}
                </span>
              </li>
              <li className="flex items-center gap-2">
                <StatusDot ok={report.integrity_flags.length === 0} neutral={report.integrity_flags.length > 0} />
                <span>
                  {report.integrity_flags.length} integrity flag{report.integrity_flags.length === 1 ? "" : "s"} (review items)
                </span>
              </li>
            </ul>

            {blockers.length > 0 && (
              <Alert tone="warning" title="Blocked from publishing">
                <ul className="list-disc pl-4">
                  {blockers.map((b) => (
                    <li key={b}>{b}</li>
                  ))}
                </ul>
              </Alert>
            )}

            {canPublish ? (
              <Button onClick={() => setConfirm(true)} disabled={blocked} leftIcon={<Send className="h-4 w-4" aria-hidden />} title={blocked ? "Resolve the blockers first" : undefined}>
                Publish report
              </Button>
            ) : (
              <p className="text-xs text-fg-muted">Only an assigned reviewer can publish.</p>
            )}
          </>
        )}
      </CardContent>

      <Dialog
        open={confirm}
        onClose={() => setConfirm(false)}
        title="Publish this report?"
        description="Hiring managers and recruiters with matching region and business unit will be able to read it. Grades can no longer be overridden."
        size="sm"
        footer={
          <>
            <Button variant="ghost" onClick={() => setConfirm(false)}>
              Not yet
            </Button>
            <Button onClick={doPublish} loading={publish.isPending}>
              Publish
            </Button>
          </>
        }
      >
        <p className="text-sm text-fg-muted">Your identity and the time are written to the audit log.</p>
      </Dialog>
    </Card>
  );
}

function StatusDot({ ok, neutral }: { ok: boolean; neutral?: boolean }) {
  return (
    <span aria-hidden className={`inline-block h-2 w-2 shrink-0 rounded-full ${neutral ? "bg-warning" : ok ? "bg-success" : "bg-danger"}`} />
  );
}
