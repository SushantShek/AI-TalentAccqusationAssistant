/** Typed fetch wrapper for the internal console API. */

import { getAuthHeaders, notifyUnauthorized } from "../auth/session";
import type {
  AuditEventOut,
  AuditQuery,
  CandidateCreate,
  CandidateOut,
  IdvCheckOut,
  IdvDecisionIn,
  InterviewCreate,
  InterviewOut,
  JoinLinkOut,
  MeOut,
  OverrideIn,
  PlanOut,
  PlanPatch,
  PresignedUrlOut,
  PublishOut,
  ReportOut,
  RequisitionCreate,
  RequisitionOut,
  ResumeProfileOut,
  TopicSheetManual,
  TopicSheetOut,
  TranscriptOut,
  CopilotAnswerIn,
  CopilotNextIn,
  CopilotStateOut,
  CopilotTranscriptOut,
} from "./types";

export const API_BASE_URL = (process.env.NEXT_PUBLIC_API_BASE_URL ?? "http://localhost:8000").replace(/\/$/, "");

export type Clearance = "pii" | "idv";

export class ApiError extends Error {
  readonly status: number;
  readonly detail: unknown;
  readonly url: string;

  constructor(status: number, detail: unknown, url: string, message?: string) {
    super(message ?? detailToMessage(detail) ?? `Request failed with status ${status}`);
    this.name = "ApiError";
    this.status = status;
    this.detail = detail;
    this.url = url;
  }

  get isUnauthorized(): boolean {
    return this.status === 401;
  }

  get isForbidden(): boolean {
    return this.status === 403;
  }

  get isNotFound(): boolean {
    return this.status === 404;
  }

  /** When a 403 names a clearance in its detail, which one is missing. */
  get missingClearance(): Clearance | null {
    if (this.status !== 403) return null;
    const text = detailToMessage(this.detail)?.toLowerCase() ?? "";
    if (/\bidv\b/.test(text)) return "idv";
    if (/\bpii\b/.test(text)) return "pii";
    return null;
  }
}

export class NetworkError extends Error {
  constructor(message = "The API could not be reached.") {
    super(message);
    this.name = "NetworkError";
  }
}

function detailToMessage(detail: unknown): string | null {
  if (detail == null) return null;
  if (typeof detail === "string") return detail;
  if (Array.isArray(detail)) {
    const parts = detail
      .map((item) => {
        if (item && typeof item === "object" && "msg" in item) {
          const loc = Array.isArray((item as { loc?: unknown[] }).loc)
            ? (item as { loc: unknown[] }).loc.filter((l) => l !== "body").join(".")
            : "";
          return loc ? `${loc}: ${String((item as { msg: unknown }).msg)}` : String((item as { msg: unknown }).msg);
        }
        return typeof item === "string" ? item : null;
      })
      .filter(Boolean);
    return parts.length ? parts.join("; ") : null;
  }
  if (typeof detail === "object" && "message" in detail) {
    return String((detail as { message: unknown }).message);
  }
  return null;
}

/** Human-readable description of any error thrown by the client. */
export function describeError(error: unknown): string {
  if (error instanceof ApiError) return error.message;
  if (error instanceof Error) return error.message;
  return "Something went wrong.";
}

export type QueryParams = Record<string, string | number | boolean | null | undefined>;

export interface RequestOptions {
  method?: "GET" | "POST" | "PATCH" | "PUT" | "DELETE";
  query?: QueryParams;
  /** Plain objects are sent as JSON; FormData is sent as multipart. */
  body?: unknown;
  signal?: AbortSignal;
  headers?: Record<string, string>;
}

export function buildUrl(path: string, query?: QueryParams): string {
  const url = new URL(path.startsWith("http") ? path : `${API_BASE_URL}${path}`);
  if (query) {
    for (const [key, value] of Object.entries(query)) {
      if (value === undefined || value === null || value === "") continue;
      url.searchParams.set(key, String(value));
    }
  }
  return url.toString();
}

async function parseBody(res: Response): Promise<unknown> {
  if (res.status === 204) return undefined;
  const type = res.headers.get("content-type") ?? "";
  if (type.includes("application/json")) return res.json().catch(() => undefined);
  const text = await res.text().catch(() => "");
  return text || undefined;
}

export async function apiFetch<T>(path: string, options: RequestOptions = {}): Promise<T> {
  const { method = "GET", query, body, signal, headers = {} } = options;
  const url = buildUrl(path, query);
  const authHeaders = await getAuthHeaders();

  const init: RequestInit = {
    method,
    signal,
    headers: { Accept: "application/json", ...authHeaders, ...headers },
  };

  if (body instanceof FormData) {
    init.body = body;
  } else if (body !== undefined) {
    (init.headers as Record<string, string>)["Content-Type"] = "application/json";
    init.body = JSON.stringify(body);
  }

  let res: Response;
  try {
    res = await fetch(url, init);
  } catch (error) {
    if (error instanceof DOMException && error.name === "AbortError") throw error;
    throw new NetworkError();
  }

  if (!res.ok) {
    const payload = await parseBody(res);
    const detail =
      payload && typeof payload === "object" && "detail" in payload
        ? (payload as { detail: unknown }).detail
        : payload;
    if (res.status === 401) notifyUnauthorized();
    throw new ApiError(res.status, detail, url);
  }

  return (await parseBody(res)) as T;
}

function appendForm(form: FormData, values: Record<string, unknown>): void {
  for (const [key, value] of Object.entries(values)) {
    if (value === undefined || value === null || value === "") continue;
    form.append(key, String(value));
  }
}

