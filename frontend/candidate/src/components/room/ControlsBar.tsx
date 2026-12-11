"use client";

import { Camera, CameraOff, Keyboard, Mic, MicOff, PauseCircle, PhoneOff, Repeat } from "lucide-react";
import { Button } from "@/components/ui/Button";
import type { RoomActions, RoomMedia } from "./types";

interface ControlsBarProps {
  media: RoomMedia;
  actions: RoomActions;
  composerOpen: boolean;
  onToggleComposer: () => void;
  onEnd: () => void;
  disabled: boolean;
}

export function ControlsBar({ media, actions, composerOpen, onToggleComposer, onEnd, disabled }: ControlsBarProps) {
  return (
    <nav aria-label="Interview controls" className="flex flex-wrap items-center justify-center gap-2 sm:gap-3">
      <Button
        variant="secondary"
        onClick={actions.toggleMic}
        disabled={disabled || !media.micAvailable}
        active={!media.micEnabled && media.micAvailable}
        aria-label={media.micEnabled ? "Mute microphone" : "Unmute microphone"}
        icon={media.micEnabled ? <Mic className="size-5" aria-hidden="true" /> : <MicOff className="size-5" aria-hidden="true" />}
      >
        <span className="hidden sm:inline">{media.micEnabled ? "Mute" : "Unmute"}</span>
      </Button>
      <Button
        variant="secondary"
        onClick={actions.toggleCam}
        disabled={disabled || !media.camAvailable}
        active={!media.camEnabled && media.camAvailable}
        aria-label={media.camEnabled ? "Turn camera off" : "Turn camera on"}
        icon={media.camEnabled ? <Camera className="size-5" aria-hidden="true" /> : <CameraOff className="size-5" aria-hidden="true" />}
      >
        <span className="hidden sm:inline">{media.camEnabled ? "Camera off" : "Camera on"}</span>
      </Button>
      <Button
        variant="secondary"
        onClick={actions.requestRepeat}
        disabled={disabled}
        icon={<Repeat className="size-5" aria-hidden="true" />}
      >
        Repeat the question
      </Button>
      <Button
        variant="secondary"
        onClick={actions.requestPause}
        disabled={disabled}
        icon={<PauseCircle className="size-5" aria-hidden="true" />}
      >
        I need a moment
      </Button>
      <Button
        variant="secondary"
        onClick={onToggleComposer}
        active={composerOpen}
        disabled={!media.micAvailable}
        aria-expanded={composerOpen}
        aria-controls="text-composer"
        icon={<Keyboard className="size-5" aria-hidden="true" />}
      >
        {composerOpen ? "Hide typing" : "Switch to typing"}
      </Button>
      <Button
        variant="danger"
        onClick={onEnd}
        icon={<PhoneOff className="size-5" aria-hidden="true" />}
      >
        End interview
      </Button>
    </nav>
  );
}
