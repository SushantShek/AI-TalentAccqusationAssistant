import { LoaderCircle } from "lucide-react";
import { cn } from "../lib/cn";

export interface SpinnerProps {
  label?: string;
  className?: string;
  size?: "sm" | "md" | "lg";
}

const SIZES = { sm: "h-4 w-4", md: "h-6 w-6", lg: "h-8 w-8" } as const;

export function Spinner({ label = "Loading", className, size = "md" }: SpinnerProps) {
  return (
    <span role="status" className={cn("inline-flex items-center text-fg-muted", className)}>
      <LoaderCircle className={cn("animate-spin", SIZES[size])} aria-hidden />
      <span className="sr-only">{label}</span>
    </span>
  );
}
