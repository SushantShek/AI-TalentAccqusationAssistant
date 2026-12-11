"use client";

import { useState } from "react";
import { useParams } from "next/navigation";
import { CalendarPlus } from "lucide-react";
import { Badge, Button, Card, CardContent, CardDescription, CardHeader, CardTitle, Skeleton, SkeletonText } from "@interview/ui";
import { ErrorNotice } from "@/components/ErrorNotice";
import { PageHeader } from "@/components/PageHeader";
import { useInterviews, useMe, useRequisition } from "@/lib/api/hooks";
import { BAND_LABELS, BAND_YEARS } from "@/lib/api/labels";
import { can } from "@/lib/authz";
import { formatDateTime } from "@/lib/format";
import { InterviewsTable } from "./InterviewsTable";
import { ScheduleInterviewDialog } from "./ScheduleInterviewDialog";
import { TopicSheetSection } from "./TopicSheetSection";

export default function RequisitionPage() {
  const { id } = useParams<{ id: string }>();
  const { data: me } = useMe();
  const requisition = useRequisition(id);
  const interviews = useInterviews(id);
  const [scheduleOpen, setScheduleOpen] = useState(false);

  if (requisition.isPending) {
    return (
      <>
        <Skeleton className="mb-2 h-4 w-24" />
        <Skeleton className="mb-6 h-8 w-80" />
        <Card>
          <CardContent className="p-5">
            <SkeletonText lines={6} />
          </CardContent>
        </Card>
      </>
    );
  }
  if (requisition.isError) {
    return <ErrorNotice error={requisition.error} onRetry={() => void requisition.refetch()} subject="this requisition" />;
  }

  const r = requisition.data;
  const canSchedule = can.scheduleInterview(me);

  return (
    <>
      <PageHeader
        title={r.title}
        backHref="/"
        backLabel="Dashboard"
        meta={
          <>
            <Badge tone="accent">
              {BAND_LABELS[r.band] ?? r.band} · {BAND_YEARS[r.band]}
            </Badge>
            <Badge tone="outline" className="font-mono">
              {r.region}
            </Badge>
            <Badge tone="outline">{r.business_unit}</Badge>
            <Badge tone={r.status === "open" ? "success" : "neutral"}>{r.status}</Badge>
            <span className="text-xs text-fg-subtle">Created {formatDateTime(r.created_at)}</span>
          </>
        }
        actions={
          canSchedule ? (
            <Button leftIcon={<CalendarPlus className="h-4 w-4" aria-hidden />} onClick={() => setScheduleOpen(true)} disabled={!r.active_topic_sheet_id} title={!r.active_topic_sheet_id ? "Upload a topic sheet first" : undefined}>
              Schedule interview
            </Button>
          ) : undefined
        }
      />

      <div className="flex flex-col gap-6">
        <TopicSheetSection requisitionId={r.id} activeSheetId={r.active_topic_sheet_id} canUpload={can.uploadTopicSheet(me)} />

        <Card>
          <CardHeader className="flex-row items-start justify-between gap-3">
            <div>
              <CardTitle>Interviews</CardTitle>
              <CardDescription>{r.interview_count} scheduled for this requisition.</CardDescription>
            </div>
          </CardHeader>
          <CardContent>
            <InterviewsTable interviews={interviews.data} isPending={interviews.isPending} error={interviews.error} onRetry={() => void interviews.refetch()} />
          </CardContent>
        </Card>

        <Card>
          <CardHeader>
            <CardTitle>Closing script</CardTitle>
            <CardDescription>Read by the agent at the end of every interview for this role. It never hints at the outcome.</CardDescription>
          </CardHeader>
          <CardContent>
            <blockquote className="border-l-2 border-border-strong pl-3 text-sm italic text-fg-muted">{r.closing_script}</blockquote>
          </CardContent>
        </Card>
      </div>

      <ScheduleInterviewDialog open={scheduleOpen} onClose={() => setScheduleOpen(false)} requisition={r} />
    </>
  );
}
