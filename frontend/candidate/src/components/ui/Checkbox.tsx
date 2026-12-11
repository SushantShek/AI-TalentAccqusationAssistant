"use client";

import { useId, type InputHTMLAttributes, type ReactNode } from "react";
import { cn } from "@/lib/cn";

interface CheckboxProps extends Omit<InputHTMLAttributes<HTMLInputElement>, "type"> {
  label: ReactNode;
  description?: ReactNode;
}

export function Checkbox({ label, description, className, id, ...rest }: CheckboxProps) {
  const autoId = useId();
  const inputId = id ?? autoId;
  const descriptionId = description ? `${inputId}-description` : undefined;
  return (
    <label
      htmlFor={inputId}
      className={cn(
        "flex cursor-pointer items-start gap-4 rounded-xl border border-border bg-surface p-4 transition-colors",
        "has-[:checked]:border-accent has-[:checked]:bg-accent-soft has-[:focus-visible]:ring-2 has-[:focus-visible]:ring-focus",
        className,
      )}
    >
      <input
        id={inputId}
        type="checkbox"
        aria-describedby={descriptionId}
        className="mt-1 size-6 shrink-0 cursor-pointer accent-accent"
        {...rest}
      />
      <span className="min-w-0">
        <span className="block font-medium">{label}</span>
        {description ? (
          <span id={descriptionId} className="mt-1 block text-base text-muted">
            {description}
          </span>
        ) : null}
      </span>
    </label>
  );
}
