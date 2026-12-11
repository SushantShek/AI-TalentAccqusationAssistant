import * as React from "react";
import { cn } from "../lib/cn";

export type BadgeTone = "neutral" | "accent" | "info" | "success" | "warning" | "danger" | "violet" | "outline";

const TONES: Record<BadgeTone, string> = {
  neutral: "bg-surface-inset text-fg-muted",
  accent: "bg-accent-soft text-accent",
  info: "bg-info-soft text-info",
  success: "bg-success-soft text-success",
  warning: "bg-warning-soft text-warning",
  danger: "bg-danger-soft text-danger",
  violet: "bg-violet-soft text-violet",
  outline: "border border-border-strong text-fg-muted",
};

export interface BadgeProps extends React.ComponentPropsWithRef<"span"> {
  tone?: BadgeTone;
  size?: "sm" | "md";
  icon?: React.ReactNode;
}

export function Badge({ tone = "neutral", size = "md", icon, className, children, ...props }: BadgeProps) {
  return (
    <span
      className={cn(
        "inline-flex items-center gap-1 rounded-full font-medium whitespace-nowrap",
        size === "sm" ? "px-1.5 py-0 text-[11px] leading-5" : "px-2 py-0.5 text-xs leading-5",
        TONES[tone],
        className,
      )}
      {...props}
    >
      {icon}
      {children}
    </span>
  );
}
