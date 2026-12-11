import * as React from "react";
import { cn } from "../lib/cn";

/** Mirrors `Grade` in backend/interview_agent/core/levels.py. */
export type Grade = "beginner" | "intermediate" | "high_intermediate" | "advanced" | "not_enough_evidence";

export const GRADES: readonly Grade[] = [
  "beginner",
  "intermediate",
  "high_intermediate",
  "advanced",
  "not_enough_evidence",
];

export const GRADE_LABELS: Record<Grade, string> = {
  beginner: "Beginner",
  intermediate: "Intermediate",
  high_intermediate: "High Intermediate",
  advanced: "Advanced",
  not_enough_evidence: "Not enough evidence",
};

/** Ladder level each grade corresponds to (0 = no grade). */
export const GRADE_LEVEL: Record<Grade, number> = {
  not_enough_evidence: 0,
  beginner: 1,
  intermediate: 2,
  high_intermediate: 3,
  advanced: 4,
};

/** CSS variable carrying the grade colour (defined in theme.css, one ordinal ramp). */
export function gradeColorVar(grade: Grade): string {
  const level = GRADE_LEVEL[grade];
  return level === 0 ? "var(--chart-grade-none)" : `var(--chart-grade-${level})`;
}

export function isGrade(value: string): value is Grade {
  return (GRADES as readonly string[]).includes(value);
}

export interface GradePillProps extends React.ComponentPropsWithRef<"span"> {
  grade: Grade | string;
  size?: "sm" | "md" | "lg";
}

/**
 * Grade label with a colour swatch. Text stays in text tokens; the swatch carries the colour,
 * so the grade is never communicated by colour alone.
 */
export function GradePill({ grade, size = "md", className, ...props }: GradePillProps) {
  const known = isGrade(grade);
  const label = known ? GRADE_LABELS[grade] : grade;
  const none = !known || grade === "not_enough_evidence";
  return (
    <span
      className={cn(
        "inline-flex items-center gap-1.5 rounded-full border font-medium whitespace-nowrap",
        none ? "border-dashed border-border-strong text-fg-muted" : "border-border bg-surface text-fg",
        size === "sm" && "px-1.5 text-[11px] leading-5",
        size === "md" && "px-2 py-0.5 text-xs leading-5",
        size === "lg" && "px-3 py-1 text-sm leading-6",
        className,
      )}
      {...props}
    >
      <span
        aria-hidden
        className={cn("inline-block shrink-0 rounded-sm", size === "lg" ? "h-3 w-3" : "h-2.5 w-2.5")}
        style={{ backgroundColor: known ? gradeColorVar(grade) : "var(--chart-grade-none)" }}
      />
      {label}
    </span>
  );
}
