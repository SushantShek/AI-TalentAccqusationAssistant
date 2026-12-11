"use client";

import { useEffect, useMemo, useState } from "react";
import Link from "next/link";
import { z } from "zod";
import { Alert, Badge, Button, buttonVariants, Dialog, Field, Input, Select, cn } from "@interview/ui";
import { CandidateForm } from "@/components/candidates/CandidateForm";
import { CopyButton } from "@/components/CopyButton";
import { ErrorNotice } from "@/components/ErrorNotice";
import { describeError } from "@/lib/api/client";
import { useCandidates, useCreateInterview, useJoinLink } from "@/lib/api/hooks";
import { INTERVIEW_MODE_LABELS, type CandidateOut, type InterviewMode, type InterviewOut, type RequisitionOut } from "@/lib/api/types";
import { formatDateTime, toDateTimeLocal } from "@/lib/format";

const schema = z.object({
  candidate_id: z.string().min(1, "Choose or create a candidate."),
  scheduled_at: z
    .string()
    .min(1, "Pick a date and time.")
    .refine((v) => !Number.isNaN(new Date(v).getTime()), "Pick a valid date and time.")
    .refine((v) => new Date(v).getTime() > Date.now() - 5 * 60 * 1000, "The interview must be in the future."),
});

export interface ScheduleInterviewDialogProps {
  open: boolean;
  onClose: () => void;
  requisition: RequisitionOut;
}

function defaultSlot(): string {
  const date = new Date();
  date.setDate(date.getDate() + 1);
  date.setHours(10, 0, 0, 0);
  return toDateTimeLocal(date);
}

