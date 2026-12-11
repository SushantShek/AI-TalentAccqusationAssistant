import { cn } from "@interview/ui";

export function JsonView({ value, className }: { value: unknown; className?: string }) {
  return (
    <pre
      className={cn(
        "max-h-64 overflow-auto rounded-md border border-border bg-surface-sunken p-3 font-mono text-xs leading-relaxed text-fg-muted",
        className,
      )}
    >
      {JSON.stringify(value, null, 2)}
    </pre>
  );
}
