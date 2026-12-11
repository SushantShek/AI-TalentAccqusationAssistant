"use client";

import { useCallback, useEffect, useState, type ReactNode } from "react";
import { Captions, CaptionsOff } from "lucide-react";
import { Button } from "@/components/ui/Button";
import { ConfirmDialog } from "@/components/ui/Dialog";
import type { ProtocolState } from "@/hooks/useInterviewProtocol";
import { cn } from "@/lib/cn";
import { readJson, storageKeys, writeJson } from "@/lib/storage";
import { CaptionsPanel } from "./CaptionsPanel";
import { ControlsBar } from "./ControlsBar";
import { IdCaptureOverlay } from "./IdCaptureOverlay";
import { InterviewerPanel } from "./InterviewerPanel";
import { StatusBanners } from "./StatusBanners";
import { TextComposer } from "./TextComposer";
import type { ConnectionStatus, RoomActions, RoomMedia } from "./types";

export interface RoomViewProps {
  firstName: string;
  protocol: ProtocolState;
  status: ConnectionStatus;
  online: boolean;
  hasConnectedOnce: boolean;
  rejoining: boolean;
  ending: boolean;
  media: RoomMedia;
  actions: RoomActions;
  /** The candidate's own camera element. Rendered in the small tile, or large inside the ID overlay. */
  localVideo: ReactNode;
  /** Dev-only extras (mock mode). */
  devTools?: ReactNode;
}

const statusLabel: Record<ConnectionStatus, string> = {
  connecting: "Connecting",
  connected: "Connected",
  reconnecting: "Reconnecting",
  disconnected: "Disconnected",
};

