import { cn } from "../lib/cn";

export interface ProgressBarProps {
  value: number;
  max: number;
  label: string;
  className?: string;
  showValue?: boolean;
}

/** Meter: the fill and the unfilled track are two steps of the same ramp. */
export function ProgressBar({ value, max, label, className, showValue = true }: ProgressBarProps) {
  const safeMax = max > 0 ? max : 1;
  const pct = Math.min(100, Math.max(0, (value / safeMax) * 100));
  return (
    <div className={cn("flex flex-col gap-1", className)}>
      <div className="flex items-center justify-between text-xs text-fg-muted">
        <span>{label}</span>
        {showValue && (
          <span className="tabular-nums">
            {value} / {max}
          </span>
        )}
      </div>
      <div
        role="progressbar"
        aria-label={label}
        aria-valuemin={0}
        aria-valuemax={max}
        aria-valuenow={value}
        className="h-2 w-full overflow-hidden rounded-full bg-accent-soft"
      >
        <div className="h-full rounded-full bg-accent transition-[width]" style={{ width: `${pct}%` }} />
      </div>
    </div>
  );
}
