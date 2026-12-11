"use client";

import { forwardRef, type ButtonHTMLAttributes, type ReactNode } from "react";
import { cn } from "@/lib/cn";
import { Spinner } from "./Spinner";

type Variant = "primary" | "secondary" | "ghost" | "danger";
type Size = "md" | "lg";

export interface ButtonProps extends ButtonHTMLAttributes<HTMLButtonElement> {
  variant?: Variant;
  size?: Size;
  loading?: boolean;
  icon?: ReactNode;
  /** Highlighted (pressed) state for toggles such as mute. */
  active?: boolean;
}

const variantClass: Record<Variant, string> = {
  primary: "bg-accent text-accent-foreground hover:brightness-110 border-transparent",
  secondary: "bg-surface text-foreground border-border hover:bg-surface-muted",
  ghost: "bg-transparent text-foreground border-transparent hover:bg-surface-muted",
  danger: "bg-danger-soft text-danger border-transparent hover:brightness-95",
};

const sizeClass: Record<Size, string> = {
  md: "min-h-11 px-4 text-base",
  lg: "min-h-13 px-6 text-lg",
};

export const Button = forwardRef<HTMLButtonElement, ButtonProps>(function Button(
  { className, variant = "primary", size = "md", loading, icon, active, children, disabled, ...rest },
  ref,
) {
  return (
    <button
      ref={ref}
      type="button"
      disabled={disabled || loading}
      aria-pressed={active}
      className={cn(
        "inline-flex items-center justify-center gap-2 rounded-xl border font-medium transition-colors",
        "disabled:cursor-not-allowed disabled:opacity-50",
        variantClass[variant],
        sizeClass[size],
        active && "ring-2 ring-accent ring-offset-2 ring-offset-background",
        className,
      )}
      {...rest}
    >
      {loading ? <Spinner className="size-5" /> : icon}
      {children}
    </button>
  );
});
