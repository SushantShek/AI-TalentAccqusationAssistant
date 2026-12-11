import * as React from "react";
import { cn } from "../lib/cn";

export function Skeleton({ className, ...props }: React.ComponentPropsWithRef<"div">) {
  return <div aria-hidden className={cn("animate-pulse rounded-md bg-surface-inset", className)} {...props} />;
}

export interface SkeletonTextProps {
  lines?: number;
  className?: string;
}

export function SkeletonText({ lines = 3, className }: SkeletonTextProps) {
  return (
    <div className={cn("flex flex-col gap-2", className)} aria-hidden>
      {Array.from({ length: lines }).map((_, i) => (
        <Skeleton key={i} className={cn("h-3.5", i === lines - 1 ? "w-2/3" : "w-full")} />
      ))}
    </div>
  );
}
