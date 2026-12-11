/**
 * Candidate API client. Wire types mirror backend/interview_agent/api/schemas.py.
 */

import { z } from "zod";
import { API_BASE_URL, MOCK_ROOM } from "./env";
import { mockApi } from "./mock/api";

export const interviewStateSchema = z.enum([
  "scheduled",
  "lobby",
  "id_check",
  "intro",
  "questioning",
  "closing",
  "ended",
  "grading",
  "in_review",
  "published",
  "aborted",
]);
export type InterviewState = z.infer<typeof interviewStateSchema>;

export const candidateJoinOutSchema = z
  .object({
    interview_id: z.string(),
    room_name: z.string(),
    livekit_url: z.string().catch(""),
    livekit_token: z.string(),
    candidate_first_name: z.string().catch(""),
    minutes_total: z.number().catch(30),
    recording_notice: z.string().catch(""),
    state: interviewStateSchema.catch("lobby"),
    /** Optional: a dedicated bearer for follow-up calls. Falls back to the join token. */
    session_token: z.string().optional(),
  })
  .loose();
export type CandidateJoinOut = z.infer<typeof candidateJoinOutSchema>;

export interface CandidateConsentIn {
  recording: boolean;
  id_capture: boolean;
}

export type CandidateEventKind =
  | "visibility_hidden"
  | "visibility_visible"
  | "focus_lost"
  | "focus_gained"
  | "device_change";

export interface CandidateEventIn {
  kind: CandidateEventKind;
  at_ms: number;
  details?: Record<string, unknown>;
}

export const candidateStatusOutSchema = z
  .object({
    interview_id: z.string(),
    state: z.enum(["not_started", "in_progress", "closed"]),
  })
  .loose();
export type CandidateStatusOut = z.infer<typeof candidateStatusOutSchema>;

/** Everything a request after join needs. */
export interface CandidateSession {
  interviewId: string;
  /** `session_token` from the join response when present, otherwise the join-link token. */
  authToken: string;
}

export class ApiError extends Error {
  readonly status: number;
  readonly kind: "http" | "network" | "parse";

  constructor(message: string, status: number, kind: "http" | "network" | "parse" = "http") {
    super(message);
    this.name = "ApiError";
    this.status = status;
    this.kind = kind;
  }

  /** 401/403/404/410: the one-time link is spent, expired, or unknown. */
  get isLinkInvalid(): boolean {
    return this.kind === "http" && [401, 403, 404, 410].includes(this.status);
  }
}

async function request<T>(
  path: string,
  init: RequestInit & { session?: CandidateSession; schema?: z.ZodType<T> } = {},
): Promise<T> {
  const { session, schema, ...rest } = init;
  const headers = new Headers(rest.headers);
  headers.set("Accept", "application/json");
  if (rest.body !== undefined && !headers.has("Content-Type")) {
    headers.set("Content-Type", "application/json");
  }
  if (session) headers.set("Authorization", `Bearer ${session.authToken}`);

  let response: Response;
  try {
    response = await fetch(`${API_BASE_URL}${path}`, { ...rest, headers, cache: "no-store" });
  } catch (error) {
    throw new ApiError(
      error instanceof Error ? error.message : "Network request failed",
      0,
      "network",
    );
  }

  if (!response.ok) {
    let detail = "";
    try {
      const body = (await response.json()) as { detail?: unknown };
      if (typeof body.detail === "string") detail = body.detail;
    } catch {
      /* body may be empty */
    }
    throw new ApiError(detail || `Request failed with status ${response.status}`, response.status);
  }

  if (response.status === 204 || !schema) return undefined as T;

  let json: unknown;
  try {
    json = await response.json();
  } catch {
    throw new ApiError("Unexpected response from the server", response.status, "parse");
  }
  const parsed = schema.safeParse(json);
  if (!parsed.success) {
    throw new ApiError("Unexpected response from the server", response.status, "parse");
  }
  return parsed.data;
}

// ---- Real client -------------------------------------------------------------------------

const realApi = {
  async join(token: string): Promise<CandidateJoinOut> {
    return request("/candidate/v1/join", {
      method: "POST",
      body: JSON.stringify({ token }),
      schema: candidateJoinOutSchema,
    });
  },

  async consent(session: CandidateSession, body: CandidateConsentIn): Promise<void> {
    await request<void>(`/candidate/v1/interviews/${session.interviewId}/consent`, {
      method: "POST",
      body: JSON.stringify(body),
      session,
    });
  },

  async event(
    session: CandidateSession,
    body: CandidateEventIn,
    options: { keepalive?: boolean } = {},
  ): Promise<void> {
    await request<void>(`/candidate/v1/interviews/${session.interviewId}/events`, {
      method: "POST",
      body: JSON.stringify({ details: {}, ...body }),
      session,
      keepalive: options.keepalive,
    });
  },

  async status(session: CandidateSession): Promise<CandidateStatusOut> {
    return request(`/candidate/v1/interviews/${session.interviewId}/status`, {
      method: "GET",
      session,
      schema: candidateStatusOutSchema,
    });
  },

  /** Simple reachability / round-trip probe used by the device check. */
  async healthz(): Promise<{ ok: boolean; rttMs: number }> {
    const started = performance.now();
    try {
      const response = await fetch(`${API_BASE_URL}/healthz`, { cache: "no-store" });
      return { ok: response.ok, rttMs: Math.round(performance.now() - started) };
    } catch {
      return { ok: false, rttMs: Math.round(performance.now() - started) };
    }
  },
};

export type CandidateApi = typeof realApi;

/** Mock mode (NEXT_PUBLIC_MOCK_ROOM=1) swaps the whole client; see src/lib/mock. */
export function getCandidateApi(): CandidateApi {
  return MOCK_ROOM ? mockApi : realApi;
}

export function sessionFromJoin(joinToken: string, out: CandidateJoinOut): CandidateSession {
  return {
    interviewId: out.interview_id,
    authToken: out.session_token && out.session_token.length > 0 ? out.session_token : joinToken,
  };
}
