"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { Camera, CameraOff, Mic, MicOff, RefreshCw, Volume2, Wifi, WifiOff } from "lucide-react";
import { Banner } from "@/components/ui/Banner";
import { Button } from "@/components/ui/Button";
import { Select } from "@/components/ui/Select";
import { useDeviceCheck, type DeviceProblem } from "@/hooks/useDeviceCheck";
import { getCandidateApi } from "@/lib/api";
import { cn } from "@/lib/cn";
import { StepShell } from "./StepShell";
import type { DevicePrefs } from "./types";

interface DeviceCheckStepProps {
  returning: boolean;
  onBack: () => void;
  onContinue: (prefs: DevicePrefs) => void;
}

type NetworkResult = { status: "checking" } | { status: "good" | "ok" | "slow"; rttMs: number } | { status: "failed" };

function problemCopy(kind: "camera" | "microphone", problem: DeviceProblem): { title: string; body: string } | null {
  if (!problem) return null;
  const thing = kind === "camera" ? "camera" : "microphone";
  switch (problem) {
    case "denied":
      return {
        title: `Your browser blocked the ${thing}`,
        body: `Click the lock or camera icon in your browser's address bar, allow the ${thing}, then press "Try again". On a phone, check the browser's site settings.`,
      };
    case "not_found":
      return {
        title: `No ${thing} was found`,
        body: `Connect a ${thing} or pick a different one below, then press "Try again".`,
      };
    case "in_use":
      return {
        title: `The ${thing} is busy`,
        body: `Another app or browser tab may be using it. Close that app, then press "Try again".`,
      };
    case "unsupported":
      return {
        title: "This browser cannot access your devices",
        body: "Please open this link in a recent version of Chrome, Edge, Safari or Firefox.",
      };
    default:
      return {
        title: `We could not start the ${thing}`,
        body: `Press "Try again". If it keeps failing, try another browser or device.`,
      };
  }
}

function labelFor(device: MediaDeviceInfo, index: number, kind: string) {
  return device.label || `${kind} ${index + 1}`;
}

