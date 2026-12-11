"use client";

import { useState } from "react";
import Link from "next/link";
import { useParams } from "next/navigation";
import { Badge, Card, CardContent, CardDescription, CardHeader, CardTitle, EmptyState, Skeleton, SkeletonText, Alert } from "@interview/ui";
import { ErrorNotice } from "@/components/ErrorNotice";
import { PageHeader } from "@/components/PageHeader";
import { useMe, useReport } from "@/lib/api/hooks";
import { BAND_FIT_LABELS, BAND_LABELS, REPORT_STATUS_LABELS } from "@/lib/api/labels";
import type { BandFit, TopicGradeOut } from "@/lib/api/types";
import { can } from "@/lib/authz";
import { formatDateTime } from "@/lib/format";
import { GradesChart } from "./GradesChart";
import { OverrideDialog } from "./OverrideDialog";
import { OverrideHistory } from "./OverrideHistory";
import { PublishPanel, STATUS_TONE } from "./PublishPanel";
import { TopicGradeCard } from "./TopicGradeCard";

const FIT_TONE: Record<BandFit, "success" | "warning" | "accent" | "neutral"> = { at_band: "success", below_band: "warning", above_band: "accent", undetermined: "neutral" };

export default function ReportPage() {
  const { id } = useParams<{ id: string }>();
  const { data: me } = useMe();
  const report = useReport(id);
  const [overrideTopic, setOverrideTopic] = useState<TopicGradeOut | null>(null);

  if (report.isPending) {
    return (
      <>
        <Skeleton className="mb-2 h-4 w-24" />
        <Skeleton className="mb-6 h-8 w-96" />
        <div className="grid gap-4 lg:grid-cols-[2fr_1fr]">
          <SkeletonText lines={10} />
          <SkeletonText lines={6} />
        </div>
      </>
    );
  }
  if (report.isError) return <ErrorNotice error={report.error} onRetry={() => void report.refetch()} subject="this report" />;

  const r = report.data;
  const published = r.status === "published";
  const canOverride = can.override(me) && !published;
  const topics = [...r.topic_grades];

  return (
    <>
      <PageHeader
        title="Interview report"
        description={r.summary || "No summary was written."}
        backHref={`/interviews/${r.interview_id}`}
        backLabel="Interview"
        meta={
          <>
            <Badge tone="accent">{BAND_LABELS[r.band] ?? r.band}</Badge>
            <Badge tone={FIT_TONE[r.band_fit]}>{BAND_FIT_LABELS[r.band_fit] ?? r.band_fit}</Badge>
            <Badge tone={STATUS_TONE[r.status]}>{REPORT_STATUS_LABELS[r.status] ?? r.status}</Badge>
            <span className="text-xs text-fg-subtle">
              v{r.version} · created {formatDateTime(r.created_at)}
            </span>
          </>
        }
      />

      {published && <Alert tone="success" className="mb-4" title="This report is published and read-only.">Overrides and publishing are closed. Published {formatDateTime(r.published_at)}.</Alert>}
      {r.status === "incomplete" && <Alert tone="warning" className="mb-4" title="Incomplete report">The interview was aborted; grades cover only the topics reached.</Alert>}

      {r.qa_result && (
        <Card className="mb-4">
          <CardHeader>
            <CardTitle>Question-bank result: {r.qa_result.score_out_of_10} / 10</CardTitle>
            <CardDescription>
              Ended by {r.qa_result.end_reason.replaceAll("_", " ")} · scored from the interview question bank
            </CardDescription>
          </CardHeader>
          <CardContent className="flex flex-col gap-4">
            {r.qa_result.answers.map((answer) => (
              <article key={answer.position} className="rounded-md border border-border p-3">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <h3 className="text-sm font-medium">{answer.position}. {answer.question_text}</h3>
                  <Badge tone={answer.red_flag ? "danger" : "neutral"}>
                    {answer.score} / 2{answer.red_flag ? " · red flag" : ""}
                  </Badge>
                </div>
                <p className="mt-2 whitespace-pre-wrap text-sm text-fg-muted">
                  {answer.answer_text || "No answer recorded."}
                </p>
                {answer.notes && <p className="mt-2 text-xs text-fg-subtle">{answer.notes}</p>}
              </article>
            ))}
          </CardContent>
        </Card>
      )}

      <div className="grid gap-4 lg:grid-cols-[minmax(0,2fr)_minmax(280px,1fr)]">
        <div className="flex min-w-0 flex-col gap-4">
          <Card>
            <CardHeader>
              <CardTitle>Band fit</CardTitle>
              <CardDescription>Relative to the {BAND_LABELS[r.band] ?? r.band} band the candidate applied for.</CardDescription>
            </CardHeader>
            <CardContent className="flex flex-col gap-3">
              <div className="flex items-center gap-2">
                <Badge tone={FIT_TONE[r.band_fit]} className="text-sm">
                  {BAND_FIT_LABELS[r.band_fit] ?? r.band_fit}
                </Badge>
              </div>
              <p className="text-sm leading-relaxed">{r.band_fit_rationale || "No rationale was recorded."}</p>
              {r.next_steps && (
                <div className="rounded-md bg-surface-sunken p-3">
                  <p className="text-xs font-semibold uppercase tracking-wide text-fg-subtle">Suggested next steps</p>
                  <p className="mt-1 text-sm">{r.next_steps}</p>
                </div>
              )}
            </CardContent>
          </Card>

          <Card>
            <CardHeader>
              <CardTitle>Grades per topic</CardTitle>
              <CardDescription>Effective grade after overrides. Details for each topic are below.</CardDescription>
            </CardHeader>
            <CardContent>{topics.length === 0 ? <EmptyState compact title="No topics were graded" /> : <GradesChart topicGrades={topics} />}</CardContent>
          </Card>

          <section className="flex flex-col gap-3" aria-labelledby="topics-heading">
            <h2 id="topics-heading" className="text-base font-semibold">
              Topics
            </h2>
            {topics.map((topic) => (
              <TopicGradeCard key={topic.id} topic={topic} lineGrades={r.line_grades.filter((l) => l.topic_id === topic.topic_id)} canOverride={canOverride} onOverride={setOverrideTopic} />
            ))}
          </section>

          <Card>
            <CardHeader>
              <CardTitle>Override history</CardTitle>
              <CardDescription>Reviewer overrides are stored beside the model&apos;s grade so calibration can measure drift.</CardDescription>
            </CardHeader>
            <CardContent>{r.overrides.length === 0 ? <p className="text-sm text-fg-muted">No overrides.</p> : <OverrideHistory overrides={r.overrides} topics={topics} />}</CardContent>
          </Card>
        </div>

        <div className="flex flex-col gap-4">
          <PublishPanel report={r} canPublish={can.publish(me)} />
          <Card>
            <CardHeader>
              <CardTitle>Related</CardTitle>
            </CardHeader>
            <CardContent className="flex flex-col gap-2 text-sm">
              <Link href={`/interviews/${r.interview_id}`} className="text-accent hover:underline">
                Interview, transcript and recording
              </Link>
              <Link href={`/interviews/${r.interview_id}`} className="text-accent hover:underline">
                ID check ({r.idv ? r.idv.verdict : "none"})
              </Link>
              <Link href={`/interviews/${r.interview_id}`} className="text-accent hover:underline">
                Integrity flags ({r.integrity_flags.length})
              </Link>
            </CardContent>
          </Card>
        </div>
      </div>

      <OverrideDialog open={overrideTopic !== null} onClose={() => setOverrideTopic(null)} reportId={r.id} topic={overrideTopic} />
    </>
  );
}
