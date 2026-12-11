import * as React from "react";
import { cn } from "../lib/cn";

/** Mirrors `InterviewState` in backend/interview_agent/core/models.py. */
export type InterviewState =
  | "scheduled"
  | "lobby"
  | "id_check"
  | "intro"
  | "questioning"
  | "closing"
  | "ended"
  | "grading"
  | "in_review"
  | "published"
  | "aborted";

export const INTERVIEW_STATES: readonly InterviewState[] = [
  "scheduled",
  "lobby",
  "id_check",
  "intro",
  "questioning",
  "closing",
  "ended",
  "grading",
  "in_review",
  "published",
  "aborted",
];

export const INTERVIEW_STATE_LABELS: Record<InterviewState, string> = {
  scheduled: "Scheduled",
  lobby: "Lobby",
  id_check: "ID check",
  intro: "Intro",
  questioning: "Questioning",
  closing: "Closing",
  ended: "Ended",
  grading: "Grading",
  in_review: "In review",
  published: "Published",
  aborted: "Aborted",
};

/** States in which the room is open and a live feed is meaningful. */
export const LIVE_INTERVIEW_STATES: readonly InterviewState[] = [
  "lobby",
  "id_check",
  "intro",
  "questioning",
  "closing",
];

/** States after which nothing changes any more. */
export const TERMINAL_INTERVIEW_STATES: readonly InterviewState[] = ["published", "aborted"];

const STYLES: Record<InterviewState, { pill: string; dot: string; live?: boolean }> = {
  scheduled: { pill: "bg-surface-inset text-fg-muted", dot: "bg-fg-subtle" },
  lobby: { pill: "bg-info-soft text-info", dot: "bg-info" },
  id_check: { pill: "bg-warning-soft text-warning", dot: "bg-warning", live: true },
  intro: { pill: "bg-accent-soft text-accent", dot: "bg-accent", live: true },
  questioning: { pill: "bg-accent text-accent-fg", dot: "bg-accent-fg", live: true },
  closing: { pill: "bg-violet-soft text-violet", dot: "bg-violet", live: true },
  ended: { pill: "bg-surface-inset text-fg", dot: "bg-fg-muted" },
  grading: { pill: "bg-violet-soft text-violet", dot: "bg-violet" },
  in_review: { pill: "bg-warning-soft text-warning", dot: "bg-warning" },
  published: { pill: "bg-success-soft text-success", dot: "bg-success" },
  aborted: { pill: "bg-danger-soft text-danger", dot: "bg-danger" },
};

export interface StatePillProps extends React.ComponentPropsWithRef<"span"> {
  state: InterviewState | string;
  size?: "sm" | "md";
  showDot?: boolean;
}

export function isInterviewState(value: string): value is InterviewState {
  return (INTERVIEW_STATES as readonly string[]).includes(value);
}

export function StatePill({ state, size = "md", showDot = true, className, ...props }: StatePillProps) {
  const known = isInterviewState(state);
  const style = known ? STYLES[state] : { pill: "bg-surface-inset text-fg-muted", dot: "bg-fg-subtle" };
  const label = known ? INTERVIEW_STATE_LABELS[state] : state;
  return (
    <span
      className={cn(
        "inline-flex items-center gap-1.5 rounded-full font-medium whitespace-nowrap",
        size === "sm" ? "px-1.5 text-[11px] leading-5" : "px-2 py-0.5 text-xs leading-5",
        style.pill,
        className,
      )}
      {...props}
    >
      {showDot && (
        <span className="relative flex h-1.5 w-1.5" aria-hidden>
          {style.live && (
            <span className={cn("absolute inline-flex h-full w-full animate-ping rounded-full opacity-60", style.dot)} />
          )}
          <span className={cn("relative inline-flex h-1.5 w-1.5 rounded-full", style.dot)} />
        </span>
      )}
      {label}
    </span>
  );
}
