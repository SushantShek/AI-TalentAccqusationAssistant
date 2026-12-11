"use client";

import { EyeOff, Eye, Pin, Sparkles } from "lucide-react";
import { Alert, Badge, Button, Card, CardContent, EmptyState, SkeletonText, cn, useToast } from "@interview/ui";
import { ErrorNotice } from "@/components/ErrorNotice";
import { ApiError, describeError } from "@/lib/api/client";
import { useGeneratePlan, usePatchPlan, usePlan } from "@/lib/api/hooks";
import { BAND_LABELS, LEVEL_LABELS, TOPIC_ORIGIN_LABELS } from "@/lib/api/labels";
import type { PlanItem, TopicOrigin } from "@/lib/api/types";
import { formatDateTime, formatMinutes } from "@/lib/format";

const ORIGIN_TONE: Record<TopicOrigin, "neutral" | "violet" | "accent"> = { sheet: "neutral", resume: "violet", both: "accent" };

export interface PlanTabProps {
  interviewId: string;
  canEdit: boolean;
  /** Plans can only be generated or edited before the interview starts. */
  editable: boolean;
}

export function PlanTab({ interviewId, canEdit, editable }: PlanTabProps) {
  const plan = usePlan(interviewId);
  const generate = useGeneratePlan(interviewId);
  const patch = usePatchPlan(interviewId);
  const { toast } = useToast();

  const apply = (body: Parameters<typeof patch.mutate>[0], label: string) =>
    patch.mutate(body, {
      onSuccess: () => toast({ title: label, tone: "success" }),
      onError: (error) => toast({ title: "The plan could not be updated", description: describeError(error), tone: "danger" }),
    });

  if (plan.isPending) return <SkeletonText lines={8} />;

  if (plan.isError) {
    if (plan.error instanceof ApiError && plan.error.isNotFound) {
      return (
        <EmptyState
          icon={<Sparkles className="h-8 w-8" />}
          title="No plan yet"
          description="The planner merges the topic sheet with the resume claims and allocates the 40-minute questioning budget."
          action={
            canEdit && editable ? (
              <Button onClick={() => generate.mutate()} loading={generate.isPending} leftIcon={<Sparkles className="h-4 w-4" aria-hidden />}>
                Generate plan
              </Button>
            ) : undefined
          }
        />
      );
    }
    return <ErrorNotice error={plan.error} onRetry={() => void plan.refetch()} subject="the plan" />;
  }

  const p = plan.data;
  const items = [...p.items].sort((a, b) => a.order - b.order);
  const active = items.filter((i) => !i.excluded);
  const allocated = active.reduce((sum, i) => sum + i.minutes, 0);
  const controls = canEdit && editable;

  return (
    <div className="flex flex-col gap-4">
      <div className="flex flex-wrap items-center gap-x-4 gap-y-2 text-sm text-fg-muted">
        <span>
          Version <span className="font-medium text-fg">{p.version}</span>
        </span>
        <span>
          Band <span className="font-medium text-fg">{BAND_LABELS[p.band] ?? p.band}</span>
        </span>
        <span>
          Questioning <span className="font-medium text-fg tabular-nums">{formatMinutes(allocated)}</span> of {formatMinutes(p.minutes_questioning)} ({formatMinutes(p.minutes_total)} session)
        </span>
        <span>
          Generated {formatDateTime(p.generated_at)} by {p.generated_by}
        </span>
        {controls && (
          <Button variant="outline" size="sm" className="ml-auto" onClick={() => generate.mutate()} loading={generate.isPending}>
            Regenerate
          </Button>
        )}
      </div>

      {p.band_mismatch_note && (
        <Alert tone="warning" title="Band mismatch">
          {p.band_mismatch_note}
        </Alert>
      )}
      {generate.isError && (
        <Alert tone="danger" title="The plan could not be generated">
          {describeError(generate.error)}
        </Alert>
      )}
      {!editable && <Alert tone="neutral">The interview has started; the plan is read-only. The planner re-plans after each topic from the time left.</Alert>}

      <ol className="flex flex-col gap-3">
        {items.map((item) => (
          <li key={item.topic_id}>
            <PlanItemCard item={item} controls={controls} busy={patch.isPending} onPin={() => apply({ pin_topic_ids: [item.topic_id] }, `${item.topic_name} pinned`)} onExclude={() => apply({ exclude_topic_ids: [item.topic_id] }, `${item.topic_name} excluded`)} onInclude={() => apply({ include_topic_ids: [item.topic_id] }, `${item.topic_name} included`)} />
          </li>
        ))}
      </ol>
    </div>
  );
}

