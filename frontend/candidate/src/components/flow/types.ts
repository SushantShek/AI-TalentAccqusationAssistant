import type { InputMode } from "@/hooks/useInterviewProtocol";

/** What the device check learned, handed to the room. */
export interface DevicePrefs {
  cameraId?: string;
  micId?: string;
  speakerId?: string;
  cameraOk: boolean;
  micOk: boolean;
  inputMode: InputMode;
}
