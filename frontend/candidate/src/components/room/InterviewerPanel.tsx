"use client";

import { Bot } from "lucide-react";
import { cn } from "@/lib/cn";

interface InterviewerPanelProps {
  speaking: boolean;
  present: boolean;
  agentText: string | null;
  nudge: string | null;
  connecting: boolean;
}

export function InterviewerPanel({ speaking, present, agentText, nudge, connecting }: InterviewerPanelProps) {
  return (
    <section
      aria-label="Interviewer"
      className="flex flex-1 flex-col items-center justify-center gap-6 rounded-2xl border border-border bg-surface p-6 text-center"
    >
      <div className="relative flex size-28 items-center justify-center sm:size-36">
        {speaking ? <span className="speak-ring absolute inset-0 rounded-full bg-speaking" aria-hidden="true" /> : null}
        <span
          className={cn(
            "relative flex size-24 items-center justify-center rounded-full bg-accent-soft text-accent transition-transform sm:size-32",
            speaking && "scale-105",
          )}
          aria-hidden="true"
        >
          <Bot className="size-12 sm:size-16" />
        </span>
      </div>
      <div className="flex flex-col items-center gap-1">
        <p className="text-lg font-semibold">Your interviewer</p>
        <p className="text-muted" role="status">
          {connecting
            ? "Connecting…"
            : !present
              ? "The interviewer will join in a moment."
              : speaking
                ? "Speaking"
                : "Listening"}
        </p>
      </div>

      <div className="w-full max-w-2xl" aria-live="polite" aria-atomic="true">
        {agentText ? <p className="text-xl leading-relaxed sm:text-2xl">{agentText}</p> : null}
        {nudge ? <p className="mt-3 text-lg text-muted italic">{nudge}</p> : null}
      </div>
    </section>
  );
}