export function RoomView({
  firstName,
  protocol,
  status,
  online,
  hasConnectedOnce,
  rejoining,
  ending,
  media,
  actions,
  localVideo,
  devTools,
}: RoomViewProps) {
  const [captionsOn, setCaptionsOn] = useState(true);
  const [endOpen, setEndOpen] = useState(false);
  const [browserSpeaking, setBrowserSpeaking] = useState(false);

  useEffect(() => {
    const saved = readJson<boolean>(storageKeys.captions);
    if (saved === false) setCaptionsOn(false);
  }, []);

  useEffect(() => {
    if (protocol.agentAudioMode !== "browser" || protocol.agentTextSeq === 0 || !protocol.agentText) return;
    if (!("speechSynthesis" in window) || typeof SpeechSynthesisUtterance === "undefined") return;
    window.speechSynthesis.cancel();
    const utterance = new SpeechSynthesisUtterance(protocol.agentText);
    utterance.lang = "en-US";
    utterance.onstart = () => setBrowserSpeaking(true);
    utterance.onend = () => setBrowserSpeaking(false);
    utterance.onerror = () => setBrowserSpeaking(false);
    window.speechSynthesis.speak(utterance);
    return () => {
      window.speechSynthesis.cancel();
      setBrowserSpeaking(false);
    };
  }, [protocol.agentAudioMode, protocol.agentText, protocol.agentTextSeq]);

  const toggleCaptions = useCallback(() => {
    setCaptionsOn((on) => {
      writeJson(storageKeys.captions, !on);
      return !on;
    });
  }, []);

  // A candidate without a working microphone always keeps the composer, whatever the agent asks.
  const composerOpen = protocol.inputMode === "text" || !media.micAvailable;
  const controlsDisabled = status !== "connected" || ending;
  const idCaptureActive = protocol.idCapture !== null;

  const confirmEnd = () => {
    setEndOpen(false);
    actions.requestStop();
  };

  return (
    <div className="mx-auto flex min-h-dvh w-full max-w-5xl flex-col gap-3 p-3 sm:gap-4 sm:p-4">
      <header className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex items-center gap-3">
          <h1 className="text-lg font-semibold sm:text-xl">Your interview</h1>
          <span
            className={cn(
              "inline-flex items-center gap-1.5 rounded-full px-2.5 py-0.5 text-sm font-medium",
              status === "connected" && "bg-success-soft text-success",
              status === "connecting" && "bg-surface-muted text-muted",
              status === "reconnecting" && "bg-warning-soft text-warning",
              status === "disconnected" && "bg-danger-soft text-danger",
            )}
            role="status"
          >
            <span className="size-2 rounded-full bg-current" aria-hidden="true" />
            {statusLabel[status]}
          </span>
        </div>
        <Button
          variant="ghost"
          onClick={toggleCaptions}
          aria-pressed={captionsOn}
          icon={captionsOn ? <Captions className="size-5" aria-hidden="true" /> : <CaptionsOff className="size-5" aria-hidden="true" />}
        >
          Captions {captionsOn ? "on" : "off"}
        </Button>
      </header>

      <StatusBanners
        status={status}
        online={online}
        media={media}
        hasConnectedOnce={hasConnectedOnce}
        rejoining={rejoining}
        onRejoin={actions.rejoin}
        onUnlockAudio={actions.unlockAudio}
      />

      {ending ? (
        <p className="rounded-xl bg-surface-muted px-4 py-3 text-muted" role="status">
          Ending the interview…
        </p>
      ) : null}

      <div className="relative flex min-h-[40dvh] flex-1 flex-col">
        <InterviewerPanel
          speaking={media.agentSpeaking || browserSpeaking}
          present={media.agentPresent}
          agentText={protocol.agentText}
          nudge={protocol.nudge?.text ?? null}
          connecting={status === "connecting"}
        />
        {/* Local camera tile. Hidden while the ID overlay shows the camera large. */}
        <div
          className={cn(
            "absolute top-3 right-3 w-28 overflow-hidden rounded-xl border-2 border-surface bg-black shadow-lg sm:w-44",
            idCaptureActive && "invisible",
          )}
          aria-label="Your camera"
        >
          <div className="aspect-[3/4] sm:aspect-[4/3]">
            {media.camEnabled ? (
              !idCaptureActive && localVideo
            ) : (
              <div className="flex size-full items-center justify-center p-2 text-center text-xs text-white/80 sm:text-sm">
                Camera off
              </div>
            )}
          </div>
          <span className="absolute bottom-1 left-2 rounded bg-black/60 px-1.5 text-xs text-white">
            {firstName || "You"}
            {!media.micEnabled ? " · muted" : ""}
          </span>
        </div>
      </div>

      {captionsOn ? <CaptionsPanel captions={protocol.captions} firstName={firstName} /> : null}

      {composerOpen ? (
        <TextComposer onSend={actions.sendText} agentForcedText={protocol.agentForcedText} disabled={controlsDisabled} />
      ) : null}

      <ControlsBar
        media={media}
        actions={actions}
        composerOpen={composerOpen}
        onToggleComposer={() => {
          if (!media.micAvailable) return;
          actions.setInputMode(composerOpen ? "voice" : "text");
        }}
        onEnd={() => setEndOpen(true)}
        disabled={controlsDisabled}
      />

      <p className="text-center text-sm text-muted">
        This conversation is recorded and reviewed by a person on the hiring team.
      </p>

      {devTools}

      {protocol.idCapture ? (
        <IdCaptureOverlay
          capture={protocol.idCapture}
          cameraOn={media.camEnabled}
          onEnableCamera={() => {
            if (!media.camEnabled) actions.toggleCam();
          }}
          video={<div className="size-full [&_video]:size-full [&_video]:object-cover [&_video]:[transform:scaleX(-1)]">{localVideo}</div>}
        />
      ) : null}

      <ConfirmDialog
        open={endOpen}
        title="End the interview?"
        description="If you end now, the interviewer will say goodbye and the conversation will finish. You will not be able to rejoin with this link."
        confirmLabel="End interview"
        cancelLabel="Keep going"
        destructive
        onConfirm={confirmEnd}
        onCancel={() => setEndOpen(false)}
      />
    </div>
  );
}
