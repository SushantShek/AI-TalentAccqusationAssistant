"use client";

import { useEffect, useState } from "react";
import Link from "next/link";
import { useParams } from "next/navigation";
import { Ban, FileText, Link2 } from "lucide-react";
import {
  Alert,
  Badge,
  Button,
  buttonVariants,
  Dialog,
  LIVE_INTERVIEW_STATES,
  Skeleton,
  SkeletonText,
  StatePill,
  Tab,
  TabList,
  TabPanel,
  Tabs,
  useToast,
} from "@interview/ui";
import { ErrorNotice } from "@/components/ErrorNotice";
import { PageHeader } from "@/components/PageHeader";
import { describeError } from "@/lib/api/client";
import { useAbortInterview, useInterview, useLiveStatus, useMe } from "@/lib/api/hooks";
import { BAND_LABELS } from "@/lib/api/labels";
import { INTERVIEW_MODE_LABELS, type InterviewState } from "@/lib/api/types";
import { can } from "@/lib/authz";
import { formatDateTime } from "@/lib/format";
import { IdvTab } from "./IdvTab";
import { IntegrityTab } from "./IntegrityTab";
import { JoinLinkDialog } from "./JoinLinkDialog";
import { LiveTab } from "./LiveTab";
import { PlanTab } from "./PlanTab";
import { TranscriptTab } from "./TranscriptTab";
import { CopilotTab } from "./CopilotTab";

const POST_INTERVIEW: readonly InterviewState[] = ["ended", "grading", "in_review", "published", "aborted"];

function defaultTab(state: InterviewState): string {
  if ((LIVE_INTERVIEW_STATES as readonly string[]).includes(state)) return "live";
  if (POST_INTERVIEW.includes(state)) return "transcript";
  return "plan";
}

