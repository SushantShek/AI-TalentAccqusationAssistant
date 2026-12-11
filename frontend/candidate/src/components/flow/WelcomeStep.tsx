"use client";

import { Camera, Clock, Mic, UserRoundCheck, Video } from "lucide-react";
import { Banner } from "@/components/ui/Banner";
import { Button } from "@/components/ui/Button";
import { StepShell } from "./StepShell";

interface WelcomeStepProps {
  firstName: string;
  minutesTotal: number;
  recordingNotice: string;
  returning: boolean;
  onContinue: () => void;
}

export function WelcomeStep({ firstName, minutesTotal, recordingNotice, returning, onContinue }: WelcomeStepProps) {
  const minutes = Math.max(1, Math.round(minutesTotal));
  const greeting = firstName ? `Welcome, ${firstName}` : "Welcome";

  const items = [
    {
      icon: <Mic className="size-6" />,
      title: "A voice conversation",
      body: "You will talk with an AI interviewer. Speak naturally, as you would with a person. You can ask it to repeat a question at any time.",
    },
    {
      icon: <Clock className="size-6" />,
      title: `About ${minutes} minutes`,
      body: "The interviewer keeps track of time, so you do not need to.",
    },
    {
      icon: <Camera className="size-6" />,
      title: "Show your ID at the start",
      body: "You will be asked to hold a photo ID up to your camera, then look at the camera. This confirms it is you.",
    },
    {
      icon: <Video className="size-6" />,
      title: "It is recorded",
      body: "Audio and video are recorded so a member of the hiring team can review the conversation later.",
    },
    {
      icon: <UserRoundCheck className="size-6" />,
      title: "A person reviews it",
      body: "The AI only runs the conversation. People on the hiring team make the decisions and will be in touch about next steps.",
    },
  ];

  return (
    <StepShell
      step={{ index: 1, total: returning ? 2 : 3 }}
      title={returning ? `Welcome back${firstName ? `, ${firstName}` : ""}` : greeting}
      lead={
        returning
          ? "Let's get you reconnected. We will quickly check your camera and microphone, then take you back into the interview."
          : "Here is what will happen. It should take a minute to get set up."
      }
      footer={
        <Button size="lg" onClick={onContinue} className="w-full sm:w-auto">
          Continue
        </Button>
      }
    >
      <ul className="flex flex-col gap-4">
        {items.map((item) => (
          <li key={item.title} className="flex gap-4">
            <span className="mt-0.5 flex size-10 shrink-0 items-center justify-center rounded-full bg-accent-soft text-accent" aria-hidden="true">
              {item.icon}
            </span>
            <div>
              <p className="font-medium">{item.title}</p>
              <p className="text-muted">{item.body}</p>
            </div>
          </li>
        ))}
      </ul>
      {recordingNotice ? (
        <Banner tone="info" className="mt-6">
          <p className="font-medium">Recording notice</p>
          <p className="mt-1">{recordingNotice}</p>
        </Banner>
      ) : null}
      <p className="mt-6 text-base text-muted">
        Tip: find a quiet, well-lit spot, and have your photo ID ready.
      </p>
    </StepShell>
  );
}
