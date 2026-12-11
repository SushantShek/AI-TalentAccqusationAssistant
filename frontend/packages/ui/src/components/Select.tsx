import * as React from "react";
import { ChevronDown } from "lucide-react";
import { cn } from "../lib/cn";
import { inputBaseClass } from "./Input";

export interface SelectProps extends React.ComponentPropsWithRef<"select"> {
  invalid?: boolean;
  /** Wrapper class name (the select itself takes `className`). */
  wrapperClassName?: string;
}

export function Select({ className, wrapperClassName, invalid, children, ...props }: SelectProps) {
  return (
    <span className={cn("relative block w-full", wrapperClassName)}>
      <select
        aria-invalid={invalid || props["aria-invalid"] || undefined}
        className={cn(inputBaseClass, "appearance-none pr-9", className)}
        {...props}
      >
        {children}
      </select>
      <ChevronDown
        aria-hidden
        className="pointer-events-none absolute right-3 top-1/2 h-4 w-4 -translate-y-1/2 text-fg-subtle"
      />
    </span>
  );
}
