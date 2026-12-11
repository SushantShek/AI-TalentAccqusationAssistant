"use client";

import { Flag } from "lucide-react";
import { Alert, Badge, Card, CardContent, CardDescription, CardHeader, CardTitle, EmptyState, SkeletonText } from "@interview/ui";
import { JsonView } from "@/components/JsonView";
import { ApiError } from "@/lib/api/client";
import { useInterviewReport } from "@/lib/api/hooks";
import { INTEGRITY_FLAG_DESCRIPTIONS, INTEGRITY_FLAG_LABELS } from "@/lib/api/labels";
import { INTEGRITY_FLAG_KINDS, type IntegrityFlag, type IntegrityFlagKind } from "@/lib/api/types";
import { formatClock, formatPercent } from "@/lib/format";

export interface IntegrityTabProps {
  interviewId: string;
  /** Flags received over the live feed, used until a report exists. */
  liveFlags: IntegrityFlag[] | null;
  /** Whether the interview is over (a report may exist). */
  postInterview: boolean;
}

export function IntegrityTab({ interviewId, liveFlags, postInterview }: IntegrityTabProps) {
  const report = useInterviewReport(interviewId, postInterview);

  if (postInterview && report.isPending) return <SkeletonText lines={6} />;

  const reportUnavailable = report.isError && !(report.error instanceof ApiError && (report.error.isNotFound || report.error.isForbidden));
  const flags: IntegrityFlag[] = report.data?.integrity_flags ?? liveFlags ?? [];
  const source = report.data ? "report" : liveFlags ? "live feed" : null;

  const groups = INTEGRITY_FLAG_KINDS.map((kind) => ({ kind, flags: flags.filter((f) => f.kind === kind).sort((a, b) => a.start_ms - b.start_ms) })).filter((g) => g.flags.length > 0);
  const unknown = flags.filter((f) => !(INTEGRITY_FLAG_KINDS as readonly string[]).includes(f.kind));
  if (unknown.length > 0) groups.push({ kind: "unknown" as IntegrityFlagKind, flags: unknown });

  return (
    <div className="flex flex-col gap-4">
      <Alert tone="info" title="Review items, not verdicts">
        Integrity detectors raise flags for a human to look at alongside the recording. A flag on its own is never a finding about the candidate, and candidates never see them.
      </Alert>

      {reportUnavailable && (
        <Alert tone="warning" title="The report could not be loaded">
          Showing {liveFlags ? "flags from the live feed" : "nothing"} instead.
        </Alert>
      )}

      {flags.length === 0 ? (
        <EmptyState compact icon={<Flag className="h-7 w-7" />} title="No integrity flags" description={postInterview ? "No detector raised a flag during this interview." : "Flags appear here as the detectors raise them during the interview."} />
      ) : (
        <>
          <p className="text-xs text-fg-muted">
            {flags.length} flag{flags.length === 1 ? "" : "s"} from the {source}. Times are offsets into the recording.
          </p>
          <div className="grid gap-3 lg:grid-cols-2">
            {groups.map((group) => (
              <Card key={group.kind}>
                <CardHeader className="pb-3">
                  <CardTitle className="flex items-center gap-2 text-sm">
                    {INTEGRITY_FLAG_LABELS[group.kind] ?? group.kind}
                    <Badge size="sm" tone="warning">
                      {group.flags.length}
                    </Badge>
                  </CardTitle>
                  <CardDescription>{INTEGRITY_FLAG_DESCRIPTIONS[group.kind] ?? "Flag raised by a detector."}</CardDescription>
                </CardHeader>
                <CardContent>
                  <ul className="flex flex-col divide-y divide-border">
                    {group.flags.map((flag) => (
                      <li key={flag.id} className="flex flex-col gap-1 py-2 first:pt-0 last:pb-0 text-sm">
                        <div className="flex flex-wrap items-center gap-2">
                          <span className="font-mono text-xs tabular-nums">
                            {formatClock(flag.start_ms)}–{formatClock(flag.end_ms)}
                          </span>
                          <span className="text-xs text-fg-muted">
                            {Math.max(1, Math.round((flag.end_ms - flag.start_ms) / 1000))}s · confidence {formatPercent(flag.confidence)}
                          </span>
                          <Badge size="sm" tone="outline" className="ml-auto">
                            Review item
                          </Badge>
                        </div>
                        {flag.details && Object.keys(flag.details).length > 0 && <JsonView value={flag.details} className="max-h-32" />}
                      </li>
                    ))}
                  </ul>
                </CardContent>
              </Card>
            ))}
          </div>
        </>
      )}
    </div>
  );
}
