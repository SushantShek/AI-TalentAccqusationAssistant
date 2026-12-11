"use client";

import {
  LiveKitRoom,
  RoomAudioRenderer,
  VideoTrack,
  useAudioPlayback,
  useConnectionState,
  useDataChannel,
  useLocalParticipant,
  useRemoteParticipants,
  useRoomContext,
  useSpeakingParticipants,
  useTracks,
} from "@livekit/components-react";
import {
  ConnectionState,
  RoomEvent,
  Track,
  VideoPresets,
  type DisconnectReason,
  type MediaDeviceFailure,
  type RoomOptions,
} from "livekit-client";
import { useCallback, useEffect, useMemo, useRef, useState, type Dispatch } from "react";
import { useOnline } from "@/hooks/useOnline";
import { useBrowserSpeechRecognition } from "@/hooks/useBrowserSpeechRecognition";
import {
  useInterviewProtocol,
  type ProtocolAction,
  type ProtocolState,
} from "@/hooks/useInterviewProtocol";
import { useRoomLifecycle } from "@/hooks/useRoomLifecycle";
import { captureJpegBase64 } from "@/lib/capture";
import { LIVEKIT_URL_FALLBACK } from "@/lib/env";
import {
  PROTOCOL_TOPIC,
  decodeAgentMessage,
  encodeMessage,
  stamp,
  type UnstampedCandidateMessage,
} from "@/lib/protocol";
import { RoomView } from "./RoomView";
import type { ConnectionStatus, RoomActions, RoomControllerProps, RoomMedia } from "./types";

type Publish = (message: UnstampedCandidateMessage) => Promise<void>;

const ID_FRAME_DELAY_MS = 700;

/**
 * The real room: connects to LiveKit with the token from `POST /candidate/v1/join` and speaks
 * the data-channel protocol from docs/PROTOCOL.md.
 */
export function LiveRoom(props: RoomControllerProps) {
  const { joinInfo, session, prefs, onClosing, onEnded } = props;
  const [protocol, dispatch] = useInterviewProtocol(prefs.inputMode);
  const [attempt, setAttempt] = useState(0);
  const [hasConnectedOnce, setHasConnectedOnce] = useState(false);
  const [disconnected, setDisconnected] = useState(false);
  const [deviceFailure, setDeviceFailure] = useState({ mic: !prefs.micOk, cam: !prefs.cameraOk });

  const serverUrl = joinInfo.livekit_url || LIVEKIT_URL_FALLBACK || undefined;

  const roomOptions = useMemo<RoomOptions>(
    () => ({
      adaptiveStream: true,
      dynacast: true,
      videoCaptureDefaults: {
        deviceId: prefs.cameraId,
        resolution: VideoPresets.h540.resolution,
      },
      audioCaptureDefaults: {
        deviceId: prefs.micId,
        echoCancellation: true,
        noiseSuppression: true,
        autoGainControl: true,
      },
      publishDefaults: { dtx: true, red: true, simulcast: true },
    }),
    [prefs.cameraId, prefs.micId],
  );

  const lifecycle = useRoomLifecycle({ session, protocol, disconnected, onClosing, onEnded });

  const onDisconnected = useCallback((reason?: DisconnectReason) => {
    setDisconnected(true);
    if (process.env.NODE_ENV !== "production") console.debug("[room] disconnected", reason);
  }, []);

  const onConnected = useCallback(() => {
    setHasConnectedOnce(true);
    setDisconnected(false);
  }, []);

  const onMediaDeviceFailure = useCallback((failure?: MediaDeviceFailure, kind?: MediaDeviceKind) => {
    if (kind === "audioinput") setDeviceFailure((f) => ({ ...f, mic: true }));
    if (kind === "videoinput") setDeviceFailure((f) => ({ ...f, cam: true }));
    if (process.env.NODE_ENV !== "production") console.debug("[room] media device failure", failure, kind);
  }, []);

  const rejoin = useCallback(() => {
    setDisconnected(false);
    setAttempt((n) => n + 1);
  }, []);

  return (
    <LiveKitRoom
      key={attempt}
      serverUrl={serverUrl}
      token={joinInfo.livekit_token}
      connect
      audio={prefs.micOk && prefs.inputMode === "voice"}
      video={prefs.cameraOk}
      options={roomOptions}
      onConnected={onConnected}
      onDisconnected={onDisconnected}
      onMediaDeviceFailure={onMediaDeviceFailure}
      onError={(error) => {
        setDisconnected(true);
        if (process.env.NODE_ENV !== "production") console.debug("[room] error", error);
      }}
      className="contents"
    >
      <RoomAudioRenderer />
      <LiveRoomController
        {...props}
        protocol={protocol}
        dispatch={dispatch}
        hasConnectedOnce={hasConnectedOnce}
        forcedDisconnected={disconnected}
        deviceFailure={deviceFailure}
        setDeviceFailure={setDeviceFailure}
        ending={lifecycle.ending}
        beginStop={lifecycle.beginStop}
        rejoin={rejoin}
      />
    </LiveKitRoom>
  );
}

