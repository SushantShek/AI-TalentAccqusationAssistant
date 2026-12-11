import { Check, Minus, Pencil, TriangleAlert } from "lucide-react";
import { Badge, Button, Card, CardContent, GradePill, GRADE_LABELS } from "@interview/ui";
import { CopyButton } from "@/components/CopyButton";
import { CONFIDENCE_LABELS, LEVEL_DESCRIPTIONS, SPEAKER_LABELS, levelLabel } from "@/lib/api/labels";
import type { Confidence, LineGrade, TopicGradeOut, TranscriptSegment } from "@/lib/api/types";
import { formatClock } from "@/lib/format";

const CONFIDENCE_TONE: Record<Confidence, "warning" | "neutral" | "success"> = { low: "warning", medium: "neutral", high: "success" };

function evidenceText(segment: TranscriptSegment): string {
  return `[${formatClock(segment.start_ms)}–${formatClock(segment.end_ms)}] ${SPEAKER_LABELS[segment.speaker] ?? segment.speaker}: “${segment.text}”`;
}

export interface TopicGradeCardProps {
  topic: TopicGradeOut;
  lineGrades: LineGrade[];
  canOverride: boolean;
  onOverride: (topic: TopicGradeOut) => void;
}

export function TopicGradeCard({ topic, lineGrades, canOverride, onOverride }: TopicGradeCardProps) {
  const effective = topic.effective_grade ?? topic.grade;
  const overridden = Boolean(topic.effective_grade && topic.effective_grade !== topic.grade);
  const evidence = [...topic.evidence].sort((a, b) => a.start_ms - b.start_ms);

  return (
    <Card id={`topic-${topic.topic_id}`}>
      <CardContent className="flex flex-col gap-4 p-5">
        <div className="flex flex-wrap items-start justify-between gap-3">
          <div className="min-w-0">
            <h3 className="text-base font-semibold">{topic.topic_name}</h3>
            <div className="mt-1.5 flex flex-wrap items-center gap-1.5">
              <GradePill grade={effective} size="lg" />
              {overridden && (
                <span className="text-xs text-fg-muted">
                  model said <span className="line-through">{GRADE_LABELS[topic.grade]}</span>
                </span>
              )}
              <Badge tone={CONFIDENCE_TONE[topic.confidence]}>{CONFIDENCE_LABELS[topic.confidence]}</Badge>
              {topic.disagreement && (
                <Badge tone="danger" icon={<TriangleAlert className="h-3 w-3" aria-hidden />} title="Live and post-interview grades differ by more than one step">
                  Disagreement
                </Badge>
              )}
              <Badge tone="outline" size="sm">
                {topic.source === "post" ? "Post-interview grade" : "Live grade"}
              </Badge>
            </div>
            <p className="mt-1.5 text-xs text-fg-muted" title={topic.level != null ? LEVEL_DESCRIPTIONS[topic.level] : undefined}>
              {levelLabel(topic.level)}
              {topic.confidence === "low" && " · Low confidence: listen to the recording before relying on this grade."}
            </p>
          </div>
          {canOverride && (
            <Button variant="outline" size="sm" leftIcon={<Pencil className="h-4 w-4" aria-hidden />} onClick={() => onOverride(topic)}>
              Override
            </Button>
          )}
        </div>

        {topic.narrative && <p className="text-sm leading-relaxed">{topic.narrative}</p>}

        {(topic.strengths.length > 0 || topic.gaps.length > 0) && (
          <div className="grid gap-4 sm:grid-cols-2">
            <div>
              <p className="text-xs font-semibold uppercase tracking-wide text-fg-subtle">Strengths</p>
              {topic.strengths.length === 0 ? (
                <p className="mt-1 text-sm text-fg-subtle">None noted</p>
              ) : (
                <ul className="mt-1 flex flex-col gap-1">
                  {topic.strengths.map((s, i) => (
                    <li key={i} className="flex gap-2 text-sm">
                      <Check className="mt-0.5 h-4 w-4 shrink-0 text-success" aria-hidden />
                      <span>{s}</span>
                    </li>
                  ))}
                </ul>
              )}
            </div>
            <div>
              <p className="text-xs font-semibold uppercase tracking-wide text-fg-subtle">Gaps</p>
              {topic.gaps.length === 0 ? (
                <p className="mt-1 text-sm text-fg-subtle">None noted</p>
              ) : (
                <ul className="mt-1 flex flex-col gap-1">
                  {topic.gaps.map((g, i) => (
                    <li key={i} className="flex gap-2 text-sm">
                      <Minus className="mt-0.5 h-4 w-4 shrink-0 text-warning" aria-hidden />
                      <span>{g}</span>
                    </li>
                  ))}
                </ul>
              )}
            </div>
          </div>
        )}

        <div>
          <p className="text-xs font-semibold uppercase tracking-wide text-fg-subtle">Evidence</p>
          {evidence.length === 0 ? (
            <p className="mt-1 text-sm text-fg-subtle">
              {topic.evidence_segment_ids.length > 0 ? `${topic.evidence_segment_ids.length} transcript segment(s) referenced; open the transcript to read them.` : "No evidence quotes were attached."}
            </p>
          ) : (
            <ul className="mt-1 flex flex-col gap-2">
              {evidence.map((segment) => (
                <li key={segment.id} className="group flex items-start gap-2 rounded-md bg-surface-sunken p-3">
                  <span className="shrink-0 font-mono text-xs tabular-nums text-fg-subtle">{formatClock(segment.start_ms)}</span>
                  <blockquote className="min-w-0 flex-1 text-sm">
                    <span className="mr-1 text-xs font-medium text-fg-muted">{SPEAKER_LABELS[segment.speaker] ?? segment.speaker}:</span>“{segment.text}”
                  </blockquote>
                  <CopyButton value={evidenceText(segment)} label="Copy evidence" variant="ghost" size="icon-sm" className="opacity-60 group-hover:opacity-100 focus-visible:opacity-100">
                    <span className="sr-only">Copy evidence</span>
                  </CopyButton>
                </li>
              ))}
            </ul>
          )}
        </div>

        {lineGrades.length > 0 && (
          <details className="group rounded-md border border-border">
            <summary className="cursor-pointer select-none px-3 py-2 text-xs font-medium text-fg-muted hover:text-fg">
              Lines of questioning ({lineGrades.length})
            </summary>
            <ul className="divide-y divide-border border-t border-border">
              {lineGrades.map((line) => (
                <li key={line.id} className="flex flex-wrap items-center gap-x-3 gap-y-1 px-3 py-2 text-xs">
                  <span className="font-medium text-fg">{line.ladder_title || "Ladder"}</span>
                  <span className="text-fg-muted">deepest level {line.deepest_level ?? "-"}</span>
                  <span className="text-fg-muted">{line.scored_answers} scored answer{line.scored_answers === 1 ? "" : "s"}</span>
                  <Badge tone="outline" size="sm">
                    {line.source}
                  </Badge>
                  {line.notes && <span className="basis-full text-fg-muted">{line.notes}</span>}
                </li>
              ))}
            </ul>
          </details>
        )}
      </CardContent>
    </Card>
  );
}
