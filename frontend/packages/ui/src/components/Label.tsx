import * as React from "react";
import { cn } from "../lib/cn";

export interface LabelProps extends React.ComponentPropsWithRef<"label"> {
  required?: boolean;
}

export function Label({ className, required, children, ...props }: LabelProps) {
  return (
    <label className={cn("text-sm font-medium leading-none text-fg", className)} {...props}>
      {children}
      {required && (
        <span aria-hidden className="ml-0.5 text-danger">
          *
        </span>
      )}
    </label>
  );
}