interface ControllerProps extends RoomControllerProps {
  protocol: ProtocolState;
  dispatch: Dispatch<ProtocolAction>;
  hasConnectedOnce: boolean;
  forcedDisconnected: boolean;
  deviceFailure: { mic: boolean; cam: boolean };
  setDeviceFailure: Dispatch<React.SetStateAction<{ mic: boolean; cam: boolean }>>;
  ending: boolean;
  beginStop: () => void;
  rejoin: () => void;
}

function LiveRoomController({
  joinInfo,
  prefs,
  reportEvent,
  protocol,
  dispatch,
  hasConnectedOnce,
  forcedDisconnected,
  deviceFailure,
  setDeviceFailure,
  ending,
  beginStop,
  rejoin,
}: ControllerProps) {
  const room = useRoomContext();
  const connectionState = useConnectionState(room);
  const online = useOnline();
  const { localParticipant, isMicrophoneEnabled, isCameraEnabled } = useLocalParticipant();
  const remoteParticipants = useRemoteParticipants();
  const speakers = useSpeakingParticipants();
  const { canPlayAudio, startAudio } = useAudioPlayback(room);
  const videoRef = useRef<HTMLVideoElement>(null);

  const agentIdentity = `agent-${joinInfo.interview_id}`;
  const agent = useMemo(
    () =>
      remoteParticipants.find((p) => p.identity === agentIdentity) ??
      remoteParticipants.find((p) => p.identity.startsWith("agent-")) ??
      remoteParticipants[0],
    [remoteParticipants, agentIdentity],
  );
  const agentSpeaking = agent !== undefined && speakers.some((p) => p.identity === agent.identity);

  // ---- data channel ----------------------------------------------------------------------

  const onMessage = useCallback(
    (msg: { payload: Uint8Array; from?: { identity: string } }) => {
      // Only the agent (or the server) may drive the UI.
      if (msg.from && !msg.from.identity.startsWith("agent-")) return;
      const message = decodeAgentMessage(msg.payload);
      if (message) dispatch({ type: "agent", message });
    },
    [dispatch],
  );
  const { send } = useDataChannel(PROTOCOL_TOPIC, onMessage);

  const publish = useCallback<Publish>(
    async (message) => {
      if (room.state !== ConnectionState.Connected) return;
      try {
        await send(encodeMessage(stamp(message)), { reliable: true });
      } catch (error) {
        if (process.env.NODE_ENV !== "production") console.debug("[room] publish failed", error);
      }
    },
    [room, send],
  );

  const onRecognizedSpeech = useCallback(
    (text: string) => void publish({ type: "candidate_text", text }),
    [publish],
  );
  const onSpeechRecognitionUnavailable = useCallback(
    () => dispatch({ type: "set_input_mode", mode: "text" }),
    [dispatch],
  );
  useBrowserSpeechRecognition({
    enabled:
      connectionState === ConnectionState.Connected &&
      protocol.agentAudioMode === "browser" &&
      protocol.inputMode === "voice" &&
      isMicrophoneEnabled,
    speaking: agentSpeaking,
    onTranscript: onRecognizedSpeech,
    onUnavailable: onSpeechRecognitionUnavailable,
  });

  // ---- device availability -------------------------------------------------------------

  useEffect(() => {
    if (connectionState !== ConnectionState.Connected) return;
    void publish({ type: "device", camera: isCameraEnabled, microphone: isMicrophoneEnabled });
  }, [connectionState, isCameraEnabled, isMicrophoneEnabled, publish]);

  useEffect(() => {
    const onDevicesChanged = () => {
      reportEvent("device_change", { source: "room" });
      void publish({ type: "device", camera: isCameraEnabled, microphone: isMicrophoneEnabled });
    };
    const onDevicesError = (error: Error) => {
      if (process.env.NODE_ENV !== "production") console.debug("[room] media devices error", error);
    };
    room.on(RoomEvent.MediaDevicesChanged, onDevicesChanged);
    room.on(RoomEvent.MediaDevicesError, onDevicesError);
    return () => {
      room.off(RoomEvent.MediaDevicesChanged, onDevicesChanged);
      room.off(RoomEvent.MediaDevicesError, onDevicesError);
    };
  }, [room, publish, reportEvent, isCameraEnabled, isMicrophoneEnabled]);

  // Preferred speaker from the device check, where the browser allows it.
  useEffect(() => {
    if (connectionState !== ConnectionState.Connected || !prefs.speakerId) return;
    void room.switchActiveDevice("audiooutput", prefs.speakerId).catch(() => undefined);
  }, [connectionState, prefs.speakerId, room]);

  // ---- ID frame capture on hold_still ----------------------------------------------------

  const lastCaptureSeq = useRef(0);
  useEffect(() => {
    const capture = protocol.idCapture;
    if (!capture || capture.phase !== "hold_still" || capture.seq === lastCaptureSeq.current) return;
    lastCaptureSeq.current = capture.seq;
    const timer = setTimeout(() => {
      const frame = captureJpegBase64(videoRef.current);
      if (frame) void publish({ type: "id_frame", frame_b64: frame, kind: capture.expectedKind });
    }, ID_FRAME_DELAY_MS);
    return () => clearTimeout(timer);
  }, [protocol.idCapture, publish]);

  // ---- actions ---------------------------------------------------------------------------

  const actions = useMemo<RoomActions>(
    () => ({
      toggleMic: () => {
        void localParticipant.setMicrophoneEnabled(!isMicrophoneEnabled).catch(() => {
          setDeviceFailure((f) => ({ ...f, mic: true }));
        });
      },
      toggleCam: () => {
        void localParticipant.setCameraEnabled(!isCameraEnabled).catch(() => {
          setDeviceFailure((f) => ({ ...f, cam: true }));
        });
      },
      requestRepeat: () => void publish({ type: "request_repeat" }),
      requestPause: () => void publish({ type: "request_pause" }),
      requestStop: () => {
        beginStop();
        void publish({ type: "request_stop" });
      },
      sendText: (text) => {
        void publish({ type: "candidate_text", text });
      },
      setInputMode: (mode) => dispatch({ type: "set_input_mode", mode }),
      rejoin,
      unlockAudio: () => void startAudio().catch(() => undefined),
    }),
    [localParticipant, isMicrophoneEnabled, isCameraEnabled, publish, beginStop, dispatch, rejoin, startAudio, setDeviceFailure],
  );

  // ---- derived view state ----------------------------------------------------------------

  const status: ConnectionStatus = forcedDisconnected
    ? "disconnected"
    : connectionState === ConnectionState.Connected
      ? "connected"
      : connectionState === ConnectionState.Reconnecting || connectionState === ConnectionState.SignalReconnecting
        ? "reconnecting"
        : connectionState === ConnectionState.Disconnected && hasConnectedOnce
          ? "disconnected"
          : "connecting";

  const media: RoomMedia = {
    micEnabled: isMicrophoneEnabled,
    camEnabled: isCameraEnabled,
    micAvailable: !deviceFailure.mic,
    camAvailable: !deviceFailure.cam,
    agentSpeaking,
    agentPresent: agent !== undefined,
    needsAudioUnlock: !canPlayAudio,
  };

  const cameraTracks = useTracks([Track.Source.Camera], { onlySubscribed: false });
  const localCamera = cameraTracks.find((t) => t.participant.isLocal);

  const localVideo = localCamera ? (
    <VideoTrack
      ref={videoRef}
      trackRef={localCamera}
      muted
      playsInline
      className="size-full object-cover [transform:scaleX(-1)]"
      aria-label="Your camera"
    />
  ) : (
    <div className="flex size-full items-center justify-center text-xs text-white/70">Starting camera…</div>
  );

  return (
    <RoomView
      firstName={joinInfo.candidate_first_name}
      protocol={protocol}
      status={status}
      online={online}
      hasConnectedOnce={hasConnectedOnce}
      rejoining={status === "connecting" && hasConnectedOnce}
      ending={ending}
      media={media}
      actions={actions}
      localVideo={localVideo}
    />
  );
}
