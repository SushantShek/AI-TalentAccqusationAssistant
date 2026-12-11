"use client";

import { useEffect, useState } from "react";
import { Check, Copy } from "lucide-react";
import { Button, type ButtonProps, useToast } from "@interview/ui";

export interface CopyButtonProps extends Omit<ButtonProps, "onClick" | "children"> {
  value: string;
  /** Accessible label; defaults to "Copy". */
  label?: string;
  children?: React.ReactNode;
  toastTitle?: string;
}

export function CopyButton({ value, label = "Copy", children, toastTitle, variant = "outline", size = "sm", ...props }: CopyButtonProps) {
  const [copied, setCopied] = useState(false);
  const { toast } = useToast();

  useEffect(() => {
    if (!copied) return;
    const timer = setTimeout(() => setCopied(false), 1800);
    return () => clearTimeout(timer);
  }, [copied]);

  const copy = async () => {
    try {
      await navigator.clipboard.writeText(value);
      setCopied(true);
      if (toastTitle) toast({ title: toastTitle, tone: "success" });
    } catch {
      toast({ title: "Could not copy to the clipboard", tone: "danger" });
    }
  };

  return (
    <Button
      variant={variant}
      size={size}
      aria-label={copied ? "Copied" : label}
      onClick={() => void copy()}
      leftIcon={copied ? <Check className="h-4 w-4 text-success" aria-hidden /> : <Copy className="h-4 w-4" aria-hidden />}
      {...props}
    >
      {children ?? (copied ? "Copied" : label)}
    </Button>
  );
}
