import type { DevicePrefs } from "@/components/flow/types";
import type { InputMode } from "@/hooks/useInterviewProtocol";
import type { CandidateEventKind, CandidateJoinOut, CandidateSession } from "@/lib/api";

export type ConnectionStatus = "connecting" | "connected" | "reconnecting" | "disconnected";

export interface RoomMedia {
  micEnabled: boolean;
  camEnabled: boolean;
  micAvailable: boolean;
  camAvailable: boolean;
  agentSpeaking: boolean;
  agentPresent: boolean;
  /** True when the browser blocked autoplay and the candidate must tap to hear the interviewer. */
  needsAudioUnlock: boolean;
}

export interface RoomActions {
  toggleMic: () => void;
  toggleCam: () => void;
  requestRepeat: () => void;
  requestPause: () => void;
  requestStop: () => void;
  sendText: (text: string) => void;
  setInputMode: (mode: InputMode) => void;
  rejoin: () => void;
  unlockAudio: () => void;
}

export type EndReason = "agent" | "room_closed" | "timeout";

/** Shared by the live (LiveKit) and mock room controllers. */
export interface RoomControllerProps {
  joinInfo: CandidateJoinOut;
  session: CandidateSession;
  prefs: DevicePrefs;
  reportEvent: (kind: CandidateEventKind, details?: Record<string, unknown>) => void;
  onClosing: (message: string | null) => void;
  onEnded: (reason: EndReason) => void;
}
