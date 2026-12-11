/**
 * LiveKit data-channel protocol between the candidate app and the voice agent.
 * Source of truth: docs/PROTOCOL.md. Topic `interview`, reliable delivery, JSON.
 * Every message has `type` and `at_ms` (ms since the candidate joined). Unknown types are ignored.
 */

import { z } from "zod";
import { sinceJoinedMs } from "./clock";

export const PROTOCOL_TOPIC = "interview" as const;

export const roomPhaseSchema = z.enum([
  "lobby",
  "id_check",
  "intro",
  "questioning",
  "closing",
  "ended",
]);
export type RoomPhase = z.infer<typeof roomPhaseSchema>;

export const idCapturePhaseSchema = z.enum([
  "start",
  "hold_still",
  "captured",
  "retry",
  "done",
  "skipped",
]);
export type IdCapturePhase = z.infer<typeof idCapturePhaseSchema>;

const base = { at_ms: z.number().int().nonnegative().catch(0) };

// ---- Agent -> candidate ----------------------------------------------------------------

export const agentMessageSchema = z.discriminatedUnion("type", [
  z.object({ ...base, type: z.literal("state"), state: roomPhaseSchema }),
  z.object({
    ...base,
    type: z.literal("caption"),
    speaker: z.enum(["agent", "candidate"]),
    text: z.string(),
    final: z.boolean(),
    segment_id: z.union([z.string(), z.number()]).transform(String),
  }),
  z.object({ ...base, type: z.literal("agent_text"), text: z.string() }),
  z.object({ ...base, type: z.literal("audio_mode"), mode: z.enum(["browser", "livekit"]) }),
  z.object({
    ...base,
    type: z.literal("id_capture"),
    phase: idCapturePhaseSchema,
    hint: z.string().catch(""),
  }),
  z.object({ ...base, type: z.literal("nudge"), text: z.string() }),
  z.object({ ...base, type: z.literal("fallback"), mode: z.enum(["voice", "text"]) }),
  z.object({ ...base, type: z.literal("closing"), message: z.string() }),
]);
export type AgentMessage = z.infer<typeof agentMessageSchema>;

// ---- Candidate -> agent ----------------------------------------------------------------

export type CandidateMessage =
  | { type: "candidate_text"; at_ms: number; text: string }
  | { type: "request_repeat"; at_ms: number }
  | { type: "request_pause"; at_ms: number }
  | { type: "request_stop"; at_ms: number }
  | { type: "device"; at_ms: number; camera: boolean; microphone: boolean }
  | { type: "id_frame"; at_ms: number; frame_b64: string; kind: "id" | "selfie" };

/** `Omit` that distributes over a union, so each variant keeps its own fields. */
export type DistributiveOmit<T, K extends PropertyKey> = T extends unknown ? Omit<T, K> : never;

/** A candidate message before the clock stamps it. */
export type UnstampedCandidateMessage = DistributiveOmit<CandidateMessage, "at_ms">;

/** An agent message before the clock stamps it (used by the mock agent). */
export type UnstampedAgentMessage = DistributiveOmit<AgentMessage, "at_ms">;

/** Stamp a candidate message with the shared clock. */
export function stamp(message: UnstampedCandidateMessage): CandidateMessage {
  return { ...message, at_ms: sinceJoinedMs() } as CandidateMessage;
}

const encoder = new TextEncoder();
const decoder = new TextDecoder();

export function encodeMessage(message: CandidateMessage): Uint8Array {
  return encoder.encode(JSON.stringify(message));
}

/**
 * Decode an incoming payload. Returns `null` for malformed JSON or unknown/invalid types
 * (the protocol says unknown types are ignored).
 */
export function decodeAgentMessage(payload: Uint8Array | string): AgentMessage | null {
  let raw: unknown;
  try {
    raw = JSON.parse(typeof payload === "string" ? payload : decoder.decode(payload));
  } catch {
    return null;
  }
  const parsed = agentMessageSchema.safeParse(raw);
  return parsed.success ? parsed.data : null;
}