// ---- endpoints -----------------------------------------------------------------------

export const api = {
  me: () => apiFetch<MeOut>("/api/v1/me"),

  requisitions: {
    list: () => apiFetch<RequisitionOut[]>("/api/v1/requisitions"),
    get: (id: string) => apiFetch<RequisitionOut>(`/api/v1/requisitions/${id}`),
    create: (input: RequisitionCreate) =>
      apiFetch<RequisitionOut>("/api/v1/requisitions", { method: "POST", body: input }),
    topicSheets: (id: string) => apiFetch<TopicSheetOut[]>(`/api/v1/requisitions/${id}/topic-sheets`),
    uploadTopicSheet: (id: string, file: File) => {
      const form = new FormData();
      form.append("file", file, file.name);
      return apiFetch<TopicSheetOut>(`/api/v1/requisitions/${id}/topic-sheets`, { method: "POST", body: form });
    },
    createTopicSheet: (id: string, input: TopicSheetManual) =>
      apiFetch<TopicSheetOut>(`/api/v1/requisitions/${id}/topic-sheets`, { method: "POST", body: input }),
  },

  candidates: {
    list: () => apiFetch<CandidateOut[]>("/api/v1/candidates"),
    get: (id: string) => apiFetch<CandidateOut>(`/api/v1/candidates/${id}`),
    /** Multipart: each JSON field as a form field plus the optional `resume` file. */
    create: (input: CandidateCreate, resume?: File | null) => {
      const form = new FormData();
      appendForm(form, input as unknown as Record<string, unknown>);
      if (resume) form.append("resume", resume, resume.name);
      return apiFetch<CandidateOut>("/api/v1/candidates", { method: "POST", body: form });
    },
    /** Parsed resume claims; not part of the core contract, so callers tolerate a 404. */
    resume: (id: string) => apiFetch<ResumeProfileOut>(`/api/v1/candidates/${id}/resume`),
  },

  interviews: {
    list: (requisitionId?: string) =>
      apiFetch<InterviewOut[]>("/api/v1/interviews", { query: { requisition_id: requisitionId } }),
    get: (id: string) => apiFetch<InterviewOut>(`/api/v1/interviews/${id}`),
    create: (input: InterviewCreate) => apiFetch<InterviewOut>("/api/v1/interviews", { method: "POST", body: input }),
    joinLink: (id: string) => apiFetch<JoinLinkOut>(`/api/v1/interviews/${id}/join-link`, { method: "POST" }),
    plan: {
      get: (id: string) => apiFetch<PlanOut>(`/api/v1/interviews/${id}/plan`),
      generate: (id: string) => apiFetch<PlanOut>(`/api/v1/interviews/${id}/plan`, { method: "POST" }),
      patch: (id: string, patch: PlanPatch) =>
        apiFetch<PlanOut>(`/api/v1/interviews/${id}/plan`, { method: "PATCH", body: patch }),
    },
    transcript: (id: string) => apiFetch<TranscriptOut>(`/api/v1/interviews/${id}/transcript`),
    recordingUrl: (id: string) => apiFetch<PresignedUrlOut>(`/api/v1/interviews/${id}/recording-url`),
    idv: (id: string) => apiFetch<IdvCheckOut>(`/api/v1/interviews/${id}/idv`),
    idvDecision: (id: string, input: IdvDecisionIn) =>
      apiFetch<IdvCheckOut>(`/api/v1/interviews/${id}/idv/decision`, { method: "POST", body: input }),
    abort: (id: string) => apiFetch<InterviewOut>(`/api/v1/interviews/${id}/abort`, { method: "POST" }),
    report: (id: string) => apiFetch<ReportOut>(`/api/v1/interviews/${id}/report`),
    liveUrl: (id: string) => buildUrl(`/api/v1/interviews/${id}/live`),
    copilot: {
      get: (id: string) => apiFetch<CopilotStateOut>(`/api/v1/interviews/${id}/copilot`),
      start: (id: string) => apiFetch<CopilotStateOut>(`/api/v1/interviews/${id}/copilot/start`, { method: "POST" }),
      next: (id: string, input: CopilotNextIn) =>
        apiFetch<CopilotStateOut>(`/api/v1/interviews/${id}/copilot/next`, { method: "POST", body: input }),
      answer: (id: string, input: CopilotAnswerIn) =>
        apiFetch<CopilotStateOut>(`/api/v1/interviews/${id}/copilot/answer`, { method: "POST", body: input }),
      transcribe: (id: string, clip: Blob) => {
        const form = new FormData();
        form.append("audio", clip, "clip.wav");
        return apiFetch<CopilotTranscriptOut>(`/api/v1/interviews/${id}/copilot/transcribe`, { method: "POST", body: form });
      },
      end: (id: string) => apiFetch<CopilotStateOut>(`/api/v1/interviews/${id}/copilot/end`, { method: "POST" }),
    },
  },

  reports: {
    get: (id: string) => apiFetch<ReportOut>(`/api/v1/reports/${id}`),
    override: (id: string, input: OverrideIn) =>
      apiFetch<ReportOut>(`/api/v1/reports/${id}/overrides`, { method: "POST", body: input }),
    publish: (id: string) => apiFetch<PublishOut>(`/api/v1/reports/${id}/publish`, { method: "POST" }),
  },

  audit: {
    list: (filters: AuditQuery) =>
      apiFetch<AuditEventOut[]>("/api/v1/audit", {
        query: { region: filters.region, action: filters.action, from: filters.from, to: filters.to },
      }),
  },
};
