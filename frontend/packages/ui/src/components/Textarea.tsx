import * as React from "react";
import { cn } from "../lib/cn";
import { inputBaseClass } from "./Input";

export interface TextareaProps extends React.ComponentPropsWithRef<"textarea"> {
  invalid?: boolean;
}

export function Textarea({ className, invalid, ...props }: TextareaProps) {
  return (
    <textarea
      aria-invalid={invalid || props["aria-invalid"] || undefined}
      className={cn(inputBaseClass, "h-auto min-h-20 py-2 leading-relaxed", className)}
      {...props}
    />
  );
}
