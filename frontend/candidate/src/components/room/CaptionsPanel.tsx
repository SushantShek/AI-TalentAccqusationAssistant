"use client";

import { useEffect, useRef } from "react";
import type { CaptionLine } from "@/hooks/useInterviewProtocol";
import { cn } from "@/lib/cn";

interface CaptionsPanelProps {
  captions: CaptionLine[];
  firstName: string;
}

export function CaptionsPanel({ captions, firstName }: CaptionsPanelProps) {
  const endRef = useRef<HTMLDivElement>(null);
  const prefersReducedMotion = useRef(false);

  useEffect(() => {
    prefersReducedMotion.current = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
  }, []);

  useEffect(() => {
    endRef.current?.scrollIntoView({ behavior: prefersReducedMotion.current ? "auto" : "smooth", block: "end" });
  }, [captions]);

  const recent = captions.slice(-6);

  return (
    <section
      aria-label="Captions"
      className="max-h-44 overflow-y-auto rounded-2xl border border-border bg-surface px-4 py-3 text-base sm:max-h-52 sm:text-lg"
    >
      {recent.length === 0 ? (
        <p className="text-muted">Captions will appear here.</p>
      ) : (
        <ol className="flex flex-col gap-2">
          {recent.map((line) => (
            <li key={line.segmentId} className="flex gap-3">
              <span className="shrink-0 font-medium text-muted">
                {line.speaker === "agent" ? "Interviewer" : firstName || "You"}
              </span>
              <span className={cn(!line.final && "text-muted")}>{line.text}</span>
            </li>
          ))}
        </ol>
      )}
      <div ref={endRef} />
    </section>
  );
}
