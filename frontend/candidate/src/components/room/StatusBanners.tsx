"use client";

import { Volume2, WifiOff } from "lucide-react";
import { Banner } from "@/components/ui/Banner";
import { Button } from "@/components/ui/Button";
import { RECONNECT_GRACE_MINUTES } from "@/lib/env";
import type { ConnectionStatus, RoomMedia } from "./types";

interface StatusBannersProps {
  status: ConnectionStatus;
  online: boolean;
  media: RoomMedia;
  hasConnectedOnce: boolean;
  rejoining: boolean;
  onRejoin: () => void;
  onUnlockAudio: () => void;
}

export function StatusBanners({ status, online, media, hasConnectedOnce, rejoining, onRejoin, onUnlockAudio }: StatusBannersProps) {
  return (
    <div className="flex flex-col gap-2">
      {!online ? (
        <Banner tone="danger" live="alert" icon={<WifiOff className="size-5" />}>
          You appear to be offline. We will reconnect as soon as your connection is back. The interview room stays
          open for {RECONNECT_GRACE_MINUTES} minutes.
        </Banner>
      ) : null}

      {status === "reconnecting" ? (
        <Banner tone="warning" live="status">
          Reconnecting… Your interview will continue where it left off. The room stays open for{" "}
          {RECONNECT_GRACE_MINUTES} minutes, so there is no rush.
        </Banner>
      ) : null}

      {status === "disconnected" && !hasConnectedOnce ? (
        <Banner tone="danger" live="alert">
          <p className="font-medium">We could not connect to the interview room.</p>
          <p className="mt-1">Please check your internet connection and try again. If it keeps failing, contact your recruiter.</p>
          <div className="mt-3">
            <Button onClick={onRejoin} loading={rejoining} disabled={!online}>
              Try again
            </Button>
          </div>
        </Banner>
      ) : null}

      {status === "disconnected" && hasConnectedOnce ? (
        <Banner tone="warning" live="alert">
          <p className="font-medium">Your connection to the interview dropped.</p>
          <p className="mt-1">
            You have up to {RECONNECT_GRACE_MINUTES} minutes to rejoin, and the interviewer will pick up where you left
            off.
          </p>
          <div className="mt-3">
            <Button onClick={onRejoin} loading={rejoining} disabled={!online}>
              Rejoin now
            </Button>
          </div>
        </Banner>
      ) : null}

      {media.needsAudioUnlock && status === "connected" ? (
        <Banner tone="info" live="status" icon={<Volume2 className="size-5" />}>
          <div className="flex flex-wrap items-center justify-between gap-3">
            <span>Your browser needs a tap before it can play sound.</span>
            <Button variant="secondary" onClick={onUnlockAudio}>
              Turn on sound
            </Button>
          </div>
        </Banner>
      ) : null}

      {status === "connected" && !media.micAvailable ? (
        <Banner tone="warning" live="status">
          Your microphone is not available. You can type your answers instead using &quot;Switch to typing&quot;.
        </Banner>
      ) : null}
    </div>
  );
}
