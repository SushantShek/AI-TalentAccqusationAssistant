"use client";

import { useState } from "react";
import { Banner } from "@/components/ui/Banner";
import { Button } from "@/components/ui/Button";
import { Checkbox } from "@/components/ui/Checkbox";
import { StepShell } from "./StepShell";

interface ConsentStepProps {
  onBack: () => void;
  onSubmit: (consent: { recording: boolean; id_capture: boolean }) => Promise<void>;
}

export function ConsentStep({ onBack, onSubmit }: ConsentStepProps) {
  const [recording, setRecording] = useState(false);
  const [idCapture, setIdCapture] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const canContinue = recording && idCapture && !busy;

  const submit = async () => {
    setBusy(true);
    setError(null);
    try {
      await onSubmit({ recording, id_capture: idCapture });
    } catch {
      setError("We could not save your consent. Please check your connection and try again.");
    } finally {
      setBusy(false);
    }
  };

  return (
    <StepShell
      step={{ index: 3, total: 3 }}
      title="Before we start"
      lead="Please confirm the two points below. Both are needed to run the interview."
      footer={
        <>
          <Button variant="secondary" size="lg" onClick={onBack} disabled={busy} className="w-full sm:w-auto">
            Back
          </Button>
          <Button size="lg" onClick={submit} disabled={!canContinue} loading={busy} className="w-full sm:w-auto">
            Start the interview
          </Button>
        </>
      }
    >
      <div className="flex flex-col gap-4">
        <Checkbox
          checked={recording}
          onChange={(e) => setRecording(e.target.checked)}
          label="I agree to this interview being recorded."
          description="Audio and video of the conversation are recorded so that a member of the hiring team can review it."
        />
        <Checkbox
          checked={idCapture}
          onChange={(e) => setIdCapture(e.target.checked)}
          label="I agree to show my photo ID to the camera."
          description="A picture of your ID and a picture of your face are taken at the start to confirm your identity."
        />
      </div>

      <details className="mt-6 rounded-xl border border-border bg-surface-muted p-4">
        <summary className="cursor-pointer font-medium text-accent">What is stored, in plain language</summary>
        <div className="mt-3 flex flex-col gap-2 text-muted">
          <p>
            <strong className="text-foreground">The recording and a transcript</strong> of the conversation, so that
            a person on the hiring team can review it.
          </p>
          <p>
            <strong className="text-foreground">The pictures of your ID and your face</strong>, kept separately and
            securely, used only to confirm your identity for this application.
          </p>
          <p>
            <strong className="text-foreground">Basic technical details</strong> about the session, such as whether your
            camera and microphone were working, so problems can be understood.
          </p>
          <p>
            Everything is kept in your region and deleted according to the hiring team&apos;s retention policy. If you
            have questions about your data, your recruiter can help.
          </p>
        </div>
      </details>

      {error ? (
        <Banner tone="danger" live="alert" className="mt-6">
          {error}
        </Banner>
      ) : null}
    </StepShell>
  );
}
