"use client";

import { useEffect, useState, type ReactNode } from "react";
import { Camera, CheckCircle2, IdCard, ScanFace } from "lucide-react";
import { Button } from "@/components/ui/Button";
import type { IdCaptureState } from "@/hooks/useInterviewProtocol";
import { cn } from "@/lib/cn";

interface IdCaptureOverlayProps {
  capture: IdCaptureState;
  /** The live camera element, rendered large inside the overlay. */
  video: ReactNode;
  cameraOn: boolean;
  onEnableCamera: () => void;
}

/**
 * Full-screen guide for the ID step. Driven only by `id_capture` messages: a document-shaped
 * frame for the ID, an oval for the selfie, a flash and "Captured" on `captured`.
 */
export function IdCaptureOverlay({ capture, video, cameraOn, onEnableCamera }: IdCaptureOverlayProps) {
  const [flashKey, setFlashKey] = useState<number | null>(null);

  useEffect(() => {
    if (capture.phase === "captured") setFlashKey(capture.seq);
  }, [capture.phase, capture.seq]);

  // While showing "Captured", keep the guide of the frame that was just taken.
  const showSelfieGuide =
    capture.phase === "captured" ? capture.capturedKind === "selfie" : capture.expectedKind === "selfie";
  const holdStill = capture.phase === "hold_still";
  const captured = capture.phase === "captured";
  const retry = capture.phase === "retry";

  const heading = captured
    ? "Captured"
    : retry
      ? "Let's try that again"
      : showSelfieGuide
        ? "Look at the camera"
        : "Show your ID";

  return (
    <div
      role="dialog"
      aria-modal="true"
      aria-labelledby="id-capture-heading"
      aria-describedby="id-capture-hint"
      className="fixed inset-0 z-40 flex flex-col items-center justify-center bg-black/85 p-4 text-white"
    >
      <div className="flex w-full max-w-2xl flex-col items-center gap-4">
        <h2 id="id-capture-heading" className="flex items-center gap-2 text-2xl font-semibold">
          {captured ? (
            <CheckCircle2 className="size-7 text-success" aria-hidden="true" />
          ) : showSelfieGuide ? (
            <ScanFace className="size-7" aria-hidden="true" />
          ) : (
            <IdCard className="size-7" aria-hidden="true" />
          )}
          {heading}
        </h2>

        <div className="relative aspect-[4/3] w-full overflow-hidden rounded-2xl bg-black">
          {cameraOn ? (
            video
          ) : (
            <div className="flex size-full flex-col items-center justify-center gap-4 p-6 text-center text-white/80">
              <p>Your camera is off. Turn it on to continue with the ID check.</p>
              <Button onClick={onEnableCamera} icon={<Camera className="size-5" aria-hidden="true" />}>
                Turn camera on
              </Button>
            </div>
          )}

          {/* Guide shape */}
          <div className="pointer-events-none absolute inset-0 flex items-center justify-center" aria-hidden="true">
            {showSelfieGuide ? (
              <div
                className={cn(
                  "h-[72%] w-[48%] rounded-[50%] border-4 border-dashed transition-colors",
                  holdStill ? "border-success" : retry ? "border-warning" : "border-white/80",
                )}
              />
            ) : (
              <div
                className={cn(
                  "aspect-[1.586] w-[78%] rounded-xl border-4 border-dashed transition-colors",
                  holdStill ? "border-success" : retry ? "border-warning" : "border-white/80",
                )}
              />
            )}
          </div>

          {flashKey !== null ? <div key={flashKey} className="capture-flash pointer-events-none absolute inset-0 bg-white" aria-hidden="true" /> : null}

          {captured ? (
            <div className="absolute inset-x-0 bottom-0 flex justify-center bg-gradient-to-t from-black/70 to-transparent p-4">
              <span className="rounded-full bg-success px-4 py-1.5 text-lg font-semibold text-white">Captured</span>
            </div>
          ) : null}
        </div>

        <p id="id-capture-hint" className="min-h-[1.5em] text-center text-xl" aria-live="assertive">
          {capture.hint ||
            (showSelfieGuide
              ? "Look straight at the camera and hold still."
              : "Hold your photo ID inside the frame so the whole card is visible.")}
        </p>
        {holdStill ? <p className="text-lg text-white/80">Hold still…</p> : null}
      </div>
    </div>
  );
}