export default function InterviewPage() {
  const { id } = useParams<{ id: string }>();
  const { data: me } = useMe();
  const interview = useInterview(id);
  const state = interview.data?.state;
  const postInterview = state ? POST_INTERVIEW.includes(state) : false;
  const isLive = state ? (LIVE_INTERVIEW_STATES as readonly string[]).includes(state) : false;

  const live = useLiveStatus(id, Boolean(state) && !postInterview);
  const [tab, setTab] = useState<string | null>(null);
  const [joinOpen, setJoinOpen] = useState(false);
  const [abortOpen, setAbortOpen] = useState(false);
  const abort = useAbortInterview();
  const { toast } = useToast();

  useEffect(() => {
    if (state && tab === null) setTab(defaultTab(state));
  }, [state, tab]);

  if (interview.isPending) {
    return (
      <>
        <Skeleton className="mb-2 h-4 w-24" />
        <Skeleton className="mb-6 h-8 w-96" />
        <SkeletonText lines={8} />
      </>
    );
  }
  if (interview.isError) return <ErrorNotice error={interview.error} onRetry={() => void interview.refetch()} subject="this interview" />;

  const iv = interview.data;
  const effectiveState = live.status?.state ?? iv.state;
  const canAbort = can.abortInterview(me) && !POST_INTERVIEW.includes(effectiveState);
  const canEditPlan = can.editPlan(me);
  const planEditable = effectiveState === "scheduled";
  const showCopilot = iv.interview_mode === "copilot" && can.runCopilot(me);

  const confirmAbort = () =>
    abort.mutate(iv.id, {
      onSuccess: () => {
        setAbortOpen(false);
        toast({ title: "Interview aborted", description: "The recording so far is kept and the report will be marked incomplete.", tone: "warning" });
      },
      onError: (error) => toast({ title: "Could not abort", description: describeError(error), tone: "danger" }),
    });

  return (
    <>
      <PageHeader
        title={
          <span className="flex flex-wrap items-center gap-3">
            {iv.candidate_name ? (
              <Link href={`/candidates/${iv.candidate_id}`} className="hover:underline">
                {iv.candidate_name}
              </Link>
            ) : (
              "Interview"
            )}
            <StatePill state={effectiveState} />
          </span>
        }
        description={
          <>
            {iv.requisition_title ? (
              <Link href={`/requisitions/${iv.requisition_id}`} className="text-accent hover:underline">
                {iv.requisition_title}
              </Link>
            ) : (
              "Requisition"
            )}
            {" · "}
            {formatDateTime(iv.scheduled_at)}
          </>
        }
        backHref={`/requisitions/${iv.requisition_id}`}
        backLabel="Requisition"
        meta={
          <>
            <Badge tone="accent">{BAND_LABELS[iv.band] ?? iv.band}</Badge>
            <Badge tone="outline" className="font-mono">
              {iv.region}
            </Badge>
            <Badge tone="outline">{iv.language.toUpperCase()}</Badge>
            <Badge tone="neutral">{iv.interview_mode ? INTERVIEW_MODE_LABELS[iv.interview_mode] : "Default format"}</Badge>
            {iv.started_at && <span className="text-xs text-fg-subtle">Started {formatDateTime(iv.started_at)}</span>}
            {iv.ended_at && <span className="text-xs text-fg-subtle">Ended {formatDateTime(iv.ended_at)}</span>}
          </>
        }
        actions={
          <>
            {iv.report_id && (
              <Link href={`/reports/${iv.report_id}`} className={buttonVariants({ variant: "outline" })}>
                <FileText className="h-4 w-4" aria-hidden />
                Report
              </Link>
            )}
            {can.scheduleInterview(me) && effectiveState === "scheduled" && (
              <Button variant="outline" leftIcon={<Link2 className="h-4 w-4" aria-hidden />} onClick={() => setJoinOpen(true)}>
                Join link
              </Button>
            )}
            {canAbort && (
              <Button variant="danger" leftIcon={<Ban className="h-4 w-4" aria-hidden />} onClick={() => setAbortOpen(true)}>
                Abort
              </Button>
            )}
          </>
        }
      />

      {effectiveState === "aborted" && <Alert tone="danger" title="This interview was aborted" className="mb-4">The recording up to that point is kept and the report is marked incomplete.</Alert>}

      <Tabs value={tab ?? (showCopilot && !postInterview ? "copilot" : defaultTab(iv.state))} onValueChange={setTab}>
        <TabList aria-label="Interview sections">
          {showCopilot && <Tab value="copilot">Copilot</Tab>}
          <Tab value="plan">Plan</Tab>
          <Tab value="live" badge={isLive ? <span className="h-1.5 w-1.5 rounded-full bg-success" aria-label="live" /> : undefined}>
            Live
          </Tab>
          <Tab value="transcript">Transcript</Tab>
          <Tab value="idv">ID check</Tab>
          <Tab value="integrity" badge={live.status && live.status.flags.length > 0 ? <Badge size="sm" tone="warning">{live.status.flags.length}</Badge> : undefined}>
            Integrity
          </Tab>
        </TabList>
        {showCopilot && (
          <TabPanel value="copilot">
            <CopilotTab interview={iv} />
          </TabPanel>
        )}
        <TabPanel value="plan">
          <PlanTab interviewId={iv.id} canEdit={canEditPlan} editable={planEditable} />
        </TabPanel>
        <TabPanel value="live">
          <LiveTab interview={iv} live={live} enabled={!postInterview} />
        </TabPanel>
        <TabPanel value="transcript">
          <TranscriptTab interviewId={iv.id} />
        </TabPanel>
        <TabPanel value="idv">
          <IdvTab interviewId={iv.id} canDecide={can.decideIdv(me)} />
        </TabPanel>
        <TabPanel value="integrity">
          <IntegrityTab interviewId={iv.id} liveFlags={live.status?.flags ?? null} postInterview={postInterview} />
        </TabPanel>
      </Tabs>

      <JoinLinkDialog open={joinOpen} onClose={() => setJoinOpen(false)} interviewId={iv.id} />

      <Dialog
        open={abortOpen}
        onClose={() => setAbortOpen(false)}
        title="Abort this interview?"
        description="The candidate's session ends immediately. The recording so far is kept and the report is marked incomplete."
        size="sm"
        footer={
          <>
            <Button variant="ghost" onClick={() => setAbortOpen(false)}>
              Keep going
            </Button>
            <Button variant="danger" onClick={confirmAbort} loading={abort.isPending}>
              Abort interview
            </Button>
          </>
        }
      >
        <p className="text-sm text-fg-muted">This is written to the audit log with your identity.</p>
      </Dialog>
    </>
  );
}