export function ScheduleInterviewDialog({ open, onClose, requisition }: ScheduleInterviewDialogProps) {
  const candidates = useCandidates();
  const create = useCreateInterview();
  const joinLink = useJoinLink();
  const [tab, setTab] = useState<"existing" | "new">("existing");
  const [candidateId, setCandidateId] = useState("");
  const [created, setCreated] = useState<CandidateOut | null>(null);
  const [scheduledAt, setScheduledAt] = useState(defaultSlot);
  const [mode, setMode] = useState<InterviewMode>("question_bank");
  const [errors, setErrors] = useState<Record<string, string>>({});
  const [result, setResult] = useState<InterviewOut | null>(null);

  useEffect(() => {
    if (!open) {
      setTab("existing");
      setCandidateId("");
      setCreated(null);
      setScheduledAt(defaultSlot());
      setMode("question_bank");
      setErrors({});
      setResult(null);
      create.reset();
      joinLink.reset();
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open]);

  const eligible = useMemo(
    () => (candidates.data ?? []).filter((c) => c.region === requisition.region),
    [candidates.data, requisition.region],
  );

  const hasSheet = Boolean(requisition.active_topic_sheet_id);
  const selectedCandidate = created ?? eligible.find((c) => c.id === candidateId) ?? null;

  const submit = () => {
    const parsed = schema.safeParse({ candidate_id: selectedCandidate?.id ?? "", scheduled_at: scheduledAt });
    if (!parsed.success) {
      const fieldErrors: Record<string, string> = {};
      for (const issue of parsed.error.issues) fieldErrors[String(issue.path[0])] = issue.message;
      setErrors(fieldErrors);
      return;
    }
    setErrors({});
    create.mutate(
      {
        requisition_id: requisition.id,
        candidate_id: parsed.data.candidate_id,
        scheduled_at: new Date(parsed.data.scheduled_at).toISOString(),
        language: "en",
        interview_mode: mode,
      },
      {
        onSuccess: (interview) => {
          setResult(interview);
          if (!interview.join_url) joinLink.mutate(interview.id);
        },
      },
    );
  };

  const joinUrl = result?.join_url ?? joinLink.data?.join_url ?? null;

  return (
    <Dialog
      open={open}
      onClose={onClose}
      title={result ? "Interview scheduled" : "Schedule interview"}
      description={result ? undefined : `${requisition.title} · ${requisition.region}`}
      size="lg"
      footer={
        result ? (
          <>
            <Link href={`/interviews/${result.id}`} className={buttonVariants({ variant: "outline" })}>
              Open interview
            </Link>
            <Button onClick={onClose}>Done</Button>
          </>
        ) : (
          <>
            <Button variant="ghost" onClick={onClose}>
              Cancel
            </Button>
            <Button onClick={submit} loading={create.isPending} disabled={!hasSheet || !selectedCandidate}>
              Schedule and create join link
            </Button>
          </>
        )
      }
    >
      {result ? (
        <div className="flex flex-col gap-4">
          <Alert tone="success" title={`${result.candidate_name ?? selectedCandidate?.full_name ?? "Candidate"} is scheduled`}>
            {formatDateTime(result.scheduled_at)} · {INTERVIEW_MODE_LABELS[result.interview_mode ?? mode]}.{" "}
            {(result.interview_mode ?? mode) === "plan"
              ? "The plan is generated from the active topic sheet and the resume."
              : (result.interview_mode ?? mode) === "copilot"
                ? "The curated question list is being built from the resume; the assigned interviewer runs it from the Copilot tab. No join link is needed."
                : "Five questions from the bank, weighted by the resume, with a text report."}
          </Alert>
          <div className="flex flex-col gap-1.5">
            <p className="text-sm font-medium">One-time join link</p>
            {joinUrl ? (
              <div className="flex items-center gap-2">
                <Input readOnly value={joinUrl} className="font-mono text-xs" onFocus={(e) => e.currentTarget.select()} aria-label="Join link" />
                <CopyButton value={joinUrl} label="Copy link" toastTitle="Join link copied" />
              </div>
            ) : joinLink.isPending ? (
              <p className="text-sm text-fg-muted">Creating the join link…</p>
            ) : joinLink.isError ? (
              <ErrorNotice error={joinLink.error} onRetry={() => joinLink.mutate(result.id)} subject="the join link" />
            ) : null}
            {joinLink.data?.expires_at && <p className="text-xs text-fg-muted">Expires {formatDateTime(joinLink.data.expires_at)}.</p>}
            <p className="text-xs text-fg-muted">Share it only with the candidate; it can be used once. You can reissue it from the interview page.</p>
          </div>
        </div>
      ) : (
        <div className="flex flex-col gap-5">
          {!hasSheet && (
            <Alert tone="warning" title="Upload a topic sheet first">
              An interview needs an active topic sheet to plan from.
            </Alert>
          )}

          <section className="flex flex-col gap-3">
            <div className="flex items-center justify-between">
              <h3 className="text-sm font-semibold">1. Candidate</h3>
              {selectedCandidate && (
                <Badge tone="success">
                  {selectedCandidate.full_name} · {selectedCandidate.email}
                </Badge>
              )}
            </div>
            {!created && (
              <div className="flex gap-1 rounded-md bg-surface-inset p-0.5 text-xs font-medium" role="tablist" aria-label="Candidate source">
                {(["existing", "new"] as const).map((t) => (
                  <button
                    key={t}
                    type="button"
                    role="tab"
                    aria-selected={tab === t}
                    onClick={() => setTab(t)}
                    className={cn(
                      "flex-1 rounded px-2 py-1 transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-focus",
                      tab === t ? "bg-surface text-fg shadow-xs" : "text-fg-muted hover:text-fg",
                    )}
                  >
                    {t === "existing" ? "Existing candidate" : "New candidate with resume"}
                  </button>
                ))}
              </div>
            )}
            {created ? (
              <Alert tone="neutral">
                Candidate created.{" "}
                <button type="button" className="font-medium text-accent hover:underline" onClick={() => setCreated(null)}>
                  Choose a different one
                </button>
              </Alert>
            ) : tab === "existing" ? (
              <Field
                label="Candidate"
                error={errors.candidate_id}
                hint={
                  candidates.isPending
                    ? "Loading candidates…"
                    : `Only candidates in ${requisition.region} can be scheduled for this requisition.`
                }
              >
                <Select value={candidateId} onChange={(e) => setCandidateId(e.target.value)} disabled={candidates.isPending}>
                  <option value="">Select a candidate</option>
                  {eligible.map((c) => (
                    <option key={c.id} value={c.id}>
                      {c.full_name} ({c.email}){c.resume_parsed ? "" : " - no resume"}
                    </option>
                  ))}
                </Select>
              </Field>
            ) : (
              <div className="rounded-lg border border-border bg-surface-sunken p-4">
                <CandidateForm
                  defaultRegion={requisition.region}
                  lockRegion
                  submitLabel="Create and select"
                  onCreated={(candidate) => {
                    setCreated(candidate);
                    setCandidateId(candidate.id);
                  }}
                />
              </div>
            )}
            {candidates.isError && <ErrorNotice error={candidates.error} onRetry={() => void candidates.refetch()} subject="candidates" />}
          </section>

          <section className="flex flex-col gap-3">
            <h3 className="text-sm font-semibold">2. Interview format</h3>
            <Field
              label="Format"
              required
              hint={
                mode === "plan"
                  ? "Adaptive: a plan from the topic sheet and the resume, depth ladders per topic, ID check, per-topic grades and a reviewed report. About 50 minutes."
                  : mode === "copilot"
                    ? "Interviewer copilot: a human interviewer assigned to this requisition asks the questions, for example on a Teams call. The console supplies curated questions from the resume claims, follow-ups, answer capture by typing or speech-to-text, and the usual graded report. No candidate app, no AI voice."
                    : "Question bank: 2 screening + 3 concept questions drawn from the bank and weighted by the resume, no ID check, a text report. About 20 minutes."
              }
            >
              <Select value={mode} onChange={(e) => setMode(e.target.value as InterviewMode)} aria-label="Interview format">
                {(Object.keys(INTERVIEW_MODE_LABELS) as InterviewMode[]).map((m) => (
                  <option key={m} value={m}>
                    {INTERVIEW_MODE_LABELS[m]}
                  </option>
                ))}
              </Select>
            </Field>
          </section>

          <section className="flex flex-col gap-3">
            <h3 className="text-sm font-semibold">3. Date and time</h3>
            <Field
              label="Scheduled at"
              required
              error={errors.scheduled_at}
              hint={
                mode === "plan"
                  ? "Local time. A 50-minute slot: 3 min opening, 3 min ID check, 40 min questioning, 4 min closing."
                  : mode === "copilot"
                    ? "Local time. The interviewer's own meeting slot; the copilot is untimed."
                    : "Local time. A 25-minute slot: greeting, a short introduction, five questions, closing."
              }
            >
              <Input type="datetime-local" value={scheduledAt} onChange={(e) => setScheduledAt(e.target.value)} />
            </Field>
          </section>

          {create.isError && (
            <Alert tone="danger" title="The interview could not be scheduled">
              {describeError(create.error)}
            </Alert>
          )}
        </div>
      )}
    </Dialog>
  );
}
