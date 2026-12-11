/**
 * In-memory stand-in for the candidate API, used when NEXT_PUBLIC_MOCK_ROOM=1.
 * Open /join/anything to get a working interview; /join/expired simulates a spent link.
 */

import { ApiError, type CandidateApi } from "../api";
import { mockRegistry } from "./registry";

const delay = (ms: number) => new Promise<void>((resolve) => setTimeout(resolve, ms));

export const mockApi: CandidateApi = {
  async join(token) {
    await delay(500);
    if (token === "expired" || token === "used") {
      throw new ApiError("Join link has expired", 401);
    }
    if (token === "offline") {
      throw new ApiError("Failed to fetch", 0, "network");
    }
    const interviewId = `mock-${token.slice(0, 8)}`;
    mockRegistry.ensure(interviewId);
    return {
      interview_id: interviewId,
      room_name: `interview-${interviewId}`,
      livekit_url: "",
      livekit_token: "mock",
      candidate_first_name: "Priya",
      minutes_total: 30,
      recording_notice:
        "This interview is recorded (audio and video) so that a member of the hiring team can review it. By continuing you confirm that you understand this.",
      state: "lobby",
    };
  },

  async consent(session, body) {
    await delay(350);
    if (!body.recording || !body.id_capture) {
      throw new ApiError("Both consents are required", 422);
    }
    mockRegistry.ensure(session.interviewId).consented = true;
  },

  async event(session, body) {
    // Audited silently in the real system; here we just make it visible to developers.
    if (typeof console !== "undefined") {
      console.debug("[mock] candidate event", session.interviewId, body.kind, body.at_ms, body.details);
    }
  },

  async status(session) {
    await delay(120);
    const entry = mockRegistry.ensure(session.interviewId);
    return { interview_id: session.interviewId, state: entry.status };
  },

  async healthz() {
    const started = performance.now();
    await delay(60 + Math.random() * 60);
    return { ok: true, rttMs: Math.round(performance.now() - started) };
  },
};
