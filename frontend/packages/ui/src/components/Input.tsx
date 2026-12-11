import * as React from "react";
import { cn } from "../lib/cn";

export const inputBaseClass =
  "flex h-9 w-full min-w-0 rounded-md border border-border-strong bg-surface px-3 py-1 text-sm text-fg " +
  "shadow-xs placeholder:text-fg-subtle focus-visible:border-transparent focus-visible:outline-none " +
  "focus-visible:ring-2 focus-visible:ring-focus disabled:cursor-not-allowed disabled:opacity-50 " +
  "aria-invalid:border-danger aria-invalid:focus-visible:ring-danger " +
  "file:mr-3 file:border-0 file:bg-transparent file:text-sm file:font-medium file:text-fg";

export interface InputProps extends React.ComponentPropsWithRef<"input"> {
  invalid?: boolean;
}

export function Input({ className, invalid, type = "text", ...props }: InputProps) {
  return (
    <input
      type={type}
      aria-invalid={invalid || props["aria-invalid"] || undefined}
      className={cn(inputBaseClass, className)}
      {...props}
    />
  );
}
