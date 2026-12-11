"use client";

import { useState, type FormEvent, type KeyboardEvent } from "react";
import { SendHorizontal } from "lucide-react";
import { Banner } from "@/components/ui/Banner";
import { Button } from "@/components/ui/Button";

interface TextComposerProps {
  onSend: (text: string) => void;
  agentForcedText: boolean;
  disabled: boolean;
}

export function TextComposer({ onSend, agentForcedText, disabled }: TextComposerProps) {
  const [value, setValue] = useState("");

  const submit = (event?: FormEvent) => {
    event?.preventDefault();
    const text = value.trim();
    if (!text) return;
    onSend(text);
    setValue("");
  };

  const onKeyDown = (event: KeyboardEvent<HTMLTextAreaElement>) => {
    if (event.key === "Enter" && !event.shiftKey) {
      event.preventDefault();
      submit();
    }
  };

  return (
    <form id="text-composer" onSubmit={submit} className="flex flex-col gap-3 rounded-2xl border border-border bg-surface p-4" aria-label="Type your answer">
      {agentForcedText ? (
        <Banner tone="warning">
          Voice input is not available right now, so please type your answers. Your interviewer will read them.
        </Banner>
      ) : null}
      <label htmlFor="composer-input" className="font-medium">
        Type your answer
      </label>
      <textarea
        id="composer-input"
        value={value}
        onChange={(e) => setValue(e.target.value)}
        onKeyDown={onKeyDown}
        rows={3}
        disabled={disabled}
        placeholder="Write your answer here. Press Enter to send, Shift+Enter for a new line."
        className="w-full resize-y rounded-xl border border-border bg-background p-3 text-base text-foreground placeholder:text-muted/70"
      />
      <div className="flex justify-end">
        <Button type="submit" disabled={disabled || value.trim().length === 0} icon={<SendHorizontal className="size-5" aria-hidden="true" />}>
          Send
        </Button>
      </div>
    </form>
  );
}
