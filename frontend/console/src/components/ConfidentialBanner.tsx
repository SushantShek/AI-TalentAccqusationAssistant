import { Lock } from "lucide-react";

/** Persistent notice shown on every page of the internal console. */
export function ConfidentialBanner() {
  return (
    <div
      role="note"
      className="sticky top-0 z-50 flex h-6 items-center justify-center gap-1.5 bg-fg px-3 text-[11px] font-medium tracking-wide text-surface"
    >
      <Lock className="h-3 w-3" aria-hidden />
      <span>Internal — confidential. Access is logged.</span>
    </div>
  );
}
