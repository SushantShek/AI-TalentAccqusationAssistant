import type { HTMLAttributes, ReactNode } from "react";
import { cn } from "@/lib/cn";

type Tone = "info" | "success" | "warning" | "danger";

const toneClass: Record<Tone, string> = {
  info: "bg-accent-soft text-foreground border-accent/30",
  success: "bg-success-soft text-foreground border-success/30",
  warning: "bg-warning-soft text-foreground border-warning/40",
  danger: "bg-danger-soft text-foreground border-danger/40",
};

export interface BannerProps extends HTMLAttributes<HTMLDivElement> {
  tone?: Tone;
  icon?: ReactNode;
  /** `alert` interrupts screen readers; use only for problems that need action. */
  live?: "status" | "alert";
}

export function Banner({ tone = "info", icon, live = "status", className, children, ...rest }: BannerProps) {
  return (
    <div
      role={live}
      className={cn("flex items-start gap-3 rounded-xl border px-4 py-3 text-base", toneClass[tone], className)}
      {...rest}
    >
      {icon ? <span className="mt-0.5 shrink-0" aria-hidden="true">{icon}</span> : null}
      <div className="min-w-0 flex-1">{children}</div>
    </div>
  );
}
