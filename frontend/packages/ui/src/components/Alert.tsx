import * as React from "react";
import { CircleAlert, CircleCheck, Info, TriangleAlert } from "lucide-react";
import { cn } from "../lib/cn";

export type AlertTone = "neutral" | "info" | "success" | "warning" | "danger";

const TONES: Record<AlertTone, { box: string; icon: React.ReactNode }> = {
  neutral: { box: "border-border bg-surface-sunken text-fg", icon: <Info className="h-4 w-4" /> },
  info: { box: "border-info/30 bg-info-soft text-fg", icon: <Info className="h-4 w-4 text-info" /> },
  success: {
    box: "border-success/30 bg-success-soft text-fg",
    icon: <CircleCheck className="h-4 w-4 text-success" />,
  },
  warning: {
    box: "border-warning/30 bg-warning-soft text-fg",
    icon: <TriangleAlert className="h-4 w-4 text-warning" />,
  },
  danger: {
    box: "border-danger/30 bg-danger-soft text-fg",
    icon: <CircleAlert className="h-4 w-4 text-danger" />,
  },
};

export interface AlertProps extends Omit<React.ComponentPropsWithRef<"div">, "title"> {
  tone?: AlertTone;
  title?: React.ReactNode;
  icon?: React.ReactNode;
  action?: React.ReactNode;
}

export function Alert({ tone = "neutral", title, icon, action, className, children, ...props }: AlertProps) {
  const t = TONES[tone];
  return (
    <div
      role={tone === "danger" || tone === "warning" ? "alert" : "status"}
      className={cn("flex items-start gap-3 rounded-lg border px-4 py-3 text-sm", t.box, className)}
      {...props}
    >
      <span className="mt-0.5 shrink-0" aria-hidden>
        {icon ?? t.icon}
      </span>
      <div className="min-w-0 flex-1">
        {title && <p className="font-semibold">{title}</p>}
        {children && <div className={cn("text-fg-muted", title && "mt-0.5")}>{children}</div>}
      </div>
      {action && <div className="shrink-0">{action}</div>}
    </div>
  );
}
