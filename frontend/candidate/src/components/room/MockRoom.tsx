"use client";

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { Button } from "@/components/ui/Button";
import { useInterviewProtocol } from "@/hooks/useInterviewProtocol";
import { useBrowserSpeechRecognition } from "@/hooks/useBrowserSpeechRecognition";
import { useOnline } from "@/hooks/useOnline";
import { useRoomLifecycle } from "@/hooks/useRoomLifecycle";
import { captureJpegBase64 } from "@/lib/capture";
import { MockAgent } from "@/lib/mock";
import { stamp, type UnstampedCandidateMessage } from "@/lib/protocol";
import { RoomView } from "./RoomView";
import type { ConnectionStatus, RoomActions, RoomControllerProps, RoomMedia } from "./types";

/**
 * Dev-only room (NEXT_PUBLIC_MOCK_ROOM=1): same UI, scripted agent, no LiveKit.
 */
export function MockRoom(props: RoomControllerProps) {
  const { joinInfo, session, prefs, reportEvent, onClosing, onEnded } = props;
  const [protocol, dispatch] = useInterviewProtocol(prefs.inputMode);
  const [status, setStatus] = useState<ConnectionStatus>("connecting");
  const [hasConnectedOnce, setHasConnectedOnce] = useState(false);
  const [agentSpeaking, setAgentSpeaking] = useState(false);
  const [micEnabled, setMicEnabled] = useState(prefs.micOk && prefs.inputMode === "voice");
  const [camEnabled, setCamEnabled] = useState(prefs.cameraOk);
  const [stream, setStream] = useState<MediaStream | null>(null);
  const videoRef = useRef<HTMLVideoElement>(null);
  const online = useOnline();

  const agentRef = useRef<MockAgent | null>(null);

  const lifecycle = useRoomLifecycle({
    session,
    protocol,
    disconnected: status === "disconnected",
    onClosing,
    onEnded,
  });

  // Agent wiring. The agent is created here (not in a memo) so React's dev double-mount
  // cannot leave a stopped instance behind.
  useEffect(() => {
    const agent = new MockAgent(joinInfo.interview_id, joinInfo.candidate_first_name);
    agentRef.current = agent;
    const offMessage = agent.onMessage((message) => dispatch({ type: "agent", message }));
    const offSpeaking = agent.onSpeaking(setAgentSpeaking);
    const connectTimer = setTimeout(() => {
      setStatus("connected");
      setHasConnectedOnce(true);
      agent.start();
    }, 900);
    return () => {
      clearTimeout(connectTimer);
      offMessage();
      offSpeaking();
      agent.stop();
      if (agentRef.current === agent) agentRef.current = null;
    };
  }, [joinInfo.interview_id, joinInfo.candidate_first_name, dispatch]);

  // Local camera preview.
  useEffect(() => {
    if (!camEnabled || !navigator.mediaDevices?.getUserMedia) {
      setStream(null);
      return;
    }
    let cancelled = false;
    let acquired: MediaStream | null = null;
    navigator.mediaDevices
      .getUserMedia({
        video: prefs.cameraId ? { deviceId: { exact: prefs.cameraId } } : { facingMode: "user" },
        audio: false,
      })
      .then((s) => {
        if (cancelled) {
          s.getTracks().forEach((t) => t.stop());
          return;
        }
        acquired = s;
        setStream(s);
      })
      .catch(() => setStream(null));
    return () => {
      cancelled = true;
      acquired?.getTracks().forEach((t) => t.stop());
    };
  }, [camEnabled, prefs.cameraId]);

  const publish = useCallback(
    (message: UnstampedCandidateMessage) => {
      if (status !== "connected") return;
      agentRef.current?.receive(stamp(message));
    },
    [status],
  );

  useEffect(() => {
    if (status !== "connected") return;
    publish({ type: "device", camera: camEnabled, microphone: micEnabled });
  }, [status, camEnabled, micEnabled, publish]);

  const onRecognizedSpeech = useCallback(
    (text: string) => publish({ type: "candidate_text", text }),
    [publish],
  );
  const onSpeechRecognitionUnavailable = useCallback(
    () => dispatch({ type: "set_input_mode", mode: "text" }),
    [dispatch],
  );
  useBrowserSpeechRecognition({
    enabled:
      status === "connected" &&
      protocol.agentAudioMode === "browser" &&
      protocol.inputMode === "voice" &&
      micEnabled,
    speaking: agentSpeaking,
    onTranscript: onRecognizedSpeech,
    onUnavailable: onSpeechRecognitionUnavailable,
  });

  const lastCaptureSeq = useRef(0);
  useEffect(() => {
    const capture = protocol.idCapture;
    if (!capture || capture.phase !== "hold_still" || capture.seq === lastCaptureSeq.current) return;
    lastCaptureSeq.current = capture.seq;
    const timer = setTimeout(() => {
      const frame = captureJpegBase64(videoRef.current);
      if (frame) publish({ type: "id_frame", frame_b64: frame, kind: capture.expectedKind });
    }, 700);
    return () => clearTimeout(timer);
  }, [protocol.idCapture, publish]);

  const simulateDrop = useCallback(() => {
    setStatus("reconnecting");
    setTimeout(() => setStatus("disconnected"), 2500);
  }, []);

  const rejoin = useCallback(() => {
    setStatus("connecting");
    setTimeout(() => setStatus("connected"), 1200);
  }, []);

  const actions = useMemo<RoomActions>(
    () => ({
      toggleMic: () => {
        setMicEnabled((on) => {
          reportEvent("device_change", { microphone: !on, source: "mock" });
          return !on;
        });
      },
      toggleCam: () => setCamEnabled((on) => !on),
      requestRepeat: () => publish({ type: "request_repeat" }),
      requestPause: () => publish({ type: "request_pause" }),
      requestStop: () => {
        lifecycle.beginStop();
        publish({ type: "request_stop" });
      },
      sendText: (text) => {
        publish({ type: "candidate_text", text });
      },
      setInputMode: (mode) => dispatch({ type: "set_input_mode", mode }),
      rejoin,
      unlockAudio: () => undefined,
    }),
    [publish, lifecycle, dispatch, rejoin, reportEvent],
  );

  const media: RoomMedia = {
    micEnabled,
    camEnabled,
    micAvailable: prefs.micOk,
    camAvailable: true,
    agentSpeaking,
    agentPresent: status === "connected",
    needsAudioUnlock: false,
  };

  const localVideo = <MockLocalVideo stream={stream} videoRef={videoRef} />;

  return (
    <RoomView
      firstName={joinInfo.candidate_first_name}
      protocol={protocol}
      status={status}
      online={online}
      hasConnectedOnce={hasConnectedOnce}
      rejoining={status === "connecting" && hasConnectedOnce}
      ending={lifecycle.ending}
      media={media}
      actions={actions}
      localVideo={localVideo}
      devTools={
        <div className="flex flex-wrap items-center justify-center gap-2 rounded-xl border border-dashed border-border p-2 text-sm text-muted">
          <span>Mock mode</span>
          <Button variant="ghost" onClick={simulateDrop} disabled={status !== "connected"}>
            Simulate connection drop
          </Button>
        </div>
      }
    />
  );
}

function MockLocalVideo({
  stream,
  videoRef,
}: {
  stream: MediaStream | null;
  videoRef: React.RefObject<HTMLVideoElement | null>;
}) {
  useEffect(() => {
    const video = videoRef.current;
    if (!video) return;
    video.srcObject = stream;
    if (stream) void video.play().catch(() => undefined);
  }, [stream, videoRef]);

  if (!stream) {
    return <div className="flex size-full items-center justify-center text-xs text-white/70">No camera</div>;
  }
  return (
    <video
      ref={videoRef}
      muted
      playsInline
      autoPlay
      aria-label="Your camera"
      className="size-full object-cover [transform:scaleX(-1)]"
    />
  );
}
