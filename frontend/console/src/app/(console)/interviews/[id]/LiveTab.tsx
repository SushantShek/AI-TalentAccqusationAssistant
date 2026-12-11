"use client";

import { useEffect, useState } from "react";
import { Activity, Flag, Radio } from "lucide-react";
import { Alert, Badge, Card, CardContent, EmptyState, LIVE_INTERVIEW_STATES, ProgressBar, StatePill } from "@interview/ui";
import { ErrorNotice } from "@/components/ErrorNotice";
import type { LiveStatusHook } from "@/lib/api/hooks";
import { INTEGRITY_FLAG_LABELS, LEVEL_DESCRIPTIONS, LEVEL_LABELS } from "@/lib/api/labels";
import type { InterviewOut } from "@/lib/api/types";
import { formatClock, formatDateTime, formatPercent } from "@/lib/format";

export interface LiveTabProps {
  interview: InterviewOut;
  live: LiveStatusHook;
  /** False once the interview is over; the feed is not opened then. */
  enabled: boolean;
}

function ConnectionBadge({ live, enabled }: { live: LiveStatusHook; enabled: boolean }) {
  const { state, retryInMs, attempt } = live.connection;
  if (!enabled) return <Badge>Feed closed</Badge>;
  if (state === "open")
    return (
      <Badge tone="success" icon={<Radio className="h-3 w-3" aria-hidden />}>
        Live
      </Badge>
    );
  if (state === "connecting") return <Badge tone="info">Connecting…</Badge>;
  if (state === "reconnecting")
    return (
      <Badge tone="warning">
        Reconnecting{retryInMs ? ` in ${Math.ceil(retryInMs / 1000)}s` : "…"}
        {attempt > 1 ? ` (attempt ${attempt})` : ""}
      </Badge>
    );
  return <Badge>Disconnected</Badge>;
}

export function LiveTab({ interview, live, enabled }: LiveTabProps) {
  const status = live.status;
  const state = status?.state ?? interview.state;
  const isLive = (LIVE_INTERVIEW_STATES as readonly string[]).includes(state);
  const ticking = isLive && live.connection.state === "open" && Boolean(status);

  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    if (!ticking) return;
    const timer = setInterval(() => setNow(Date.now()), 1000);
    return () => clearInterval(timer);
  }, [ticking]);

  const elapsed = status
    ? status.elapsed_ms + (ticking ? Math.min(60_000, Math.max(0, now - new Date(status.updated_at).getTime())) : 0)
    : null;

  const flags = [...(status?.flags ?? [])].sort((a, b) => a.start_ms - b.start_ms);

  return (
    <div className="flex flex-col gap-4">
      <div className="flex flex-wrap items-center gap-2">
        <ConnectionBadge live={live} enabled={enabled} />
        {status && <span className="text-xs text-fg-muted">Updated {formatDateTime(status.updated_at)}</span>}
      </div>

      {live.connection.error && live.connection.state === "closed" && <ErrorNotice error={live.connection.error} subject="the live feed" />}

      {!status && !live.connection.error && (
        <EmptyState
          compact
          icon={<Activity className="h-7 w-7" />}
          title={
            !enabled
              ? "The interview is over"
              : state === "scheduled"
                ? "Waiting for the candidate to open the join link"
                : "Waiting for the first status update"
          }
          description={!enabled ? "Review the transcript, ID check and integrity tabs." : "Status appears here as soon as the room reports it."}
        />
      )}

      {status && (
        <>
          <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
            <Card>
              <CardContent className="p-4">
                <p className="text-xs font-medium text-fg-muted">State</p>
                <div className="mt-1.5">
                  <StatePill state={status.state} />
                </div>
              </CardContent>
            </Card>
            <Card>
              <CardContent className="p-4">
                <p className="text-xs font-medium text-fg-muted">Elapsed</p>
                <p className="mt-1 text-2xl font-semibold tabular-nums" aria-live="off">
                  {formatClock(elapsed)}
                </p>
              </CardContent>
            </Card>
            <Card>
              <CardContent className="p-4">
                <p className="text-xs font-medium text-fg-muted">Current topic</p>
                <p className="mt-1 truncate text-sm font-semibold" title={status.current_topic ?? undefined}>
                  {status.current_topic ?? <span className="text-fg-subtle">None yet</span>}
                </p>
                {status.current_level != null && (
                  <p className="text-xs text-fg-muted" title={LEVEL_DESCRIPTIONS[status.current_level]}>
                    Level {status.current_level} · {LEVEL_LABELS[status.current_level] ?? ""}
                  </p>
                )}
              </CardContent>
            </Card>
            <Card>
              <CardContent className="p-4">
                <ProgressBar label="Topics done" value={status.topics_done} max={Math.max(status.topics_total, status.topics_done)} />
              </CardContent>
            </Card>
          </div>

          <Card>
            <CardContent className="p-4">
              <p className="text-xs font-medium text-fg-muted">Last agent text</p>
              <blockquote className="mt-1.5 border-l-2 border-accent pl-3 text-sm leading-relaxed" aria-live="polite">
                {status.last_agent_text ?? <span className="text-fg-subtle">Nothing said yet.</span>}
              </blockquote>
            </CardContent>
          </Card>

          <Card>
            <CardContent className="flex flex-col gap-3 p-4">
              <div className="flex items-center justify-between gap-2">
                <p className="flex items-center gap-1.5 text-sm font-semibold">
                  <Flag className="h-4 w-4 text-fg-muted" aria-hidden />
                  Integrity flags
                  <Badge size="sm">{flags.length}</Badge>
                </p>
                <span className="text-xs text-fg-subtle">Review items, not verdicts</span>
              </div>
              {flags.length === 0 ? (
                <p className="text-sm text-fg-muted">No flags so far.</p>
              ) : (
                <ol className="relative flex flex-col gap-2 border-l border-border pl-4">
                  {flags.map((flag) => (
                    <li key={flag.id} className="relative text-sm">
                      <span aria-hidden className="absolute -left-[21px] top-1.5 h-2.5 w-2.5 rounded-full border-2 border-surface bg-warning" />
                      <span className="font-mono text-xs text-fg-muted">
                        {formatClock(flag.start_ms)}–{formatClock(flag.end_ms)}
                      </span>{" "}
                      <span className="font-medium">{INTEGRITY_FLAG_LABELS[flag.kind] ?? flag.kind}</span>{" "}
                      <span className="text-xs text-fg-muted">confidence {formatPercent(flag.confidence)}</span>
                    </li>
                  ))}
                </ol>
              )}
            </CardContent>
          </Card>
        </>
      )}

      {status && !isLive && enabled && <Alert tone="neutral">The room has closed. Grading starts automatically once the recording is finalised.</Alert>}
    </div>
  );
}
