"use client";

import { useReducer } from "react";
import type { AgentMessage, IdCapturePhase, RoomPhase } from "@/lib/protocol";

export interface CaptionLine {
  segmentId: string;
  speaker: "agent" | "candidate";
  text: string;
  final: boolean;
}

export interface IdCaptureState {
  phase: IdCapturePhase;
  hint: string;
  /** Which frame the next `hold_still` should capture: the document first, then the selfie. */
  expectedKind: "id" | "selfie";
  /** What the most recent `captured` referred to (for the overlay while it shows "Captured"). */
  capturedKind: "id" | "selfie" | null;
  /** Increments on every id_capture message so effects can react once per message. */
  seq: number;
}

export type InputMode = "voice" | "text";
export type AgentAudioMode = "browser" | "livekit";

export interface ProtocolState {
  phase: RoomPhase | null;
  captions: CaptionLine[];
  agentText: string | null;
  agentTextSeq: number;
  agentAudioMode: AgentAudioMode | null;
  nudge: { text: string; seq: number } | null;
  inputMode: InputMode;
  /** True while the agent has asked for typed answers (STT outage). */
  agentForcedText: boolean;
  idCapture: IdCaptureState | null;
  closingMessage: string | null;
  ended: boolean;
}

export type ProtocolAction =
  | { type: "agent"; message: AgentMessage }
  | { type: "set_input_mode"; mode: InputMode }
  | { type: "clear_nudge" }
  | { type: "reset" };

const MAX_CAPTIONS = 40;

export const initialProtocolState: ProtocolState = {
  phase: null,
  captions: [],
  agentText: null,
  agentTextSeq: 0,
  agentAudioMode: null,
  nudge: null,
  inputMode: "voice",
  agentForcedText: false,
  idCapture: null,
  closingMessage: null,
  ended: false,
};

function upsertCaption(captions: CaptionLine[], line: CaptionLine): CaptionLine[] {
  const index = captions.findIndex((c) => c.segmentId === line.segmentId);
  const next = index >= 0 ? captions.map((c, i) => (i === index ? line : c)) : [...captions, line];
  return next.length > MAX_CAPTIONS ? next.slice(next.length - MAX_CAPTIONS) : next;
}

export function protocolReducer(state: ProtocolState, action: ProtocolAction): ProtocolState {
  switch (action.type) {
    case "reset":
      return initialProtocolState;

    case "set_input_mode":
      return { ...state, inputMode: action.mode };

    case "clear_nudge":
      return state.nudge ? { ...state, nudge: null } : state;

    case "agent": {
      const message = action.message;
      switch (message.type) {
        case "state": {
          const ended = message.state === "ended";
          return {
            ...state,
            phase: message.state,
            ended: state.ended || ended,
            // Leaving the ID check always hides the overlay.
            idCapture: message.state === "id_check" ? state.idCapture : null,
          };
        }
        case "caption":
          return {
            ...state,
            captions: upsertCaption(state.captions, {
              segmentId: message.segment_id,
              speaker: message.speaker,
              text: message.text,
              final: message.final,
            }),
          };
        case "agent_text":
          return { ...state, agentText: message.text, agentTextSeq: state.agentTextSeq + 1, nudge: null };
        case "audio_mode":
          return { ...state, agentAudioMode: message.mode };
        case "nudge":
          return { ...state, nudge: { text: message.text, seq: (state.nudge?.seq ?? 0) + 1 } };
        case "fallback":
          return {
            ...state,
            inputMode: message.mode,
            agentForcedText: message.mode === "text",
          };
        case "closing":
          return { ...state, closingMessage: message.message };
        case "id_capture": {
          const seq = (state.idCapture?.seq ?? 0) + 1;
          if (message.phase === "done" || message.phase === "skipped") {
            return { ...state, idCapture: null };
          }
          let expectedKind: "id" | "selfie" = state.idCapture?.expectedKind ?? "id";
          let capturedKind = state.idCapture?.capturedKind ?? null;
          if (message.phase === "retry") expectedKind = "id";
          if (message.phase === "captured") {
            // After the document is captured the next frame is the selfie.
            capturedKind = expectedKind;
            expectedKind = "selfie";
          }
          return {
            ...state,
            idCapture: { phase: message.phase, hint: message.hint, expectedKind, capturedKind, seq },
          };
        }
        default:
          return state;
      }
    }
    default:
      return state;
  }
}

export function useInterviewProtocol(initialMode: InputMode = "voice") {
  return useReducer(protocolReducer, { ...initialProtocolState, inputMode: initialMode });
}