interface PlanItemCardProps {
  item: PlanItem;
  controls: boolean;
  busy: boolean;
  onPin: () => void;
  onExclude: () => void;
  onInclude: () => void;
}

function PlanItemCard({ item, controls, busy, onPin, onExclude, onInclude }: PlanItemCardProps) {
  return (
    <Card className={cn(item.excluded && "opacity-60")}>
      <CardContent className="flex flex-col gap-3 p-4">
        <div className="flex flex-wrap items-start gap-2">
          <span className="flex h-6 w-6 shrink-0 items-center justify-center rounded-full bg-surface-inset text-xs font-semibold tabular-nums">{item.order + 1}</span>
          <div className="min-w-0 flex-1">
            <div className="flex flex-wrap items-center gap-1.5">
              <h3 className={cn("text-sm font-semibold", item.excluded && "line-through")}>{item.topic_name}</h3>
              <Badge tone={ORIGIN_TONE[item.origin]} size="sm" title="Why this topic is in the plan">
                {TOPIC_ORIGIN_LABELS[item.origin]}
              </Badge>
              {item.must_cover && (
                <Badge tone="warning" size="sm">
                  Must cover
                </Badge>
              )}
              {item.pinned && (
                <Badge tone="accent" size="sm" icon={<Pin className="h-3 w-3" aria-hidden />}>
                  Pinned
                </Badge>
              )}
              {item.excluded && (
                <Badge tone="danger" size="sm">
                  Excluded
                </Badge>
              )}
              {item.cut_for_time && (
                <Badge tone="danger" size="sm">
                  Cut for time
                </Badge>
              )}
            </div>
            <p className="mt-1 text-xs text-fg-muted">
              <span className="tabular-nums">{formatMinutes(item.minutes)}</span> · weight {item.weight}/5 · target level {item.target_depth} ({LEVEL_LABELS[item.target_depth]})
              {item.resume_claim_ids.length > 0 && ` · ${item.resume_claim_ids.length} resume claim${item.resume_claim_ids.length === 1 ? "" : "s"}`}
            </p>
          </div>
          {controls && (
            <div className="flex shrink-0 items-center gap-1">
              <Button variant="ghost" size="sm" onClick={onPin} disabled={busy || item.pinned || item.excluded} leftIcon={<Pin className="h-4 w-4" aria-hidden />} title={item.pinned ? "Already pinned" : "Keep this topic in every re-plan"}>
                Pin
              </Button>
              {item.excluded ? (
                <Button variant="ghost" size="sm" onClick={onInclude} disabled={busy} leftIcon={<Eye className="h-4 w-4" aria-hidden />}>
                  Include
                </Button>
              ) : (
                <Button variant="ghost" size="sm" onClick={onExclude} disabled={busy} leftIcon={<EyeOff className="h-4 w-4" aria-hidden />}>
                  Exclude
                </Button>
              )}
            </div>
          )}
        </div>

        {item.ladders.length > 0 && (
          <ul className="flex flex-col gap-2 border-t border-border pt-3">
            {item.ladders.map((ladder) => (
              <li key={ladder.id} className="rounded-md bg-surface-sunken p-3">
                <div className="flex flex-wrap items-center gap-2 text-xs text-fg-muted">
                  <span className="font-medium text-fg">{ladder.title}</span>
                  <span>
                    levels {ladder.starting_level}–{ladder.max_level}
                  </span>
                  <span className="tabular-nums">{formatMinutes(ladder.minutes)}</span>
                </div>
                <p className="mt-1.5 text-sm">
                  <span className="text-fg-muted">Seed: </span>“{ladder.seed_question}”
                </p>
                {ladder.context && <p className="mt-1 text-xs text-fg-muted">Context: {ladder.context}</p>}
                {ladder.next_band_probe && (
                  <p className="mt-1 text-xs text-fg-muted">
                    <span className="font-medium">Next-band probe:</span> {ladder.next_band_probe}
                  </p>
                )}
              </li>
            ))}
          </ul>
        )}
      </CardContent>
    </Card>
  );
}
