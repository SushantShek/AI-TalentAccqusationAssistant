import * as React from "react";
import { cn } from "../lib/cn";

export function DescriptionList({ className, ...props }: React.ComponentPropsWithRef<"dl">) {
  return <dl className={cn("grid grid-cols-1 gap-x-6 gap-y-3 sm:grid-cols-2", className)} {...props} />;
}

export interface DescriptionItemProps {
  term: React.ReactNode;
  children: React.ReactNode;
  className?: string;
}

export function DescriptionItem({ term, children, className }: DescriptionItemProps) {
  return (
    <div className={cn("flex min-w-0 flex-col gap-0.5", className)}>
      <dt className="text-xs font-medium uppercase tracking-wide text-fg-subtle">{term}</dt>
      <dd className="min-w-0 text-sm text-fg break-words">{children}</dd>
    </div>
  );
}
