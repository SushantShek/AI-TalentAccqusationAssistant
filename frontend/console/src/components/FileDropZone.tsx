"use client";

import { useId, useRef, useState, type DragEvent } from "react";
import { FileUp, X } from "lucide-react";
import { Button, cn } from "@interview/ui";

export interface FileDropZoneProps {
  label: string;
  /** Comma-separated accept list, e.g. ".csv,.json,.docx". */
  accept: string;
  file: File | null;
  onFile: (file: File | null) => void;
  hint?: string;
  disabled?: boolean;
  className?: string;
  error?: string;
}

function matchesAccept(file: File, accept: string): boolean {
  const rules = accept
    .split(",")
    .map((r) => r.trim().toLowerCase())
    .filter(Boolean);
  if (rules.length === 0) return true;
  const name = file.name.toLowerCase();
  const type = file.type.toLowerCase();
  return rules.some((rule) => {
    if (rule.startsWith(".")) return name.endsWith(rule);
    if (rule.endsWith("/*")) return type.startsWith(rule.slice(0, -1));
    return type === rule;
  });
}

export function FileDropZone({ label, accept, file, onFile, hint, disabled, className, error }: FileDropZoneProps) {
  const inputRef = useRef<HTMLInputElement>(null);
  const [dragging, setDragging] = useState(false);
  const [localError, setLocalError] = useState<string | null>(null);
  const hintId = useId();

  const pick = (candidate: File | undefined) => {
    if (!candidate) return;
    if (!matchesAccept(candidate, accept)) {
      setLocalError(`Unsupported file type. Accepted: ${accept}`);
      return;
    }
    setLocalError(null);
    onFile(candidate);
  };

  const onDrop = (event: DragEvent<HTMLDivElement>) => {
    event.preventDefault();
    setDragging(false);
    if (disabled) return;
    pick(event.dataTransfer.files?.[0]);
  };

  const shownError = error ?? localError;

  return (
    <div className={cn("flex flex-col gap-1.5", className)}>
      <div
        role="button"
        tabIndex={disabled ? -1 : 0}
        aria-disabled={disabled || undefined}
        aria-describedby={hintId}
        onClick={() => !disabled && inputRef.current?.click()}
        onKeyDown={(event) => {
          if (disabled) return;
          if (event.key === "Enter" || event.key === " ") {
            event.preventDefault();
            inputRef.current?.click();
          }
        }}
        onDragOver={(event) => {
          event.preventDefault();
          if (!disabled) setDragging(true);
        }}
        onDragLeave={() => setDragging(false)}
        onDrop={onDrop}
        className={cn(
          "flex cursor-pointer flex-col items-center justify-center gap-2 rounded-lg border-2 border-dashed px-4 py-8 text-center transition-colors",
          "focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-focus",
          dragging ? "border-accent bg-accent-soft" : "border-border-strong bg-surface hover:bg-surface-sunken",
          disabled && "cursor-not-allowed opacity-60",
          shownError && "border-danger",
        )}
      >
        <FileUp className="h-6 w-6 text-fg-subtle" aria-hidden />
        <p className="text-sm font-medium">{label}</p>
        <p id={hintId} className="text-xs text-fg-muted">
          {hint ?? `Drag and drop, or click to choose (${accept}).`}
        </p>
        <input
          ref={inputRef}
          type="file"
          accept={accept}
          className="sr-only"
          tabIndex={-1}
          disabled={disabled}
          onChange={(event) => {
            pick(event.target.files?.[0]);
            event.target.value = "";
          }}
        />
      </div>
      {file && (
        <div className="flex items-center justify-between gap-2 rounded-md border border-border bg-surface-sunken px-3 py-1.5 text-sm">
          <span className="truncate" title={file.name}>
            {file.name}{" "}
            <span className="text-xs text-fg-muted">({Math.max(1, Math.round(file.size / 1024))} KB)</span>
          </span>
          <Button
            variant="ghost"
            size="icon-sm"
            aria-label="Remove file"
            disabled={disabled}
            onClick={(event) => {
              event.stopPropagation();
              onFile(null);
            }}
          >
            <X className="h-4 w-4" aria-hidden />
          </Button>
        </div>
      )}
      {shownError && (
        <p role="alert" className="text-xs font-medium text-danger">
          {shownError}
        </p>
      )}
    </div>
  );
}
