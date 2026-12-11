"use client";

import { useCallback, useEffect, useRef, useState } from "react";

export type DeviceProblem = "denied" | "not_found" | "in_use" | "unsupported" | "unknown" | null;

export interface DeviceSelection {
  cameraId?: string;
  micId?: string;
  speakerId?: string;
}

export interface DeviceLists {
  cameras: MediaDeviceInfo[];
  mics: MediaDeviceInfo[];
  speakers: MediaDeviceInfo[];
}

function classify(error: unknown): DeviceProblem {
  if (!(error instanceof Error)) return "unknown";
  switch (error.name) {
    case "NotAllowedError":
    case "PermissionDeniedError":
    case "SecurityError":
      return "denied";
    case "NotFoundError":
    case "DevicesNotFoundError":
    case "OverconstrainedError":
      return "not_found";
    case "NotReadableError":
    case "TrackStartError":
    case "AbortError":
      return "in_use";
    default:
      return "unknown";
  }
}

function stopTracks(stream: MediaStream | null) {
  stream?.getTracks().forEach((track) => track.stop());
}

/**
 * Camera preview, microphone level meter, device lists and a speaker test tone.
 * Camera and microphone are requested separately so one failing does not block the other.
 */
export function useDeviceCheck() {
  const [videoStream, setVideoStream] = useState<MediaStream | null>(null);
  const [audioStream, setAudioStream] = useState<MediaStream | null>(null);
  const [cameraProblem, setCameraProblem] = useState<DeviceProblem>(null);
  const [micProblem, setMicProblem] = useState<DeviceProblem>(null);
  const [devices, setDevices] = useState<DeviceLists>({ cameras: [], mics: [], speakers: [] });
  const [selection, setSelection] = useState<DeviceSelection>({});
  const [requesting, setRequesting] = useState(false);
  const [micLevel, setMicLevel] = useState(0);
  const [micHeard, setMicHeard] = useState(false);
  const [supported, setSupported] = useState(true);

  const videoRef = useRef<MediaStream | null>(null);
  const audioRef = useRef<MediaStream | null>(null);
  const audioContextRef = useRef<AudioContext | null>(null);
  const mountedRef = useRef(true);

  const refreshDevices = useCallback(async () => {
    if (!navigator.mediaDevices?.enumerateDevices) return;
    try {
      const all = await navigator.mediaDevices.enumerateDevices();
      setDevices({
        cameras: all.filter((d) => d.kind === "videoinput"),
        mics: all.filter((d) => d.kind === "audioinput"),
        speakers: all.filter((d) => d.kind === "audiooutput"),
      });
    } catch {
      /* enumerate can fail in locked-down browsers; the pickers simply stay empty */
    }
  }, []);

  const requestCamera = useCallback(
    async (cameraId?: string) => {
      if (!navigator.mediaDevices?.getUserMedia) {
        setSupported(false);
        setCameraProblem("unsupported");
        return;
      }
      stopTracks(videoRef.current);
      videoRef.current = null;
      setVideoStream(null);
      try {
        const stream = await navigator.mediaDevices.getUserMedia({
          video: {
            ...(cameraId ? { deviceId: { exact: cameraId } } : { facingMode: "user" }),
            width: { ideal: 1280 },
            height: { ideal: 720 },
          },
          audio: false,
        });
        if (!mountedRef.current) {
          stopTracks(stream);
          return;
        }
        stopTracks(videoRef.current); // a concurrent request may have landed meanwhile
        videoRef.current = stream;
        setVideoStream(stream);
        setCameraProblem(null);
        const settings = stream.getVideoTracks()[0]?.getSettings();
        if (settings?.deviceId) setSelection((s) => ({ ...s, cameraId: settings.deviceId }));
      } catch (error) {
        setCameraProblem(classify(error));
      }
    },
    [],
  );

  const requestMic = useCallback(async (micId?: string) => {
    if (!navigator.mediaDevices?.getUserMedia) {
      setSupported(false);
      setMicProblem("unsupported");
      return;
    }
    stopTracks(audioRef.current);
    audioRef.current = null;
    setAudioStream(null);
    try {
      const stream = await navigator.mediaDevices.getUserMedia({
        audio: {
          ...(micId ? { deviceId: { exact: micId } } : {}),
          echoCancellation: true,
          noiseSuppression: true,
          autoGainControl: true,
        },
        video: false,
      });
      if (!mountedRef.current) {
        stopTracks(stream);
        return;
      }
      stopTracks(audioRef.current);
      audioRef.current = stream;
      setAudioStream(stream);
      setMicProblem(null);
      setMicHeard(false);
      const settings = stream.getAudioTracks()[0]?.getSettings();
      if (settings?.deviceId) setSelection((s) => ({ ...s, micId: settings.deviceId }));
    } catch (error) {
      setMicProblem(classify(error));
    }
  }, []);

  const requestAll = useCallback(async () => {
    setRequesting(true);
    await Promise.all([requestCamera(selection.cameraId), requestMic(selection.micId)]);
    await refreshDevices();
    setRequesting(false);
    // selection.* are read on purpose only at call time; callers trigger re-requests explicitly.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [requestCamera, requestMic, refreshDevices]);

  // Initial request and device list updates.
  useEffect(() => {
    void requestAll();
    const onChange = () => void refreshDevices();
    navigator.mediaDevices?.addEventListener?.("devicechange", onChange);
    return () => {
      navigator.mediaDevices?.removeEventListener?.("devicechange", onChange);
    };
  }, [requestAll, refreshDevices]);

  // Stop everything on unmount.
  useEffect(() => {
    mountedRef.current = true;
    return () => {
      mountedRef.current = false;
      stopTracks(videoRef.current);
      videoRef.current = null;
      stopTracks(audioRef.current);
      audioRef.current = null;
      void audioContextRef.current?.close().catch(() => undefined);
    };
  }, []);

  // Microphone level meter.
  useEffect(() => {
    if (!audioStream) {
      setMicLevel(0);
      return;
    }
    const AudioContextCtor =
      window.AudioContext ?? (window as unknown as { webkitAudioContext?: typeof AudioContext }).webkitAudioContext;
    if (!AudioContextCtor) return;
    const context = new AudioContextCtor();
    audioContextRef.current = context;
    const source = context.createMediaStreamSource(audioStream);
    const analyser = context.createAnalyser();
    analyser.fftSize = 1024;
    analyser.smoothingTimeConstant = 0.6;
    source.connect(analyser);
    const data = new Uint8Array(analyser.fftSize);
    let frame = 0;
    let last = 0;
    let smoothed = 0;

    const tick = (now: number) => {
      frame = requestAnimationFrame(tick);
      if (now - last < 66) return; // ~15 fps is plenty for a meter
      last = now;
      analyser.getByteTimeDomainData(data);
      let sum = 0;
      for (let i = 0; i < data.length; i += 1) {
        const v = (data[i] - 128) / 128;
        sum += v * v;
      }
      const rms = Math.sqrt(sum / data.length);
      const level = Math.min(1, rms * 4);
      smoothed = smoothed * 0.7 + level * 0.3;
      setMicLevel(smoothed);
      if (smoothed > 0.08) setMicHeard(true);
    };
    frame = requestAnimationFrame(tick);
    void context.resume().catch(() => undefined);

    return () => {
      cancelAnimationFrame(frame);
      source.disconnect();
      analyser.disconnect();
      void context.close().catch(() => undefined);
      if (audioContextRef.current === context) audioContextRef.current = null;
    };
  }, [audioStream]);

  const selectCamera = useCallback(
    async (cameraId: string) => {
      setSelection((s) => ({ ...s, cameraId }));
      await requestCamera(cameraId);
    },
    [requestCamera],
  );

  const selectMic = useCallback(
    async (micId: string) => {
      setSelection((s) => ({ ...s, micId }));
      await requestMic(micId);
    },
    [requestMic],
  );

  const selectSpeaker = useCallback((speakerId: string) => {
    setSelection((s) => ({ ...s, speakerId }));
  }, []);

  /** Plays a short, soft two-note chime through the selected output (when the browser allows it). */
  const playTestTone = useCallback(async () => {
    const AudioContextCtor =
      window.AudioContext ?? (window as unknown as { webkitAudioContext?: typeof AudioContext }).webkitAudioContext;
    if (!AudioContextCtor) return false;
    const context = new AudioContextCtor();
    const destination = context.createMediaStreamDestination();
    const gain = context.createGain();
    gain.gain.value = 0.0001;
    gain.connect(destination);
    gain.connect(context.destination);

    const notes = [523.25, 659.25];
    notes.forEach((frequency, index) => {
      const osc = context.createOscillator();
      osc.type = "sine";
      osc.frequency.value = frequency;
      const start = context.currentTime + index * 0.35;
      osc.connect(gain);
      osc.start(start);
      osc.stop(start + 0.4);
    });
    gain.gain.setValueAtTime(0.0001, context.currentTime);
    gain.gain.exponentialRampToValueAtTime(0.3, context.currentTime + 0.05);
    gain.gain.exponentialRampToValueAtTime(0.0001, context.currentTime + 0.9);

    const element = new Audio();
    element.srcObject = destination.stream;
    const sinkCapable = element as HTMLAudioElement & { setSinkId?: (id: string) => Promise<void> };
    if (selection.speakerId && typeof sinkCapable.setSinkId === "function") {
      try {
        await sinkCapable.setSinkId(selection.speakerId);
        // When we can route through the element, do not also play on the default output.
        gain.disconnect(context.destination);
      } catch {
        /* unsupported sink: fall back to default output */
      }
    }
    try {
      await element.play();
    } catch {
      /* element playback may be blocked; the direct connection still plays */
    }
    await context.resume().catch(() => undefined);
    setTimeout(() => {
      element.pause();
      element.srcObject = null;
      void context.close().catch(() => undefined);
    }, 1400);
    return true;
  }, [selection.speakerId]);

  return {
    supported,
    requesting,
    videoStream,
    audioStream,
    cameraProblem,
    micProblem,
    devices,
    selection,
    micLevel,
    micHeard,
    requestAll,
    selectCamera,
    selectMic,
    selectSpeaker,
    playTestTone,
  };
}
