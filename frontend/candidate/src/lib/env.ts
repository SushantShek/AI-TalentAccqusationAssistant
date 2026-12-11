/**
 * Public runtime configuration. All values are inlined at build time (NEXT_PUBLIC_*).
 */

export const API_BASE_URL = (
  process.env.NEXT_PUBLIC_API_BASE_URL ?? "http://localhost:8000"
).replace(/\/+$/, "");

/** Used only when the join response does not carry a `livekit_url`. */
export const LIVEKIT_URL_FALLBACK = process.env.NEXT_PUBLIC_LIVEKIT_URL ?? "";

/** Dev-only: fake the API and play a scripted agent without LiveKit. */
export const MOCK_ROOM = process.env.NEXT_PUBLIC_MOCK_ROOM === "1";

/** How long the room stays open for a reconnect after a connection drop (design doc section 10). */
export const RECONNECT_GRACE_MINUTES = 10;