export function DeviceCheckStep({ returning, onBack, onContinue }: DeviceCheckStepProps) {
  const check = useDeviceCheck();
  const videoRef = useRef<HTMLVideoElement>(null);
  const [network, setNetwork] = useState<NetworkResult>({ status: "checking" });
  const [tonePlayed, setTonePlayed] = useState(false);

  useEffect(() => {
    const video = videoRef.current;
    if (!video) return;
    video.srcObject = check.videoStream;
    if (check.videoStream) void video.play().catch(() => undefined);
  }, [check.videoStream]);

  const runNetworkCheck = useCallback(async () => {
    setNetwork({ status: "checking" });
    const result = await getCandidateApi().healthz();
    if (!result.ok) {
      setNetwork({ status: "failed" });
      return;
    }
    const status = result.rttMs < 300 ? "good" : result.rttMs < 900 ? "ok" : "slow";
    setNetwork({ status, rttMs: result.rttMs });
  }, []);

  useEffect(() => {
    void runNetworkCheck();
  }, [runNetworkCheck]);

  const cameraOk = check.videoStream !== null && check.cameraProblem === null;
  const micOk = check.audioStream !== null && check.micProblem === null;
  const cameraProblem = problemCopy("camera", check.cameraProblem);
  const micProblem = problemCopy("microphone", check.micProblem);

  const buildPrefs = (inputMode: DevicePrefs["inputMode"]): DevicePrefs => ({
    cameraId: check.selection.cameraId,
    micId: check.selection.micId,
    speakerId: check.selection.speakerId,
    cameraOk,
    micOk,
    inputMode,
  });

  const meterSegments = 12;
  const litSegments = Math.round(check.micLevel * meterSegments);

  return (
    <StepShell
      wide
      step={{ index: 2, total: returning ? 2 : 3 }}
      title={returning ? "Quick check before you rejoin" : "Check your camera and microphone"}
      lead="Make sure you can be seen and heard. Nothing is recorded during this check."
      footer={
        <>
          <Button variant="secondary" size="lg" onClick={onBack} className="w-full sm:w-auto">
            Back
          </Button>
          {!micOk && cameraOk ? (
            <Button
              variant="secondary"
              size="lg"
              onClick={() => onContinue(buildPrefs("text"))}
              className="w-full sm:w-auto"
            >
              Continue and type my answers
            </Button>
          ) : null}
          <Button
            size="lg"
            disabled={!cameraOk || !micOk || check.requesting}
            onClick={() => onContinue(buildPrefs("voice"))}
            className="w-full sm:w-auto"
          >
            {returning ? "Rejoin the interview" : "Continue"}
          </Button>
        </>
      }
    >
      <div className="grid gap-6 md:grid-cols-[minmax(0,1.2fr)_minmax(0,1fr)]">
        {/* Camera */}
        <section aria-labelledby="camera-heading" className="flex flex-col gap-3">
          <h2 id="camera-heading" className="flex items-center gap-2 text-lg font-semibold">
            {cameraOk ? <Camera className="size-5 text-success" aria-hidden="true" /> : <CameraOff className="size-5 text-muted" aria-hidden="true" />}
            Camera
          </h2>
          <div className="relative aspect-[4/3] w-full overflow-hidden rounded-2xl bg-black">
            <video
              ref={videoRef}
              muted
              playsInline
              autoPlay
              aria-label="Your camera preview"
              className={cn("size-full object-cover [transform:scaleX(-1)]", !cameraOk && "invisible")}
            />
            {!cameraOk ? (
              <div className="absolute inset-0 flex flex-col items-center justify-center gap-2 p-4 text-center text-white/90">
                <CameraOff className="size-10" aria-hidden="true" />
                <p>{check.requesting ? "Starting your camera…" : "No camera preview"}</p>
              </div>
            ) : null}
          </div>
          {cameraProblem ? (
            <Banner tone="warning" live="alert">
              <p className="font-medium">{cameraProblem.title}</p>
              <p className="mt-1">{cameraProblem.body}</p>
            </Banner>
          ) : cameraOk ? (
            <p className="text-success">Your camera is working. Make sure your face is well lit and centred.</p>
          ) : null}
          {check.devices.cameras.length > 1 ? (
            <Select
              label="Camera"
              value={check.selection.cameraId ?? ""}
              onChange={(e) => void check.selectCamera(e.target.value)}
              options={check.devices.cameras.map((d, i) => ({ value: d.deviceId, label: labelFor(d, i, "Camera") }))}
            />
          ) : null}
        </section>

        {/* Microphone, speakers, network */}
        <div className="flex flex-col gap-6">
          <section aria-labelledby="mic-heading" className="flex flex-col gap-3">
            <h2 id="mic-heading" className="flex items-center gap-2 text-lg font-semibold">
              {micOk ? <Mic className="size-5 text-success" aria-hidden="true" /> : <MicOff className="size-5 text-muted" aria-hidden="true" />}
              Microphone
            </h2>
            <div
              role="meter"
              aria-label="Microphone level"
              aria-valuemin={0}
              aria-valuemax={100}
              aria-valuenow={Math.round(check.micLevel * 100)}
              className="flex h-8 items-end gap-1 rounded-xl bg-surface-muted p-2"
            >
              {Array.from({ length: meterSegments }).map((_, i) => (
                <span
                  key={i}
                  className={cn(
                    "flex-1 rounded-sm transition-colors",
                    i < litSegments ? (i > meterSegments - 3 ? "bg-warning" : "bg-success") : "bg-border",
                  )}
                  style={{ height: `${40 + (i / meterSegments) * 60}%` }}
                />
              ))}
            </div>
            {micProblem ? (
              <Banner tone="warning" live="alert">
                <p className="font-medium">{micProblem.title}</p>
                <p className="mt-1">{micProblem.body}</p>
                <p className="mt-2">If it cannot be fixed, you can still take the interview by typing your answers.</p>
              </Banner>
            ) : micOk ? (
              <p className={check.micHeard ? "text-success" : "text-muted"} aria-live="polite">
                {check.micHeard ? "We can hear you." : "Say something, such as \"testing one two\", and watch the bar move."}
              </p>
            ) : null}
            {check.devices.mics.length > 1 ? (
              <Select
                label="Microphone"
                value={check.selection.micId ?? ""}
                onChange={(e) => void check.selectMic(e.target.value)}
                options={check.devices.mics.map((d, i) => ({ value: d.deviceId, label: labelFor(d, i, "Microphone") }))}
              />
            ) : null}
          </section>

          <section aria-labelledby="speaker-heading" className="flex flex-col gap-3">
            <h2 id="speaker-heading" className="flex items-center gap-2 text-lg font-semibold">
              <Volume2 className="size-5 text-muted" aria-hidden="true" />
              Speakers
            </h2>
            <div className="flex flex-wrap items-center gap-3">
              <Button
                variant="secondary"
                icon={<Volume2 className="size-5" aria-hidden="true" />}
                onClick={() => {
                  void check.playTestTone().then(() => setTonePlayed(true));
                }}
              >
                Play a test sound
              </Button>
              {tonePlayed ? <span className="text-muted">Did you hear two soft notes? If not, check your volume.</span> : null}
            </div>
            {check.devices.speakers.length > 1 ? (
              <Select
                label="Speaker"
                value={check.selection.speakerId ?? ""}
                onChange={(e) => check.selectSpeaker(e.target.value)}
                options={check.devices.speakers.map((d, i) => ({ value: d.deviceId, label: labelFor(d, i, "Speaker") }))}
              />
            ) : null}
          </section>

          <section aria-labelledby="network-heading" className="flex flex-col gap-3">
            <h2 id="network-heading" className="flex items-center gap-2 text-lg font-semibold">
              {network.status === "failed" ? <WifiOff className="size-5 text-danger" aria-hidden="true" /> : <Wifi className="size-5 text-muted" aria-hidden="true" />}
              Connection
            </h2>
            <div className="flex flex-wrap items-center gap-3" aria-live="polite">
              <span className="text-muted">
                {network.status === "checking" && "Checking your connection…"}
                {network.status === "good" && "Your connection looks good."}
                {network.status === "ok" && "Your connection is fine for a voice call."}
                {network.status === "slow" && "Your connection is slow. If you can, move closer to your router or switch to a wired connection."}
                {network.status === "failed" && "We could not reach the interview service. Check your internet connection."}
              </span>
              <Button
                variant="ghost"
                icon={<RefreshCw className="size-4" aria-hidden="true" />}
                onClick={() => void runNetworkCheck()}
                disabled={network.status === "checking"}
              >
                Check again
              </Button>
            </div>
          </section>
        </div>
      </div>

      {(check.cameraProblem || check.micProblem) && (
        <div className="mt-6">
          <Button
            variant="secondary"
            icon={<RefreshCw className="size-5" aria-hidden="true" />}
            loading={check.requesting}
            onClick={() => void check.requestAll()}
          >
            Try again
          </Button>
        </div>
      )}
    </StepShell>
  );
}
