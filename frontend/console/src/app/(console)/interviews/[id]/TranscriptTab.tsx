"use client";

import { ExternalLink, MessageSquare, Zap } from "lucide-react";
import { Badge, Button, EmptyState, SkeletonText, cn, useToast } from "@interview/ui";
import { CopyButton } from "@/components/CopyButton";
import { ErrorNotice } from "@/components/ErrorNotice";
import { ApiError, describeError } from "@/lib/api/client";
import { useRecordingUrl, useTranscript } from "@/lib/api/hooks";
import { SPEAKER_LABELS } from "@/lib/api/labels";
import type { Speaker, TranscriptSegment } from "@/lib/api/types";
import { formatClock } from "@/lib/format";

const SPEAKER_TONE: Record<Speaker, "accent" | "outline" | "violet"> = { agent: "accent", candidate: "outline", system: "violet" };

export function evidenceText(segment: TranscriptSegment): string {
  return `[${formatClock(segment.start_ms)}–${formatClock(segment.end_ms)}] ${SPEAKER_LABELS[segment.speaker] ?? segment.speaker}: “${segment.text}”`;
}

export function TranscriptTab({ interviewId }: { interviewId: string }) {
  const transcript = useTranscript(interviewId);
  const recording = useRecordingUrl();
  const { toast } = useToast();

  const openRecording = () =>
    recording.mutate(interviewId, {
      onSuccess: (result) => {
        window.open(result.url, "_blank", "noopener,noreferrer");
        toast({ title: "Recording link opened", description: `Expires in ${Math.round(result.expires_in_seconds / 60)} minutes.`, tone: "info" });
      },
      onError: (error) => {
        const clearance = error instanceof ApiError ? error.missingClearance : null;
        toast({
          title: "Recording not available",
          description: clearance ? `Playing the recording needs the ${clearance.toUpperCase()} clearance.` : describeError(error),
          tone: "danger",
        });
      },
    });

  if (transcript.isPending) return <SkeletonText lines={10} />;
  if (transcript.isError) return <ErrorNotice error={transcript.error} onRetry={() => void transcript.refetch()} subject="the transcript" />;

  const segments = [...transcript.data.segments].sort((a, b) => a.start_ms - b.start_ms);
  const all = segments.map(evidenceText).join("\n");

  return (
    <div className="flex flex-col gap-3">
      <div className="flex flex-wrap items-center gap-2">
        <p className="text-sm text-fg-muted">
          {segments.length} segment{segments.length === 1 ? "" : "s"}. Click the copy icon on a line to copy it as evidence with its timestamp.
        </p>
        <div className="ml-auto flex items-center gap-2">
          {segments.length > 0 && <CopyButton value={all} label="Copy transcript" />}
          <Button variant="outline" size="sm" onClick={openRecording} loading={recording.isPending} leftIcon={<ExternalLink className="h-4 w-4" aria-hidden />}>
            Open recording
          </Button>
        </div>
      </div>

      {segments.length === 0 ? (
        <EmptyState compact icon={<MessageSquare className="h-7 w-7" />} title="No transcript yet" description="Segments are posted by the agent in batches during the interview." />
      ) : (
        <ol className="divide-y divide-border rounded-lg border border-border bg-surface">
          {segments.map((segment) => (
            <li key={segment.id} className={cn("group flex gap-3 px-4 py-2.5", segment.speaker === "system" && "bg-surface-sunken/60")}>
              <span className="w-14 shrink-0 pt-0.5 font-mono text-xs tabular-nums text-fg-subtle">{formatClock(segment.start_ms)}</span>
              <div className="min-w-0 flex-1">
                <div className="flex flex-wrap items-center gap-1.5">
                  <Badge tone={SPEAKER_TONE[segment.speaker] ?? "outline"} size="sm">
                    {SPEAKER_LABELS[segment.speaker] ?? segment.speaker}
                  </Badge>
                  {segment.interrupted && (
                    <Badge tone="warning" size="sm" icon={<Zap className="h-3 w-3" aria-hidden />} title="The speaker was interrupted (barge-in)">
                      Interrupted
                    </Badge>
                  )}
                  {segment.stt_confidence != null && segment.stt_confidence < 0.6 && (
                    <Badge tone="outline" size="sm" title="Low speech-to-text confidence">
                      Low STT confidence
                    </Badge>
                  )}
                </div>
                <p className="mt-1 text-sm leading-relaxed">{segment.text}</p>
              </div>
              <CopyButton value={evidenceText(segment)} label="Copy as evidence" variant="ghost" size="icon-sm" className="opacity-60 group-hover:opacity-100 focus-visible:opacity-100">
                <span className="sr-only">Copy as evidence</span>
              </CopyButton>
            </li>
          ))}
        </ol>
      )}
    </div>
  );
}
